#!/usr/bin/env python3
"""AVIX Браузер: лёгкий браузер AVIX OS на движке Chromium (Qt WebEngine).

Свой интерфейс: вкладки, адресная строка с поиском и подсказками, закладки,
история, загрузки, приватные окна, поиск по странице, масштаб.
Бережёт память: фоновые вкладки «засыпают», вкладки восстанавливаются без загрузки,
число процессов движка подбирается под объём памяти компьютера.
"""
import json
import os
import re
import sys
import time
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlparse, urlunparse

APP_NAME = "AVIX Браузер"
APP_ID = "avix-browser"
VERSION = "1.0"

# ---------------------------------------------------------------- память
def total_ram_mb():
    if os.environ.get("AVIX_RAM_MB", "").isdigit():
        return int(os.environ["AVIX_RAM_MB"])
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 2048


RAM_MB = total_ram_mb()
LOW_MEMORY = RAM_MB < 1500


def software_gl():
    """Нет аппаратного OpenGL (виртуальная машина, нет драйвера, удалённый стенд)?

    Тогда OpenGL у Qt рисует программно (llvmpipe), и окно с веб-страницей в простое
    перерисовывается целиком на процессоре. Замер на стенде, страница с анимацией:
    106% ядра через llvmpipe против 39% при программной отрисовке; статичная — около 0%. Ответ запоминается до перезагрузки.
    AVIX_SOFTWARE_GL=1 / 0 — задать вручную.
    """
    forced = os.environ.get("AVIX_SOFTWARE_GL", "")
    if forced in ("0", "1"):
        return forced == "1"
    import glob
    import subprocess
    if not glob.glob("/dev/dri/*"):
        return True
    cache = os.path.join(os.path.expanduser("~/.cache"), "avix", "gl-renderer")
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            boot = f.read().strip()
    except OSError:
        boot = ""
    renderer = None
    try:
        with open(cache, encoding="utf-8") as f:
            cached_boot, cached = f.read().split("\n", 1)
        if cached_boot == boot:
            renderer = cached
    except (OSError, ValueError):
        pass
    if renderer is None:
        renderer = ""
        try:
            out = subprocess.run(["glxinfo", "-B"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"OpenGL renderer string:\s*(.+)", out)
            renderer = m.group(1).strip() if m else ""
        except (OSError, subprocess.SubprocessError):
            return False          # нет glxinfo, но видеокарта есть: считаем, что ускорение работает
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache, "w", encoding="utf-8") as f:
                f.write(boot + "\n" + renderer)
        except OSError:
            pass
    return bool(re.search(r"llvmpipe|softpipe|software rasterizer|swrast", renderer, re.I))


SOFTWARE_GL = RAM_MB < 1024 or software_gl()


def chromium_flags():
    flags = [
        "--disk-cache-size=104857600",
        "--disable-background-networking",
        "--disable-breakpad",
        "--disable-features=Translate,MediaRouter,OptimizationHints",
    ]
    if RAM_MB < 1024:
        flags += ["--renderer-process-limit=1", "--enable-low-end-device-mode",
                  "--disable-gpu", "--disable-gpu-compositing", "--num-raster-threads=1",
                  "--js-flags=--max-old-space-size=192 --optimize-for-size",
                  "--disable-gpu-shader-disk-cache"]
    elif RAM_MB < 3000:
        flags += ["--renderer-process-limit=3", "--js-flags=--optimize-for-size"]
    elif RAM_MB < 6000:
        flags += ["--renderer-process-limit=6"]
    if SOFTWARE_GL and RAM_MB >= 1024:
        flags += ["--disable-gpu", "--disable-gpu-compositing"]
    extra = os.environ.get("AVIX_BROWSER_FLAGS", "")
    return " ".join(flags + ([extra] if extra else []))


os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", chromium_flags())
os.environ.setdefault("QT_QPA_PLATFORMTHEME", "gtk3")
if SOFTWARE_GL:
    # без аппаратного OpenGL (или на слабых машинах) рисуем программно, без llvmpipe
    # QT_QUICK_BACKEND=software обязателен: без OpenGL страница иначе не рисуется вовсе
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PyQt6.QtCore import (QObject, QSize, QStandardPaths, QStringListModel, Qt, QTimer,
                          QUrl, pyqtSignal)
from PyQt6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QKeySequence,
                         QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut)
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEngineHttpRequest, QWebEnginePage,
                                   QWebEnginePermission, QWebEngineProfile,
                                   QWebEngineSettings)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QApplication, QCompleter, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QProgressBar, QPushButton, QComboBox,
                             QCheckBox, QInputDialog, QSizePolicy, QStackedWidget, QTabBar,
                             QToolBar, QToolButton, QVBoxLayout, QWidget)

# ---------------------------------------------------------------- данные
DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), APP_ID)
CONF_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), APP_ID)
SHARE_DIR = os.environ.get("AVIX_BROWSER_SHARE", "/usr/share/avix-browser")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(CONF_DIR, exist_ok=True)

SEARCH_ENGINES = {
    "DuckDuckGo": "https://duckduckgo.com/?q={}",
    "Google": "https://www.google.com/search?q={}",
    "Яндекс": "https://yandex.ru/search/?text={}",
    "Bing": "https://www.bing.com/search?q={}",
}

DEFAULT_SETTINGS = {
    "search_engine": "DuckDuckGo",
    "homepage": "",            # пусто = стартовая страница AVIX
    "restore_session": True,
    "sleep_tabs_minutes": 5 if LOW_MEMORY else 30,
    "block_popups": True,
    "show_bookmarks_bar": True,
}


def load_json(name, default):
    path = os.path.join(CONF_DIR if name.endswith("settings.json") else DATA_DIR, name)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(default, dict) and isinstance(data, dict):
            merged = dict(default)
            merged.update(data)
            return merged
        return data
    except (OSError, ValueError):
        return default.copy() if isinstance(default, (dict, list)) else default


def save_json(name, data):
    path = os.path.join(CONF_DIR if name.endswith("settings.json") else DATA_DIR, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Store(QObject):
    """Настройки, закладки и история одного профиля."""
    bookmarks_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.settings = load_json("settings.json", DEFAULT_SETTINGS)
        self.bookmarks = load_json("bookmarks.json", [
            {"title": "Википедия", "url": "https://ru.wikipedia.org/"},
            {"title": "YouTube", "url": "https://www.youtube.com/"},
            {"title": "Новости", "url": "https://news.google.com/?hl=ru"},
            {"title": "Погода", "url": "https://www.gismeteo.ru/"},
        ])
        self.history = load_json("history.json", [])
        self._history_dirty = False
        self._save_timer = QTimer(self)
        self._save_timer.setInterval(15000)
        self._save_timer.timeout.connect(self.flush)
        self._save_timer.start()

    def save_settings(self):
        save_json("settings.json", self.settings)

    def search_url(self, text):
        tpl = SEARCH_ENGINES.get(self.settings["search_engine"], SEARCH_ENGINES["DuckDuckGo"])
        return tpl.format(quote_plus(text))

    def is_bookmarked(self, url):
        return any(b["url"] == url for b in self.bookmarks)

    def toggle_bookmark(self, url, title):
        if self.is_bookmarked(url):
            self.bookmarks = [b for b in self.bookmarks if b["url"] != url]
        else:
            self.bookmarks.append({"title": title or url, "url": url})
        save_json("bookmarks.json", self.bookmarks)
        self.bookmarks_changed.emit()

    def get_bookmark(self, url):
        return next((b for b in self.bookmarks if b["url"] == url), None)

    def add_bookmark(self, url, title, folder="bar"):
        if not self.get_bookmark(url):
            self.bookmarks.append({"title": title or url, "url": url, "folder": folder})
            save_json("bookmarks.json", self.bookmarks)
            self.bookmarks_changed.emit()

    def update_bookmark(self, url, title, folder):
        b = self.get_bookmark(url)
        if b is not None:
            b["title"] = title or url
            b["folder"] = folder
            save_json("bookmarks.json", self.bookmarks)
            self.bookmarks_changed.emit()

    def rename_bookmark(self, url, title):
        for b in self.bookmarks:
            if b["url"] == url:
                b["title"] = title
        save_json("bookmarks.json", self.bookmarks)
        self.bookmarks_changed.emit()

    def move_bookmark(self, url, delta):
        i = next((k for k, b in enumerate(self.bookmarks) if b["url"] == url), None)
        j = None if i is None else i + delta
        if j is None or not 0 <= j < len(self.bookmarks):
            return
        self.bookmarks.insert(j, self.bookmarks.pop(i))
        save_json("bookmarks.json", self.bookmarks)
        self.bookmarks_changed.emit()

    def remove_bookmark(self, url):
        self.bookmarks = [b for b in self.bookmarks if b["url"] != url]
        save_json("bookmarks.json", self.bookmarks)
        self.bookmarks_changed.emit()

    def add_history(self, url, title):
        if not url.startswith(("http://", "https://")):
            return
        if self.history and self.history[-1]["url"] == url:
            self.history[-1]["title"] = title or self.history[-1]["title"]
        else:
            self.history.append({"url": url, "title": title or url, "t": int(time.time())})
            if len(self.history) > 3000:
                self.history = self.history[-3000:]
        self._history_dirty = True

    def clear_history(self):
        self.history = []
        self._history_dirty = True
        self.flush()

    def suggestions(self):
        seen, out = set(), []
        for item in reversed(self.history):
            if item["url"] not in seen:
                seen.add(item["url"])
                out.append(item["url"])
        for b in self.bookmarks:
            if b["url"] not in seen:
                out.append(b["url"])
        return out[:1500]

    def flush(self):
        if self._history_dirty:
            save_json("history.json", self.history)
            self._history_dirty = False


# ---------------------------------------------------------------- значки
ACCENT = QColor("#6a4be0")
INK = QColor("#2b2f4a")


def round_icon(pm, size=40):
    """Круглая аватарка из любой картинки (обрезка по кругу, без искажений)."""
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addEllipse(0, 0, size, size)
    p.setClipPath(clip)
    pm = pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                   Qt.TransformationMode.SmoothTransformation)
    p.drawPixmap((size - pm.width()) // 2, (size - pm.height()) // 2, pm)
    p.end()
    return QIcon(out)


def letter_icon(text, size=40):
    """Аватарка-буква, как в Chrome, пока фото не загрузилось (или его нет)."""
    colors = ["#6a4be0", "#1e88e5", "#00897b", "#e53935", "#fb8c00", "#8e24aa", "#3949ab"]
    letter = (text.strip()[:1] or "?").upper()
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(colors[sum(map(ord, text)) % len(colors)]))
    p.drawEllipse(0, 0, size, size)
    f = QFont()
    f.setPixelSize(int(size * .5))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(out.rect(), Qt.AlignmentFlag.AlignCenter, letter)
    p.end()
    return QIcon(out)


