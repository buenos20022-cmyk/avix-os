"""Ход копирования на значке «Файлы» в доке: виден, даже если окно копирования закрыто другими окнами.

Просьба владельца, 23.12.2026 (так делает панель задач Windows). Plank умеет рисовать ход на значке по сигналу
com.canonical.Unity.LauncherEntry, но Thunar такого не посылает. Готовую долю (сразу по всем файлам) берём из полоски
в окне Thunar «Действия над файлами» через шину специальных возможностей AT-SPI: рисунок экрана и сами файлы не читаются.
Пока таких окон нет, поток спит в ожидании событий X и ничего не опрашивает.

Нажатие на значок во время операции док передаёт сюда (org.avix.DockProgress.Show, правка avix-progress.py в Plank):
поднимаем окно операции. Закрытое окно Thunar прячет, не останавливая работу, и сам покажет только вместе со следующей
операцией. Поэтому просим у него крошечную: ярлык во временной папке сеанса.
"""
import os
import shutil
import sys
import tempfile
import threading
import time

from gi.repository import Gio, GLib

APP = "application://thunar.desktop"
FACE = """<node><interface name="org.avix.DockProgress"><method name="Show">
<arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="b" direction="out"/></method></interface></node>"""
SPI = "org.a11y.atspi."
BAR = 42                # роль «полоска хода» в AT-SPI
DEFUNCT = 6             # состояние «предмета больше нет»
STEP = 0.3              # секунд между опросами
GONE = ("UnknownObject", "UnknownMethod", "ServiceUnknown", "NameHasNoOwner", "Disconnected")


class Reader:
    """Полоски хода в окнах Thunar."""

    def __init__(self, session):
        address = session.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0, 3000, None).unpack()[0]
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        self.bars, self.looked, self.titles = {}, 0.0, set()

    def call(self, where, face, method, args=None):
        return self.bus.call_sync(*where, face, method, args, None, 0, 1000, None).unpack()

    def get(self, where, face, name):
        return self.call(where, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (SPI + face, name)))[0]

    def children(self, where):
        return self.call(where, SPI + "Accessible", "GetChildren")[0]

    def look(self, where, depth=0, title=None):
        for child in self.children(where):
            if depth == 0:
                title = self.get(child, "Accessible", "Name")
            if self.call(child, SPI + "Accessible", "GetRole")[0] == BAR:
                self.bars.setdefault(child, 0)
                self.titles.add(title)
            elif depth < 12:
                self.look(child, depth + 1, title)

    def read(self):
        """Общая доля от 0 до 1; None — файловых операций нет."""
        now = time.monotonic()
        if now - self.looked > 1:       # появилась или закончилась ещё одна операция
            self.looked = now
            for app in self.children(("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")):
                try:
                    if self.get(app, "Accessible", "Name").lower() == "thunar":
                        self.look(app)
                except GLib.Error:      # программа занята или уже закрылась
                    pass
        values = []
        for bar, misses in list(self.bars.items()):
            try:
                if self.call(bar, SPI + "Accessible", "GetState")[0][0] >> DEFUNCT & 1:
                    del self.bars[bar]  # операция закончилась, полоску убрали; на вопрос о доле она ответила бы нулём
                    continue
                values.append(min(1.0, max(0.0, self.get(bar, "Value", "CurrentValue"))))
                self.bars[bar] = 0
            except GLib.Error as e:
                self.bars[bar] = misses + 1
                if misses > 4 or any(g in e.message for g in GONE):
                    del self.bars[bar]
        return sum(values) / len(values) if values else None if not self.bars else -1

    def close(self):
        try:
            self.bus.close_sync(None)
        except GLib.Error:
            pass


