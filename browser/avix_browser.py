#!/usr/bin/env python3
"""AVIX Браузер: лёгкий браузер AVIX OS на движке Chromium (Qt WebEngine).

Свой интерфейс: вкладки, адресная строка с поиском и подсказками, закладки,
история, загрузки, приватные окна, поиск по странице, масштаб.
Бережёт память: фоновые вкладки «засыпают», вкладки восстанавливаются без загрузки,
число процессов движка подбирается под объём памяти компьютера.
"""
import json
import os
import sys
import time
from urllib.parse import quote_plus, urlparse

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
    extra = os.environ.get("AVIX_BROWSER_FLAGS", "")
    return " ".join(flags + ([extra] if extra else []))


os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", chromium_flags())
os.environ.setdefault("QT_QPA_PLATFORMTHEME", "gtk3")
if RAM_MB < 1024:
    # без OpenGL-драйвера в памяти: на слабых машинах рисуем программно
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PyQt6.QtCore import (QObject, QSize, QStandardPaths, QStringListModel, Qt, QTimer,
                          QUrl, pyqtSignal)
from PyQt6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence,
                         QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut)
from PyQt6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage,
                                   QWebEnginePermission, QWebEngineProfile,
                                   QWebEngineSettings)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QApplication, QCompleter, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QProgressBar, QPushButton, QComboBox,
                             QCheckBox, QSizePolicy, QStackedWidget, QTabBar,
                             QToolButton, QVBoxLayout, QWidget)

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
    logo = "file://" + os.path.join(SHARE_DIR, "bird.png")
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
img{{width:120px;height:auto;filter:drop-shadow(0 10px 18px rgba(80,40,160,.18))}}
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
class BrowserWindow(QMainWindow):
    def __init__(self, app, private=False):
        super().__init__()
        self.app = app
        self.private = private
        self.store = app.store
        self.profile = app.private_profile() if private else app.profile
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("avix-browser", QIcon(os.path.join(SHARE_DIR, "bird.png"))))
        self.resize(1200, 800)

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
        self.btn_menu = self.tool("menu", "Меню", None)
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_menu.setMenu(self.build_menu())
        bl.addWidget(self.btn_menu)
        root.addWidget(bar)
        self.toolbar_widget = bar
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
        self.btn_star.setToolTip("Убрать из закладок" if on else "Добавить в закладки (Ctrl+D)")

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
        tab = self.current()
        if tab is None:
            return
        u = tab.url()
        if is_start(u) or not u.isValid():
            return
        self.store.toggle_bookmark(u.toString(), tab.title())
        self.app.refresh_start_pages()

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
        self.profile = QWebEngineProfile(APP_ID, self)
        self.profile.setPersistentStoragePath(os.path.join(DATA_DIR, "profile"))
        self.profile.setCachePath(os.path.join(os.path.expanduser("~/.cache"), APP_ID))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self.setup_profile(self.profile)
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
        profile.downloadRequested.connect(self.on_download)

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
    qapp = QApplication(sys.argv)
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
