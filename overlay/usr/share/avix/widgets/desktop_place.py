"""Рабочий стол и виджеты: новые значки не прячутся под виджеты, а Ctrl+V после окна Thunar работает.

Место новому значку выбирает сам xfdesktop (наш пакет, extras/xfdesktop): первая свободная клетка слева сверху,
которую не закрывает виджет (владелец, 19.12.2026: «так понятнее будет»). Отсюда он узнаёт, где стоят виджеты:
свойство корневого окна _AVIX_WIDGET_AREAS, CARDINAL[4*n], точки экрана: x, y, ширина, высота.
Раньше файл переносили к последнему щелчку мыши, и значок прыгал из угла в середину стола.
"""
import os
import struct
import threading
import time

from gi.repository import GLib


class Placer:
    def __init__(self, covers, scale):
        self.covers, self.scale = covers, scale     # covers() — где сейчас стоят виджеты
        self.sent = None
        self.rescue()
        try:
            from Xlib import X, Xatom, display
            self.x, self.cardinal, self.replace = display.Display(), Xatom.CARDINAL, X.PropModeReplace
            self.root, self.atom = self.x.screen().root, self.x.intern_atom("_AVIX_WIDGET_AREAS")
        except Exception as e:      # без этого виджеты работают как обычно
            print("avix-widgets: рабочий стол не знает, где виджеты:", e, flush=True)
            return
        self.tell()
        GLib.timeout_add(1000, self.tell)
        threading.Thread(target=self.listen, daemon=True).start()

    def tell(self):
        """Сообщить столу, где виджеты, если они изменились."""
        k = self.scale()
        areas = [max(0, round(v * k)) for r in self.covers() for v in r]
        if areas != self.sent:
            try:
                self.root.change_property(self.atom, self.cardinal, 32, areas, self.replace)
                self.x.flush()
                self.sent = areas
            except Exception as e:
                print("avix-widgets: рабочий стол не знает, где виджеты:", e, flush=True)
                return False
        return True

    @staticmethod
    def rescue():
        """Файл, застрявший при переносе в прежней версии, — вернуть на стол."""
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP) or ""
        hold = os.path.join(GLib.get_user_data_dir(), "avix", "desktop-move")
        try:
            for name in os.listdir(hold) if os.path.isdir(folder) else []:
                path, n = os.path.join(folder, name), 2
                while os.path.lexists(path):
                    path, n = os.path.join(folder, f"{n} {name}"), n + 1
                os.rename(os.path.join(hold, name), path)
        except OSError:
            pass

    # --- щелчок по столу должен вернуть ему клавиатуру
    def listen(self):
        try:
            from Xlib import display
            from Xlib.ext import xinput
            d = display.Display()
            root = d.screen().root
            root.xinput_select_events([(xinput.AllMasterDevices, xinput.RawButtonReleaseMask)])
            d.sync()
            while True:
                e = d.next_event()
                if e.type != d.extension_event.GenericEvent or e.evtype != xinput.RawButtonRelease:
                    continue
                # python-xlib это событие не разбирает: устройство, время, номер кнопки
                if struct.unpack_from("=HII", e.data)[2] != 1:
                    continue
                try:
                    p = root.query_pointer()
                    if self.is_desktop(d, p.child):
                        self.focus(d, p.child)
                except Exception:       # окно успели закрыть
                    continue
        except Exception as e:
            print("avix-widgets: щелчки по столу не отслеживаются:", e, flush=True)

    @staticmethod
    def is_desktop(d, w):
        for _ in range(4):      # окно стола лежит внутри рамки xfwm4
            if not w:
                return False
            names = w.get_wm_class()
            if names:
                if "xfdesktop" not in [n.lower() for n in names]:
                    return False
                kind = w.get_full_property(d.intern_atom("_NET_WM_WINDOW_TYPE"), 0)
                return bool(kind) and d.intern_atom("_NET_WM_WINDOW_TYPE_DESKTOP") in kind.value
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
