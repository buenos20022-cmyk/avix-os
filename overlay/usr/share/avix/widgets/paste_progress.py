"""Окно «Копирование с вашего компьютера»: видно сразу, как только файл вставили из буфера RDP.

Thunar показывает ход копирования, только если оно длится дольше 0,75 с. Небольшой файл приходит
быстрее, и значок появлялся без единого знака, что вставка идёт. xrdp кладёт файлы из буфера
в ~/thinclient_drives/.clipboard, поэтому начало и конец видны по открытию файла там (inotify).
Когда появляется окно самого Thunar (там есть пауза и отмена), это окно уступает ему место.

Здесь же проверяется, целиком ли дошёл файл. Если связь с компьютером оборвалась или он отказал,
xrdp отдаёт «конец файла», и Thunar молча оставляет пустой или обрезанный файл. Если компьютер
не отвечает совсем, чтение ждёт без конца. В обоих случаях человек должен увидеть сообщение.
"""
import ctypes
import os
import stat
import struct
import threading
import time

import gi
gi.require_version("GdkX11", "3.0")
from gi.repository import GdkX11  # noqa: F401  (даёт get_xid)
from gi.repository import Gio, GLib, Gtk, Pango

ACCESS, OPEN = 0x1, 0x20
GONE = 0x400 | 0x2000 | 0x8000      # папку удалили, отключили, наблюдение снято
IS_DIR = 0x40000000
SHOWN = 1.6         # сколько секунд окно видно самое меньшее
SILENCE = 30        # столько секунд без единого байта — компьютер не отвечает


