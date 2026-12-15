#!/usr/bin/env python3
"""Окно веб-приложения AVIX на движке AVIX Браузера (Chromium через Qt WebEngine).

Запасной вариант к Tauri-версиям Codex Mint и IMEX: в Chromium гарантированно
работают звонки (WebRTC), камера и микрофон.

Одно окно без вкладок и адресной строки, свой профиль в ~/.local/share/avix-apps/<id>,
значок в трее (закрытие окна прячет его в трей), второй запуск показывает уже открытое окно.
Камера, микрофон, уведомления и буфер обмена разрешены только сайту приложения.
Ссылки на чужие сайты открываются в браузере системы.

Запуск: avix-webapp --id imex --name IMEX --url https://... [--icon imex] [--popup-hosts a.com,b.com]
"""
import argparse
import os
import re
import sys
from urllib.parse import urlparse


def total_ram_mb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 2048


RAM_MB = total_ram_mb()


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
    flags = ["--disable-background-networking", "--disable-breakpad",
             "--disable-features=Translate,MediaRouter,OptimizationHints"]
    if RAM_MB < 1024:
        flags += ["--renderer-process-limit=1", "--enable-low-end-device-mode",
                  "--js-flags=--max-old-space-size=192 --optimize-for-size"]
    elif RAM_MB < 3000:
        flags += ["--renderer-process-limit=2", "--js-flags=--optimize-for-size"]
    if SOFTWARE_GL:
        flags += ["--disable-gpu", "--disable-gpu-compositing"]
    return " ".join(flags)


def parse_args(argv):
    p = argparse.ArgumentParser(prog="avix-webapp", description=__doc__.splitlines()[0])
    p.add_argument("--id", required=True, help="короткое имя: латиница, цифры, дефис")
    p.add_argument("--name", required=True, help="название окна")
    p.add_argument("--url", required=True, help="адрес приложения (https)")
    p.add_argument("--icon", default="", help="имя значка в теме")
    p.add_argument("--popup-hosts", default="",
                   help="чужие домены через запятую, чьи всплывающие окна открываются внутри (вход)")
    a, _ = p.parse_known_args(argv)   # лишнее (например %U из ярлыка) пропускаем
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", a.id):
        p.error("--id: только строчная латиница, цифры и дефис")
    u = urlparse(a.url)
    if u.scheme != "https" or not u.hostname:
        p.error("--url: нужен адрес https://")
    a.host = u.hostname
    a.popups = [h.strip().lower() for h in a.popup_hosts.split(",") if h.strip()]
    return a


ARGS = parse_args(sys.argv[1:])

os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", chromium_flags())
os.environ.setdefault("QT_QPA_PLATFORMTHEME", "gtk3")
if SOFTWARE_GL:
    # QT_QUICK_BACKEND=software обязателен: без OpenGL страница иначе не рисуется вовсе
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["RESOURCE_NAME"] = f"avix-{ARGS.id}"   # имя окна (WM_CLASS) для дока

from PyQt6.QtCore import QProcess, QStandardPaths, Qt, QUrl
from PyQt6.QtGui import QAction, QDesktopServices, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage,
                                   QWebEnginePermission, QWebEngineProfile,
                                   QWebEngineSettings)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon

DATA_HOME = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
DATA_DIR = os.path.join(DATA_HOME, "avix-apps", ARGS.id)
CACHE_DIR = os.path.join(os.path.expanduser("~/.cache"), "avix-apps", ARGS.id)
SOCKET = f"avix-webapp-{ARGS.id}-{os.getuid()}"

ALLOWED = {
    QWebEnginePermission.PermissionType.MediaAudioCapture,
    QWebEnginePermission.PermissionType.MediaVideoCapture,
    QWebEnginePermission.PermissionType.MediaAudioVideoCapture,
    QWebEnginePermission.PermissionType.Notifications,
    QWebEnginePermission.PermissionType.ClipboardReadWrite,
    QWebEnginePermission.PermissionType.DesktopVideoCapture,
    QWebEnginePermission.PermissionType.DesktopAudioVideoCapture,
}