class DockProgress:
    def __init__(self):
        self.shown, self.sent, self.reader = None, 0.0, None
        Gio.bus_own_name(Gio.BusType.SESSION, "org.avix.DockProgress", Gio.BusNameOwnerFlags.NONE, self.serve, None, None)
        threading.Thread(target=self.run, daemon=True).start()

    def show(self, part):
        """part — доля или None, когда всё закончилось."""
        part = None if part is None else round(part, 2)
        now = time.monotonic()
        if part == self.shown and (part is None or now - self.sent < 2):      # повтор раз в 2 с: док могли перезапустить
            return
        self.shown, self.sent = part, now
        what = {"progress": GLib.Variant("d", part or 0.0), "progress-visible": GLib.Variant("b", part is not None)}
        self.session.emit_signal(None, "/com/canonical/unity/launcherentry/1", "com.canonical.Unity.LauncherEntry", "Update",
                                 GLib.Variant("(sa{sv})", (APP, what)))

    def run(self):
        try:
            from Xlib import X, display
            self.session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self.d = display.Display()
            self.a = self.d.intern_atom
            self.root = self.d.screen().root
            self.root.change_attributes(event_mask=X.PropertyChangeMask)
            while True:
                if self.dialogs():
                    self.follow()
                while True:             # спать, пока не изменится список окон
                    e = self.d.next_event()
                    if e.type == X.PropertyNotify and e.atom == self.a("_NET_CLIENT_LIST"):
                        break
        except Exception as e:
            print("avix-widgets: ход копирования в доке не показывается:", e, file=sys.stderr, flush=True)

    # --- нажатие на значок в доке
    def serve(self, bus, _name):
        bus.register_object("/org/avix/DockProgress", Gio.DBusNodeInfo.new_for_xml(FACE).interfaces[0], self.asked, None, None)

    def asked(self, _bus, _sender, _path, _face, _method, args, answer):
        launcher, when = args.unpack()

        def work():
            ok = False
            try:
                ok = os.path.basename(launcher) == os.path.basename(APP) and self.reader is not None and (self.raise_window(when) or self.bring_back())
            except Exception as e:
                print("avix-widgets: окно копирования не показано:", e, file=sys.stderr, flush=True)
            answer.return_value(GLib.Variant("(b)", (bool(ok),)))
        threading.Thread(target=work, daemon=True).start()

    def bring_back(self):
        """Окно закрыли: Thunar снова покажет его через 0,75 с после начала новой операции."""
        home = tempfile.mkdtemp(prefix="avix-progress-", dir=os.environ.get("XDG_RUNTIME_DIR") or None)
        try:
            os.mkdir(home + "/to")
            open(home + "/mark", "w").close()
            uri = GLib.filename_to_uri
            self.session.call_sync("org.xfce.FileManager", "/org/xfce/FileManager", "org.xfce.FileManager", "LinkInto",
                                   GLib.Variant("(sassss)", (home, [uri(home + "/mark")], uri(home + "/to"), os.environ.get("DISPLAY", ""), "")),
                                   None, 0, 3000, None)
            for _ in range(12):
                time.sleep(0.15)
                if self.raise_window(0):
                    return True
            return False
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def raise_window(self, when):
        """Своё соединение с X: основной поток занят опросом."""
        from Xlib import X, display, error
        from Xlib.protocol import event
        titles = set(self.reader.titles)
        d = display.Display()
        try:
            a, root = d.intern_atom, d.screen().root
            found = root.get_full_property(a("_NET_CLIENT_LIST_STACKING"), 0)
            for i in found.value if found else ():
                w = d.create_resource_object("window", i)
                try:
                    names, name = w.get_wm_class(), w.get_full_property(a("_NET_WM_NAME"), 0)
                except error.XError:
                    continue
                if names and names[1].lower() == "thunar" and name and name.value.decode("utf-8", "replace") in titles:
                    root.send_event(event.ClientMessage(window=w, client_type=a("_NET_ACTIVE_WINDOW"), data=(32, [2, when, 0, 0, 0])),
                                    event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
                    d.sync()
                    return True
        finally:
            d.close()
        return False

    def dialogs(self):
        """Есть ли у Thunar открытые окна-диалоги."""
        from Xlib import error
        found = self.root.get_full_property(self.a("_NET_CLIENT_LIST"), 0)
        for i in found.value if found else ():
            try:
                w = self.d.create_resource_object("window", i)
                names, kind = w.get_wm_class(), w.get_full_property(self.a("_NET_WM_WINDOW_TYPE"), 0)
            except error.XError:        # окно успели закрыть
                continue
            if names and names[1].lower() == "thunar" and kind and self.a("_NET_WM_WINDOW_TYPE_DIALOG") in kind.value:
                return True
        return False

    def follow(self):
        """Опрашивать, пока есть диалог или пока идёт сама операция: окно могли закрыть, а копирование продолжается."""
        reader = None
        try:
            reader = self.reader = Reader(self.session)
            while True:
                part = reader.read()
                if part is None or part >= 0:
                    self.show(part)
                if part is None and not self.dialogs():
                    break
                time.sleep(STEP)
        except GLib.Error as e:
            print("avix-widgets: ход копирования не прочитан:", e.message, file=sys.stderr, flush=True)
        finally:
            self.reader = None
            self.show(None)
            if reader:
                reader.close()


if __name__ == "__main__":      # отдельный запуск для проверки
    DockProgress()
    GLib.MainLoop().run()
