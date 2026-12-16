"""Новые файлы на рабочем столе встают туда, где щёлкнули мышью, и не прячутся под виджеты.

Сам xfdesktop 4.18 ставит новый значок в первую свободную ячейку слева сверху, то есть под виджет.
Место значков он хранит в ~/.config/xfce4/desktop/icons.screen0-ШxВ.rc и читает его, когда файл
появляется на столе. Отсюда два случая:
1. Вставка. Имена файлов известны из буфера обмена ещё при щелчке по столу: места для них
   записываются заранее, сами файлы никто не трогает.
2. Имя заранее неизвестно («Создать», копия с новым именем, перетаскивание). Ждём, пока файл
   допишут и закроют, записываем место и переносим его из стола и обратно (переименование внутри
   одного диска, содержимое не трогается).
Сетка посчитана так же, как в xfdesktop-icon-view.c (xfdesktop_setup_grids).
"""
import math
import os
import stat
import struct
import subprocess
import threading
import time

from gi.repository import Gdk, Gio, GLib, Gtk

STAMP = "xfdesktop-version-4.10.3+-rcfile_format"
MARGIN = 8
WAIT = 120          # сколько секунд после щелчка ждать файл: имя ещё вводят в окошке
PARTIAL = (".crdownload", ".part", ".tmp", ".download")


def read_rc(path):
    """Файл мест: {путь значка: (строка, столбец)}."""
    icons, name = {}, None
    try:
        with open(path, encoding="utf-8") as f:
            for s in f:
                s = s.rstrip("\n")
                if s.startswith("[") and s.endswith("]"):
                    name = s[1:-1]
                    if name != STAMP:
                        icons[name] = {}
                elif name in icons and "=" in s:
                    k, v = s.split("=", 1)
                    if k in ("row", "col") and v.isdigit():
                        icons[name][k] = int(v)
    except (OSError, UnicodeDecodeError):
        return {}
    return {k: (v["row"], v["col"]) for k, v in icons.items() if len(v) == 2}


def write_rc(path, icons):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".avix", "w", encoding="utf-8") as f:
        f.write(f"[{STAMP}]\n4.10.3+=true\n")
        for name, (row, col) in icons.items():
            f.write(f"\n[{name}]\nrow={row}\ncol={col}\n")
    os.replace(path + ".avix", path)


class Grid:
    """Сетка значков xfdesktop для рабочей области area = (x, y, ширина, высота)."""

    def __init__(self, area, icon):
        x, y, w, h = area
        self.w, self.h = w - 2 * MARGIN, h - 2 * MARGIN
        self.cell = 1.9 * icon + 12
        self.rows = max(int((self.h - 2 * MARGIN) / self.cell), 0)
        self.cols = max(int((self.w - 2 * MARGIN) / self.cell), 0)
        self.x0, self.dx = self.axis(x + MARGIN, self.w, self.cols)
        self.y0, self.dy = self.axis(y + MARGIN, self.h, self.rows)

    def axis(self, start, size, n):
        rest = int(size - n * self.cell)
        space = (rest - 2 * MARGIN) // (n - 1) if n > 1 else 1
        return start + (rest - (n - 1) * space) // 2, self.cell + space

    def rect(self, row, col):
        return self.x0 + col * self.dx, self.y0 + row * self.dy, self.cell, self.cell

    def covered(self, cell, covers):
        cx, cy, w, h = self.rect(*cell)
        return any(cx < ox + ow and ox < cx + w and cy < oy + oh and oy < cy + h for ox, oy, ow, oh in covers)

    def nearest(self, x, y, busy, covers):
        """Ближайшая к точке ячейка: не занята значком и не под виджетом."""
        best = None
        for row in range(self.rows):
            for col in range(self.cols):
                cx, cy, w, h = self.rect(row, col)
                if (row, col) in busy or self.covered((row, col), covers):
                    continue
                far = (cx + w / 2 - x) ** 2 + (cy + h / 2 - y) ** 2
                if best is None or far < best[0]:
                    best = (far, row, col)
        return best[1:] if best else None


