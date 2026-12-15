#!/usr/bin/env python3
"""Часы с календарём на рабочем столе AVIX OS.

Прозрачное окно поверх обоев (под всеми окнами): крупное время, дата и календарь на месяц,
всё выровнено по центру. Виджет можно перетащить мышью; место запоминается.
Правая кнопка мыши — меню: закрепить на месте, показать/скрыть календарь,
вернуть на место по умолчанию, убрать часы с рабочего стола.
Настройки: ~/.config/avix/clock.json. Убрать насовсем: файл ~/.config/avix/no-clock.

Сделано на GTK 3 (как окно облегчённого режима): лёгкое, без лишних библиотек.
"""
import calendar
import datetime
import json
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
              "сентября", "октября", "ноября", "декабря"]
MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август",
          "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]

CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "avix")
CONF = os.path.join(CONF_DIR, "clock.json")
NOCLOCK = os.path.join(CONF_DIR, "no-clock")
# fx, fy — место часов в долях свободного места рабочей области (0 — левый/верхний край,
# 1 — правый/нижний). Так часы остаются на том же месте экрана при любом разрешении.
DEFAULT = {"fx": None, "fy": None, "locked": False, "calendar": True}
# место по умолчанию: от левого верхнего угла рабочей области
DEFAULT_OFFSET = (220, 60)  # правее значков рабочего стола

CSS = b"""
window, .avix-clock { background-color: transparent; }
.avix-clock label { color: #FFFFFF; text-shadow: 0 1px 3px rgba(10, 20, 64, 0.85); }
.avix-clock .time { font-family: "Noto Sans"; font-weight: 300; font-size: 72px; }
.avix-clock .date { font-family: "Noto Sans"; font-size: 19px; }
.avix-clock .month { font-family: "Noto Sans"; font-weight: bold; font-size: 15px; margin-top: 14px; }
.avix-clock .head { font-family: "Noto Sans"; font-size: 12px; color: #A9C4FF; }
.avix-clock .day { font-family: "Noto Sans"; font-size: 13px; min-width: 30px; min-height: 24px; }
.avix-clock .weekend { color: #A9C4FF; }
.avix-clock .today { color: #0A1440; background-color: #5CE1FF; border-radius: 12px;
                     text-shadow: none; font-weight: bold; }
"""


def load_conf():
    conf = dict(DEFAULT)
    try:
        with open(CONF, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            conf.update({k: data[k] for k in DEFAULT if k in data})
    except (OSError, ValueError):
        pass
    return conf


def save_conf(conf):
    try:
        os.makedirs(CONF_DIR, exist_ok=True)
        tmp = CONF + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False)
        os.replace(tmp, CONF)
    except OSError:
        pass


def label(text, *classes):
    lab = Gtk.Label(label=text)
    lab.set_justify(Gtk.Justification.CENTER)
    lab.set_halign(Gtk.Align.CENTER)
    for c in classes:
        lab.get_style_context().add_class(c)
    return lab