def holder(path):
    """Процесс Thunar и номер дескриптора, которым он держит этот файл."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip().lower() != "thunar":
                    continue
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if os.readlink(f"/proc/{pid}/fd/{fd}") == path:
                    return pid, fd
        except OSError:
            continue
    return None


def target(pid, name):
    """Куда Thunar пишет: обычный файл, открытый на запись. Лучше с тем же именем."""
    found = None
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                if not os.stat(f"/proc/{pid}/fd/{fd}").st_mode & stat.S_IFREG:
                    continue
                with open(f"/proc/{pid}/fdinfo/{fd}") as f:
                    flags = int(next(s for s in f if s.startswith("flags:")).split()[1], 8)
                path = os.readlink(f"/proc/{pid}/fd/{fd}")
            except (OSError, StopIteration, ValueError, IndexError):
                continue
            if flags & os.O_ACCMODE == os.O_RDONLY or not path.startswith("/") or path.endswith(" (deleted)"):
                continue
            if os.path.basename(path) == name:
                return path
            if os.path.splitext(name)[0] in os.path.basename(path):     # «имя (копия 1)»
                found = path
    except OSError:
        pass
    return found


def megabytes(n):
    if n < 1 << 20:
        return f"{max(1, round(n / 1024)) if n else 0}\u00a0КБ"
    return f"{n / (1 << 20):.1f}\u00a0МБ".replace(".", ",")


class Window(Gtk.Window):
    """Одно окно на всё: ход копирования и сообщение об ошибке."""

    def __init__(self):
        super().__init__()
        self.set_default_size(456, -1)
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER_ALWAYS)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_skip_taskbar_hint(True)
        self.stick()
        self.connect("delete-event", lambda w, _e: w.shut.clicked() or True)
        css = Gtk.CssProvider()         # окно без клавиатуры тема рисует бледным, а прочитать надо сразу
        css.load_from_data(b"label, image, button, button label { color: @theme_fg_color; }")
        box = Gtk.Box(spacing=14, border_width=14)
        self.icon = Gtk.Image()
        box.pack_start(self.icon, False, False, 0)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.name = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=44)
        self.bar = Gtk.ProgressBar()
        self.note = Gtk.Label(xalign=0, wrap=True, max_width_chars=46)
        self.buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.drop = Gtk.Button(label="Убрать неполный файл")
        self.shut = Gtk.Button(label="Закрыть")
        for b in (self.drop, self.shut):
            self.buttons.pack_start(b, False, False, 0)
        for w in (self.name, self.bar, self.note, self.buttons):
            side.pack_start(w, False, False, 0)
        for w in (self.icon, self.name, self.note, self.drop, self.shut, self.drop.get_child(), self.shut.get_child()):
            w.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        box.pack_start(side, True, True, 0)
        self.add(box)
        box.show_all()

    def progress(self, name, note, part):
        self.set_title("Копирование с вашего компьютера")
        self.icon.set_from_icon_name("edit-copy", Gtk.IconSize.DIALOG)
        self.name.set_text(name)
        self.note.set_text(note)
        self.bar.set_fraction(min(max(part, 0.0), 1.0))
        self.bar.show()
        self.buttons.hide()

    def error(self, title, name, note, drop):
        self.set_title(title)
        self.icon.set_from_icon_name("dialog-error", Gtk.IconSize.DIALOG)
        self.name.set_text(name)
        self.note.set_text(note)
        self.bar.hide()
        self.buttons.show()
        self.drop.set_visible(drop)
        self.resize(1, 1)


class PasteProgress:
    def __init__(self, folder=None):
        self.folder = folder or os.path.join(os.path.expanduser("~"), "thinclient_drives", ".clipboard")
        self.window = None
        self.hiding = 0
        self.since = 0
        self.busy = None            # имя файла, который сейчас копируется
        self.got = 0                # сколько файлов уже получено за эту вставку
        self.broken = []            # неполные файлы, о которых ещё не решили
        self.read = set()           # файлы, из которых только что пришли данные
        self.mine = Gtk.Invisible()
        self.mine.realize()
        threading.Thread(target=self.watch, daemon=True).start()
        threading.Thread(target=self.watch_refused, args=(self.mine.get_window().get_xid() >> 21,), daemon=True).start()

    # --- наблюдение, отдельный поток: папка живёт в xrdp и может отвечать не сразу
    def watch(self):
        libc = ctypes.CDLL(None, use_errno=True)
        while True:
            fd = -1
            try:
                if os.path.isdir(self.folder):
                    fd = libc.inotify_init1(0x80000)
                    if fd >= 0 and libc.inotify_add_watch(
                            fd, os.fsencode(self.folder), ACCESS | OPEN | 0x400) >= 0:
                        self.listen(fd)
            except OSError:
                pass
            finally:
                if fd >= 0:
                    os.close(fd)
            time.sleep(3)           # нет подключения по RDP или xrdp перезапустился

    def watch_refused(self, mine):
        """Компьютер не отдал даже список файлов. Наш xrdp отмечает это на корневом окне: кто просил и который раз."""
        try:
            from Xlib import X, display
            d = display.Display()
            root, note = d.screen().root, d.intern_atom("_XRDP_CLIPBOARD_FAILED")
            root.change_attributes(event_mask=X.PropertyChangeMask)
            while True:
                e = d.next_event()
                if e.type != X.PropertyNotify or e.atom != note:
                    continue
                value = root.get_full_property(note, X.AnyPropertyType)
                if value and value.value[0] >> 21 != mine:      # сами виджеты тоже смотрят в буфер, это не вставка
                    GLib.idle_add(self.refused)
        except Exception as e:
            print("avix-widgets: отказы буфера не отслеживаются:", e, flush=True)

    def listen(self, fd):
        while True:
            data = os.read(fd, 65536)
            at = 0
            while at < len(data):
                _wd, mask, _cookie, n = struct.unpack_from("iIII", data, at)
                name = os.fsdecode(data[at + 16:at + 16 + n].split(b"\0")[0])
                at += 16 + n
                if mask & GONE:
                    return
                if mask & IS_DIR or not name:
                    continue
                if mask & ACCESS:
                    self.read.add(name)
                if mask & OPEN:
                    path = os.path.join(self.folder, name)
                    who = holder(path)
                    if who:
                        self.read.discard(name)
                        threading.Thread(target=self.follow, args=(name, path, *who), daemon=True).start()

    def follow(self, name, path, pid, fd):
        """Следить за одним файлом, пока Thunar его не закроет, потом проверить, что получилось."""
        dest = target(pid, name)
        try:
            size = os.stat(path).st_size
        except OSError:
            return
        GLib.idle_add(self.begin, name, size, self.thunar_dialogs() > 0)
        start = moved = time.time()
        last, silent, alone = -1, False, True
        while True:
            dest = dest or target(pid, name)
            try:
                if os.readlink(f"/proc/{pid}/fd/{fd}") != path:
                    break
                with open(f"/proc/{pid}/fdinfo/{fd}") as f:
                    pos = int(f.readline().split()[1])
                if dest:            # пока идёт кусок в 1 МБ, место чтения стоит, а записанное уже видно
                    pos = max(pos, os.stat(dest).st_size if os.path.exists(dest) else 0)
            except (OSError, ValueError, IndexError):
                break
            now = time.time()
            if pos != last or name in self.read:
                self.read.discard(name)
                last, moved = pos, now
                if silent:
                    silent = False
                    GLib.idle_add(self.calm)
                if alone:
                    GLib.idle_add(self.step, name, pos, size)
            elif not silent and now - moved > SILENCE:
                silent = True
                GLib.idle_add(self.silence, name, pos, size)
            if alone and now - start > 0.7 and self.thunar_dialogs():
                alone = False
                GLib.idle_add(self.give_way, name)
            time.sleep(0.03 if now - start < 1 else 0.15)
        have = None
        try:
            have = os.stat(dest).st_size if dest else None
        except OSError:
            pass                    # копирование отменили, Thunar убрал файл сам
        self.read.discard(name)
        if silent:
            GLib.idle_add(self.calm)
        if have is None:            # ещё не писал: такой файл уже есть, Thunar спрашивает о замене
            GLib.idle_add(self.give_way, name)
        elif have == size:
            GLib.idle_add(self.done, name, alone)
        else:
            time.sleep(0.4)         # о настоящей ошибке Thunar спрашивает сам, вторым окном
            if self.thunar_dialogs() < 2:
                GLib.idle_add(self.fail, name, dest, have, size)
            else:
                GLib.idle_add(self.give_way, name)

    @staticmethod
    def thunar_dialogs():
        """Сколько открыто окон Thunar с ходом копирования и вопросами."""
        n = 0
        try:
            from Xlib import display
            d = display.Display()
            try:
                a = d.intern_atom
                for i in d.screen().root.get_full_property(a("_NET_CLIENT_LIST"), 0).value:
                    w = d.create_resource_object("window", i)
                    names, kind = w.get_wm_class(), w.get_full_property(a("_NET_WM_WINDOW_TYPE"), 0)
                    if names and names[1].lower() == "thunar" and kind and \
                            a("_NET_WM_WINDOW_TYPE_DIALOG") in kind.value:
                        n += 1
            finally:
                d.close()
        except Exception:       # окно успели закрыть или экран недоступен
            pass
        return n

    # --- окно, главный поток
    def begin(self, name, size, same):
        if self.broken and not same:    # новая вставка, а сообщение о прошлой ещё открыто
            self.hide()
        if self.hiding:
            GLib.source_remove(self.hiding)
            self.hiding = 0
        else:
            self.got, self.since = 0, time.time()
        self.busy = name
        self.prepare()
        if not self.broken:         # сообщение об ошибке не закрывать следующим файлом
            self.window.progress(name, "Получаю, " + megabytes(size), 0)
            self.window.show()
        return False

    def prepare(self):
        if not self.window:
            self.window = Window()
            self.window.drop.connect("clicked", self.on_drop)
            self.window.shut.connect("clicked", lambda _b: self.hide())

    def refused(self):
        self.prepare()
        if not self.broken and not self.busy:
            if self.hiding:
                GLib.source_remove(self.hiding)
                self.hiding = 0
            self.window.error("Не удалось вставить", "Файлы из буфера обмена",
                              "Ваш компьютер их не отдал: связь прервалась или в буфере уже другое. "
                              "Скопируйте файлы заново и вставьте ещё раз.", False)
            self.window.show()
        return False

    def step(self, name, pos, size):
        if name == self.busy and size and pos and not self.broken:
            self.window.progress(name, f"{megabytes(pos)} из {megabytes(size)}", pos / size)
        return False

    def done(self, name, alone):
        self.got += 1
        if name != self.busy:
            return False
        self.busy = None
        if not alone or self.broken:
            return False
        self.window.progress(name, "Файл получен" if self.got == 1 else f"Получено файлов: {self.got}", 1)
        left = max(self.since + SHOWN - time.time(), 0.8)
        self.hiding = GLib.timeout_add(int(left * 1000), self.hide)
        return False

    def give_way(self, name):
        if name == self.busy:
            self.busy = None
            if not self.broken:
                self.hide()
        return False

    def fail(self, name, dest, have, size):
        if name == self.busy:
            self.busy = None
        self.broken.append((dest, have))
        if len(self.broken) == 1:
            what, drop = name, "неполный файл"
            note = f"Связь с вашим компьютером прервалась: получено {megabytes(have)} из {megabytes(size)}. " \
                   "Скопируйте файл заново и вставьте ещё раз."
        else:
            what, drop = f"Не дошло файлов: {len(self.broken)}", "неполные файлы"
            note = "Связь с вашим компьютером прервалась. Скопируйте файлы заново и вставьте ещё раз."
        self.window.drop.set_label("Убрать " + drop)
        self.window.error("Не удалось вставить", what, note, True)
        self.window.show()
        return False

    def silence(self, name, pos, size):
        if not self.broken:
            self.window.error("Ваш компьютер не отвечает", name,
                              f"Получено {megabytes(pos)} из {megabytes(size)}, дальше данных нет. Можно подождать. "
                              "Чтобы прервать копирование, отключитесь от удалённого рабочего стола и подключитесь снова.", False)
            self.window.show()
        return False

    def calm(self):
        if not self.broken:
            self.hide()
        return False

    def on_drop(self, _b):
        """Неполные файлы — в корзину, но только если с тех пор их никто не дописал и не заменил."""
        for path, have in self.broken:
            try:
                if os.stat(path).st_size == have:
                    Gio.File.new_for_path(path).trash(None)
            except (OSError, GLib.Error) as e:
                print("avix-widgets: неполный файл не убран:", e, flush=True)
        self.hide()

    def hide(self):
        self.hiding, self.broken = 0, []
        if self.window:
            self.window.hide()
        return False