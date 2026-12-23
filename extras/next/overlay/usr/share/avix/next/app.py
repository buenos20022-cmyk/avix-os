#!/usr/bin/python3
"""AVIX NEXT: лёгкий видеоредактор (GTK 3 + ffmpeg)."""
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import media  # noqa: E402
import render  # noqa: E402
from model import ASPECTS, CLIP, SOUND, TITLE, Project, make, projects  # noqa: E402
from player import Playback  # noqa: E402
from timeline import TARGET, Timeline, clock  # noqa: E402

APP_ID, PRG = "ru.avix.Next", "avix-next"
CSS = b"""
window, dialog, .base { background: #1a1a1e; color: #ededf2; }
label { color: #ededf2; }
.dim, .dim label { color: #9a9aa5; }
.head { font-weight: bold; font-size: 90%; color: #9a9aa5; }
.bar { background: #232328; }
.side { background: #202025; }
button.tight { padding: 4px 2px; }
.tabs button { padding: 4px 5px; } .tabs label { font-size: 88%; }
button { background: #2e2e35; color: #ededf2; border: 1px solid #3a3a43; border-radius: 8px; box-shadow: none; text-shadow: none;
         padding: 4px 9px; min-height: 22px; }
button:hover { background: #3a3a44; }
button:active, button:checked { background: #4b3f78; border-color: #7f62d8; }
button:disabled { background: #26262b; border-color: #2c2c32; }
button:disabled label { color: #696972; } button:disabled image { opacity: 0.3; }
button.flat { background: transparent; border-color: transparent; }
button.flat:hover { background: #34343c; }
button.flat:checked { background: #4b3f78; }
button.main { background-image: linear-gradient(100deg, #8a4dff, #ff7a3d); border: none; padding: 5px 14px; }
button.main label { color: #fff; font-weight: bold; }
button.main:hover { background-image: linear-gradient(100deg, #9a63ff, #ff8d57); }
button.main:disabled { background-image: none; background: #2a2a30; }
button.play { border-radius: 99px; padding: 6px 12px; background: #ededf2; border: none; }
button.play:hover { background: #fff; }
entry, textview, textview text, spinbutton { background: #2a2a30; color: #ededf2; border-color: #3a3a43; box-shadow: none; }
entry, textview { border-radius: 7px; } textview { padding: 6px; border: 1px solid #3a3a43; }
combobox button { padding: 2px 8px; }
scale trough { background: #3a3a43; border: none; min-height: 4px; border-radius: 4px; }
scale highlight { background: #9b6dff; border: none; border-radius: 4px; }
scale slider { background: #f2f2f5; border: none; box-shadow: none; min-width: 14px; min-height: 14px; border-radius: 99px; }
flowboxchild { padding: 3px; border-radius: 9px; } flowboxchild:selected { background: #3b3357; }
flowboxchild:hover { background: #2d2d34; }
scrolledwindow, viewport, flowbox, stack { background: transparent; border: none; }
scrollbar { background: #1a1a1e; border: none; } scrollbar slider { background: #4a4a54; min-width: 6px; min-height: 6px; border: 3px solid transparent; }
separator { background: #2e2e35; }
progressbar trough { background: #2e2e35; border: none; min-height: 8px; border-radius: 8px; }
progressbar progress { background-image: linear-gradient(90deg, #8a4dff, #ff7a3d); border: none; min-height: 8px; border-radius: 8px; }
menu, .menu, popover, popover.background { background: #2a2a30; color: #ededf2; border: 1px solid #3a3a43; }
menuitem:hover { background: #4b3f78; } menuitem:disabled label { color: #696972; }
.note { background: #3b3357; border-radius: 8px; padding: 7px 12px; }
"""
_icons = {}


def icon(name, size=18, color=None):
    key = name, size, color
    if key not in _icons:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(f"{HERE}/icons/{name}.png", size, size)
        if color is not None:  # белый значок → другой оттенок
            pb = pb.copy()
            pb.saturate_and_pixelate(pb, 0, False)
            data = bytearray(pb.get_pixels())
            for i in range(0, len(data), 4):
                data[i:i + 3] = color
            pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, True, 8, size, size, pb.get_rowstride())
        _icons[key] = pb
    return _icons[key]


def css(w, *names):
    for n in names:
        w.get_style_context().add_class(n)
    return w


def button(name=None, tip=None, handler=None, text=None, size=18, toggle=False, cls=()):
    b = (Gtk.ToggleButton if toggle else Gtk.Button)(can_focus=False, tooltip_text=tip)
    box = Gtk.Box(spacing=7, halign=Gtk.Align.CENTER)
    if name:
        b.image = Gtk.Image.new_from_pixbuf(icon(name, size))
        box.add(b.image)
    if text:
        b.label = Gtk.Label(label=text)
        box.add(b.label)
    b.add(box)
    if handler:
        b.connect("toggled" if toggle else "clicked", lambda w: handler())
    return css(b, *cls)


def label(text, *classes, **kw):
    return css(Gtk.Label(label=text, xalign=kw.pop("xalign", 0), **kw), *classes)


def scrolled(child, **kw):
    s = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, **kw)
    s.add(child)
    return s


def later(work, done, failed=lambda e: None):
    """work — в фоновом потоке, done и failed — в потоке окна."""
    def job():
        try:
            result = work()
        except Exception as e:
            GLib.idle_add(lambda error=e: failed(error) and False)
        else:
            GLib.idle_add(lambda: done(result) and False)
    media.pool.submit(job)


def picture(surface, cr, w, h):
    k = min(w / surface.get_width(), h / surface.get_height())
    if abs(k - 1) < 0.01:
        k = 1
    cr.translate(round((w - surface.get_width() * k) / 2), round((h - surface.get_height() * k) / 2))
    cr.scale(k, k)
    cr.set_source_surface(surface, 0, 0)
    cr.paint()


