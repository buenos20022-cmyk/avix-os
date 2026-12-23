"""Ход копирования на значке «Файлы» в доке: виден, даже если окно копирования закрыто другими окнами.

Просьба владельца, 23.12.2026 (так делает панель задач Windows). Plank умеет рисовать ход на значке по сигналу
com.canonical.Unity.LauncherEntry, но Thunar такого не посылает. Готовую долю (сразу по всем файлам) берём из полоски
в окне Thunar «Действия над файлами» через шину специальных возможностей AT-SPI: рисунок экрана и сами файлы не читаются.
Пока таких окон нет, поток спит в ожидании событий X и ничего не опрашивает.
"""
import sys
import threading
import time

from gi.repository import Gio, GLib

APP = "application://thunar.desktop"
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
        self.bars, self.looked = {}, 0.0

    def call(self, where, face, method, args=None):
        return self.bus.call_sync(*where, face, method, args, None, 0, 1000, None).unpack()

    def get(self, where, face, name):
        return self.call(where, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (SPI + face, name)))[0]

    def children(self, where):
        return self.call(where, SPI + "Accessible", "GetChildren")[0]

    def look(self, where, depth=0):
        for child in self.children(where):
            if self.call(child, SPI + "Accessible", "GetRole")[0] == BAR:
                self.bars.setdefault(child, 0)
            elif depth < 12:
                self.look(child, depth + 1)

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
        self.shown, self.sent = None, 0.0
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
            reader = Reader(self.session)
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
            self.show(None)
            if reader:
                reader.close()


if __name__ == "__main__":      # отдельный запуск для проверки
    DockProgress()
    GLib.MainLoop().run()