def host_in(host, domains):
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def own(url):
    return host_in(url.host(), [ARGS.host])


def debug(*parts):
    """AVIX_WEBAPP_DEBUG=1: разрешения и сообщения консоли страницы — в stderr."""
    if os.environ.get("AVIX_WEBAPP_DEBUG"):
        print("[avix-webapp]", *parts, file=sys.stderr, flush=True)


def open_external(url):
    QDesktopServices.openUrl(url)


def notify(title, body):
    QProcess.startDetached("notify-send", ["-a", ARGS.name, "-i", ARGS.icon or "dialog-information",
                                           title or ARGS.name, body or ""])


class Page(QWebEnginePage):
    def __init__(self, profile, window):
        super().__init__(profile, window)
        self.window_ref = window
        self.permissionRequested.connect(self.on_permission)
        self.fullScreenRequested.connect(self.on_fullscreen)
        # Доступ к папкам и файлам (File System Access API: showDirectoryPicker и т. п.).
        # Без ответа Qt отказывает, и сайт не может открыть выбранную папку — так было у
        # Codex Mint с выбором рабочей папки. Своему сайту разрешаем: папку человек
        # уже выбрал сам в окне выбора.
        self.fileSystemAccessRequested.connect(self.on_fs_access)

    def on_permission(self, permission):
        ok = permission.permissionType() in ALLOWED and own(permission.origin())
        debug("permission", permission.permissionType().name, permission.origin().toString(),
              "grant" if ok else "deny")
        if ok:
            permission.grant()
        else:
            permission.deny()

    def javaScriptConsoleMessage(self, level, message, line, source):
        debug("js", level.name, message, f"{source}:{line}")

    def on_fs_access(self, request):
        if own(request.origin()):
            request.accept()
        else:
            request.reject()

    def on_fullscreen(self, request):
        request.accept()
        w = self.window_ref
        if request.toggleOn():
            w.showFullScreen()
        else:
            w.showNormal()

    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if url.scheme() in ("http", "https", "about", "data", "blob", "qrc"):
            return True
        open_external(url)   # mailto:, tel: и прочее — программам системы
        return False

    def createWindow(self, kind):
        # адрес всплывающего окна ещё неизвестен: страница ждёт первой навигации
        return PopupCatcher(self.profile(), self.window_ref)


class PopupCatcher(QWebEnginePage):
    """Новое окно со страницы: свой сайт и вход (--popup-hosts) открываются внутри
    (window.opener сохраняется), чужие ссылки уходят в браузер системы."""

    def __init__(self, profile, window):
        super().__init__(profile, window)
        self.window_ref = window
        self.view = None
        self.permissionRequested.connect(lambda p: p.deny())
        self.urlChanged.connect(self.on_url)
        self.windowCloseRequested.connect(self.close_popup)
        window.popups.append(self)

    def on_url(self, url):
        if self.view is not None or url.scheme() == "about" or url.isEmpty():
            return
        if own(url) or host_in(url.host(), ARGS.popups):
            self.view = QWebEngineView()
            self.view.setPage(self)
            self.view.setWindowTitle(ARGS.name)
            self.view.setWindowIcon(self.window_ref.windowIcon())
            self.view.resize(560, 680)
            self.view.show()
        else:
            open_external(url)
            self.close_popup()

    def close_popup(self):
        if self in self.window_ref.popups:
            self.window_ref.popups.remove(self)
        if self.view is not None:
            self.view.deleteLater()
        self.deleteLater()


def fit_to_screen(win, width, height):
    """Окно по размеру экрана: не больше 92% свободной области и по центру;
    на маленьком экране окно сразу разворачивается (раньше было всегда 1180×800)."""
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