class Clock(Gtk.Window):
    def __init__(self):
        super().__init__(title="avix-clock")
        self.conf = load_conf()
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_below(True)
        self.set_accept_focus(False)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)
        self.set_app_paintable(True)
        self.get_style_context().add_class("avix-clock")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_margin_top(6)
        box.set_margin_bottom(10)
        box.get_style_context().add_class("avix-clock")
        self.time_l = label("", "time")
        self.date_l = label("", "date")
        self.cal = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.cal.set_halign(Gtk.Align.CENTER)
        self.cal.get_style_context().add_class("avix-clock")
        box.pack_start(self.time_l, False, False, 0)
        box.pack_start(self.date_l, False, False, 0)
        box.pack_start(self.cal, False, False, 0)
        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add(box)
        events.connect("button-press-event", self.on_press)
        self.add(events)

        self.connect("draw", self.on_draw)
        self.connect("configure-event", self.on_configure)
        self.connect("destroy", Gtk.main_quit)
        self.save_id = 0
        self.place_id = 0
        self.user_moved = False
        self.shown_day = None
        self.tick()
        self.show_all()
        self.cal.set_visible(bool(self.conf["calendar"]))
        self.place()
        # сменилось разрешение или монитор: ставим часы заново (рабочая область
        # обновляется чуть позже самого экрана, поэтому с небольшой задержкой)
        screen.connect("size-changed", self.on_screen_changed)
        screen.connect("monitors-changed", self.on_screen_changed)

    # --- внешний вид -------------------------------------------------------
    def on_draw(self, _w, cr):
        # прозрачный фон окна: рисуем только надписи
        cr.set_source_rgba(0, 0, 0, 0)
        cr.set_operator(0)  # cairo.OPERATOR_CLEAR
        cr.paint()
        cr.set_operator(2)  # cairo.OPERATOR_OVER
        return False

    def build_calendar(self, today):
        for child in self.cal.get_children():
            self.cal.remove(child)
        self.cal.pack_start(label(f"{MONTHS[today.month - 1]} {today.year}", "month"), False, False, 6)
        grid = Gtk.Grid(column_spacing=2, row_spacing=2, column_homogeneous=True)
        grid.set_halign(Gtk.Align.CENTER)
        for i, name in enumerate(SHORT):
            grid.attach(label(name, "head", "day"), i, 0, 1, 1)
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(today.year, today.month)
        for r, week in enumerate(weeks, start=1):
            for i, d in enumerate(week):
                if not d:
                    continue
                classes = ["day"]
                if d == today.day:
                    classes.append("today")
                elif i >= 5:
                    classes.append("weekend")
                grid.attach(label(str(d), *classes), i, r, 1, 1)
        self.cal.pack_start(grid, False, False, 0)
        self.cal.show_all()

    def tick(self):
        now = datetime.datetime.now()
        self.time_l.set_text(now.strftime("%H:%M"))
        today = now.date()
        if today != self.shown_day:
            self.shown_day = today
            self.date_l.set_text(f"{DAYS[today.weekday()]}, {today.day} {MONTHS_GEN[today.month - 1]}")
            self.build_calendar(today)
        # следующий запуск — ровно в начале следующей минуты
        GLib.timeout_add((60 - now.second) * 1000 - now.microsecond // 1000 + 50, self.tick)
        return False

    # --- место на экране ---------------------------------------------------
    def workarea(self):
        display = Gdk.Display.get_default()
        mon = display.get_primary_monitor() or display.get_monitor(0)
        return mon.get_workarea()

    def place(self):
        self.place_id = 0
        area = self.workarea()
        w, h = self.get_size()
        free_w, free_h = max(0, area.width - w), max(0, area.height - h)
        fx, fy = self.conf.get("fx"), self.conf.get("fy")
        if isinstance(fx, (int, float)) and isinstance(fy, (int, float)):
            x = area.x + round(min(max(fx, 0.0), 1.0) * free_w)
            y = area.y + round(min(max(fy, 0.0), 1.0) * free_h)
        else:
            x = area.x + min(DEFAULT_OFFSET[0], free_w)
            y = area.y + min(DEFAULT_OFFSET[1], free_h)
        self.move(x, y)
        return False

    def on_screen_changed(self, *_args):
        if self.place_id:
            GLib.source_remove(self.place_id)
        self.place_id = GLib.timeout_add(700, self.place)

    def on_configure(self, _w, _event):
        # запоминаем место только после того, как часы двигал сам человек:
        # перестановки при смене разрешения не должны портить сохранённое место
        if not self.user_moved:
            return False
        if self.save_id:
            GLib.source_remove(self.save_id)
        self.save_id = GLib.timeout_add(600, self.remember_place)
        return False

    def remember_place(self):
        self.save_id = 0
        self.user_moved = False
        area = self.workarea()
        w, h = self.get_size()
        x, y = self.get_position()
        free_w, free_h = max(1, area.width - w), max(1, area.height - h)
        self.conf["fx"] = round(min(max((x - area.x) / free_w, 0.0), 1.0), 4)
        self.conf["fy"] = round(min(max((y - area.y) / free_h, 0.0), 1.0), 4)
        save_conf(self.conf)
        return False

    # --- мышь и меню -------------------------------------------------------
    def on_press(self, _w, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        if event.button == 1 and not self.conf["locked"]:
            self.user_moved = True
            self.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
            return True
        if event.button == 3:
            self.menu().popup_at_pointer(event)
            return True
        return False

    def menu(self):
        m = Gtk.Menu()
        lock = Gtk.CheckMenuItem(label="Закрепить на месте")
        lock.set_active(bool(self.conf["locked"]))
        lock.connect("toggled", self.on_lock)
        cal = Gtk.CheckMenuItem(label="Показывать календарь")
        cal.set_active(bool(self.conf["calendar"]))
        cal.connect("toggled", self.on_calendar)
        reset = Gtk.MenuItem(label="Вернуть на место по умолчанию")
        reset.connect("activate", self.on_reset)
        hide = Gtk.MenuItem(label="Убрать часы с рабочего стола")
        hide.connect("activate", self.on_hide)
        for item in (lock, cal, Gtk.SeparatorMenuItem(), reset, hide):
            m.append(item)
        m.show_all()
        self.keep_menu = m  # иначе меню может исчезнуть раньше времени
        return m

    def on_lock(self, item):
        self.conf["locked"] = item.get_active()
        save_conf(self.conf)

    def on_calendar(self, item):
        self.conf["calendar"] = item.get_active()
        self.cal.set_visible(self.conf["calendar"])
        self.resize(1, 1)
        save_conf(self.conf)

    def on_reset(self, _item):
        self.conf["fx"] = self.conf["fy"] = None
        self.place()
        save_conf(self.conf)

    def on_hide(self, _item):
        try:
            os.makedirs(CONF_DIR, exist_ok=True)
            open(NOCLOCK, "a").close()
        except OSError:
            pass
        Gtk.main_quit()


def main():
    if os.path.exists(NOCLOCK):
        return 0
    GLib.set_prgname("avix-clock")  # класс окна для оконного менеджера
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    Clock()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