class Tile(Gtk.EventBox):
    """Карточка в левой панели: картинка, подпись, перетаскивание и нажатие."""

    def __init__(self, text, payload, clicked, draw, w=98, h=60, loop=0):
        super().__init__(tooltip_text=None)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.area = Gtk.DrawingArea(width_request=w, height_request=h)
        self.area.connect("draw", self._draw)
        self.paint, self.clicked = draw, clicked
        box.add(self.area)
        box.add(label(text, xalign=0.5, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=10, width_chars=8))
        self.add(box)
        self.connect("button-release-event", self._release)
        self.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [Gtk.TargetEntry.new(TARGET, Gtk.TargetFlags.SAME_APP, 0)], Gdk.DragAction.COPY)
        self.connect("drag-data-get", lambda w, c, d, *a: d.set(d.get_target(), 8, json.dumps(payload).encode()))
        self.connect("drag-begin", self._begin)
        self.dragged, self.now = False, None
        if loop:  # образец оживает под мышью
            self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            self.connect("enter-notify-event", lambda *a: self._animate(loop))
            self.connect("leave-notify-event", lambda *a: setattr(self, "now", None) or self.area.queue_draw())

    def _animate(self, loop):
        if self.now is not None:
            return
        began, self.now = time.monotonic(), 0.0

        def step():
            if self.now is None or not self.get_mapped():
                self.now = None
                return False
            self.now = (time.monotonic() - began) % (loop + 0.4)
            self.area.queue_draw()
            return True
        GLib.timeout_add(50, step)

    def _begin(self, w, context):
        self.dragged = True
        a = self.area.get_allocation()
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, a.width, a.height)
        self._draw(self.area, cairo.Context(s))
        Gtk.drag_set_icon_surface(context, s)

    def _release(self, w, e):
        if e.button == 1 and not self.dragged:
            self.clicked()
        self.dragged = False

    def _draw(self, area, cr):
        from timeline import rounded
        w, h = area.get_allocated_width(), area.get_allocated_height()
        rounded(cr, 0, 0, w, h, 7)
        cr.clip()
        cr.set_source_rgb(0.08, 0.08, 0.1)
        cr.paint()
        self.paint(cr, w, h) if self.now is None else self.paint(cr, w, h, now=self.now)


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AVIX NEXT", icon_name=PRG)
        self.set_default_size(1240, 690)
        self.project = Project()
        self.selected, self.head, self.play, self.surface = None, 0, None, None
        self.still_job, self.still_busy, self.save_timer, self.edit_timer = None, False, 0, 0
        self.volume, self.full, self.exporting, self.loading = 1.0, False, None, set()
        self.tiles = {}
        self.light_busy, self.light_real, self.light_done = False, False, set()
        css(self, "base")

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.top = self._top()
        root.pack_start(self.top, False, False, 0)
        middle = Gtk.Box()
        self.left = self._left()
        middle.pack_start(self.left, False, False, 0)
        view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.screen = Gtk.DrawingArea(can_focus=True)
        self.screen.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
        self.screen.connect("draw", self._draw_screen)
        self.screen.connect("size-allocate", self._screen_sized)
        self.screen.connect("button-press-event", self._screen_press)
        self.screen.connect("motion-notify-event", self._screen_move)
        self.screen.connect("button-release-event", self._screen_release)
        self.grab = None
        view.pack_start(self.screen, True, True, 0)
        view.pack_start(self._transport(), False, False, 0)
        middle.pack_start(view, True, True, 0)
        self.right = css(Gtk.Box(width_request=264, hexpand=False, hexpand_set=True), "side")
        middle.pack_start(self.right, False, False, 0)
        root.pack_start(middle, True, True, 0)
        self.tools = self._tools()
        root.pack_start(self.tools, False, False, 0)
        self.line = Timeline(SimpleNamespace(seek=self.seek, select=self.select, changed=self.changed, drop=self.drop, menu=self.menu,
                                             zoomed=self._zoomed), icon)
        self.line.set_size_request(-1, 216)
        root.pack_start(self.line, False, False, 0)
        overlay = Gtk.Overlay()
        overlay.add(root)
        self.note = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.NONE, halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=52)
        self.note.add(css(Gtk.Label(wrap=True, max_width_chars=70), "note"))
        overlay.add_overlay(self.note)
        self.add(overlay)
        self.connect("key-press-event", self._key)
        self.connect("delete-event", self._close)
        self.open_project(self.project)
        self.show_all()
        self.set_focus(self.screen)

    # --- панели ---
    def _top(self):
        bar = css(Gtk.Box(spacing=6, border_width=6), "bar")
        self.projects_button = button("folder", "Проекты", self._projects_menu, "Проекты")
        bar.pack_start(self.projects_button, False, False, 0)
        self.name = Gtk.Entry(width_chars=22, tooltip_text="Название фильма. Проект сохраняется сам")
        self.name.connect("changed", self._renamed)
        self.name.connect("activate", lambda e: self.set_focus(self.screen))
        bar.pack_start(self.name, False, False, 6)
        self.b_undo = button("undo", "Отменить (Ctrl+Z)", lambda: self.step("undo"), cls=("flat",))
        self.b_redo = button("redo", "Вернуть (Ctrl+Shift+Z)", lambda: self.step("redo"), cls=("flat",))
        bar.pack_start(self.b_undo, False, False, 0)
        bar.pack_start(self.b_redo, False, False, 0)
        self.b_export = button("export", "Сохранить готовый фильм (Ctrl+E)", self.export_dialog, "Экспорт", cls=("main",))
        bar.pack_end(self.b_export, False, False, 0)
        self.b_job = button(None, "Показать ход экспорта", lambda: self.exporting and self.exporting.present(), " ")
        self.b_job.show_all()
        self.b_job.hide()
        self.b_job.set_no_show_all(True)
        bar.pack_end(self.b_job, False, False, 0)
        return bar

    def _left(self):
        box = css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=352, hexpand=False, hexpand_set=True), "side")
        tabs = css(Gtk.Box(spacing=1, border_width=5), "tabs")
        self.stack = Gtk.Stack()
        first = None
        for id, name, text, page in (("media", "media", "Медиа", self._page_media("media")), ("sound", "music", "Звук", self._page_media("sound")),
                                     ("titles", "title", "Титры", self._page_titles()), ("trans", "transition", "Переходы", self._page_transitions()),
                                     ("color", "background", "Фоны", self._page_colors())):
            b = Gtk.RadioButton.new_from_widget(first)
            first = first or b
            b.set_mode(False)
            b.set_can_focus(False)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            inner.add(Gtk.Image.new_from_pixbuf(icon(name, 20)))
            inner.add(Gtk.Label(label=text))
            b.add(inner)
            css(b, "flat").connect("toggled", lambda w, i=id: w.get_active() and self.stack.set_visible_child_name(i))
            tabs.pack_start(b, True, True, 0)
            self.stack.add_named(page, id)
        box.pack_start(tabs, False, False, 0)
        box.pack_start(self.stack, True, True, 0)
        return box

    @staticmethod
    def _flow():
        return Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=3, max_children_per_line=3,
                           valign=Gtk.Align.START, border_width=4)

    def _page_media(self, kind):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        flow = self._flow()
        setattr(self, "flow_" + kind, flow)

        def order(child):
            media_list, path = self.project.data["media"], child.get_child().path
            return media_list.index(path) if path in media_list else 0
        flow.set_sort_func(lambda a, b: order(a) - order(b))
        add = button("plus", None, lambda: self.import_dialog(kind == "sound"), "Добавить музыку" if kind == "sound" else "Добавить видео и фото")
        add.set_margin_start(8), add.set_margin_end(8)
        box.pack_start(add, False, False, 0)
        hint = label("Нажмите на карточку, чтобы поставить её в фильм, или перетащите на ленту. Файлы можно бросать сюда из папки.",
                     "dim", wrap=True, margin=10, max_width_chars=34, width_chars=30)
        setattr(self, "hint_" + kind, hint)
        box.pack_start(hint, False, False, 0)
        box.pack_start(scrolled(flow), True, True, 0)
        box.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 1)], Gdk.DragAction.COPY)
        box.connect("drag-data-received", lambda w, c, x, y, data, *a: self.add_files(self._paths(data.get_uris())))
        return box

    def _page_titles(self):
        flow = self._flow()
        small = {"lower": 3.4, "sub": 3.4, "box": 3.2, "type": 3.4, "credits": 3.0, "ticker": 3.6, "bold": 1.6, "outline": 1.7, "spread": 3.2,
                 "slide": 1.9, "gradient": 2.0, "glitch": 2.0}
        words = {"lower": "Имя", "words": "Раз два", "spread": "Текст", "ticker": "Новости дня", "credits": "Имя\nИмя"}
        moment = {"focus": 0.45, "words": 0.55, "wave": 0.55, "reveal": 0.55, "glitch": 0.32, "type": 0.35, "line": 1.2}
        for style, name in render.STYLES.items():
            sample = {**TITLE, "text": words.get(style, "Текст"), "style": style, "size": small.get(style, 2.3), "dur": 2.4,
                      "color": "#7df9ff" if style == "neon" else "#ffffff"}

            def paint(cr, w, h, t=sample, at=moment.get(style, 1.2), now=None):
                g = cairo.LinearGradient(0, 0, w, h)
                g.add_color_stop_rgb(0, 0.27, 0.2, 0.45)
                g.add_color_stop_rgb(1, 0.13, 0.13, 0.2)
                cr.set_source(g)
                cr.paint()
                render.draw_title(cr, t, w, h, at if now is None else now)
            flow.add(Tile(name, {"title": style}, lambda s=style: self.add_title(s), paint, loop=2.4))
        return self._page(flow, "Наведите мышь, чтобы увидеть титр в движении. Встанет там, где указатель на ленте.")

    def _page_transitions(self):
        flow = self._flow()
        flow.add(Tile("Без перехода", {"trans": None}, lambda: self.set_transition(None), lambda cr, w, h: None))
        demo = Project({"clips": [make(CLIP, kind="color", colors=["#7c4dff", "#4a2fb8"], end=2.0, trans={"kind": "fade", "dur": 1.0}),
                                  make(CLIP, kind="color", colors=["#ff9a3d", "#ff5b4a"], end=2.0)]})
        for kind, name in render.TRANSITIONS.items():
            demo.clips[0]["trans"]["kind"] = kind
            shot = render.still(demo, 52 if kind == "black" else 38 if kind == "white" else 43, 104, 62)

            def paint(cr, w, h, s=shot):
                cr.scale(w / s.get_width(), h / s.get_height())
                cr.set_source_surface(s, 0, 0)
                cr.paint()
            flow.add(Tile(name, {"trans": kind}, lambda k=kind: self.set_transition(k), paint))
        page = self._page(flow, "Переход встанет на выбранный или ближайший к указателю стык.")
        everywhere = button("transition", None, self.transitions_everywhere, "Растворение на все стыки")
        everywhere.set_margin_start(8), everywhere.set_margin_end(8), everywhere.set_margin_bottom(8)
        page.pack_end(everywhere, False, False, 0)
        return page

    def _page_colors(self):
        flow = self._flow()
        for name, a, b in (("Чёрный", "#000000", "#000000"), ("Белый", "#ffffff", "#ffffff"), ("Графит", "#3a3d46", "#15161a"),
                           ("Закат", "#ff9a3d", "#c2255c"), ("NEXT", "#8a4dff", "#ff7a3d"), ("Море", "#2bc0e4", "#1b3a8a"),
                           ("Лес", "#56ab2f", "#123524"), ("Ночь", "#1e2a5a", "#05060f"), ("Роза", "#f7a1c4", "#8e3b7d"),
                           ("Зелёный", "#00b140", "#00b140"), ("Песок", "#f3e2c0", "#c79a5b"), ("Лёд", "#e6f4ff", "#8fb8de")):
            def paint(cr, w, h, colors=(a, b)):
                g = cairo.LinearGradient(0, 0, w * 0.6, h)
                for i, c in enumerate(colors):
                    g.add_color_stop_rgb(i, *render._hex(c))
                cr.set_source(g)
                cr.paint()
            flow.add(Tile(name, {"color": [a, b]}, lambda c=(a, b): self.add_color(list(c)), paint))
        return self._page(flow, "Фон для заставки: добавьте поверх него титр.")

    @staticmethod
    def _page(flow, hint):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(label(hint, "dim", wrap=True, margin=10, margin_top=2, max_width_chars=34, width_chars=30), False, False, 0)
        box.pack_start(scrolled(flow), True, True, 0)
        return box

    def _transport(self):
        self.bar = bar = css(Gtk.Box(spacing=6, border_width=6), "base")
        self.time = label("0:00,0 / 0:00", "dim", width_chars=15)
        bar.pack_start(self.time, False, False, 6)
        self.b_play = button("play", "Смотреть (пробел)", self.toggle, cls=("play",))
        self.b_play.image.set_from_pixbuf(icon("play", 18, (26, 26, 30)))
        bar.set_center_widget(self.b_play)
        bar.pack_end(button("fullscreen", "Во весь экран (F)", self.toggle_full, cls=("flat",)), False, False, 0)
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.05)
        s.set_draw_value(False), s.set_value(1), s.set_size_request(80, -1), s.set_can_focus(False)
        s.set_tooltip_text("Громкость просмотра. На готовый фильм не влияет")
        s.connect("value-changed", self._volume)
        bar.pack_end(s, False, False, 0)
        bar.pack_end(Gtk.Image.new_from_pixbuf(icon("sound", 16)), False, False, 0)
        return bar

    def _volume(self, s):
        self.volume = s.get_value() ** 2
        if self.play:
            self.play.volume = self.volume

    def _tools(self):
        bar = css(Gtk.Box(spacing=6, border_width=5), "bar")
        self.b_split = button("split", "Разрезать под указателем (S)", self.split, "Разрезать")
        self.b_copy = button("duplicate", "Дублировать (Ctrl+D)", self.duplicate, "Дублировать")
        self.b_delete = button("trash", "Убрать из фильма (Delete)", self.delete, "Удалить")
        for b in (self.b_split, self.b_copy, self.b_delete):
            bar.pack_start(b, False, False, 0)
        self.light_note = label("", "dim", margin_start=10)
        bar.pack_start(self.light_note, False, False, 0)
        self.zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.01)
        self.zoom.set_draw_value(False), self.zoom.set_size_request(130, -1), self.zoom.set_can_focus(False)
        self.zoom.set_tooltip_text("Масштаб ленты (Ctrl и колесо)")
        self.zoom_lock = False
        self.zoom.connect("value-changed", lambda s: self.zoom_lock or self.line.set_zoom(1.5 * (400 / 1.5) ** s.get_value()))
        bar.pack_end(button(None, "Показать весь фильм (Shift+Z)", self.fit, "Весь фильм"), False, False, 0)
        bar.pack_end(self.zoom, False, False, 0)
        bar.pack_end(label("Масштаб", "dim"), False, False, 0)
        return bar

    def fit(self):
        self.line.fit()
        self._zoomed()

    def _zoomed(self):
        import math
        self.zoom_lock = True
        self.zoom.set_value(math.log(self.line.pps / 1.5) / math.log(400 / 1.5))
        self.zoom_lock = False

    # --- сообщения ---
    def say(self, text, seconds=5):
        self.note.get_child().set_text(text)
        self.note.set_reveal_child(True)
        self.note_stamp = stamp = object()
        GLib.timeout_add_seconds(seconds, lambda: (stamp is self.note_stamp and self.note.set_reveal_child(False)) and False)

    # --- проекты ---
    def open_project(self, project):
        self.stop()
        self.project = self.line.project = project
        self.selected = self.line.selected = None
        self.head = self.line.head = 0
        self.surface = None
        self.name.handler_block_by_func(self._renamed)
        self.name.set_text(project.data["name"])
        self.name.handler_unblock_by_func(self._renamed)
        for t in self.tiles.values():
            t.get_parent().destroy()
        self.tiles = {}
        self.line.rebuild()
        for path in list(project.data["media"]):
            self._load(path)
        self.refresh()
        self._lighten()
        GLib.idle_add(lambda: self.fit() and False)

    def _projects_menu(self):
        m = Gtk.Menu()

        def item(text, f, sensitive=True):
            i = Gtk.MenuItem(label=text, sensitive=sensitive)
            i.connect("activate", lambda w: f())
            m.append(i)
        item("Новый проект", self.new_project)
        item("Удалить этот проект…", self.delete_project, bool(self.project.file))
        found = [p for p in projects() if p[0] != self.project.file][:15]
        if found:
            m.append(Gtk.SeparatorMenuItem())
        for file, name, when in found:
            item(f"{name}   —   {time.strftime('%d.%m.%Y %H:%M', time.localtime(when))}", lambda f=file: self.load_project(f))
        m.show_all()
        m.popup_at_widget(self.projects_button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def new_project(self):
        self.save()
        self.open_project(Project())

    def load_project(self, file):
        self.save()
        try:
            self.open_project(Project.load(file))
        except (OSError, ValueError) as e:
            self.say(f"Проект не открылся: {e}")

    def delete_project(self):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              text=f"Убрать проект «{self.project.data['name']}» в корзину?")
        d.format_secondary_text("Исходные видео, фото и готовые фильмы останутся на месте.")
        d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "В корзину", Gtk.ResponseType.YES)
        answer = d.run()
        d.destroy()
        if answer == Gtk.ResponseType.YES:
            try:
                Gio.File.new_for_path(str(self.project.file)).trash(None)
            except GLib.Error as e:
                return self.say(f"Не удалось убрать проект: {e.message}")
            self.open_project(Project())

    def _renamed(self, entry):
        self.project.data["name"] = entry.get_text().strip() or "Новый фильм"
        self._save_soon()

    def _save_soon(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = GLib.timeout_add(1200, self.save)

    def save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = 0
        self._finish_edit()
        d = self.project.data
        if self.project.file or d["media"] or d["clips"] or d["titles"] or d["sounds"]:
            try:
                self.project.save()
            except OSError as e:
                self.say(f"Проект не сохранился: {e.strerror}", 15)
        return False

    # --- правки ---
    def changed(self):
        """Проект изменился: перерисовать всё и сохранить."""
        self.stop()
        if self.selected and not self.project.find(self.selected.removeprefix("trans:"))[2]:
            self.selected = self.line.selected = None
        self.line.rebuild(True)
        self.head = max(0, min(self.head, self.line.total - 1))
        self.line.set_head(self.head)
        self.refresh()
        self._save_soon()
        self._lighten()

    def _lighten(self):
        """Тяжёлым видео в фильме — лёгкие копии для просмотра, по одной, в фоне."""
        if self.light_busy:
            return
        path = next((c["path"] for c in self.project.clips if c["kind"] == "video" and c["path"] not in self.light_done), None)
        waiting = len({c["path"] for c in self.project.clips if c["kind"] == "video"} - self.light_done)
        self.light_note.set_text(f"Готовлю плавный просмотр, осталось файлов: {waiting}" if path and self.light_real else "")
        if not path:
            self.light_real = False
            return
        self.light_busy = True

        def work():
            try:
                if media.heavy(media.probe(path)) and not media.light(path):
                    GLib.idle_add(note)
                    media.make_light(path)
            except Exception as e:
                print("Лёгкая копия не вышла:", e, file=sys.stderr)
            GLib.idle_add(done)

        def note():
            self.light_real = True
            self.light_note.set_text(f"Готовлю плавный просмотр, осталось файлов: {waiting}")

        def done():
            self.light_busy = False
            self.light_done.add(path)
            self._lighten()
        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        self._inspector()
        self._buttons()
        self._time()
        self.request_still()

    def _buttons(self):
        p = self.project
        self.b_undo.set_sensitive(bool(p.undos))
        self.b_redo.set_sensitive(bool(p.redos))
        self.b_export.set_sensitive(self.line.total > 0)
        self.b_play.set_sensitive(self.line.total > 0)
        item = bool(self.selected)
        self.b_copy.set_sensitive(item and not self.selected.startswith("trans:"))
        self.b_delete.set_sensitive(item)
        self.b_split.set_sensitive(self.line.total > 0)

    def step(self, what):
        self._finish_edit()
        if getattr(self.project, what)():
            self.name.handler_block_by_func(self._renamed)
            self.name.set_text(self.project.data["name"])
            self.name.handler_unblock_by_func(self._renamed)
            for path in self.project.data["media"]:
                self._load(path)
            self.changed()

    def select(self, id):
        if id != self.selected:
            self._finish_edit()
            self.selected = self.line.selected = id
            self.line.area.queue_draw()
            self._inspector()
            self._buttons()
            self.screen.queue_draw()

    def tweak(self, action, ripple=False):
        """Правка ползунком: много мелких изменений становятся одной отменой."""
        self.stop()
        self.project.begin()
        action()
        if ripple:
            self.project.ripple()
        self.line.rebuild()
        self._time()
        self.request_still()
        if self.edit_timer:
            GLib.source_remove(self.edit_timer)
        self.edit_timer = GLib.timeout_add(700, self._finish_edit)

    def _finish_edit(self):
        if self.edit_timer:
            GLib.source_remove(self.edit_timer)
            self.edit_timer = 0
            if self.project.commit():
                self._buttons()
                self._save_soon()
        return False

    def split(self):
        self._finish_edit()
        self.halt()
        new = None
        if self.selected and self.project.find(self.selected)[0] in ("titles", "sounds"):
            new = self.project.split_item(self.selected, self.head)
        else:
            new = self.project.split(self.head)
        if not new:
            return self.say("Здесь резать нечего: поставьте указатель внутрь клипа, не на его край")
        self.selected = self.line.selected = new["id"]
        self.changed()

    def delete(self):
        if not self.selected:
            return
        self._finish_edit()
        if self.selected.startswith("trans:"):
            clip = self.project.find(self.selected[6:])[2]
            self.selected = self.line.selected = None
            self.project.edit(lambda: clip.update(trans=None), ripple=True)
        else:
            self.project.remove({self.selected})
        self.changed()

    def duplicate(self):
        kind, i, item = self.project.find(self.selected or "")
        if not item:
            return
        self._finish_edit()
        copy = make(item)
        if kind != "clips":
            copy["start"] += item["dur"] if kind == "titles" else item["out"] - item["in"]
        self.project.edit(lambda: self.project.data[kind].insert(i + 1, copy), ripple=kind == "clips")
        self.selected = self.line.selected = copy["id"]
        self.changed()

    def menu(self, event):
        m = Gtk.Menu()
        kind, i, item = self.project.find((self.selected or "").removeprefix("trans:"))
        trans = (self.selected or "").startswith("trans:")

        def add(text, f, on=True):
            w = Gtk.MenuItem(label=text, sensitive=on)
            w.connect("activate", lambda x: f())
            m.append(w)
        if not trans:
            add("Разрезать под указателем", self.split)
            add("Дублировать", self.duplicate)
            if kind == "clips" and item["kind"] == "video":
                add("Отделить звук", self.detach, not item["mute"])
        add("Убрать переход" if trans else "Удалить", self.delete)
        m.show_all()
        m.popup_at_pointer(event)
        self._menu = m

    def detach(self):
        clip = self.project.find(self.selected or "")[2]
        try:
            has = clip and media.probe(clip["path"])["audio"]
        except ValueError:
            has = False
        if not has:
            return self.say("В этом клипе нет звука")
        self._finish_edit()
        self.selected = self.line.selected = self.project.detach(clip["id"])["id"]
        self.changed()

    # --- добавление ---
    @staticmethod
    def _paths(uris):
        out = []
        for uri in uris or []:
            path = unquote(urlparse(uri).path) if uri.startswith("file:") else None
            if path and os.path.isdir(path):
                out += sorted(str(f) for f in Path(path).iterdir() if f.is_file() and media.kind_of(f))
            elif path:
                out.append(path)
        return out

    def import_dialog(self, sound=False):
        d = Gtk.FileChooserNative(title="Добавить музыку" if sound else "Добавить видео и фото", transient_for=self,
                                  action=Gtk.FileChooserAction.OPEN, select_multiple=True, accept_label="Добавить", cancel_label="Отмена")
        f = Gtk.FileFilter()
        f.set_name("Звук и видео со звуком" if sound else "Видео и фото")
        for ext in (media.SOUND if sound else media.VIDEO | media.PHOTO):
            f.add_pattern("*" + ext)
            f.add_pattern("*" + ext.upper())
        d.add_filter(f)
        where = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC if sound else GLib.UserDirectory.DIRECTORY_VIDEOS)
        d.set_current_folder(getattr(self, "folder_sound" if sound else "folder_media", None) or where or str(Path.home()))
        if d.run() == Gtk.ResponseType.ACCEPT:
            setattr(self, "folder_sound" if sound else "folder_media", d.get_current_folder())
            self.add_files(d.get_filenames())
        d.destroy()

    def add_files(self, paths, place=None):
        """Файлы в медиатеку. place = (кадр, номер места) — ещё и сразу на ленту."""
        good = [os.path.abspath(p) for p in paths if media.kind_of(p) and os.path.isfile(p)]
        if len(good) < len(paths):
            self.say(f"Пропущено файлов: {len(paths) - len(good)}. Подходят видео, фото и звук")
        for path in good:
            if path not in self.project.data["media"]:
                self.project.data["media"].append(path)
            self._load(path)
        if good:
            self.stack.set_visible_child_name("sound" if all(media.kind_of(p) == "sound" for p in good) else "media")
            self._save_soon()
        if place and good:
            project = self.project

            def ready(infos):
                if project is self.project:
                    self._finish_edit()
                    self._place([p for p, i in zip(good, infos) if i], *place)

            def look():
                out = []
                for p in good:
                    try:
                        out.append(media.probe(p))
                    except ValueError:
                        out.append(None)
                return out
            later(look, ready)

    def _load(self, path):
        if path in self.tiles or path in self.loading:
            return
        self.loading.add(path)
        project = self.project

        def work():
            info = media.probe(path)
            file = media.thumb(path)
            return info, file and GdkPixbuf.Pixbuf.new_from_file(file)

        def done(result):
            self.loading.discard(path)
            if project is not self.project:
                return self._load(path) if path in self.project.data["media"] else None
            info, pb = result
            sound = info["kind"] == "sound"
            shot = pb and Gdk.cairo_surface_create_from_pixbuf(pb, 1, None)

            def paint(cr, w, h):
                if shot:
                    k = max(w / pb.get_width(), h / pb.get_height())
                    cr.save()
                    cr.translate((w - pb.get_width() * k) / 2, (h - pb.get_height() * k) / 2)
                    cr.scale(k, k)
                    cr.set_source_surface(shot, 0, 0)
                    cr.paint()
                    cr.restore()
                else:
                    g = cairo.LinearGradient(0, 0, w, h)
                    g.add_color_stop_rgb(0, 0.12, 0.47, 0.54)
                    g.add_color_stop_rgb(1, 0.07, 0.23, 0.3)
                    cr.set_source(g)
                    cr.paint()
                    Gdk.cairo_set_source_pixbuf(cr, icon("music", 26), w / 2 - 13, h / 2 - 13)
                    cr.paint()
                if info["dur"]:
                    text = clock(info["dur"])
                    cr.select_font_face("Sans")
                    cr.set_font_size(10.5)
                    tw = cr.text_extents(text).x_advance
                    cr.set_source_rgba(0, 0, 0, 0.65)
                    cr.rectangle(w - tw - 11, h - 18, tw + 8, 15)
                    cr.fill()
                    cr.set_source_rgb(1, 1, 1)
                    cr.move_to(w - tw - 7, h - 7)
                    cr.show_text(text)
            tile = Tile(os.path.basename(path), {"files": [Path(path).as_uri()]}, lambda: self._tile_clicked(path), paint)
            tile.set_tooltip_text(f"{path}\nНажмите, чтобы добавить в фильм. Правая кнопка — убрать из списка")
            tile.connect("button-press-event", lambda w, e: e.button == 3 and self._forget(path))
            tile.path = path
            self.tiles[path] = tile
            (self.flow_sound if sound else self.flow_media).add(tile)
            tile.get_parent().show_all()

        def failed(e):
            self.loading.discard(path)
            self.say(f"{os.path.basename(path)}: {e}", 8)
            if project is self.project and path in project.data["media"] and os.path.exists(path):
                project.data["media"].remove(path)
        later(work, done, failed)

    def _forget(self, path):
        used = any(c.get("path") == path for c in self.project.clips + self.project.sounds)
        if used:
            return self.say("Этот файл стоит в фильме. Сначала удалите его с ленты")
        self.project.data["media"].remove(path)
        self.tiles.pop(path).get_parent().destroy()
        self._save_soon()

    def _tile_clicked(self, path):
        self._finish_edit()
        self._place([path], self.head, len(self.project.clips))

    def _place(self, paths, frame, index):
        """Видео и фото — в клипы на место index, звук — на момент frame."""
        clips, sounds, at = [], [], frame / self.project.fps
        for path in paths:
            info = media.probe(path)
            if info["kind"] == "sound":
                length = info["dur"]
                sounds.append(make(SOUND, path=path, start=at, out=length, fade_out=min(1.0, length / 4)))
                at += length
            elif info["kind"] == "photo":
                clips.append(make(CLIP, kind="photo", path=path, end=4.0, burns=True, fit="fill" if self._alike(info) else "blur"))
            else:
                clips.append(make(CLIP, path=path, end=info["dur"], fit="fit" if self._alike(info) else "blur"))
        if not clips and not sounds:
            return
        first = not self.project.clips
        whole = first or self.line.whole()

        def work():
            if first and clips and not self.project.undos:  # фильм принимает форму первого видео
                i = media.probe(clips[0]["path"])
                self.project.data["aspect"] = min(ASPECTS, key=lambda a: abs(ASPECTS[a][0] / ASPECTS[a][1] - i["w"] / max(1, i["h"])))
                for c in clips:
                    if c["fit"] == "blur" and self._alike(media.probe(c["path"])):
                        c["fit"] = "fit"
            self.project.clips[index:index] = clips
            self.project.sounds.extend(sounds)
        self.project.edit(work, ripple=bool(clips))
        new = (clips or sounds)[0]
        self.selected = self.line.selected = new["id"]
        self.changed()
        if clips:
            place = next(p for p in self.line.places if p.clip["id"] == new["id"])
            self.seek(place.at + place.tin, True)
        if whole:
            self.fit()

    def _alike(self, info):
        """Форма картинки почти как у фильма."""
        a, b = ASPECTS[self.project.data["aspect"]]
        return abs(info["w"] / max(1, info["h"]) / (a / b) - 1) < 0.04

    def add_title(self, style, frame=None):
        self._finish_edit()
        text = {"lower": "Имя Фамилия\nкто это", "credits": "В ролях\nИмя Фамилия\n\nМузыка\nИмя Фамилия"}.get(style, "Ваш текст")
        t = make(TITLE, style=style, text=text, start=(self.head if frame is None else frame) / self.project.fps,
                 dur={"credits": 6.0, "ticker": 8.0}.get(style, 4.0), color="#7df9ff" if style == "neon" else "#ffffff")
        end = self.project.clips_end() / self.project.fps
        if end - t["start"] > 0.5:
            t["dur"] = min(t["dur"], end - t["start"])
        self.project.edit(lambda: self.project.titles.append(t))
        self.selected = self.line.selected = t["id"]
        self.changed()
        self.seek(min(round((t["start"] + t["dur"] / 2) * self.project.fps), self.line.total - 1))
        if hasattr(self, "text"):
            self.text.grab_focus()
            b = self.text.get_buffer()
            b.select_range(b.get_start_iter(), b.get_end_iter())

    def add_color(self, colors, index=None):
        self._finish_edit()
        c = make(CLIP, kind="color", colors=colors, end=3.0)
        if index is None:
            p = self.project.at(self.head)
            index = self.project.clips.index(p.clip) + 1 if p and self.head else 0 if self.project.clips and not self.head else len(self.project.clips)
        self.project.edit(lambda: self.project.clips.insert(index, c), ripple=True)
        self.selected = self.line.selected = c["id"]
        self.changed()
        self.seek(next(p.at + p.tin for p in self.line.places if p.clip is c), True)

    def _nearest_joint(self, frame):
        places = self.line.places
        return min(range(len(places) - 1), key=lambda i: abs(places[i + 1].at + places[i].tout / 2 - frame)) if len(places) > 1 else None

    def set_transition(self, kind, frame=None):
        if len(self.project.clips) < 2:
            return self.say("Для перехода нужны хотя бы два клипа")
        self._finish_edit()
        if frame is None and (self.selected or "").startswith("trans:"):
            clip = self.project.find(self.selected[6:])[2]
        else:
            clip = self.project.clips[self._nearest_joint(self.head if frame is None else frame)]
        old = clip["trans"]
        self.project.edit(lambda: clip.update(trans=kind and {"kind": kind, "dur": old["dur"] if old else 0.5 if kind == "whip" else 1.0}), ripple=True)
        self.selected = self.line.selected = "trans:" + clip["id"]
        self.changed()
        i = self.project.clips.index(clip)
        self.seek(self.line.places[i + 1].at + self.line.places[i].tout // 2, True)

    def transitions_everywhere(self):
        if len(self.project.clips) < 2:
            return self.say("Для перехода нужны хотя бы два клипа")
        self._finish_edit()

        def work():
            for c in self.project.clips[:-1]:
                c["trans"] = c["trans"] or {"kind": "fade", "dur": 1.0}
        self.project.edit(work, ripple=True)
        self.changed()

    def drop(self, what, frame, index):
        if "files" in what:
            self.add_files(self._paths(what["files"]), (frame, index))
        elif "title" in what:
            self.add_title(what["title"], frame)
        elif "color" in what:
            self.add_color(what["color"], index)
        elif "trans" in what:
            self.set_transition(what["trans"], frame)

    # --- свойства справа ---
    def _inspector(self):
        for w in self.right.get_children():
            w.destroy()
        self.__dict__.pop("text", None)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, border_width=12)
        id = self.selected or ""
        kind, i, item = self.project.find(id.removeprefix("trans:"))
        if id.startswith("trans:") and item:
            self._about_transition(box, item)
        elif kind:
            getattr(self, "_about_" + kind)(box, item)
        else:
            self._about_film(box)
        s = scrolled(box, hexpand=True)
        self.right.add(s)
        s.show_all()

    def _slider(self, box, name, low, high, value, show, action, step=0.01, ripple=False, mark=None):
        head = Gtk.Box()
        head.pack_start(label(name), True, True, 0)
        shown = label(show(value), "dim", xalign=1)
        head.pack_end(shown, False, False, 0)
        box.add(head)
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        s.set_draw_value(False), s.set_value(value)
        s.set_can_focus(False)

        def moved(w):
            v = w.get_value()
            if mark is not None and abs(v - mark) < (high - low) * 0.025:
                v = mark
            shown.set_text(show(v))
            self.tweak(lambda: action(v), ripple)
        s.connect("value-changed", moved)
        # Колесо прокручивает панель, а не меняет значение под мышью
        s.connect("scroll-event", lambda w, e: w.stop_emission_by_name("scroll-event") or False)
        box.add(s)
        return s

    def _combo(self, box, name, options, value, action):
        row = Gtk.Box(spacing=8)
        row.pack_start(label(name), True, True, 0)
        c = Gtk.ComboBoxText()
        for k, text in options.items():
            c.append(str(k), text)
        c.set_active_id(str(value))
        c.connect("changed", lambda w: action(w.get_active_id()))
        c.connect("scroll-event", lambda w, e: w.stop_emission_by_name("scroll-event") or False)
        row.pack_end(c, False, False, 0)
        box.add(row)

    def _check(self, box, name, value, action):
        row = Gtk.Box()
        row.pack_start(label(name), True, True, 0)
        s = Gtk.Switch(active=value, can_focus=False)
        s.connect("notify::active", lambda w, p: action(w.get_active()))
        row.pack_end(s, False, False, 0)
        box.add(row)

    def _change(self, item, ripple=False, **values):
        """Правка одним нажатием."""
        self._finish_edit()
        self.project.edit(lambda: self.project.find(item["id"])[2].update(values), ripple)
        self.changed()

    @staticmethod
    def _section(box, text):
        if box.get_children():
            box.add(Gtk.Separator(margin_top=5, margin_bottom=2))
        box.add(label(text.upper(), "head"))

    def _about_film(self, box):
        d = self.project.data
        self._section(box, "Фильм")
        self._combo(box, "Форма кадра", {"16:9": "16:9 обычная", "9:16": "9:16 для телефона", "1:1": "1:1 квадрат", "4:5": "4:5 лента", "4:3": "4:3"},
                    d["aspect"], lambda v: self._film(aspect=v))
        self._combo(box, "Кадров в секунду", {f: str(f) for f in sorted({24, 25, 30, 50, 60} | {d["fps"]})}, d["fps"], lambda v: self._film(fps=int(v)))
        self._section(box, "Подсказка")
        box.add(label("Нажмите на клип, титр или звук на ленте: здесь появятся его настройки.\n\nКружок между клипами — переход.\n\n"
                      "Пробел — смотреть, S — разрезать, Delete — убрать, стрелки — по кадру, Ctrl+Z — отменить.", "dim", wrap=True, max_width_chars=28))

    def _film(self, **values):
        self._finish_edit()
        second = self.head / self.project.fps
        self.project.edit(lambda: self.project.data.update(values))
        self.head = round(second * self.project.fps)
        self.changed()

    def _about_clips(self, box, c):
        real = c["kind"] != "color"
        self._section(box, {"video": "Видео", "photo": "Фото", "color": "Фон"}[c["kind"]])
        if real:
            box.add(label(os.path.basename(c["path"]), "dim", ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=28))
        if c["kind"] == "video":
            self._slider(box, "Громкость", 0, 2, c["volume"], lambda v: f"{v * 100:.0f}%", lambda v: c.update(volume=v), mark=1)
            self._check(box, "Без звука", c["mute"], lambda v: self._change(c, mute=v))
            if not c["mute"]:
                box.add(button("music", "Положить звук отдельной полосой", self.detach, "Отделить звук"))
            self._section(box, "Скорость")
            row = Gtk.Box(spacing=3, homogeneous=True)
            for v in (0.25, 0.5, 1, 1.5, 2, 4):
                b = button(None, None, None, f"{v:g}×".replace(".", ","), toggle=True, cls=("flat", "tight"))
                b.set_active(c["speed"] == v)
                b.connect("clicked", lambda w, v=v: self._change(c, True, speed=float(v)))
                row.add(b)
            box.add(row)
        else:
            self._slider(box, "Длительность", 0.5, 20, c["end"], lambda v: f"{v:.1f} с".replace(".", ","), lambda v: c.update(end=v), 0.1, True)
        if not real:
            row = Gtk.Box(spacing=8)
            for i in (0, 1):
                row.add(self._color(c["colors"][i], lambda v, i=i: c["colors"].__setitem__(i, v)))
            box.add(row)
            return
        self._section(box, "Кадр")
        self._combo(box, "Заполнение", {"fit": "Целиком", "blur": "Размытые поля", "fill": "Обрезать поля"}, c["fit"], lambda v: self._change(c, fit=v))
        row = Gtk.Box(spacing=6, homogeneous=True)
        row.add(button("rotate", "Повернуть на 90°", lambda: self._change(c, rotate=(c["rotate"] + 90) % 360), "Повернуть"))
        flip = button(None, "Отразить слева направо", None, "Отразить", toggle=True)
        flip.set_active(c["flip"])
        flip.connect("clicked", lambda w: self._change(c, flip=not c["flip"]))
        row.add(flip)
        box.add(row)
        if c["kind"] == "photo":
            self._check(box, "Плавное движение", c["burns"], lambda v: self._change(c, burns=v))
        self._section(box, "Цвет")
        self._combo(box, "Фильтр", {k: v[0] for k, v in render.LOOKS.items()}, c["look"], lambda v: self._change(c, look=v))
        percent = lambda v: f"{(v - 1) * 100:+.0f}" if abs(v - 1) > 0.004 else "0"  # noqa: E731
        self._slider(box, "Яркость", -0.4, 0.4, c["brightness"], lambda v: f"{v * 250:+.0f}" if abs(v) > 0.002 else "0",
                     lambda v: c.update(brightness=v), mark=0)
        self._slider(box, "Контраст", 0.4, 1.6, c["contrast"], percent, lambda v: c.update(contrast=v), mark=1)
        self._slider(box, "Насыщенность", 0, 2, c["saturation"], percent, lambda v: c.update(saturation=v), mark=1)
        changed = any(c[k] != CLIP[k] for k in ("look", "brightness", "contrast", "saturation"))
        reset = button("undo", None, lambda: self._change(c, look="none", brightness=0.0, contrast=1.0, saturation=1.0), "Вернуть цвета", size=14)
        reset.set_sensitive(changed)
        box.add(reset)

    def _color(self, value, action):
        rgba = Gdk.RGBA()
        rgba.parse(value)
        b = Gtk.ColorButton(rgba=rgba, can_focus=False)

        def picked(w):
            c = w.get_rgba()
            text = "#" + "".join(f"{round(v * 255):02x}" for v in (c.red, c.green, c.blue))
            self.tweak(lambda: action(text))
        b.connect("color-set", picked)
        return b

    def _about_titles(self, box, t):
        self._section(box, "Титр")
        self.text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, height_request=78, accepts_tab=False)
        self.text.get_buffer().set_text(t["text"])
        self.text.get_buffer().connect("changed", lambda b: self.tweak(lambda: t.update(text=b.get_property("text"))))
        box.add(self.text)
        self._combo(box, "Вид", render.STYLES, t["style"], lambda v: self._change(t, style=v))
        row = Gtk.Box()
        row.pack_start(label("Цвет"), True, True, 0)
        row.pack_end(self._color(t["color"], lambda v: t.update(color=v)), False, False, 0)
        box.add(row)
        self._slider(box, "Размер", 0.4, 2.5, t["size"], lambda v: f"{v * 100:.0f}%", lambda v: t.update(size=v), mark=1)
        self._slider(box, "Длительность", 0.5, max(20, t["dur"]), t["dur"], lambda v: f"{v:.1f} с".replace(".", ","), lambda v: t.update(dur=v), 0.1)
        box.add(label("Титр можно двигать мышью прямо на экране просмотра.", "dim", wrap=True, max_width_chars=28))
        back = button("undo", None, lambda: self._change(t, x=0.0, y=0.0), "На обычное место", size=14)
        back.set_sensitive(bool(t["x"] or t["y"]))
        box.add(back)

    def _about_sounds(self, box, s):
        self._section(box, "Звук клипа" if s["link"] else "Музыка")
        box.add(label(os.path.basename(s["path"]), "dim", ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=28))
        self._slider(box, "Громкость", 0, 2, s["volume"], lambda v: f"{v * 100:.0f}%", lambda v: s.update(volume=v), mark=1)
        self._check(box, "Без звука", s["mute"], lambda v: self._change(s, mute=v))
        top = min(8.0, (s["out"] - s["in"]) / 2)
        show = lambda v: f"{v:.1f} с".replace(".", ",")  # noqa: E731
        self._slider(box, "Нарастание", 0, top, s["fade_in"], show, lambda v: s.update(fade_in=v), 0.1)
        self._slider(box, "Затухание", 0, top, s["fade_out"], show, lambda v: s.update(fade_out=v), 0.1)
        end = self.project.clips_end() / self.project.fps
        if end > s["start"] + 0.5 and s["start"] + s["out"] - s["in"] > end + 0.05:
            box.add(button("split", None, lambda: self._change(s, out=s["in"] + end - s["start"], fade_out=min(1.5, (end - s["start"]) / 2)),
                           "Подрезать по фильму"))

    def _about_transition(self, box, c):
        self._section(box, "Переход")
        t = c["trans"]
        self._combo(box, "Вид", {"": "Нет", **render.TRANSITIONS}, t["kind"] if t else "", lambda v: self.set_transition(v or None))
        if t:
            self._slider(box, "Длительность", 0.2, 3, t["dur"], lambda v: f"{v:.1f} с".replace(".", ","), lambda v: t.update(dur=v), 0.1, True)
            box.add(label("Переход забирает кусочек обоих клипов, поэтому фильм становится чуть короче.", "dim", wrap=True, max_width_chars=28))

    # --- просмотр ---
    def _view_size(self):
        """Размер кадра под окно, не больше 960 точек: этого хватает глазам и процессору."""
        a, b = ASPECTS[self.project.data["aspect"]]
        w, h = max(64, self.screen.get_allocated_width()), max(64, self.screen.get_allocated_height())
        k = min(w / a, h / b, 960 / max(a, b))
        return max(32, int(a * k / 2) * 2), max(32, int(b * k / 2) * 2)

    def _screen_sized(self, w, a):
        size = a.width, a.height
        if getattr(self, "_size", None) != size:
            self._size = size
            if self.play:
                self.play_from(int(self.play.now()))
            else:
                self.request_still()

    def request_still(self):
        """Кадр под указателем. Пока готовится один, запоминается только последний запрос."""
        if self.play:
            return
        if not self.line.total:
            self.surface = self.still_job = None
            self.screen.queue_draw()
            return
        self.still_job = self.project.snapshot(), self.head, self._view_size()
        if not self.still_busy:
            self._next_still()

    def _next_still(self):
        job, self.still_job = self.still_job, None
        if not job:
            return
        self.still_busy = True

        def work():
            try:
                surface = render.still(Project(json.loads(job[0])), job[1], *job[2], draft=True)
            except Exception as e:
                print("Кадр не собран:", e, file=sys.stderr)
                surface = None
            GLib.idle_add(done, surface)

        def done(surface):
            self.still_busy = False
            if surface and not self.play and self.line.total:
                self.surface = surface
                self.screen.queue_draw()
            self._next_still()
        threading.Thread(target=work, daemon=True).start()

    def _draw_screen(self, area, cr):
        cr.set_source_rgb(0.055, 0.055, 0.066)
        cr.paint()
        w, h = area.get_allocated_width(), area.get_allocated_height()
        if self.surface:
            cr.save()
            picture(self.surface, cr, w, h)
            cr.restore()
            if self.grab and self.grab["moved"]:
                cr.set_source_rgba(0.24, 0.62, 0.42, 0.9)
                cr.rectangle(w / 2, 0, 1, h)
                cr.rectangle(0, h / 2, w, 1)
                cr.fill()
        else:
            Gdk.cairo_set_source_pixbuf(cr, icon("media", 56), w / 2 - 28, h / 2 - 50)
            cr.paint_with_alpha(0.25)
            lay = area.create_pango_layout("Добавьте видео, и здесь появится фильм")
            tw, _ = lay.get_pixel_size()
            cr.set_source_rgb(0.5, 0.5, 0.56)
            cr.move_to((w - tw) / 2, h / 2 + 20)
            from gi.repository import PangoCairo
            PangoCairo.show_layout(cr, lay)

    def _screen_press(self, area, e):
        self.set_focus(area)
        if e.button != 1:
            return
        if e.type == Gdk.EventType._2BUTTON_PRESS:
            self.grab = None
            return self.toggle_full()
        kind, _, t = self.project.find(self.selected or "")
        self.grab = {"at": (e.x, e.y), "moved": False, "title": t if kind == "titles" and not self.play else None, "was": t and (t.get("x"), t.get("y"))}

    def _screen_move(self, area, e):
        g = self.grab
        if not g or not g["title"]:
            return
        dx, dy = e.x - g["at"][0], e.y - g["at"][1]
        if g["moved"] or abs(dx) + abs(dy) > 4:
            g["moved"] = True
            w, h = self._view_size()
            x, y = (max(-0.6, min(0.6, was + d / size)) for was, d, size in ((g["was"][0], dx, w), (g["was"][1], dy, h)))
            t = self.project.find(g["title"]["id"])[2]
            self.tweak(lambda: t.update(x=0.0 if abs(x) < 0.012 else x, y=0.0 if abs(y) < 0.015 else y))

    def _screen_release(self, area, e):
        g, self.grab = self.grab, None
        if g and g["moved"]:
            self._finish_edit()
            self._inspector()
            area.queue_draw()
        elif g and self.line.total:
            self.toggle()

    def seek(self, frame, follow=False):
        self.stop()
        frame = max(0, min(frame, max(0, self.line.total - 1)))
        self.head = frame
        self.line.set_head(frame, follow)
        self._time()
        self.request_still()

    def _time(self):
        fps = self.project.fps
        self.time.set_text(f"{clock(self.head / fps, True)} / {clock(self.line.total / fps, True)}")

    def toggle(self):
        if self.play:
            self.halt()
        elif self.line.total:
            self._finish_edit()
            self.play_from(0 if self.head >= self.line.total - 2 else self.head)

    def play_from(self, frame):
        self.stop()
        self.head = frame
        self.play = Playback(Project(json.loads(self.project.snapshot())), frame, *self._view_size(), self.volume)
        self.b_play.image.set_from_pixbuf(icon("pause", 18, (26, 26, 30)))
        self.play_timer = GLib.timeout_add(12, self._tick)

    def _tick(self):
        p = self.play
        if not p:
            return False
        if got := p.poll():
            self.surface = got[1]
            self.screen.queue_draw()
            if got[0] != self.head:
                self.head = got[0]
                self.line.set_head(self.head, "play")
                self._time()
        if p.done:
            self.stop()
            self.seek(self.line.total - 1)
            return False
        return True

    def stop(self):
        """Остановить просмотр. Кадр на экране остаётся."""
        if p := self.play:
            self.play = None
            GLib.source_remove(self.play_timer) if not p.done else None
            p.stop()
            self.b_play.image.set_from_pixbuf(icon("play", 18, (26, 26, 30)))

    def halt(self):
        if self.play:
            self.seek(self.head)

    def toggle_full(self):
        self.full = not self.full
        for w in (self.top, self.left, self.right, self.tools, self.line):
            w.set_visible(not self.full)
        self.fullscreen() if self.full else self.unfullscreen()

    # --- клавиши ---
    def _key(self, w, e):
        focus = self.get_focus()
        ctrl, shift = e.state & Gdk.ModifierType.CONTROL_MASK, e.state & Gdk.ModifierType.SHIFT_MASK
        if isinstance(focus, (Gtk.Entry, Gtk.TextView)):
            if e.keyval == Gdk.KEY_Escape:
                self.set_focus(self.screen)
                return True
            return False
        # Буквы по месту на клавиатуре: в русской раскладке S — это «ы»
        ok, code, *_ = Gdk.Keymap.get_for_display(self.get_display()).translate_keyboard_state(e.hardware_keycode, 0, 0)
        key = Gdk.keyval_name(Gdk.keyval_to_lower(code if ok else e.keyval)) or ""
        name = Gdk.keyval_name(e.keyval) or ""
        actions = {"z": lambda: self.step("redo" if shift else "undo"), "y": lambda: self.step("redo"), "e": self.export_dialog, "b": self.split,
                   "d": self.duplicate, "o": self.import_dialog, "i": self.import_dialog, "n": self.new_project, "s": self.save} if ctrl else {
                   "z": self.fit if shift else None, "s": self.split, "f": self.toggle_full, "space": self.toggle, "Delete": self.delete, "BackSpace": self.delete,
                   "Left": lambda: self.seek(self.head - (10 if shift else 1), True), "Right": lambda: self.seek(self.head + (10 if shift else 1), True),
                   "Home": lambda: self.seek(0, True), "End": lambda: self.seek(self.line.total - 1, True),
                   "Up": lambda: self._jump(-1), "Down": lambda: self._jump(1),
                   "Escape": self.toggle_full if self.full else lambda: self.select(None)}
        f = actions.get(name) or actions.get(key)
        if not f or (key == "e" and not self.line.total):
            return False
        f()
        return True

    def _jump(self, way):
        """К соседнему стыку."""
        points = sorted({p.at for p in self.line.places} | {max(0, self.line.total - 1)})
        found = [p for p in points if (p < self.head if way < 0 else p > self.head)]
        if found:
            self.seek(found[-1] if way < 0 else found[0], True)

    # --- экспорт ---
    def export_dialog(self):
        if self.exporting:
            return self.exporting.present()
        self.halt()
        self._finish_edit()
        d = Gtk.Dialog(title="Экспорт фильма", transient_for=self, modal=True, resizable=False)
        box = d.get_content_area()
        box.set_spacing(10)
        box.set_border_width(16)
        settings = {"short": "1080", "quality": "good"}
        name = Gtk.Entry(text=self._file_name(self.project.data["name"]), width_chars=34, activates_default=True)
        folder = Gtk.FileChooserButton(title="Куда сохранить", action=Gtk.FileChooserAction.SELECT_FOLDER)
        folder.set_current_folder(getattr(self, "folder_out", None) or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS) or str(Path.home()))
        for text, w in (("Название", name), ("Папка", folder)):
            row = Gtk.Box(spacing=12)
            row.pack_start(label(text, width_chars=10), False, False, 0)
            row.pack_start(w, True, True, 0)
            box.add(row)
        about = label("", "dim")

        def describe(**new):
            settings.update(new)
            w, h = render.size_of(self.project, int(settings["short"]))
            about.set_text(f"{w}×{h}, {self.project.fps} к/с, {clock(self.line.total / self.project.fps)}, MP4 (H.264)")
        self._combo(box, "Размер", {"2160": "4K", "1080": "1080p", "720": "720p", "480": "480p"}, "1080", lambda v: describe(short=v))
        self._combo(box, "Качество", {k: v[0] for k, v in render.QUALITY.items()}, "good", lambda v: describe(quality=v))
        describe()
        box.add(about)
        d.add_button("Отмена", Gtk.ResponseType.CANCEL)
        css(d.add_button("Сохранить фильм", Gtk.ResponseType.OK), "main")
        d.set_default_response(Gtk.ResponseType.OK)
        d.show_all()
        while d.run() == Gtk.ResponseType.OK:
            where = folder.get_filename()
            out = Path(where or "") / (self._file_name(name.get_text()) + ".mp4")
            if not where or not os.access(where, os.W_OK):
                self._alert(d, "В эту папку нельзя сохранить", "Выберите другую.")
                continue
            sources = {os.path.realpath(c["path"]) for c in self.project.clips + self.project.sounds if c["path"]}
            if os.path.realpath(out) in sources:
                self._alert(d, "Этот файл стоит в фильме", "Дайте готовому фильму другое имя, иначе исходник пропадёт.")
                continue
            if out.exists() and not self._alert(d, f"«{out.name}» уже есть", "Заменить его новым фильмом?", "Заменить"):
                continue
            self.folder_out = where
            d.destroy()
            return self._export(out, int(settings["short"]), settings["quality"])
        d.destroy()

    @staticmethod
    def _file_name(text):
        return "".join(" " if c in '/\\:*?"<>|\0\n' else c for c in text).strip(" .")[:120] or "Фильм"

    @staticmethod
    def _alert(parent, text, more, yes=None):
        d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.WARNING, text=text)
        d.format_secondary_text(more)
        d.add_button("Отмена" if yes else "Понятно", Gtk.ResponseType.CANCEL)
        if yes:
            d.add_button(yes, Gtk.ResponseType.YES)
        answer = d.run() == Gtk.ResponseType.YES
        d.destroy()
        return answer

    def _export(self, out, short, quality):
        project, stop, began = Project(json.loads(self.project.snapshot())), threading.Event(), time.monotonic()
        d = Gtk.Window(title="Экспорт фильма", transient_for=self, resizable=False, window_position=Gtk.WindowPosition.CENTER_ON_PARENT,
                       type_hint=Gdk.WindowTypeHint.DIALOG)
        css(d, "base")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=18, width_request=400)
        text = label(f"Собираю «{out.name}»", ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=48)
        bar, left = Gtk.ProgressBar(), label("Можно закрыть это окно и продолжать монтаж", "dim", wrap=True, max_width_chars=48)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = button(None, None, stop.set, "Прервать")
        row.add(cancel)
        for w in (text, bar, left, row):
            box.add(w)
        d.add(box)
        d.connect("delete-event", lambda *a: d.hide() or True)
        self.exporting = d
        self.b_job.show()
        d.show_all()

        def progress(done, total):
            share, spent = done / total, time.monotonic() - began

            def show():
                bar.set_fraction(share)
                self.b_job.label.set_text(f"Экспорт {share * 100:.0f}%")
                if share > 0.03 and spent > 2:
                    left.set_text(f"{share * 100:.0f}%, осталось примерно {clock(spent / share - spent + 1)}. Окно можно закрыть, монтаж не мешает")
            GLib.idle_add(show)

        def work():
            error = None
            try:
                render.export(project, out, short, quality, progress, stop)
            except Exception as e:
                error = e
            GLib.idle_add(finish, error)

        def finish(error):
            self.exporting = None
            self.b_job.hide()
            if isinstance(error, render.Cancelled):
                d.destroy()
                return self.say("Экспорт прерван")
            cancel.destroy()
            if error:
                text.set_text("Фильм не сохранился")
                left.set_text(str(error))
            else:
                bar.set_fraction(1)
                text.set_text(f"Готово: «{out.name}»")
                left.set_text(f"{out.stat().st_size / 1e6:.1f} МБ, папка {out.parent}".replace(".", ",", 1))
                row.add(button("folder", None, lambda: self._open(out.parent), "Открыть папку"))
                row.add(button("play", None, lambda: self._open(out), "Смотреть", cls=("main",)))
            row.add(button(None, None, d.destroy, "Закрыть"))
            d.connect("hide", lambda w: GLib.idle_add(w.destroy) and None)
            d.show_all()
            d.present()
        self.export_stop = stop
        self.export_thread = threading.Thread(target=work, daemon=True)
        self.export_thread.start()

    def _open(self, path):
        try:
            Gio.AppInfo.launch_default_for_uri(Path(path).as_uri(), None)
        except GLib.Error as e:
            self.say(f"Не открылось: {e.message}")

    def _close(self, *a):
        if self.exporting:
            if not self._alert(self, "Фильм ещё сохраняется", "Если закрыть программу, экспорт прервётся.", "Закрыть"):
                return True
            self.export_stop.set()
            self.export_thread.join(5)  # чтобы не осталось недописанного файла
        self.stop()
        self.save()
        return False


def main():
    GLib.set_prgname(PRG)
    Gdk.set_program_class(PRG)  # иначе док видит окно как «App.py»
    GLib.set_application_name("AVIX NEXT")
    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
    windows = []

    def window():
        if not windows:
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            windows.append(Window(app))
            media.pool.submit(media.tidy)
            for file, *_ in projects()[:1]:
                windows[0].load_project(file)
        windows[0].present()
        GLib.idle_add(lambda: (windows[0].name.select_region(0, 0), windows[0].screen.grab_focus()) and False)
        return windows[0]
    app.connect("activate", lambda a: window())
    app.connect("open", lambda a, files, n, hint: window().add_files([f.get_path() for f in files if f.get_path()]))
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