class AppWindow(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.popups = []
        self.quitting = False
        self.setWindowTitle(ARGS.name)
        self.setWindowIcon(QIcon.fromTheme(ARGS.icon or "applications-internet"))
        self.setMinimumSize(400, 520)
        fit_to_screen(self, 1180, 800)

        os.makedirs(DATA_DIR, exist_ok=True)
        self.profile = QWebEngineProfile(f"avix-{ARGS.id}", self)
        self.profile.setPersistentStoragePath(DATA_DIR)
        self.profile.setCachePath(CACHE_DIR)
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self.profile.setHttpAcceptLanguage("ru-RU,ru;q=0.9,en-US;q=0.7,en;q=0.5")
        st = self.profile.settings()
        A = QWebEngineSettings.WebAttribute
        st.setAttribute(A.FullScreenSupportEnabled, True)
        st.setAttribute(A.JavascriptCanOpenWindows, True)
        st.setAttribute(A.JavascriptCanAccessClipboard, True)
        st.setAttribute(A.PlaybackRequiresUserGesture, False)   # звонок звонит без клика
        st.setAttribute(A.ScreenCaptureEnabled, True)
        self.profile.setNotificationPresenter(self.show_notification)
        self.profile.downloadRequested.connect(self.on_download)

        self.view = QWebEngineView(self)
        self.page = Page(self.profile, self)
        self.view.setPage(self.page)
        self.setCentralWidget(self.view)
        self.view.load(QUrl(ARGS.url))

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(ARGS.name)
            menu = QMenu(self)
            for text, slot in (("Открыть", self.bring_up), ("На главную", self.go_home),
                               ("Выход", self.quit_app)):
                act = QAction(text, menu)
                act.triggered.connect(slot)
                menu.addAction(act)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self.on_tray)
            self.tray.show()

    def show_notification(self, n):
        n.show()
        notify(n.title(), n.message())

    def on_download(self, req):
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        os.makedirs(folder, exist_ok=True)
        req.setDownloadDirectory(folder)
        req.accept()
        req.isFinishedChanged.connect(
            lambda: req.state() == QWebEngineDownloadRequest.DownloadState.DownloadCompleted
            and notify("Файл сохранён", os.path.join(folder, req.downloadFileName())))

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and self.isActiveWindow():
                self.hide()
            else:
                self.bring_up()

    def bring_up(self):
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def go_home(self):
        self.view.load(QUrl(ARGS.url))
        self.bring_up()

    def quit_app(self):
        self.quitting = True
        self.app.quit()

    def closeEvent(self, e):
        if self.tray is not None and self.tray.isVisible() and not self.quitting:
            e.ignore()
            self.hide()   # приложение работает в трее: сообщения и звонки продолжают приходить
            return
        super().closeEvent(e)


def main():
    QApplication.setApplicationName(f"avix-{ARGS.id}")
    QApplication.setApplicationDisplayName(ARGS.name)
    QApplication.setDesktopFileName(f"avix-{ARGS.id}")
    # WM_CLASS окна = argv[0]: должен совпадать со StartupWMClass ярлыка (codex-mint, imex),
    # иначе док показывает окно отдельно от закреплённой иконки
    app = QApplication([ARGS.id])
    app.setQuitOnLastWindowClosed(False)

    # уже запущено: показать то окно и выйти
    sock = QLocalSocket()
    sock.connectToServer(SOCKET)
    if sock.waitForConnected(300):
        sock.write(b"show\n")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(SOCKET)
    server = QLocalServer()
    server.listen(SOCKET)

    win = AppWindow(app)

    def on_connection():
        c = server.nextPendingConnection()
        if c is not None:
            c.disconnected.connect(c.deleteLater)
            win.bring_up()

    server.newConnection.connect(on_connection)
    win.show()
    if win.tray is None:
        app.setQuitOnLastWindowClosed(True)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