def opened(path):
    """Держит ли кто-нибудь файл (или что-то внутри папки) открытым: значит, его ещё записывают."""
    inside = path + "/"
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                for fd in os.scandir(f"/proc/{pid}/fd"):
                    try:
                        to = os.readlink(fd.path)
                    except OSError:
                        continue
                    if to == path or to.startswith(inside):
                        return True
            except OSError:
                continue
    return False


def measure(path):
    """Размер и время файла или всей папки: пока меняется — копирование идёт."""
    s = os.lstat(path)
    n, size, last = 1, s.st_size, s.st_mtime
    if stat.S_ISDIR(s.st_mode):
        for top, dirs, files in os.walk(path):
            for name in dirs + files:
                try:
                    s = os.lstat(os.path.join(top, name))
                except OSError:
                    continue
                n, size, last = n + 1, size + s.st_size, max(last, s.st_mtime)
            if n > 20000:
                break
    return n, size, last


class Placer:
    def __init__(self, covers, scale):
        self.covers, self.scale = covers, scale     # covers() — где сейчас стоят виджеты
        self.click = None       # последний щелчок по столу: x, y
        self.area = None        # рабочая область экрана
        self.until = 0
        self.taken = {}
        self.mine = {}          # свои переносы: их возвращение на стол — не новый файл
        self.expected = {}      # файлы из буфера обмена, место которым уже записано
        self.rc = None
        self.folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP) or ""
        if not os.path.isdir(self.folder) or self.folder == os.path.expanduser("~"):
            return
        self.hold = os.path.join(GLib.get_user_data_dir(), "avix", "desktop-move")
        self.places = os.path.join(GLib.get_user_config_dir(), "xfce4", "desktop")
        self.rescue()
        try:
            os.makedirs(self.places, exist_ok=True)
            self.monitors = [Gio.File.new_for_path(p).monitor_directory(Gio.FileMonitorFlags.NONE, None)
                             for p in (self.folder, self.places)]
        except (GLib.Error, OSError):
            return
        self.monitors[0].connect("changed", self.on_file)
        self.monitors[1].connect("changed", self.on_places)
        threading.Thread(target=self.listen, daemon=True).start()

    def rescue(self):
        """Если компьютер выключился посреди переноса — вернуть файл на стол."""
        try:
            for name in os.listdir(self.hold):
                self.bring_back(name)
        except OSError:
            pass

    def bring_back(self, name):
        path, n = os.path.join(self.folder, name), 2
        while os.path.lexists(path):        # тем временем появился файл с тем же именем
            path, n = os.path.join(self.folder, f"{n} {name}"), n + 1
        os.rename(os.path.join(self.hold, name), path)
        return path

    # --- щелчки по столу
    def listen(self):
        try:
            from Xlib import X, display
            from Xlib.ext import xinput
            d = display.Display()
            root = d.screen().root
            area = d.intern_atom("_NET_WORKAREA")

            def workarea():
                a = root.get_full_property(area, X.AnyPropertyType)
                return tuple(a.value[:4]) if a and len(a.value) >= 4 else None
            GLib.idle_add(self.on_click, None, workarea(), False)
            root.xinput_select_events([(xinput.AllMasterDevices,
                                        xinput.RawButtonPressMask | xinput.RawButtonReleaseMask)])
            d.sync()
            menu = False            # правой кнопкой открыли меню стола, из него ещё не выбирали
            pressed = None          # где нажали левую кнопку: точка стола, "menu" или другое окно (None)
            while True:
                e = d.next_event()
                if e.type != d.extension_event.GenericEvent or \
                        e.evtype not in (xinput.RawButtonPress, xinput.RawButtonRelease):
                    continue
                # python-xlib это событие не разбирает: устройство, время, номер кнопки
                button = struct.unpack_from("=HII", e.data)[2]
                if button != 1 and (button != 3 or e.evtype == xinput.RawButtonRelease):
                    continue
                try:
                    p = root.query_pointer()
                    # после правого щелчка под курсором может быть уже открывшееся меню, оно тоже от xfdesktop
                    at, desktop = (p.root_x, p.root_y), self.is_desktop(d, p.child, menu=button == 3)
                    if button == 3 or e.evtype == xinput.RawButtonPress:
                        if button == 3:
                            menu = desktop
                        else:
                            # Событие могло прийти с опозданием, когда меню уже закрылось, поэтому первый щелчок
                            # после правой кнопки всегда считаем выбором из меню.
                            if menu or not desktop and self.is_desktop(d, p.child, menu=True):
                                pressed, desktop = "menu", False
                            else:
                                pressed = at if desktop else None
                            menu = False
                        if desktop:
                            GLib.idle_add(self.on_click, at, workarea(), True)
                        continue
                    # Левую кнопку отпустили. После «Вставить» меню уже закрыто, и под мышью стол, но это не щелчок
                    # по столу. Второй запрос к буферу здесь нельзя: xrdp из двух запросов подряд отвечает только
                    # последнему, и вставка самого рабочего стола пропадала.
                    if desktop and pressed != "menu":
                        if pressed is None or math.dist(pressed, at) > 4:       # сюда что-то перетащили
                            GLib.idle_add(self.on_click, at, workarea(), False)
                        self.focus(d, p.child)
                    pressed = None
                except Exception:       # окно успели закрыть
                    continue
        except Exception as e:      # без этого виджеты работают как обычно
            print("avix-widgets: место новых файлов не отслеживается:", e, flush=True)

    @staticmethod
    def is_desktop(d, w, menu):
        for _ in range(4):      # окно стола лежит внутри рамки xfwm4
            if not w:
                return False
            names = w.get_wm_class()
            if names:
                if "xfdesktop" not in [n.lower() for n in names]:
                    return False
                kind = w.get_full_property(d.intern_atom("_NET_WM_WINDOW_TYPE"), 0)
                return menu or bool(kind) and d.intern_atom("_NET_WM_WINDOW_TYPE_DESKTOP") in kind.value
            w = w.query_pointer().child
        return False

    @staticmethod
    def focus(d, w):
        """После окна Thunar xfwm4 иногда оставляет клавиатуру у своего невидимого окна и щелчок по столу
        её не возвращает: Ctrl+V молчит. Тогда отдать её столу самим."""
        time.sleep(0.05)
        now = d.get_input_focus().focus
        names = now.get_wm_class() if hasattr(now, "get_wm_class") else None
        if names and names[1].lower() != "xfwm4" or not names and hasattr(now, "get_wm_class"):
            return
        for _ in range(4):
            if not w:
                return
            names = w.get_wm_class()
            if names and names[1].lower() == "xfdesktop":
                w.set_input_focus(2, 0)         # RevertToParent, CurrentTime
                d.sync()
                return
            w = w.query_pointer().child

    def on_click(self, where, area, ask):
        k = self.scale()
        if area:
            self.area = tuple(v // k for v in area)
        if where and self.area:
            self.click = where[0] / k, where[1] / k
            self.until = time.time() + WAIT
            self.taken, self.expected = {}, {}
            if ask:
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_contents(
                    Gdk.Atom.intern("x-special/gnome-copied-files", False), self.on_clipboard, self.click)
        return False

    # --- вставка: места записываются заранее
    def on_clipboard(self, _c, data, click):
        raw = data.get_data() if data and data.get_length() > 0 else None
        if not raw or click != self.click:
            return
        names = [Gio.File.new_for_uri(u.strip()).get_basename()
                 for u in raw.decode("utf-8", "replace").strip("\0").splitlines()[1:200] if u.strip()]
        grid, icons = self.load()
        for name in names:
            path = os.path.join(self.folder, name or "")
            if not name or "/" in name or "\n" in name:
                continue
            if os.path.lexists(path):       # такой уже есть: после замены останется на своём месте
                if path in icons:
                    self.expected[path] = icons[path]
                continue
            spot = grid.nearest(*click, self.busy(icons, path), self.covers())
            if not spot:
                break
            self.expected[path] = self.taken[path] = icons[path] = spot
        if self.expected:
            self.store(icons)

    def on_places(self, _m, f, _other, _event):
        """xfdesktop переписывает файл мест целиком и забывает тех, кого ещё не скопировали: напомнить."""
        if not self.expected or f.get_path() != self.rc or time.time() > self.until:
            return
        icons = read_rc(self.rc)
        lost = {p: c for p, c in self.expected.items() if p not in icons and not os.path.lexists(p)}
        if lost and icons is not None:
            self.store({**icons, **lost})

    # --- файл мест
    def load(self):
        grid = Grid(self.area, self.icon_size())
        self.rc = os.path.join(self.places, f"icons.screen0-{int(grid.w)}x{int(grid.h)}.rc")
        latest = os.path.join(self.places, "icons.screen.latest.rc")
        return grid, read_rc(self.rc if os.path.exists(self.rc) else latest)

    def store(self, icons):
        try:
            write_rc(self.rc, icons)
        except OSError:
            pass

    def busy(self, icons, path):
        return {c for p, c in icons.items() if p != path and (not p.startswith("/") or os.path.lexists(p))} | \
            {c for p, c in self.taken.items() if p != path}

    @staticmethod
    def icon_size():
        try:
            v = subprocess.run(["xfconf-query", "-c", "xfce4-desktop", "-p", "/desktop-icons/icon-size"],
                               capture_output=True, text=True, timeout=3).stdout.strip()
            return min(max(float(v), 16), 192)
        except (OSError, ValueError, subprocess.SubprocessError):
            return 48

    # --- имя заранее не известно
    def on_file(self, _m, f, _other, event):
        if event != Gio.FileMonitorEvent.CREATED or not self.area:
            return
        path = f.get_path()
        name = os.path.basename(path or "")
        if self.mine.get(path, 0) > time.time() or not name or name.startswith(".") or \
                name.lower().endswith(PARTIAL) or "\n" in name:
            return
        if path in self.expected:       # место уже записано
            self.until = max(self.until, time.time() + WAIT)        # остальные ещё копируются
            return
        click = self.click if time.time() < self.until else None
        GLib.timeout_add(350, self.settle, path, click, None, 0, time.time())

    def settle(self, path, click, was, calm, began):
        """Подождать, пока файл допишут. Папку с содержимым — дольше: её могут ещё копировать."""
        try:
            now = measure(path)
        except OSError:
            return False
        if time.time() - began > 3600:
            return False
        calm = calm + 1 if now == was and not opened(path) else 0
        need = 10 if os.path.isdir(path) and not os.path.islink(path) and now[0] > 1 else 3 if click is None else 1
        if calm >= need:
            self.move(path, click, True)
        else:
            GLib.timeout_add(500 if calm or now == was else 350, self.settle, path, click, now, calm, began)
        return False

    def move(self, path, click, again):
        grid, icons = self.load()
        covers = self.covers()
        if click is None:       # щелчка не было: вмешаться, только если значок попал под виджет
            if path not in icons or not grid.covered(icons[path], covers):
                return
            x, y = self.area[:2]
        else:
            x, y = click
        icons.pop(path, None)
        spot = grid.nearest(x, y, self.busy(icons, path), covers)
        if not spot:
            return
        self.taken[path] = spot
        name = os.path.basename(path)
        try:
            os.makedirs(self.hold, exist_ok=True)
            if os.stat(self.hold).st_dev != os.stat(self.folder).st_dev or os.path.lexists(os.path.join(self.hold, name)):
                return
            os.rename(path, os.path.join(self.hold, name))
        except OSError:
            return

        def back():
            self.store({**read_rc(self.rc), **{p: c for p, c in icons.items() if p != path}, path: spot})
            try:
                self.mine[path] = time.time() + 5
                self.mine[self.bring_back(name)] = time.time() + 5
            except OSError as e:
                print("avix-widgets: файл остался в", self.hold, e, flush=True)
            if again:
                GLib.timeout_add(1800, self.check, path, click, spot)
            return False
        GLib.timeout_add(120, back)

    def check(self, path, click, spot):
        """xfdesktop мог в тот же миг переписать файл мест — тогда повторить один раз."""
        if os.path.lexists(path) and read_rc(self.rc).get(path) not in (None, spot):
            self.move(path, click, False)
        return False