def parse_list_accounts(text):
    """Разбор ответа accounts.google.com/ListAccounts (тот же, что читает Chrome):
    [ "gaia.l.a.r", [ [ "gaia.l.a", 1, имя, почта, фото, …, 9: действителен, …, 14: вышел ], … ] ].
    Порядок в списке = номер сеанса Google (authuser). None — ответ не понят."""
    i = text.find("[")
    if i < 0:
        return None
    try:
        data = json.loads(text[i:])
    except ValueError:
        return None
    if not (isinstance(data, list) and len(data) > 1 and isinstance(data[1], list)):
        return None
    out = []
    for n, a in enumerate(data[1]):
        if not isinstance(a, list) or len(a) < 4 or not isinstance(a[3], str) or "@" not in a[3]:
            continue
        if len(a) > 9 and a[9] == 0:          # сеанс недействителен
            continue
        if len(a) > 14 and a[14] == 1:        # из этого аккаунта вышли
            continue
        photo = a[4] if len(a) > 4 and isinstance(a[4], str) and a[4].startswith("https://") else ""
        out.append({"name": a[2] if isinstance(a[2], str) else "", "email": a[3],
                    "photo": photo, "index": n})
    return out


class GoogleAccounts(QObject):
    """Аккаунты Google, в которые вошли в браузере: имя, почта и фото для кнопки аккаунта.
    Спрашиваем тот же адрес, что и Chrome (POST на accounts.google.com/ListAccounts),
    невидимой страницей нашего же профиля — со своими cookie её отправляет сам движок."""
    changed = pyqtSignal()
    URL = "https://accounts.google.com/ListAccounts?gpsia=1&source=ChromiumBrowser&json=standard"

    def __init__(self, profile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.accounts = []
        self.photos = {}
        self.page = None
        self.last = 0.0
        self.net = QNetworkAccessManager(self)

    def icon(self, account):
        return self.photos.get(account["email"]) or letter_icon(account["name"] or account["email"])

    def refresh(self, min_interval=10):
        if self.page is not None or time.monotonic() - self.last < min_interval:
            return
        self.last = time.monotonic()
        self.page = QWebEnginePage(self.profile, self)
        self.page.loadFinished.connect(self._loaded)
        req = QWebEngineHttpRequest(QUrl(self.URL), QWebEngineHttpRequest.Method.Post)
        req.setPostData(b" ")
        self.page.load(req)

    def _loaded(self, ok):
        page = self.page
        if page is None:
            return
        page.toPlainText(lambda text: self._done(page, ok, text))

    def _done(self, page, ok, text):
        self.page = None
        page.deleteLater()
        accounts = parse_list_accounts(text) if text else None
        if os.environ.get("AVIX_BROWSER_DEBUG"):
            print("ListAccounts:", ok, "->", None if accounts is None else len(accounts), file=sys.stderr)
        if accounts is None:           # нет сети или ответ не понят — оставляем, что было
            return
        if accounts != self.accounts:
            self.accounts = accounts
            self.changed.emit()
        for a in accounts:
            if a["photo"] and a["email"] not in self.photos:
                reply = self.net.get(QNetworkRequest(QUrl(a["photo"])))
                reply.finished.connect(lambda r=reply, e=a["email"]: self._photo(r, e))

    def _photo(self, reply, email):
        data = bytes(reply.readAll())
        reply.deleteLater()
        pm = QPixmap()
        if data and pm.loadFromData(data):
            self.photos[email] = round_icon(pm)
            self.changed.emit()


def draw_icon(kind, size=20, color=None):
    """Простые линейные значки, нарисованные в коде (без внешних тем)."""
    color = color or INK
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    s = size * 2
    path = QPainterPath()
    if kind == "back":
        path.moveTo(s * .62, s * .25); path.lineTo(s * .37, s * .5); path.lineTo(s * .62, s * .75)
    elif kind == "forward":
        path.moveTo(s * .38, s * .25); path.lineTo(s * .63, s * .5); path.lineTo(s * .38, s * .75)
    elif kind == "reload":
        path.arcMoveTo(s * .25, s * .25, s * .5, s * .5, 60)
        path.arcTo(s * .25, s * .25, s * .5, s * .5, 60, 290)
        p.drawPath(path)
        path = QPainterPath()
        path.moveTo(s * .63, s * .2); path.lineTo(s * .65, s * .33); path.lineTo(s * .52, s * .35)
    elif kind == "stop" or kind == "close":
        k = .3 if kind == "stop" else .33
        path.moveTo(s * k, s * k); path.lineTo(s * (1 - k), s * (1 - k))
        path.moveTo(s * (1 - k), s * k); path.lineTo(s * k, s * (1 - k))
    elif kind == "home":
        path.moveTo(s * .25, s * .48); path.lineTo(s * .5, s * .26); path.lineTo(s * .75, s * .48)
        path.moveTo(s * .32, s * .43); path.lineTo(s * .32, s * .74); path.lineTo(s * .68, s * .74)
        path.lineTo(s * .68, s * .43)
    elif kind in ("star", "star-on"):
        import math
        for i in range(10):
            r = s * (.3 if i % 2 == 0 else .13)
            a = math.radians(-90 + i * 36)
            x, y = s * .5 + r * math.cos(a), s * .52 + r * math.sin(a)
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        path.closeSubpath()
        if kind == "star-on":
            p.setPen(QPen(ACCENT, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(ACCENT)
    elif kind == "menu":
        for y in (.3, .5, .7):
            path.moveTo(s * .27, s * y); path.lineTo(s * .73, s * y)
    elif kind == "download":
        path.moveTo(s * .5, s * .22); path.lineTo(s * .5, s * .6)
        path.moveTo(s * .34, s * .46); path.lineTo(s * .5, s * .62); path.lineTo(s * .66, s * .46)
        path.moveTo(s * .27, s * .76); path.lineTo(s * .73, s * .76)
    elif kind == "plus":
        path.moveTo(s * .5, s * .27); path.lineTo(s * .5, s * .73)
        path.moveTo(s * .27, s * .5); path.lineTo(s * .73, s * .5)
    elif kind == "lock":
        p.drawRoundedRect(int(s * .3), int(s * .45), int(s * .4), int(s * .3), 4, 4)
        path.moveTo(s * .38, s * .45); path.lineTo(s * .38, s * .36)
        path.arcTo(s * .38, s * .24, s * .24, s * .24, 180, -180)
        path.lineTo(s * .62, s * .45)
    elif kind == "warn":
        path.moveTo(s * .5, s * .22); path.lineTo(s * .78, s * .74); path.lineTo(s * .22, s * .74)
        path.closeSubpath()
        path.moveTo(s * .5, s * .42); path.lineTo(s * .5, s * .56)
        path.moveTo(s * .5, s * .65); path.lineTo(s * .5, s * .66)
    elif kind == "globe":
        p.drawEllipse(int(s * .25), int(s * .25), int(s * .5), int(s * .5))
        path.moveTo(s * .25, s * .5); path.lineTo(s * .75, s * .5)
        p.drawEllipse(int(s * .4), int(s * .25), int(s * .2), int(s * .5))
    elif kind == "user":
        p.drawEllipse(int(s * .37), int(s * .2), int(s * .26), int(s * .26))
        path.moveTo(s * .24, s * .8)
        path.cubicTo(s * .26, s * .55, s * .74, s * .55, s * .76, s * .8)
    elif kind == "moon":
        p.setBrush(color)
        path.addEllipse(s * .3, s * .3, s * .4, s * .4)
    p.drawPath(path)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


STYLE = """
QMainWindow { background: #eef0f7; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: #4a4e6a; border: none;
    padding: 7px 10px 7px 12px; margin: 6px 2px 0 2px; min-width: 60px; max-width: 220px;
    border-top-left-radius: 10px; border-top-right-radius: 10px;
}
QTabBar::tab:hover { background: rgba(255,255,255,0.55); }
QTabBar::tab:selected { background: #ffffff; color: #14183a; }
#toolbar { background: #ffffff; border-bottom: 1px solid #e2e4ef; }
QToolButton { border: none; border-radius: 8px; padding: 5px; }
QToolButton:hover { background: #eef0f7; }
QToolButton:pressed { background: #e2e4f3; }
QToolButton::menu-indicator { image: none; width: 0; }
QTabBar::close-button { image: url(@CLOSE@); subcontrol-position: right; border-radius: 4px; }
QTabBar::close-button:hover { background: #e2e4f3; }
#urlbar {
    background: #f1f2f8; border: 1px solid transparent; border-radius: 16px;
    padding: 5px 12px; font-size: 10.5pt; color: #14183a; selection-background-color: #c9bff5;
}
#urlbar:focus { background: #ffffff; border: 1px solid #8f78ee; }
#findbar { background: #ffffff; border-top: 1px solid #e2e4ef; }
#bookmarksbar { background: #ffffff; border: none; border-bottom: 1px solid #e2e4ef;
                padding: 0 6px 3px 6px; spacing: 2px; }
#bookmarksbar QToolButton { padding: 3px 8px; border-radius: 7px; color: #2b2f4a; }
#bmhint { color: #8a8ea8; padding: 4px 8px; }
#bmpopup { background: #ffffff; border: 1px solid #dfe1ec; border-radius: 12px; }
#bmpopuphead { font-size: 11.5pt; font-weight: 600; color: #14183a; }
#bmpopup QLineEdit, #bmpopup QComboBox { border: 1px solid #d5d8e8; border-radius: 8px; padding: 4px 8px; }
#bmpopup QLineEdit:focus { border: 1px solid #8f78ee; }
#bmpopup QPushButton { border: 1px solid #d5d8e8; border-radius: 8px; padding: 5px 14px; background: #ffffff; }
#bmpopup QPushButton#bmdone { background: #6a4be0; color: #ffffff; border: none; }
#findbar QLineEdit { border: 1px solid #d5d8e8; border-radius: 8px; padding: 4px 8px; }
QProgressBar#pageprogress { border: none; background: transparent; max-height: 2px; }
QProgressBar#pageprogress::chunk {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #ff2e96, stop:0.5 #9646ff, stop:1 #00aaff);
}
QMenu { background: #ffffff; border: 1px solid #dfe1ec; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 6px 22px 6px 14px; border-radius: 6px; }
QMenu::item:selected { background: #efebff; color: #14183a; }
QMenu::separator { height: 1px; background: #e8e9f2; margin: 5px 8px; }
"""


# ---------------------------------------------------------------- стартовая страница
def start_page_html(store, private=False):
    tiles = "".join(
        f'<a class="tile" href="{b["url"]}"><span class="dot">{(b["title"] or "?")[0].upper()}</span>'
        f'<span class="t">{escape(b["title"])}</span></a>'
        for b in store.bookmarks[:8])
    engine = store.settings["search_engine"]
    tpl = SEARCH_ENGINES.get(engine, SEARCH_ENGINES["DuckDuckGo"])
    # эмблема браузера (птица над земным шаром); если её нет — прежняя птица
    emblem = os.path.join(SHARE_DIR, "emblem.png")
    logo = "file://" + (emblem if os.path.exists(emblem) else os.path.join(SHARE_DIR, "bird.png"))
    bg = ("linear-gradient(135deg,#14183a,#31216e)" if private
          else "linear-gradient(135deg,#fff9f2,#f1ecff)")
    fg = "#ffffff" if private else "#14183a"
    title = "Приватное окно" if private else "AVIX"
    note = ("История, файлы cookie и данные сайтов этого окна удалятся, когда вы его закроете."
            if private else "")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Новая вкладка</title><style>
html,body{{margin:0;height:100%;font-family:"Noto Sans","Inter",sans-serif;background:{bg};color:{fg}}}
.wrap{{max-width:720px;margin:0 auto;padding-top:12vh;text-align:center}}
img{{width:132px;height:auto;filter:drop-shadow(0 12px 22px rgba(60,40,170,.30))}}
h1{{font-weight:800;letter-spacing:.12em;margin:10px 0 26px;font-size:30px}}
form{{display:flex;background:#fff;border-radius:28px;box-shadow:0 8px 30px rgba(40,30,110,.12);padding:6px 6px 6px 22px}}
input{{flex:1;border:none;outline:none;font-size:17px;background:transparent;color:#14183a}}
button{{border:none;border-radius:22px;padding:10px 20px;font-size:15px;color:#fff;cursor:pointer;
background:linear-gradient(135deg,#8b5cf6,#6a4be0)}}
.tiles{{display:flex;flex-wrap:wrap;justify-content:center;gap:14px;margin-top:34px}}
.tile{{width:104px;text-decoration:none;color:inherit;padding:12px 4px;border-radius:16px}}
.tile:hover{{background:rgba(255,255,255,.55)}}
.dot{{display:inline-flex;width:46px;height:46px;border-radius:14px;align-items:center;justify-content:center;
font-weight:700;font-size:20px;color:#fff;background:linear-gradient(135deg,#ff2e96,#9646ff,#00aaff)}}
.t{{display:block;margin-top:8px;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.note{{opacity:.8;font-size:14px;margin-top:18px}}
.eng{{opacity:.55;font-size:12px;margin-top:10px}}
</style></head><body><div class="wrap">
<img src="{logo}" alt=""><h1>{title}</h1>
<form onsubmit="var q=document.getElementById('q').value.trim();if(q){{location.href='{tpl}'.replace('{{}}',encodeURIComponent(q));}}return false;">
<input id="q" autofocus placeholder="Найти в интернете" autocomplete="off"><button>Найти</button></form>
<div class="eng">Поиск: {escape(engine)}</div>
<div class="note">{note}</div>
<div class="tiles">{'' if private else tiles}</div>
</div></body></html>"""


def escape(text):
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


START_MARK = "avix-start"


def start_url(store, private=False):
    path = os.path.join(DATA_DIR, "start-private.html" if private else "start.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(start_page_html(store, private))
    return QUrl.fromLocalFile(path)


def is_start(url):
    return url.isLocalFile() and os.path.basename(url.toLocalFile()).startswith("start")


def to_url(text, store):
    text = text.strip()
    if not text:
        return None
    if " " not in text:
        if text.startswith(("http://", "https://", "file://", "about:", "chrome://", "view-source:")):
            return QUrl(text)
        host = text.split("/")[0]
        if "." in host or host.startswith("localhost") or host.replace(":", "").replace(".", "").isdigit():
            return QUrl("https://" + text)
    return QUrl(store.search_url(text))


# ---------------------------------------------------------------- страница и вкладка
class Page(QWebEnginePage):
    def __init__(self, profile, tab):
        super().__init__(profile, tab)
        self.tab = tab
        self.permissionRequested.connect(self.on_permission)
        self.fullScreenRequested.connect(self.on_fullscreen)
        self.fileSystemAccessRequested.connect(self.on_fs_access)

    def on_fs_access(self, request):
        """Сайт просит доступ к папке или файлу, выбранным человеком (File System Access API)."""
        host = request.origin().host() or request.origin().toString()
        path = request.filePath().toLocalFile() or request.filePath().toString()
        write = bool(request.accessFlags() & request.AccessFlag.Write)
        what = "читать и изменять" if write else "читать"
        ans = QMessageBox.question(self.tab.window_ref, APP_NAME,
                                   f"Сайт {host} просит разрешения {what} файлы в\n{path}\n\nРазрешить?")
        if ans == QMessageBox.StandardButton.Yes:
            request.accept()
        else:
            request.reject()

    def createWindow(self, kind):
        win = self.tab.window_ref
        if kind == QWebEnginePage.WebWindowType.WebBrowserWindow:
            nw = win.app.new_window(private=win.private)
            return nw.add_tab(None, background=False).page
        background = kind == QWebEnginePage.WebWindowType.WebBrowserBackgroundTab
        return win.add_tab(None, background=background, after=self.tab).page

    def on_permission(self, permission):
        names = {
            QWebEnginePermission.PermissionType.MediaAudioCapture: "микрофон",
            QWebEnginePermission.PermissionType.MediaVideoCapture: "камеру",
            QWebEnginePermission.PermissionType.MediaAudioVideoCapture: "камеру и микрофон",
            QWebEnginePermission.PermissionType.Geolocation: "ваше местоположение",
            QWebEnginePermission.PermissionType.Notifications: "показ уведомлений",
            QWebEnginePermission.PermissionType.DesktopVideoCapture: "показ экрана",
            QWebEnginePermission.PermissionType.DesktopAudioVideoCapture: "показ экрана со звуком",
            QWebEnginePermission.PermissionType.ClipboardReadWrite: "доступ к буферу обмена",
        }
        what = names.get(permission.permissionType(), "дополнительный доступ")
        host = permission.origin().host() or permission.origin().toString()
        ans = QMessageBox.question(self.tab.window_ref, APP_NAME,
                                   f"Сайт {host} запрашивает {what}. Разрешить?")
        if ans == QMessageBox.StandardButton.Yes:
            permission.grant()
        else:
            permission.deny()

    def on_fullscreen(self, request):
        request.accept()
        w = self.tab.window_ref
        if request.toggleOn():
            w.chrome_visible(False)
            w.showFullScreen()
        else:
            w.chrome_visible(True)
            w.showNormal()

    def certificateError(self, error):
        return False


class Tab(QWidget):
    def __init__(self, window, url=None, lazy_title=None):
        super().__init__()
        self.window_ref = window
        self.view = None
        self.page = None
        self.pending_url = url
        self.lazy_title = lazy_title
        self.last_active = time.time()
        self.sleeping = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.lay = lay
        if url is None or lazy_title is None:
            self.ensure_view()
            if url is not None:
                self.view.load(url)
                self.pending_url = None

    def ensure_view(self):
        if self.view is not None:
            return
        self.view = QWebEngineView(self)
        self.page = Page(self.window_ref.profile, self)
        self.view.setPage(self.page)
        self.lay.addWidget(self.view)
        w = self.window_ref
        self.view.titleChanged.connect(lambda t: w.on_title(self, t))
        self.view.iconChanged.connect(lambda i: w.on_icon(self, i))
        self.view.urlChanged.connect(lambda u: w.on_url(self, u))
        self.view.loadProgress.connect(lambda p: w.on_progress(self, p))
        self.view.loadStarted.connect(lambda: w.on_load_state(self, True))
        self.view.loadFinished.connect(lambda ok: w.on_load_state(self, False))
        self.page.linkHovered.connect(w.on_link_hover)
        self.page.recentlyAudibleChanged.connect(lambda a: w.on_title(self, self.title()))

    def activate(self):
        self.last_active = time.time()
        if self.view is None:
            self.ensure_view()
        if self.pending_url is not None:
            self.view.load(self.pending_url)
            self.pending_url = None
        if self.sleeping and self.page is not None:
            self.page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
            self.sleeping = False

    def put_to_sleep(self):
        """Освободить память фоновой вкладки. Страница перезагрузится при возврате."""
        if self.page is None or self.sleeping:
            return
        if self.page.recentlyAudible():
            return
        try:
            self.page.setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
            self.sleeping = True
        except Exception:
            pass

    def url(self):
        if self.pending_url is not None:
            return self.pending_url
        return self.view.url() if self.view else QUrl()

    def title(self):
        if self.view is None or self.pending_url is not None:
            return self.lazy_title or "Новая вкладка"
        t = self.view.title()
        u = self.view.url()
        if is_start(u):
            return "Новая вкладка"
        return t or u.host() or "Загрузка..."


# ---------------------------------------------------------------- загрузки
class Downloads(QDialog):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setWindowTitle("Загрузки")
        self.resize(520, 380)
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        lay.addWidget(self.list)
        row = QHBoxLayout()
        open_dir = QPushButton("Открыть папку загрузок")
        open_dir.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.app.download_dir())))
        row.addWidget(open_dir)
        row.addStretch()
        close = QPushButton("Закрыть")
        close.clicked.connect(self.hide)
        row.addWidget(close)
        lay.addLayout(row)

    def add(self, req):
        item = QListWidgetItem()
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 4, 6, 4)
        name = QLabel(req.downloadFileName())
        name.setStyleSheet("font-weight:600")
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setMaximumHeight(8)
        bar.setTextVisible(False)
        info = QLabel("Загружается...")
        info.setStyleSheet("color:#666a85")
        l.addWidget(name)
        l.addWidget(bar)
        l.addWidget(info)
        item.setSizeHint(w.sizeHint())
        self.list.insertItem(0, item)
        self.list.setItemWidget(item, w)

        def progress():
            total = req.totalBytes()
            got = req.receivedBytes()
            if total > 0:
                bar.setValue(int(got * 100 / total))
                info.setText(f"{got / 1048576:.1f} из {total / 1048576:.1f} МБ")
            else:
                bar.setRange(0, 0)
                info.setText(f"{got / 1048576:.1f} МБ")

        def state(st):
            S = QWebEngineDownloadRequest.DownloadState
            if st == S.DownloadCompleted:
                bar.setRange(0, 100)
                bar.setValue(100)
                info.setText("Готово: " + os.path.join(req.downloadDirectory(), req.downloadFileName()))
            elif st == S.DownloadCancelled:
                info.setText("Отменено")
            elif st == S.DownloadInterrupted:
                info.setText("Ошибка: " + req.interruptReasonString())

        req.receivedBytesChanged.connect(progress)
        req.totalBytesChanged.connect(progress)
        req.stateChanged.connect(state)


# ---------------------------------------------------------------- окно
def fit_to_screen(win, width, height):
    """Окно по размеру экрана: не больше 92% свободной области и по центру.
    На маленьком экране (ноутбук, удалённый доступ, VirtualBox) окно сразу разворачивается.
    Раньше окно всегда было 1200×800 и на экранах ниже 800 точек уходило за край."""
    screen = QApplication.primaryScreen()
    if screen is None:
        win.resize(width, height)
        return
    area = screen.availableGeometry()
    if area.width() < width + 80 or area.height() < height + 60:
        win.resize(min(width, area.width()), min(height, area.height()))
        win.setWindowState(win.windowState() | Qt.WindowState.WindowMaximized)
        return
    w = min(width, int(area.width() * 0.92))
    h = min(height, int(area.height() * 0.92))
    win.setGeometry(area.x() + (area.width() - w) // 2, area.y() + (area.height() - h) // 2, w, h)


def elide(text, n=24):
    text = (text or "").strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


class BookmarkButton(QToolButton):
    """Закладка на панели: щелчок — открыть здесь, средняя кнопка или Ctrl — в новой вкладке."""

    def __init__(self, win, bm):
        super().__init__()
        self.win, self.url, self.title_ = win, bm["url"], bm["title"]
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setText(elide(bm["title"]))
        self.setIcon(win.app.favicon(self.url))
        self.setIconSize(QSize(16, 16))
        self.setToolTip(f"{bm['title']}\n{self.url}")
        self.setAutoRaise(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if not self.rect().contains(e.position().toPoint()):
            return
        new_tab = (e.button() == Qt.MouseButton.MiddleButton or
                   (e.button() == Qt.MouseButton.LeftButton and
                    e.modifiers() & Qt.KeyboardModifier.ControlModifier))
        if new_tab:
            self.win.add_tab(QUrl(self.url), background=True)
        elif e.button() == Qt.MouseButton.LeftButton:
            self.win.open_here(QUrl(self.url))

    def menu(self, pos):
        st, w = self.win.store, self.win
        m = QMenu(self)
        m.addAction("Открыть", lambda: w.open_here(QUrl(self.url)))
        m.addAction("Открыть в новой вкладке", lambda: w.add_tab(QUrl(self.url)))
        m.addSeparator()
        m.addAction("Переименовать…", self.rename)
        m.addAction("Сдвинуть влево", lambda: st.move_bookmark(self.url, -1))
        m.addAction("Сдвинуть вправо", lambda: st.move_bookmark(self.url, 1))
        m.addSeparator()
        m.addAction("Удалить", lambda: (st.remove_bookmark(self.url), w.app.refresh_start_pages()))
        m.exec(self.mapToGlobal(pos))

    def rename(self):
        text, ok = QInputDialog.getText(self.win, "Закладка", "Название:", text=self.title_)
        if ok and text.strip():
            self.win.store.rename_bookmark(self.url, text.strip())
            self.win.app.refresh_start_pages()


class BookmarkPopup(QDialog):
    """Всплывает под звёздочкой: название и папка новой (или открытой) закладки."""

    FOLDERS = [("Панель закладок", "bar"), ("Другие закладки", "other")]

    def __init__(self, win, url, is_new):
        super().__init__(win, Qt.WindowType.Popup)
        self.win, self.url = win, url
        self.setObjectName("bmpopup")
        b = win.store.get_bookmark(url) or {"title": "", "folder": "bar"}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        head = QLabel("Закладка добавлена" if is_new else "Изменить закладку")
        head.setObjectName("bmpopuphead")
        lay.addWidget(head)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        self.title = QLineEdit(b["title"])
        self.title.setMinimumWidth(260)
        self.folder = QComboBox()
        for name, key in self.FOLDERS:
            self.folder.addItem(name, key)
        self.folder.setCurrentIndex(max(0, self.folder.findData(b.get("folder", "bar"))))
        form.addRow("Название", self.title)
        form.addRow("Папка", self.folder)
        lay.addLayout(form)
        row = QHBoxLayout()
        remove = QPushButton("Удалить")
        remove.clicked.connect(self.remove)
        done = QPushButton("Готово")
        done.setDefault(True)
        done.setObjectName("bmdone")
        done.clicked.connect(self.save)
        row.addWidget(remove)
        row.addStretch()
        row.addWidget(done)
        lay.addLayout(row)
        self.title.returnPressed.connect(self.save)
        self.title.selectAll()
        self.title.setFocus()

    def save(self):
        self.win.store.update_bookmark(self.url, self.title.text().strip(), self.folder.currentData())
        self.win.app.refresh_start_pages()
        self.accept()

    def remove(self):
        self.win.store.remove_bookmark(self.url)
        self.win.app.refresh_start_pages()
        self.reject()

    def show_under(self, widget):
        self.adjustSize()
        pt = widget.mapToGlobal(widget.rect().bottomRight())
        self.move(pt.x() - self.width(), pt.y() + 4)
        self.show()
        self.title.setFocus()


class BrowserWindow(QMainWindow):
    def __init__(self, app, private=False):
        super().__init__()
        self.app = app
        self.private = private
        self.store = app.store
        self.profile = app.private_profile() if private else app.profile
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("avix-browser", QIcon(os.path.join(SHARE_DIR, "bird.png"))))
        fit_to_screen(self, 1200, 800)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # вкладки
        top = QWidget()
        top.setObjectName("tabstrip")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(6, 0, 6, 0)
        tl.setSpacing(0)
        self.tabbar = QTabBar()
        self.tabbar.setTabsClosable(True)
        self.tabbar.setMovable(True)
        self.tabbar.setExpanding(False)
        self.tabbar.setDocumentMode(True)
        self.tabbar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabbar.setUsesScrollButtons(True)
        self.tabbar.setSelectionBehaviorOnRemove(QTabBar.SelectionBehavior.SelectPreviousTab)
        self.tabbar.currentChanged.connect(self.on_tab_changed)
        self.tabbar.tabCloseRequested.connect(self.close_tab)
        self.tabbar.tabMoved.connect(self.on_tab_moved)
        self.tabbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabbar.customContextMenuRequested.connect(self.tab_menu)
        tl.addWidget(self.tabbar)
        newtab = QToolButton()
        newtab.setIcon(draw_icon("plus", 18))
        newtab.setToolTip("Новая вкладка (Ctrl+T)")
        newtab.clicked.connect(lambda: self.add_tab(None))
        tl.addWidget(newtab)
        tl.addStretch()
        if private:
            lbl = QLabel("  Приватное окно  ")
            lbl.setStyleSheet("color:#ffffff;background:#31216e;border-radius:9px;padding:2px 6px;")
            tl.addWidget(lbl)
        root.addWidget(top)

        # панель с адресной строкой
        bar = QWidget()
        bar.setObjectName("toolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 5, 8, 5)
        bl.setSpacing(2)
        self.btn_back = self.tool("back", "Назад (Alt+←)", lambda: self.view_action("back"))
        self.btn_fwd = self.tool("forward", "Вперёд (Alt+→)", lambda: self.view_action("forward"))
        self.btn_reload = self.tool("reload", "Обновить (F5)", self.reload_or_stop)
        self.btn_home = self.tool("home", "Домой", self.go_home)
        for b in (self.btn_back, self.btn_fwd, self.btn_reload, self.btn_home):
            bl.addWidget(b)
        self.urlbar = QLineEdit()
        self.urlbar.setObjectName("urlbar")
        self.urlbar.setPlaceholderText("Поиск или адрес сайта")
        self.urlbar.returnPressed.connect(self.navigate)
        self.secure_action = self.urlbar.addAction(draw_icon("globe", 16, QColor("#8a8ea8")),
                                                   QLineEdit.ActionPosition.LeadingPosition)
        self.completer_model = QStringListModel(self.store.suggestions())
        comp = QCompleter(self.completer_model, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setMaxVisibleItems(8)
        self.urlbar.setCompleter(comp)
        bl.addSpacing(6)
        bl.addWidget(self.urlbar, 1)
        bl.addSpacing(6)
        self.btn_star = self.tool("star", "Добавить в закладки (Ctrl+D)", self.toggle_bookmark)
        bl.addWidget(self.btn_star)
        self.btn_dl = self.tool("download", "Загрузки", self.app.show_downloads)
        bl.addWidget(self.btn_dl)
        self.btn_account = self.tool("user", "Аккаунты Google", None)
        self.btn_account.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.account_menu = QMenu(self)
        self.account_menu.aboutToShow.connect(self.fill_account_menu)
        self.btn_account.setMenu(self.account_menu)
        if not private:
            bl.addWidget(self.btn_account)
            self.app.accounts.changed.connect(self.update_account_button)
            self.update_account_button()
        self.btn_menu = self.tool("menu", "Меню", None)
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_menu.setMenu(self.build_menu())
        bl.addWidget(self.btn_menu)
        root.addWidget(bar)
        self.toolbar_widget = bar

        # панель закладок (Ctrl+Shift+B); не поместившиеся закладки — под кнопкой »
        self.bmbar = QToolBar()
        self.bmbar.setObjectName("bookmarksbar")
        self.bmbar.setMovable(False)
        self.bmbar.setFloatable(False)
        self.bmbar.setIconSize(QSize(16, 16))
        self.bmbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.bmbar.customContextMenuRequested.connect(self.bmbar_menu)
        root.addWidget(self.bmbar)
        self.tabstrip_widget = top

        self.progress = QProgressBar()
        self.progress.setObjectName("pageprogress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(2)
        self.progress.setRange(0, 100)
        self.progress.hide()
        root.addWidget(self.progress)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # поиск по странице
        self.findbar = QWidget()
        self.findbar.setObjectName("findbar")
        fl = QHBoxLayout(self.findbar)
        fl.setContentsMargins(10, 5, 10, 5)
        fl.addWidget(QLabel("Найти:"))
        self.find_edit = QLineEdit()
        self.find_edit.textChanged.connect(lambda t: self.find(t))
        self.find_edit.returnPressed.connect(lambda: self.find(self.find_edit.text()))
        fl.addWidget(self.find_edit, 1)
        up = QPushButton("Назад")
        up.clicked.connect(lambda: self.find(self.find_edit.text(), backward=True))
        down = QPushButton("Далее")
        down.clicked.connect(lambda: self.find(self.find_edit.text()))
        close = self.tool("close", "Закрыть (Esc)", self.hide_find)
        fl.addWidget(up)
        fl.addWidget(down)
        fl.addWidget(close)
        self.findbar.hide()
        root.addWidget(self.findbar)

        self.status = QLabel(self)
        self.status.setStyleSheet("background:#ffffff;border:1px solid #dfe1ec;border-radius:6px;"
                                  "padding:2px 8px;color:#4a4e6a;")
        self.status.hide()

        self.setCentralWidget(central)
        if private:
            self.setStyleSheet("#toolbar{background:#f4f1ff;}")
        self.shortcuts()
        self.sleep_timer = QTimer(self)
        self.sleep_timer.setInterval(60000)
        self.sleep_timer.timeout.connect(self.sleep_background_tabs)
        self.sleep_timer.start()
        self.store.bookmarks_changed.connect(self.update_star)
        self.store.bookmarks_changed.connect(self.build_bookmarks_bar)
        self.build_bookmarks_bar()

    # --- элементы интерфейса
    def tool(self, icon, tip, slot):
        b = QToolButton()
        b.setIcon(draw_icon(icon))
        b.setIconSize(QSize(20, 20))
        b.setToolTip(tip)
        b.setAutoRaise(True)
        if slot:
            b.clicked.connect(slot)
        return b

    def build_menu(self):
        m = QMenu(self)
        m.addAction("Новая вкладка", QKeySequence("Ctrl+T"), lambda: self.add_tab(None))
        m.addAction("Новое окно", QKeySequence("Ctrl+N"), lambda: self.app.new_window())
        m.addAction("Новое приватное окно", QKeySequence("Ctrl+Shift+N"),
                    lambda: self.app.new_window(private=True))
        m.addSeparator()
        self.bm_menu = m.addMenu("Закладки")
        self.bmbar_action = m.addAction("Панель закладок", QKeySequence("Ctrl+Shift+B"),
                                        self.toggle_bookmarks_bar)
        self.bmbar_action.setCheckable(True)
        self.bmbar_action.setChecked(bool(self.store.settings.get("show_bookmarks_bar", True)))
        self.bm_menu.aboutToShow.connect(self.fill_bookmarks_menu)
        m.addAction("История", QKeySequence("Ctrl+H"), self.show_history)
        m.addAction("Загрузки", QKeySequence("Ctrl+J"), self.app.show_downloads)
        m.addSeparator()
        zoom = m.addMenu("Масштаб")
        zoom.addAction("Увеличить", QKeySequence("Ctrl++"), lambda: self.zoom(0.1))
        zoom.addAction("Уменьшить", QKeySequence("Ctrl+-"), lambda: self.zoom(-0.1))
        zoom.addAction("Обычный", QKeySequence("Ctrl+0"), lambda: self.zoom(0))
        m.addAction("Найти на странице", QKeySequence("Ctrl+F"), self.show_find)
        m.addAction("Сохранить страницу как PDF", self.save_pdf)
        m.addAction("Во весь экран", QKeySequence("F11"), self.toggle_fullscreen)
        m.addSeparator()
        m.addAction("Настройки", self.show_settings)
        m.addAction("О браузере", self.show_about)
        m.addSeparator()
        m.addAction("Выход", QKeySequence("Ctrl+Q"), self.app.quit_all)
        # сочетания клавиш работают через QShortcut окна; в меню они только подписаны
        for menu in (m, zoom):
            for a in menu.actions():
                a.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        return m

    def shortcuts(self):
        def sc(keys, fn):
            for k in keys if isinstance(keys, (list, tuple)) else [keys]:
                QShortcut(QKeySequence(k), self, fn)
        sc("Ctrl+T", lambda: self.add_tab(None))
        sc("Ctrl+W", lambda: self.close_tab(self.tabbar.currentIndex()))
        sc("Ctrl+Shift+T", self.app.reopen_closed)
        sc(["Ctrl+L", "F6", "Alt+D"], self.focus_url)
        sc(["F5", "Ctrl+R"], lambda: self.view_action("reload"))
        sc(["Ctrl+F5", "Ctrl+Shift+R"], lambda: self.view_action("hardreload"))
        sc("Alt+Left", lambda: self.view_action("back"))
        sc("Alt+Right", lambda: self.view_action("forward"))
        sc("Ctrl+D", self.toggle_bookmark)
        sc("Ctrl+Shift+B", self.toggle_bookmarks_bar)
        sc("Ctrl+F", self.show_find)
        sc("Escape", self.on_escape)
        sc("Ctrl+Tab", lambda: self.cycle(1))
        sc("Ctrl+Shift+Tab", lambda: self.cycle(-1))
        sc(["Ctrl+=", "Ctrl++"], lambda: self.zoom(0.1))
        sc("Ctrl+-", lambda: self.zoom(-0.1))
        sc("Ctrl+0", lambda: self.zoom(0))
        sc("F11", self.toggle_fullscreen)
        sc("Ctrl+N", lambda: self.app.new_window())
        sc("Ctrl+Shift+N", lambda: self.app.new_window(private=True))
        sc("Ctrl+H", self.show_history)
        sc("Ctrl+J", self.app.show_downloads)
        sc("Ctrl+Q", self.app.quit_all)
        for i in range(1, 9):
            sc(f"Ctrl+{i}", lambda i=i: self.tabbar.setCurrentIndex(min(i - 1, self.tabbar.count() - 1)))
        sc("Ctrl+9", lambda: self.tabbar.setCurrentIndex(self.tabbar.count() - 1))

    def chrome_visible(self, visible):
        self.tabstrip_widget.setVisible(visible)
        self.toolbar_widget.setVisible(visible)
        self.bmbar.setVisible(visible and self.bmbar_wanted())

    # --- панель закладок и аккаунты
    def bmbar_wanted(self):
        return bool(self.store.settings.get("show_bookmarks_bar", True))

    def build_bookmarks_bar(self):
        self.bmbar.clear()
        bar = [b for b in self.store.bookmarks if b.get("folder", "bar") != "other"]
        other = [b for b in self.store.bookmarks if b.get("folder", "bar") == "other"]
        for bm in bar:
            self.bmbar.addWidget(BookmarkButton(self, bm))
        if other:
            spacer = QWidget()
            spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self.bmbar.addWidget(spacer)
            more = QToolButton()
            more.setText("Другие закладки")
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(more)
            for bm in other:
                act = menu.addAction(self.app.favicon(bm["url"]), bm["title"][:60])
                act.triggered.connect(lambda _=False, u=bm["url"]: self.open_here(QUrl(u)))
            more.setMenu(menu)
            self.bmbar.addWidget(more)
        if not self.store.bookmarks:
            hint = QLabel("Нажмите ☆ в адресной строке или Ctrl+D — сайт появится на этой панели")
            hint.setObjectName("bmhint")
            self.bmbar.addWidget(hint)
        self.bmbar.setVisible(self.bmbar_wanted() and self.toolbar_widget.isVisibleTo(self))

    def bmbar_menu(self, pos):
        m = QMenu(self)
        m.addAction("Добавить эту страницу", self.toggle_bookmark)
        m.addAction("Скрыть панель закладок (Ctrl+Shift+B)", self.toggle_bookmarks_bar)
        m.exec(self.bmbar.mapToGlobal(pos))

    def toggle_bookmarks_bar(self):
        on = not self.bmbar_wanted()
        self.store.settings["show_bookmarks_bar"] = on
        self.store.save_settings()
        for w in self.app.windows:
            w.bmbar.setVisible(on and w.toolbar_widget.isVisibleTo(w))
            w.bmbar_action.setChecked(on)

    def open_here(self, url):
        tab = self.current()
        if tab is None:
            self.add_tab(url)
            return
        tab.activate()
        tab.view.load(url)
        tab.view.setFocus()

    def update_account_button(self):
        """На кнопке — фото основного аккаунта Google (как в Chrome), без входа — значок человечка."""
        accs = self.app.accounts.accounts
        if accs:
            self.btn_account.setIcon(self.app.accounts.icon(accs[0]))
            self.btn_account.setToolTip(f"Аккаунт Google: {accs[0]['name'] or accs[0]['email']}"
                                        f" ({accs[0]['email']})" if accs[0]["name"] else accs[0]["email"])
        else:
            self.btn_account.setIcon(draw_icon("user"))
            self.btn_account.setToolTip("Аккаунты Google")

    def fill_account_menu(self):
        m = self.account_menu
        m.clear()
        accs = self.app.accounts.accounts
        if accs:
            for a in accs:
                label = f"{a['name']}  ·  {a['email']}" if a["name"] else a["email"]
                m.addAction(self.app.accounts.icon(a), label,
                            lambda i=a["index"]: self.google_accounts("switch", i))
            m.addSeparator()
            m.addAction("Добавить аккаунт…", lambda: self.google_accounts("add"))
        else:
            m.addAction("Войти в аккаунт Google…", lambda: self.google_accounts("add"))
        m.addAction("Сменить аккаунт…", lambda: self.google_accounts("choose"))
        m.addAction("Управление аккаунтом", lambda: self.google_accounts("manage"))
        m.addSeparator()
        m.addAction("Безопасность аккаунта", lambda: self.google_accounts("security"))
        m.addAction("Сменить пароль Google", lambda: self.google_accounts("password"))
        m.addSeparator()
        m.addAction("Выйти из всех аккаунтов Google", lambda: self.google_accounts("logout"))
        self.app.accounts.refresh()

    def google_accounts(self, what, index=0):
        """Несколько аккаунтов Google в одном браузере — штатная возможность Google:
        второй аккаунт добавляется к первому, переключение — номером сеанса (authuser)."""
        tab = self.current()
        cur = tab.url().toString() if tab else ""
        host = urlparse(cur).hostname or ""
        on_google = host in ("google.com", "youtube.com") or host.endswith((".google.com", ".youtube.com"))
        back = cur if on_google else "https://myaccount.google.com/"
        if what == "switch":
            # та же страница Google, но от имени выбранного аккаунта
            u = urlparse(back)
            q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k != "authuser"]
            path = re.sub(r"/u/\d+(?=/|$)", f"/u/{index}", u.path)
            target = urlunparse(u._replace(path=path, query=urlencode(q + [("authuser", str(index))])))
        else:
            target = {
                "choose": "https://accounts.google.com/AccountChooser?continue=" + quote(back, safe=""),
                "add": "https://accounts.google.com/AddSession?continue=" + quote(back, safe=""),
                "manage": "https://myaccount.google.com/",
                "security": "https://myaccount.google.com/security",
                "password": "https://myaccount.google.com/signinoptions/password",
                "logout": "https://accounts.google.com/Logout",
            }[what]
        # переключение и выход — на месте; страницы аккаунта — новой вкладкой, чтобы не терять открытое
        in_place = what in ("switch", "choose", "add", "logout") and on_google
        if in_place or what == "logout" or (tab is not None and is_start(tab.url())):
            self.open_here(QUrl(target))
        else:
            self.add_tab(QUrl(target))

    # --- вкладки
    def tabs(self):
        return [self.tabbar.tabData(i) for i in range(self.tabbar.count())]

    def current(self):
        i = self.tabbar.currentIndex()
        return self.tabbar.tabData(i) if i >= 0 else None

    def add_tab(self, url, background=False, after=None, lazy_title=None):
        if url is None and lazy_title is None and after is None:
            url = self.app.home_url(self.private)
        tab = Tab(self, url, lazy_title)
        self.stack.addWidget(tab)
        if after is not None and after in self.tabs():
            idx = self.tabbar.insertTab(self.tabs().index(after) + 1, "Новая вкладка")
        else:
            idx = self.tabbar.addTab("Новая вкладка")
        self.tabbar.setTabData(idx, tab)
        self.tabbar.setTabToolTip(idx, tab.title())
        self.tabbar.setTabText(idx, tab.title())
        if lazy_title:
            self.tabbar.setTabIcon(idx, draw_icon("globe", 16, QColor("#8a8ea8")))
        if not background:
            self.tabbar.setCurrentIndex(idx)
            if url is not None and is_start(url):
                QTimer.singleShot(0, self.focus_url)
        return tab

    def close_tab(self, index):
        tab = self.tabbar.tabData(index)
        if tab is None:
            return
        u = tab.url()
        if not self.private and u.isValid() and not is_start(u):
            self.app.closed_tabs.append((u, tab.title()))
        self.tabbar.removeTab(index)
        self.stack.removeWidget(tab)
        if tab.view is not None:
            tab.view.setPage(None)
            tab.page.deleteLater()
        tab.deleteLater()
        if self.tabbar.count() == 0:
            self.close()

    def on_tab_moved(self, a, b):
        pass

    def on_tab_changed(self, index):
        tab = self.tabbar.tabData(index)
        if tab is None:
            return
        tab.activate()
        self.stack.setCurrentWidget(tab)
        self.update_chrome(tab)
        if tab.view is not None:
            tab.view.setFocus()

    def cycle(self, d):
        n = self.tabbar.count()
        if n:
            self.tabbar.setCurrentIndex((self.tabbar.currentIndex() + d) % n)

    def tab_menu(self, pos):
        idx = self.tabbar.tabAt(pos)
        if idx < 0:
            return
        tab = self.tabbar.tabData(idx)
        m = QMenu(self)
        m.addAction("Обновить", lambda: tab.view and tab.view.reload())
        m.addAction("Дублировать", lambda: self.add_tab(tab.url()))
        m.addAction("Закрыть другие вкладки", lambda: self.close_others(tab))
        m.addAction("Закрыть", lambda: self.close_tab(self.tabs().index(tab)))
        m.exec(self.tabbar.mapToGlobal(pos))

    def close_others(self, keep):
        for t in [t for t in self.tabs() if t is not keep]:
            self.close_tab(self.tabs().index(t))

    def sleep_background_tabs(self):
        minutes = self.store.settings.get("sleep_tabs_minutes", 30)
        if not minutes:
            return
        cur = self.current()
        now = time.time()
        for t in self.tabs():
            if t is not cur and now - t.last_active > minutes * 60:
                t.put_to_sleep()

    # --- сигналы страницы
    def index_of(self, tab):
        tabs = self.tabs()
        return tabs.index(tab) if tab in tabs else -1

    def on_title(self, tab, title):
        i = self.index_of(tab)
        if i < 0:
            return
        t = tab.title()
        if tab.page is not None and tab.page.recentlyAudible():
            t = "♪ " + t
        self.tabbar.setTabText(i, t)
        self.tabbar.setTabToolTip(i, t)
        if tab is self.current():
            self.setWindowTitle(f"{tab.title()} — {APP_NAME}")
        if not self.private and tab.view is not None:
            self.store.add_history(tab.view.url().toString(), tab.view.title())

    def on_icon(self, tab, icon):
        self.app.remember_favicon(tab.url(), icon)
        i = self.index_of(tab)
        if i >= 0:
            self.tabbar.setTabIcon(i, icon if not icon.isNull() else draw_icon("globe", 16, QColor("#8a8ea8")))

    def on_url(self, tab, url):
        if tab is self.current():
            self.update_chrome(tab)

    def on_progress(self, tab, p):
        if tab is self.current():
            self.progress.setValue(p)

    def on_load_state(self, tab, loading):
        tab.loading = loading
        if tab is self.current():
            self.progress.setVisible(loading)
            self.btn_reload.setIcon(draw_icon("stop" if loading else "reload"))
            self.update_chrome(tab)
        if not loading and not self.private and tab.view is not None:
            self.store.add_history(tab.view.url().toString(), tab.view.title())
            # вошли, вышли или добавили аккаунт на страницах Google — обновить фото и список
            host = tab.view.url().host()
            if host == "google.com" or host.endswith(".google.com"):
                self.app.accounts.refresh()

    def on_link_hover(self, url):
        if url:
            self.status.setText(url if len(url) < 120 else url[:117] + "...")
            self.status.adjustSize()
            self.status.move(6, self.height() - self.status.height() - 6)
            self.status.raise_()
            self.status.show()
        else:
            self.status.hide()

    def update_chrome(self, tab):
        u = tab.url()
        if not self.urlbar.hasFocus():
            self.urlbar.setText("" if is_start(u) else u.toString())
            self.urlbar.setCursorPosition(0)
        h = tab.view.history() if tab.view else None
        self.btn_back.setEnabled(bool(h and h.canGoBack()))
        self.btn_fwd.setEnabled(bool(h and h.canGoForward()))
        if u.scheme() == "https":
            self.secure_action.setIcon(draw_icon("lock", 16, QColor("#2e9e6a")))
            self.secure_action.setToolTip("Защищённое соединение")
        elif u.scheme() == "http":
            self.secure_action.setIcon(draw_icon("warn", 16, QColor("#c2780a")))
            self.secure_action.setToolTip("Соединение не защищено")
        else:
            self.secure_action.setIcon(draw_icon("globe", 16, QColor("#8a8ea8")))
            self.secure_action.setToolTip("")
        self.update_star()
        self.setWindowTitle(f"{tab.title()} — {APP_NAME}")
        self.btn_reload.setIcon(draw_icon("stop" if getattr(tab, "loading", False) else "reload"))

    def update_star(self):
        tab = self.current()
        if tab is None:
            return
        on = self.store.is_bookmarked(tab.url().toString())
        self.btn_star.setIcon(draw_icon("star-on" if on else "star"))
        self.btn_star.setToolTip("Изменить закладку" if on else "Добавить в закладки (Ctrl+D)")

    # --- действия
    def navigate(self):
        url = to_url(self.urlbar.text(), self.store)
        tab = self.current()
        if url is None or tab is None:
            return
        tab.activate()
        tab.view.load(url)
        tab.view.setFocus()

    def view_action(self, what):
        tab = self.current()
        if tab is None or tab.view is None:
            return
        v = tab.view
        if what == "back":
            v.back()
        elif what == "forward":
            v.forward()
        elif what == "reload":
            v.reload()
        elif what == "hardreload":
            v.page().triggerAction(QWebEnginePage.WebAction.ReloadAndBypassCache)

    def reload_or_stop(self):
        tab = self.current()
        if tab and tab.view:
            if getattr(tab, "loading", False):
                tab.view.stop()
            else:
                tab.view.reload()

    def go_home(self):
        tab = self.current()
        if tab:
            tab.activate()
            tab.view.load(self.app.home_url(self.private))

    def focus_url(self):
        self.urlbar.setFocus()
        self.urlbar.selectAll()

    def toggle_bookmark(self):
        """Звёздочка и Ctrl+D: закладка сразу добавляется на панель, а в окошке
        можно поменять название и папку или удалить её (как в Chrome)."""
        tab = self.current()
        if tab is None:
            return
        u = tab.url()
        if is_start(u) or not u.isValid():
            return
        url = u.toString()
        is_new = not self.store.is_bookmarked(url)
        if is_new:
            self.store.add_bookmark(url, tab.title(), "bar")
            self.app.refresh_start_pages()
        self._bm_popup = BookmarkPopup(self, url, is_new)
        anchor = self.btn_star if self.toolbar_widget.isVisible() else self
        self._bm_popup.show_under(anchor)

    def fill_bookmarks_menu(self):
        self.bm_menu.clear()
        self.bm_menu.addAction("Добавить эту страницу", self.toggle_bookmark)
        self.bm_menu.addSeparator()
        for b in self.store.bookmarks:
            act = self.bm_menu.addAction(b["title"][:60])
            act.triggered.connect(lambda _=False, u=b["url"]: self.add_tab(QUrl(u)))
        if self.store.bookmarks:
            self.bm_menu.addSeparator()
            rm = self.bm_menu.addMenu("Удалить закладку")
            for b in self.store.bookmarks:
                a = rm.addAction(b["title"][:60])
                a.triggered.connect(lambda _=False, u=b["url"]: (self.store.remove_bookmark(u),
                                                                  self.app.refresh_start_pages()))

    def show_history(self):
        d = QDialog(self)
        d.setWindowTitle("История")
        d.resize(640, 480)
        l = QVBoxLayout(d)
        flt = QLineEdit()
        flt.setPlaceholderText("Поиск по истории")
        l.addWidget(flt)
        lst = QListWidget()
        l.addWidget(lst, 1)

        def fill():
            lst.clear()
            q = flt.text().lower()
            for item in reversed(self.store.history[-1500:]):
                if q and q not in item["title"].lower() and q not in item["url"].lower():
                    continue
                when = time.strftime("%d.%m %H:%M", time.localtime(item.get("t", 0)))
                it = QListWidgetItem(f"{when}   {item['title']}\n{item['url']}")
                it.setData(Qt.ItemDataRole.UserRole, item["url"])
                lst.addItem(it)
        flt.textChanged.connect(fill)
        lst.itemActivated.connect(lambda it: (self.add_tab(QUrl(it.data(Qt.ItemDataRole.UserRole))), d.accept()))
        row = QHBoxLayout()
        clear = QPushButton("Очистить историю")

        def do_clear():
            if QMessageBox.question(d, APP_NAME, "Удалить всю историю посещений?") == QMessageBox.StandardButton.Yes:
                self.store.clear_history()
                fill()
        clear.clicked.connect(do_clear)
        row.addWidget(clear)
        row.addStretch()
        ok = QPushButton("Закрыть")
        ok.clicked.connect(d.accept)
        row.addWidget(ok)
        l.addLayout(row)
        fill()
        d.exec()

    def zoom(self, delta):
        tab = self.current()
        if tab and tab.view:
            z = 1.0 if delta == 0 else max(0.3, min(3.0, tab.view.zoomFactor() + delta))
            tab.view.setZoomFactor(z)

    def show_find(self):
        self.findbar.show()
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def hide_find(self):
        self.findbar.hide()
        tab = self.current()
        if tab and tab.view:
            tab.view.findText("")
            tab.view.setFocus()

    def find(self, text, backward=False):
        tab = self.current()
        if tab and tab.view:
            flags = QWebEnginePage.FindFlag.FindBackward if backward else QWebEnginePage.FindFlag(0)
            tab.view.findText(text, flags)

    def on_escape(self):
        if self.findbar.isVisible():
            self.hide_find()
        elif self.isFullScreen():
            self.toggle_fullscreen()
        elif self.urlbar.hasFocus() and self.current():
            self.update_chrome(self.current())
            self.current().view and self.current().view.setFocus()
        elif self.current() and self.current().view:
            self.current().view.stop()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.chrome_visible(True)
            self.showNormal()
        else:
            self.showFullScreen()

    def save_pdf(self):
        tab = self.current()
        if not tab or not tab.view:
            return
        name = (tab.title() or "страница").replace("/", "_")[:80] + ".pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить как PDF",
                                              os.path.join(self.app.download_dir(), name), "PDF (*.pdf)")
        if path:
            tab.page.printToPdf(path)

    def show_settings(self):
        s = self.store.settings
        d = QDialog(self)
        d.setWindowTitle("Настройки")
        f = QFormLayout(d)
        eng = QComboBox()
        eng.addItems(list(SEARCH_ENGINES))
        eng.setCurrentText(s["search_engine"])
        f.addRow("Поиск:", eng)
        home = QLineEdit(s.get("homepage", ""))
        home.setPlaceholderText("Стартовая страница AVIX")
        f.addRow("Домашняя страница:", home)
        restore = QCheckBox("Открывать вкладки прошлого сеанса")
        restore.setChecked(bool(s.get("restore_session", True)))
        f.addRow("", restore)
        sleep = QComboBox()
        options = [("Через 2 минуты", 2), ("Через 5 минут", 5), ("Через 15 минут", 15),
                   ("Через 30 минут", 30), ("Никогда", 0)]
        for label, val in options:
            sleep.addItem(label, val)
        cur = s.get("sleep_tabs_minutes", 30)
        sleep.setCurrentIndex(next((i for i, (_, v) in enumerate(options) if v == cur), 3))
        f.addRow("Усыплять фоновые вкладки:", sleep)
        clear = QPushButton("Очистить cookie и кеш")

        def do_clear():
            if QMessageBox.question(d, APP_NAME, "Удалить cookie и кеш? Вы выйдете из аккаунтов на сайтах.") \
                    == QMessageBox.StandardButton.Yes:
                self.app.profile.cookieStore().deleteAllCookies()
                self.app.profile.clearHttpCache()
        clear.clicked.connect(do_clear)
        f.addRow("Данные сайтов:", clear)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec():
            s["search_engine"] = eng.currentText()
            s["homepage"] = home.text().strip()
            s["restore_session"] = restore.isChecked()
            s["sleep_tabs_minutes"] = sleep.currentData()
            self.store.save_settings()
            self.app.refresh_start_pages()

    def show_about(self):
        from PyQt6.QtWebEngineCore import (qWebEngineChromiumVersion,
                                           qWebEngineChromiumSecurityPatchVersion, qWebEngineVersion)
        QMessageBox.about(self, "О браузере",
                          f"<h3>{APP_NAME} {VERSION}</h3>"
                          f"<p>Браузер AVIX OS.</p>"
                          f"<p>Движок: Chromium {qWebEngineChromiumVersion()}<br>"
                          f"Исправления безопасности Chromium до версии {qWebEngineChromiumSecurityPatchVersion()}<br>"
                          f"Qt WebEngine {qWebEngineVersion()}</p>"
                          f"<p>Память компьютера: {RAM_MB} МБ"
                          f"{' (включён режим экономии памяти)' if LOW_MEMORY else ''}</p>")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.status.isVisible():
            self.status.move(6, self.height() - self.status.height() - 6)

    def closeEvent(self, e):
        self.app.window_closing(self)
        super().closeEvent(e)


# ---------------------------------------------------------------- приложение
class BrowserApp(QObject):
    def __init__(self, qapp, args):
        super().__init__()
        self.qapp = qapp
        self.store = Store()
        self.windows = []
        self.closed_tabs = []
        self.downloads = None
        self._private_profile = None
        self.favicons = {}
        self.profile = QWebEngineProfile(APP_ID, self)
        self.profile.setPersistentStoragePath(os.path.join(DATA_DIR, "profile"))
        self.profile.setCachePath(os.path.join(os.path.expanduser("~/.cache"), APP_ID))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self.setup_profile(self.profile)
        self.accounts = GoogleAccounts(self.profile, self)
        QTimer.singleShot(3000, self.accounts.refresh)
        qapp.aboutToQuit.connect(self.save_session)

        urls = [QUrl.fromUserInput(a, os.getcwd()) for a in args if not a.startswith("-")]
        private = "--private" in args
        win = self.new_window(private=private, empty=True)
        restored = False
        if not private and not urls and self.store.settings.get("restore_session", True):
            restored = self.restore_session(win)
        for u in urls:
            win.add_tab(u)
        if not urls and not restored:
            win.add_tab(None)

    def setup_profile(self, profile):
        profile.setHttpAcceptLanguage("ru-RU,ru;q=0.9,en-US;q=0.7,en;q=0.5")
        st = profile.settings()
        A = QWebEngineSettings.WebAttribute
        st.setAttribute(A.FullScreenSupportEnabled, True)
        st.setAttribute(A.ScrollAnimatorEnabled, not LOW_MEMORY)
        st.setAttribute(A.PluginsEnabled, False)
        st.setAttribute(A.PdfViewerEnabled, True)
        st.setAttribute(A.JavascriptCanOpenWindows, not self.store.settings.get("block_popups", True))
        st.setAttribute(A.LocalContentCanAccessRemoteUrls, True)
        st.setAttribute(A.LocalContentCanAccessFileUrls, True)
        st.setAttribute(A.DnsPrefetchEnabled, not LOW_MEMORY)
        # Google не пускает в аккаунт «встроенные браузеры» и узнаёт их по слову QtWebEngine
        # в User-Agent. Движок у нас — тот же Chromium, поэтому представляемся как Chrome.
        profile.setHttpUserAgent(re.sub(r"\s*QtWebEngine/\S+", "", profile.httpUserAgent()))
        profile.downloadRequested.connect(self.on_download)

    def favicon(self, url):
        host = (urlparse(url).hostname or "").removeprefix("www.")
        icon = self.favicons.get(host)
        return icon if icon is not None else draw_icon("globe", 16, QColor("#8a8ea8"))

    def remember_favicon(self, qurl, icon):
        host = (qurl.host() or "").removeprefix("www.")
        if not host or icon.isNull():
            return
        new = host not in self.favicons
        self.favicons[host] = icon
        if new and any(host == (urlparse(b["url"]).hostname or "").removeprefix("www.")
                       for b in self.store.bookmarks):
            for w in self.windows:
                w.build_bookmarks_bar()

    def private_profile(self):
        if self._private_profile is None:
            self._private_profile = QWebEngineProfile(self)   # без имени = без следов на диске
            self.setup_profile(self._private_profile)
        return self._private_profile

    def home_url(self, private=False):
        hp = self.store.settings.get("homepage", "")
        if hp and not private:
            return to_url(hp, self.store)
        return start_url(self.store, private)

    def refresh_start_pages(self):
        start_url(self.store, False)
        for w in self.windows:
            w.completer_model.setStringList(self.store.suggestions())
            for t in w.tabs():
                if t.view is not None and is_start(t.view.url()) and not w.private:
                    t.view.reload()

    def new_window(self, private=False, empty=False):
        w = BrowserWindow(self, private)
        self.windows.append(w)
        if not empty:
            w.add_tab(None)
        w.show()
        return w

    def window_closing(self, w):
        if not w.private and len([x for x in self.windows if not x.private]) == 1:
            self.save_session()
        if w in self.windows:
            self.windows.remove(w)

    def quit_all(self):
        self.save_session()
        for w in list(self.windows):
            w.close()

    def reopen_closed(self):
        if self.closed_tabs and self.windows:
            url, _ = self.closed_tabs.pop()
            self.windows[-1].add_tab(url)

    def save_session(self):
        self.store.flush()
        wins = [w for w in self.windows if not w.private]
        if not wins:
            return
        tabs = []
        for t in wins[0].tabs():
            u = t.url()
            if u.isValid() and not is_start(u) and u.scheme() in ("http", "https"):
                tabs.append({"url": u.toString(), "title": t.title()})
        cur = wins[0].tabbar.currentIndex()
        save_json("session.json", {"tabs": tabs, "current": cur})

    def restore_session(self, win):
        data = load_json("session.json", {})
        tabs = data.get("tabs") or []
        if not tabs:
            return False
        cur = min(max(int(data.get("current", 0)), 0), len(tabs) - 1)
        for i, t in enumerate(tabs):
            # вкладки восстанавливаются «спящими» и грузятся только при открытии
            win.add_tab(QUrl(t["url"]), background=True, lazy_title=t.get("title") or t["url"])
        win.tabbar.setCurrentIndex(cur)
        win.on_tab_changed(cur)
        return True

    def download_dir(self):
        d = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        os.makedirs(d, exist_ok=True)
        return d

    def on_download(self, req):
        req.setDownloadDirectory(self.download_dir())
        req.accept()
        self.show_downloads()
        self.downloads.add(req)

    def show_downloads(self):
        if self.downloads is None:
            self.downloads = Downloads(self)
        self.downloads.show()
        self.downloads.raise_()


def main():
    QApplication.setApplicationName(APP_NAME)
    QApplication.setDesktopFileName(APP_ID)
    QApplication.setApplicationVersion(VERSION)
    # Имя процесса для X11 (WM_CLASS) берётся из argv[0]: без замены окно называлось
    # «avix_browser.py», и док не связывал его с ярлыком (StartupWMClass=avix-browser)
    qapp = QApplication(["avix-browser"] + sys.argv[1:])
    qapp.setStyle("Fusion")
    pal = qapp.palette()
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#6a4be0"))
    qapp.setPalette(pal)
    close_png = os.path.join(DATA_DIR, "tab-close.png")
    draw_icon("close", 14, QColor("#6b6f8a")).pixmap(28, 28).save(close_png)
    qapp.setStyleSheet(STYLE.replace("@CLOSE@", close_png))
    f = QFont("Noto Sans", 10)
    qapp.setFont(f)
    BrowserApp(qapp, sys.argv[1:])
    sys.exit(qapp.exec())


if __name__ == "__main__":
    main()
