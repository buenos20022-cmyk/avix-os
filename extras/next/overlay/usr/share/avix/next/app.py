#!/usr/bin/python3
"""AVIX NEXT: лёгкий видеоредактор (GTK 3 + ffmpeg)."""
import copy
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
from model import ASPECTS, CLIP, FILE, MEDIA, SOUND, TITLE, Project, aspect_of, data_home, free_name, library, make, projects, sides  # noqa: E402
from player import Playback  # noqa: E402
from timeline import TARGET, Timeline, clock  # noqa: E402

APP_ID, PRG = "ru.avix.Next", "avix-next"
XDS = "XdndDirectSave0"  # «брось файл, а запишу я его сам»: так в папку попадает то, чего на диске ещё нет
CSS = b"""
window, dialog, .base { background: #1a1a1e; color: #ededf2; }
messagedialog, messagedialog box, messagedialog .dialog-action-area { background: #232328; color: #ededf2; }
messagedialog .dialog-action-area button { border-radius: 8px; margin: 6px; }
label { color: #ededf2; }
.dim, .dim label { color: #9a9aa5; }
.head { font-weight: bold; font-size: 90%; color: #9a9aa5; }
.bar { background: #232328; }
.side { background: #202025; }
button.tight { padding: 4px 2px; }
.tabs button { padding: 4px 5px; } .tabs label { font-size: 88%; }
.small button { padding: 3px 1px; } .small label { font-size: 80%; }
button.look { padding: 3px; } button.look label { font-size: 80%; }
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
switch { background: #3a3a43; border: none; } switch:checked { background: #7f62d8; } switch slider { background: #f2f2f5; border: none; box-shadow: none; }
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


def later(work, done, failed=lambda e: None, now=False):
    """work — в фоновом потоке, done и failed — в потоке окна."""
    def job():
        try:
            result = work()
        except Exception as e:
            GLib.idle_add(lambda error=e: failed(error) and False)
        else:
            GLib.idle_add(lambda: done(result) and False)
    threading.Thread(target=job, daemon=True).start() if now else media.pool.submit(job)  # now — человек ждёт, мимо очереди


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


class XProperty:
    """Свойство XdndDirectSave0 на окне перетаскивания: туда кладут имя файла, оттуда берут, куда его писать."""
    x = None  # одна связь с экраном на всю программу

    def __init__(self, xid):
        from Xlib import display
        XProperty.x = XProperty.x or display.Display()
        self.window = self.x.create_resource_object("window", xid)
        self.name, self.kind = self.x.intern_atom(XDS), self.x.intern_atom("text/plain")

    def write(self, text):
        self.window.change_property(self.name, self.kind, 8, text.encode())
        self.x.sync()

    def read(self):
        found = self.window.get_full_property(self.name, 0)
        return bytes(found.value).decode("utf-8", "replace") if found else ""


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AVIX NEXT", icon_name=PRG)
        self._restore_window()
        self.project = Project()
        self.filling, self.copying, self.moved = [], None, {}  # проекты, которым копируют файлы; что копируется; старое место → новое
        self.pieces, self.piece_lock, self.closing = [], threading.Lock(), False
        self.held = self.pulled = self.copied = self.clip_uri = None
        self.clip_owner = Gtk.Invisible()
        for target, info in (("x-special/gnome-copied-files", 1), ("text/uri-list", 2)):
            Gtk.selection_add_target(self.clip_owner, Gdk.SELECTION_CLIPBOARD, Gdk.Atom.intern(target, False), info)
        self.clip_owner.connect("selection-get", lambda w, data, info, t: data.set(data.get_target(), 8, (
            f"copy\n{self.clip_uri}" if info == 1 else f"{self.clip_uri}\r\n").encode()))
        self.selected, self.head, self.play, self.surface = None, 0, None, None
        self.still_job, self.still_busy, self.save_timer, self.edit_timer = None, False, 0, 0
        self.volume, self.full, self.exporting, self.loading = 1.0, False, None, set()
        self.tiles = {}
        self.tab, self.framing, self.whole, self.sheet, self.sheet_wait = "frame", False, None, None, None
        self.fonts = None  # список шрифтов читается при первом титре
        self.steady_stop = threading.Event()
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
        self.screen.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        self.screen.connect("draw", self._draw_screen)
        self.screen.connect("size-allocate", self._screen_sized)
        self.screen.connect("button-press-event", self._screen_press)
        self.screen.connect("motion-notify-event", self._screen_move)
        self.screen.connect("button-release-event", self._screen_release)
        # Файл можно бросить и на экран просмотра: он встанет в конец фильма
        self.screen.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 1)], Gdk.DragAction.COPY)
        self.screen.connect("drag-data-received", lambda w, c, x, y, data, *a: self.add_files(self._paths(data.get_uris()),
                                                                                            (self.line.total, len(self.project.clips))))
        self.grab = None
        view.pack_start(self.screen, True, True, 0)
        view.pack_start(self._transport(), False, False, 0)
        middle.pack_start(view, True, True, 0)
        self.right = css(Gtk.Box(width_request=264, hexpand=False, hexpand_set=True), "side")
        middle.pack_start(self.right, False, False, 0)
        root.pack_start(middle, True, True, 0)
        self.tools = self._tools()
        root.pack_start(self.tools, False, False, 0)
        self.line = Timeline(SimpleNamespace(seek=self.seek, select=self.select, changed=self.changed, drop=self.drop, pull=self.pull, menu=self.menu,
                                             zoomed=self._zoomed), icon)
        self.line.set_size_request(-1, 216)
        root.pack_start(self.line, False, False, 0)
        overlay = Gtk.Overlay()
        overlay.add(root)
        self.note = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.NONE, halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=52)
        self.note.add(css(Gtk.Label(wrap=True, max_width_chars=70), "note"))
        self.line.area.connect("drag-data-get", self._pulled)
        overlay.add_overlay(self.note)
        self.add(overlay)
        self.connect("key-press-event", self._key)
        self.connect("delete-event", self._close)
        self.open_project(self.project)
        self.show_all()
        self.set_focus(self.screen)

    # --- окно ---
    def _restore_window(self):
        """Размер, место и разворот окна — как в прошлый раз."""
        self.place_file, self.place_timer, self.maximized = data_home() / "window.json", 0, False
        self.place = {"w": 1240, "h": 690, "x": None, "y": None, "max": False}
        try:
            saved = json.loads(self.place_file.read_text())
            self.place.update({k: int(saved[k]) for k in ("w", "h", "x", "y") if saved.get(k) is not None}, max=bool(saved.get("max")))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        p, display = self.place, Gdk.Display.get_default()
        areas = [display.get_monitor(i).get_workarea() for i in range(display.get_n_monitors())]
        if areas:  # экран мог стать меньше: по RDP он каждый раз свой
            home = next((a for a in areas if p["x"] is not None and p["y"] is not None
                         and a.x <= p["x"] + 60 < a.x + a.width and a.y <= p["y"] + 10 < a.y + a.height), None)
            a = home or areas[0]
            p["w"], p["h"] = max(400, min(p["w"], a.width)), max(300, min(p["h"], a.height))
            if home:
                self.move(max(a.x, min(p["x"], a.x + a.width - p["w"])), max(a.y, min(p["y"], a.y + a.height - p["h"])))
        self.set_default_size(p["w"], p["h"])
        if p["max"]:
            self.maximize()
        self.connect("configure-event", self._moved)
        self.connect("window-state-event", self._stated)

    def _stated(self, w, e):
        self.maximized = bool(e.new_window_state & Gdk.WindowState.MAXIMIZED)
        self._moved()
        return False

    def _moved(self, *a):
        if self.place_timer:
            GLib.source_remove(self.place_timer)
        self.place_timer = GLib.timeout_add(500, self._remember_window)
        return False

    def _remember_window(self):
        """Записать сразу, а не при закрытии: сеанс может оборваться."""
        if self.place_timer:
            GLib.source_remove(self.place_timer)
            self.place_timer = 0
        if self.full or not self.get_window():
            return False
        now = {**self.place, "max": self.maximized}
        if not self.maximized:  # размер до разворота пригодится, когда его снимут
            (now["w"], now["h"]), (now["x"], now["y"]) = self.get_size(), self.get_position()
        if now != self.place or not self.place_file.exists():
            self.place = now
            try:
                self.place_file.parent.mkdir(parents=True, exist_ok=True)
                temp = self.place_file.with_suffix(".tmp")
                temp.write_text(json.dumps(now))
                os.replace(temp, self.place_file)
            except OSError as e:
                print("Размер окна не записан:", e, file=sys.stderr)
        return False

    # --- панели ---
    def _top(self):
        bar = css(Gtk.Box(spacing=6, border_width=6), "bar")
        self.projects_button = button("folder", "Все проекты", self.projects_window, "Проекты")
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
        self.level, self.muted, self.heard = s, False, 1.0  # heard — последняя слышимая громкость
        s.connect("value-changed", self._volume)
        bar.pack_end(s, False, False, 0)
        self.b_sound = button("sound", None, self.mute, size=16, cls=("flat",))
        bar.pack_end(self.b_sound, False, False, 0)
        self._sound()
        return bar

    def _volume(self, s):
        self.muted = False  # взялись за ползунок — звук нужен
        self.heard = s.get_value() or self.heard
        self._sound()

    def mute(self):
        """Выключить звук просмотра или вернуть прежнюю громкость. Готовый фильм не меняется."""
        if not self.muted and not self.level.get_value():
            self.level.set_value(self.heard)  # ползунок стоял на нуле
            return
        self.muted = not self.muted
        self._sound()

    def _sound(self):
        self.volume = 0 if self.muted else self.level.get_value() ** 2
        self.b_sound.image.set_from_pixbuf(icon("sound", 16) if self.volume else icon("mute", 16, (229, 83, 75)))
        self.b_sound.set_tooltip_text(("Без звука" if self.volume else "Включить звук") + " (M). На готовый фильм не влияет")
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
        self.copy_note, self.piece_note = label("", "dim", margin_start=10), label("", "dim", margin_start=10)
        bar.pack_start(self.copy_note, False, False, 0)
        bar.pack_start(self.piece_note, False, False, 0)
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
        before, self.project = self.project, project
        self.line.project = project
        self.moved = {}
        project.lost.clear()
        self.selected = self.line.selected = None
        self.head = self.line.head = 0
        self.surface = self.whole = None
        self.framing = False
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
        if before is not project:
            self._leave(before)
        if project.strangers():
            self._gather()
        GLib.idle_add(lambda: self.fit() and False)

    def projects_window(self):
        """Все проекты: открыть или убрать в корзину вместе с папкой."""
        self._finish_edit()
        self.save()
        d = Gtk.Dialog(title="Проекты", transient_for=self, modal=True)
        d.set_default_size(560, 460)
        css(d, "base")
        box = d.get_content_area()
        box.set_border_width(14)
        box.set_spacing(10)
        top = Gtk.Box(spacing=8)

        def leave(f):
            d.destroy()
            f()
        top.pack_start(button("plus", None, lambda: leave(self.new_project), "Новый проект", cls=("main",)), False, False, 0)
        if library().is_dir():
            top.pack_end(button("folder", None, lambda: self._open(library()), "Открыть папку"), False, False, 0)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroll.add(rows)
        box.pack_start(top, False, False, 0)
        box.pack_start(scroll, True, True, 0)

        def fill():
            for w in rows.get_children():
                w.destroy()
            found = projects()
            for file, name, when in found:
                rows.add(row(file, name, when))
            if not found:
                rows.add(label("Проектов пока нет", "dim", xalign=0.5, margin_top=40))
            rows.show_all()

        def row(file, name, when):
            line = Gtk.Box(spacing=10)
            inner = Gtk.Box(spacing=12, border_width=4)
            image = Gtk.Image.new_from_pixbuf(icon("media", 26))
            image.set_size_request(80, 46)
            inner.add(image)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
            text.add(label(name + ("   (открыт)" if file == self.project.file else ""), ellipsize=Pango.EllipsizeMode.END, max_width_chars=36))
            about = label(time.strftime("%d.%m.%Y %H:%M", time.localtime(when)), "dim")
            text.add(about)
            inner.add(text)
            pick = css(Gtk.Button(), "flat")
            pick.add(inner)
            pick.connect("clicked", lambda w: leave(lambda: file != self.project.file and self.load_project(file)))
            line.pack_start(pick, True, True, 0)
            line.pack_end(button("trash", "Убрать проект в корзину", lambda: self.delete_project(file, name, d) and fill(), cls=("flat",)), False, False, 0)

            def look():
                size = sum(f.stat().st_size for f in file.parent.rglob("*") if f.is_file()) if file.name == FILE else 0
                shot = None
                for path in Project.load(file).data["media"]:
                    try:
                        if shot := media.thumb(path):
                            break
                    except (ValueError, OSError):
                        pass
                return size, shot and GdkPixbuf.Pixbuf.new_from_file_at_size(shot, 80, 46)

            def show(result):
                if about.get_toplevel() is d:
                    if result[0]:
                        size = result[0] / 1e6
                        about.set_text(about.get_text() + "   ·   " + (f"{size / 1000:.1f} ГБ".replace(".", ",") if size > 999 else f"{max(1, size):.0f} МБ"))
                    if result[1]:
                        image.set_from_pixbuf(result[1])
            later(look, show)
            return line
        fill()
        d.show_all()
        d.connect("response", lambda *a: d.destroy())

    def new_project(self):
        self.save()
        self.open_project(Project())

    def load_project(self, file):
        self.save()
        try:
            self.open_project(next((p for p in self.filling if p.file == file), None) or Project.load(file))
        except (OSError, ValueError) as e:
            self.say(f"Проект не открылся: {e}")

    def delete_project(self, file, name, parent):
        """Убрать проект в корзину вместе с папкой. True — убран."""
        whole = file.name == FILE
        if not self._alert(parent, f"Убрать проект «{name}» в корзину?", "Вместе с его папкой: копиями видео, фото и звука. Место на диске "
                           "освободится, когда вы очистите корзину. Файлы там, откуда вы их добавляли, останутся." if whole else
                           "Видео, фото и звук этого проекта лежат в своих папках и останутся на месте.", "В корзину"):
            return False
        if self.exporting or self.pieces:
            self.say("Сначала дождитесь, пока сохранится фильм")
            return False
        current = file == self.project.file
        mine = [p for p in {id(p): p for p in [self.project, *self.filling]}.values() if p.file == file]
        for p in mine:
            p.gone = True
            if self.copying and self.copying[0] is p:
                self.copying[1].set()  # копирование прервётся само, его папка уже в корзине
        self.filling = [p for p in self.filling if p not in mine]
        if current:
            self.stop()
        try:
            Gio.File.new_for_path(str(file.parent if whole else file)).trash(None)
        except GLib.Error as e:
            for p in mine:
                p.gone = False
            self.say(f"Не удалось убрать проект: {e.message}", 12)
            return False
        if current:
            self.open_project(Project())
        return True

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
        if self.project.gone:
            return False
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
        """В фоне по одной: устойчивые копии, где просили, и лёгкие копии тяжёлого видео для просмотра."""
        videos = [c for c in self.project.clips if c["kind"] == "video"]
        shaky = {c["path"] for c in videos if c["stab"]}
        if self.light_busy:
            if self.light_busy[0] == "stable" and self.light_busy[1] not in shaky:
                self.steady_stop.set()  # передумали
            return
        jobs = [("stable", p) for p in shaky] + [("light", p) for p in dict.fromkeys(c["path"] for c in videos)]
        jobs += [("light", copy) for p in shaky if (copy := media.stable(p))]
        jobs = [x for x in jobs if x not in self.light_done]
        if not jobs:
            self.light_real = False
            self.light_note.set_text("")
            return
        job = self.light_busy = jobs[0]
        self.steady_stop = stop = threading.Event()
        text = "Убираю дрожание, можно работать дальше" if job[0] == "stable" else f"Готовлю плавный просмотр, осталось файлов: {len(jobs)}"

        def work():
            error = None
            try:
                if job[0] == "stable":
                    if not media.stable(job[1]):
                        GLib.idle_add(note)
                        media.make_stable(job[1], stop)
                elif media.heavy(media.probe(job[1])) and not media.light(job[1]):
                    GLib.idle_add(note)
                    media.make_light(job[1])
            except Exception as e:
                error = e
                if not isinstance(e, media.Stopped):
                    print("Копия не вышла:", e, file=sys.stderr)
            GLib.idle_add(done, error)

        def note():
            self.light_real = True
            self.light_note.set_text(text)

        def done(error):
            self.light_busy = False
            if not isinstance(error, media.Stopped):
                self.light_done.add(job)
            if error and job[0] == "stable" and not isinstance(error, media.Stopped):
                self.say("Стабилизация этого видео не удалась, оно останется как есть", 10)
            if job[0] == "stable" and not error:
                self.request_still()
                if self.tab == "frame" and not self.grab:
                    self._inspector()
            self._lighten()
        self.light_thread = threading.Thread(target=work, daemon=True)
        self.light_thread.start()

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
            self._frame_mode(False)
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
            add("Копировать", self.copy)
            if kind in ("clips", "sounds"):
                add("Сохранить файлом на рабочий стол", self.to_desktop)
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
            self._gather()
        if place and good:
            project = self.project

            def ready(infos):
                if project is self.project:
                    self._finish_edit()
                    self._place([self.moved.get(p, p) for p, i in zip(good, infos) if i], *place)

            def look():
                out = []
                for p in good:
                    try:
                        out.append(media.probe(p))
                    except ValueError:
                        out.append(None)
                return out
            later(look, ready)

    # --- копии в папке проекта ---
    def _gather(self):
        """Скопировать в папку проекта всё, что лежит снаружи, по одному файлу. Монтировать можно сразу."""
        if self.project not in self.filling:
            self.filling.append(self.project)
        if self.copying:
            return
        for project in list(self.filling):
            todo = [p for p in project.strangers() if p not in project.lost]
            if todo:
                break
            self.filling.remove(project)
            if project is not self.project:
                self._leave(project)
        else:
            self.copy_note.set_text("")
            return self._idle()
        path, stop, last = todo[0], threading.Event(), [0.0]
        try:
            project.save()
        except OSError as e:
            self.filling.remove(project)
            return self.say(f"Папка проекта не создалась: {e.strerror}", 15)
        folder = project.folder / MEDIA

        def progress(share):
            if time.monotonic() - last[0] > 0.2:
                last[0] = time.monotonic()
                more = f", осталось файлов: {len(todo)}" if len(todo) > 1 else ""
                GLib.idle_add(lambda: self.copying and self.copy_note.set_text(f"Копирую в проект: {share * 100:.0f}%{more}") and False)

        def work():
            media.probe(path)  # негодный файл копировать незачем
            new = media.bring(path, folder, progress, stop)
            media.probe(new)
            return new

        def done(new):
            self.copying = None
            if not project.gone:
                project.swap(path, new)
                if not project.uses(new):
                    project.dropped.add(new)
                if project is self.project:
                    self._relocated(path, new)
                else:
                    self._store(project)
            self._gather()

        def failed(e):
            self.copying = None
            project.lost.add(path)
            if not project.gone and os.path.exists(path):
                self.say(f"«{os.path.basename(path)}» не скопировался в проект: {getattr(e, 'strerror', None) or e}", 12)
            self._gather()
        self.copying = project, stop
        later(work, done, failed, True)

    def _relocated(self, old, new):
        """Файл открытого проекта теперь читается из папки проекта."""
        self.moved[old] = new
        if old in self.tiles:
            tile = self.tiles.pop(old)
            if new in self.tiles:
                tile.get_parent().destroy()
            else:
                tile.place(new)
                self.tiles[new] = tile
        elif old not in self.loading:
            self._load(new)
        ready = self.line.assets.ready
        for what in ("strip", "peaks"):
            if ready.get((what, old)):
                ready[what, new] = ready[what, old]
        self.line.area.queue_draw()
        self._save_soon()
        self._lighten()

    def _store(self, project):
        try:
            project.save()
        except OSError as e:
            self.say(f"Проект не сохранился: {e.strerror}", 15)

    def _leave(self, project):
        """Проект больше не открыт: лишние копии в корзину, папку назвать по фильму."""
        if project.gone or not project.folder or project in self.filling or self.exporting or self.pieces:
            return
        for path in project.spare():
            try:
                Gio.File.new_for_path(path).trash(None)
            except GLib.Error as e:
                print("Не ушло в корзину:", e.message, file=sys.stderr)
        project.dropped.clear()
        try:
            project.rename_folder()
        except OSError as e:
            print("Папка не переименовалась:", e, file=sys.stderr)
        self._store(project)

    def _idle(self):
        """Окно закрыли, пока шло копирование: теперь можно выйти."""
        if self.closing and not self.copying and not self.pieces:
            self._close()
            self.destroy()

    # --- клип с ленты отдельным файлом ---
    def _piece(self, id=None):
        """(вид, предмет, имя файла, готовый файл или None) или None, если это не клип и не звук."""
        kind, _, item = self.project.find(id or self.selected or "")
        if kind not in ("clips", "sounds"):
            return None
        try:
            return kind, copy.deepcopy(item), *render.piece(kind, item)
        except ValueError as e:
            return self.say(str(e))

    def _save_piece(self, piece, out, done):
        """Записать клип в файл out. Проект берётся таким, каков он сейчас, дальше можно монтировать."""
        kind, item, *_ = piece
        project, last = Project(json.loads(self.project.snapshot())), [0.0]
        stop = threading.Event()
        self.pieces.append(stop)

        def progress(now, total):
            if time.monotonic() - last[0] > 0.2:
                last[0] = time.monotonic()
                GLib.idle_add(lambda: self.pieces and self.piece_note.set_text(f"Клип в файл: {now / total * 100:.0f}%") and False)

        def work():
            with self.piece_lock:
                render.save_piece(project, kind, item, out, progress, stop)

        def end(error=None):
            self.pieces.remove(stop)
            self.piece_note.set_text("")
            if error:
                self.say(f"Клип не сохранился: {getattr(error, 'strerror', None) or error}", 12)
            else:
                done()
            self._idle()
        self.piece_note.set_text("Клип в файл…")
        later(work, lambda r: end(), end, True)

    def copy(self):
        """Ctrl+C: клип можно вставить и здесь, и в любой папке."""
        self._finish_edit()
        kind, _, item = self.project.find(self.selected or "")
        if not item:
            return
        self.held = kind, copy.deepcopy(item)
        if not (piece := self._piece()):
            return
        self.copied = token = object()

        def offer(path):
            if self.copied is token:
                self.clip_uri = Path(path).as_uri()
                Gtk.selection_owner_set(self.clip_owner, Gdk.SELECTION_CLIPBOARD, Gdk.CURRENT_TIME)
                self.say("Клип скопирован: его можно вставить здесь или в любую папку")
        if piece[3]:
            return offer(piece[3])
        folder = media.clips_folder()
        out = folder / piece[2]
        self._save_piece(piece, out, lambda: offer(out))

    def paste(self):
        if not self.held:
            return
        self._finish_edit()
        kind, item = self.held
        new = make(item)
        if new.get("path"):
            new["path"] = self.moved.get(new["path"], new["path"])
            if not os.path.exists(new["path"]):
                return self.say("Файла этого клипа больше нет")
            if new["path"] not in self.project.data["media"]:
                self.project.data["media"].append(new["path"])
                self._load(new["path"])
        index = len(self.project.clips)
        if kind == "clips":
            new["trans"] = None
            index = next((i + (self.head >= (p.at + p.end) / 2) for i, p in enumerate(self.line.places) if p.at <= self.head < p.end), index)
        else:
            new["start"] = self.head / self.project.fps
        self.project.edit(lambda: self.project.data[kind].insert(index if kind == "clips" else len(self.project.data[kind]), new), ripple=kind == "clips")
        self.selected = self.line.selected = new["id"]
        self.changed()
        self._gather()

    def to_desktop(self):
        """Клип файлом на рабочий стол."""
        self._finish_edit()
        if piece := self._piece():
            self._drop_piece(piece, GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP) or str(Path.home()))

    def _drop_piece(self, piece, folder):
        stem, tail = os.path.splitext(piece[2])
        out = free_name(Path(folder), stem, tail)
        self._save_piece(piece, out, lambda: self.say(f"Готово: «{out.name}», папка {out.parent.name}", 8))

    def pull(self, id, event):
        """Клип вытащили мышью за окно: папка, на которую его бросят, скажет, куда писать файл (протокол XDS)."""
        if not (piece := self._piece(id)):
            return
        area = self.line.area
        context = area.drag_begin_with_coordinates(Gtk.TargetList.new([Gtk.TargetEntry.new(XDS, 0, 7)]), Gdk.DragAction.COPY, 1, event, -1, -1)
        if not context:
            return
        try:
            shot = piece[1].get("path") and media.kind_of(piece[1]["path"]) != "sound" and media.thumb(piece[1]["path"])
            pb = GdkPixbuf.Pixbuf.new_from_file_at_size(shot, 128, 96) if shot else icon("music" if piece[0] == "sounds" else "background", 48)
            Gtk.drag_set_icon_pixbuf(context, pb, 10, 10)
        except (GLib.Error, ValueError, OSError):
            pass
        self.get_display().sync()
        self.pulled = piece, XProperty(context.get_source_window().get_xid())
        self.pulled[1].write(piece[2])

    def _pulled(self, area, context, data, info, when):
        if info != 7 or not self.pulled:
            return
        piece, prop = self.pulled
        if not (where := prop.read()).startswith("file:"):
            return  # ещё только водят над столом: места назначения нет
        self.pulled = None
        folder = os.path.dirname(unquote(urlparse(where).path))
        ok = os.path.isabs(folder) and os.path.isdir(folder) and os.access(folder, os.W_OK)
        data.set(data.get_target(), 8, b"S" if ok else b"E")
        if ok:
            self._drop_piece(piece, folder)
        else:
            self.say("Сюда клип не сохранить. Вытащите его на рабочий стол или в папку")

    def _load(self, path):
        if path in self.tiles or path in self.loading:
            return
        self.loading.add(path)
        source = path
        project = self.project

        def work():
            info = media.probe(path)
            file = media.thumb(path)
            return info, file and GdkPixbuf.Pixbuf.new_from_file(file)

        def done(result):
            self.loading.discard(source)
            if project is not self.project:
                return self._load(source) if source in self.project.data["media"] else None
            path = self.moved.get(source, source)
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
            files = {}
            tile = Tile(os.path.basename(path), files, lambda: self._tile_clicked(tile.path), paint)
            tile.connect("button-press-event", lambda w, e: e.button == 3 and self._forget(tile.path))

            def place(path):
                tile.path, files["files"] = path, [Path(path).as_uri()]
                tile.set_tooltip_text(f"{path}\nНажмите, чтобы добавить в фильм. Правая кнопка — убрать из списка")
            tile.place = place
            place(path)
            self.tiles[path] = tile
            (self.flow_sound if sound else self.flow_media).add(tile)
            tile.get_parent().show_all()

        def failed(e):
            self.loading.discard(source)
            path = self.moved.get(source, source)
            self.say(f"{os.path.basename(path)}: {e}", 8)
            if project is self.project and path in project.data["media"] and os.path.exists(path):
                project.data["media"].remove(path)
        later(work, done, failed)

    def _forget(self, path):
        used = any(c.get("path") == path for c in self.project.clips + self.project.sounds)
        if used:
            return self.say("Этот файл стоит в фильме. Сначала удалите его с ленты")
        self.project.data["media"].remove(path)
        self.project.dropped.add(path)  # копия уйдёт в корзину, когда проект закроют: до того её может вернуть отмена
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
        a, b = sides(self.project.data["aspect"])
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
        place = self.selected, self.tab
        old = self.right.get_children()
        keep = old[0].get_vadjustment().get_value() if old and getattr(self, "_shown", None) == place else 0
        self._shown = place
        for w in old:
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
        if keep:  # панель собрана заново, но осталась на том же месте
            bar = s.get_vadjustment()
            hold = bar.connect("changed", lambda a: a.set_value(keep))
            GLib.timeout_add(150, lambda: bar.disconnect(hold) and False)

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
        self._picked(c, action)
        row.pack_end(c, False, False, 0)
        box.add(row)

    @staticmethod
    def _picked(c, action):
        """Правка перестраивает панель, поэтому ждём, пока список закончит свою работу: иначе он исчезает на ходу, и программа падает."""
        c.connect("changed", lambda w: GLib.idle_add(lambda v: action(v) and False, w.get_active_id()))
        # Колесо прокручивает панель, а не меняет выбор под мышью
        c.connect("scroll-event", lambda w, e: w.stop_emission_by_name("scroll-event") or False)

    def _font(self, box, t):
        """Шрифт титра: каждое название написано своим шрифтом."""
        if self.fonts is None:
            self.fonts = render.fonts()
        rows = Gtk.ListStore(str, str, str)
        rows.append(["", "Как в стиле", "Noto Sans"])
        for name in self.fonts + ([t["font"]] if t["font"] and t["font"] not in self.fonts else []):
            rows.append([name, name, name])
        c = Gtk.ComboBox(model=rows, id_column=0)
        cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, width_chars=15)
        c.pack_start(cell, True)
        c.add_attribute(cell, "text", 1), c.add_attribute(cell, "family", 2)
        c.set_active_id(t["font"])
        self._picked(c, lambda v: self._change(t, font=v))
        row = Gtk.Box(spacing=8)
        row.pack_start(label("Шрифт"), True, True, 0)
        row.pack_end(c, False, False, 0)
        box.add(row)

    def _check(self, box, name, value, action):
        row = Gtk.Box()
        row.pack_start(label(name), True, True, 0)
        s = Gtk.Switch(active=value, can_focus=False)
        s.connect("notify::active", lambda w, p: GLib.idle_add(lambda v: action(v) and False, w.get_active()))  # как в _picked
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
        own = {} if d["aspect"] in ASPECTS else {d["aspect"]: "По рамке обрезки"}
        self._combo(box, "Форма кадра", {**own, "16:9": "16:9 обычная", "9:16": "9:16 для телефона", "1:1": "1:1 квадрат", "4:5": "4:5 лента", "4:3": "4:3"},
                    d["aspect"], lambda v: self._film(aspect=v))
        self._combo(box, "Кадров в секунду", {f: str(f) for f in sorted({24, 25, 30, 50, 60} | {d["fps"]})}, d["fps"], lambda v: self._film(fps=int(v)))
        self._section(box, "Подсказка")
        box.add(label("Нажмите на клип, титр или звук на ленте: здесь появятся его настройки.\n\nКружок между клипами — переход.\n\n"
                      "Пробел — смотреть, M — без звука, S — разрезать, Delete — убрать, стрелки — по кадру, Ctrl+Z — отменить.\n\nКлип можно вытащить с ленты на рабочий стол или скопировать: Ctrl+C.", "dim", wrap=True, max_width_chars=28))

    def _film(self, **values):
        self._finish_edit()
        second = self.head / self.project.fps
        self.project.edit(lambda: self.project.data.update(values))
        self.head = round(second * self.project.fps)
        self.changed()

    def _about_clips(self, box, c):
        if c["kind"] == "color":
            self._section(box, "Фон")
            self._length(box, c)
            row = Gtk.Box(spacing=8)
            for i in (0, 1):
                row.add(self._color(c["colors"][i], lambda v, i=i: c["colors"].__setitem__(i, v)))
            box.add(row)
            return
        video = c["kind"] == "video"
        tabs = [("frame", "crop", "Кадр"), ("look", "wand", "Эффект"), ("color", "sliders", "Цвет")]
        tabs += [("sound", "sound", "Звук"), ("speed", "speed", "Темп")] if video else [("speed", "speed", "Время")]
        tab = self.tab if self.tab in [t[0] for t in tabs] else "frame"
        row, first = css(Gtk.Box(spacing=1, homogeneous=True), "small"), None
        for id, name, text in tabs:
            b = Gtk.RadioButton.new_from_widget(first)
            first = first or b
            b.set_mode(False), b.set_can_focus(False)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            inner.add(Gtk.Image.new_from_pixbuf(icon(name, 18)))
            inner.add(Gtk.Label(label=text))
            b.add(inner)
            b.set_active(id == tab)
            css(b, "flat").connect("toggled", lambda w, i=id: w.get_active() and self._tab(i))
            row.add(b)
        box.add(row)
        box.add(label(os.path.basename(c["path"]), "dim", ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=28))
        getattr(self, "_clip_" + tab)(box, c)

    def _tab(self, id):
        self._finish_edit()
        self.tab = id
        self._frame_mode(False)
        GLib.idle_add(lambda: self._inspector() and False)  # не убирать вкладку, пока она обрабатывает нажатие

    def _length(self, box, c):
        self._slider(box, "Длительность", 0.5, max(20, c["end"]), c["end"], lambda v: f"{v:.1f} с".replace(".", ","), lambda v: c.update(end=v), 0.1, True)

    def _clip_frame(self, box, c):
        def fit(v):
            self.framing = v in ("fill", "move")
            self._change(c, fit=v)
        self._combo(box, "Вид", {"fit": "Целиком", "blur": "Размытые поля", "fill": "Обрезка рамкой", "move": "Движение камеры"}, c["fit"], fit)
        if c["fit"] in ("fill", "move"):
            b = button("crop", None, None, "Готово" if self.framing else "Настроить рамку", cls=("main",) if self.framing else ())
            b.connect("clicked", lambda w: self._frame_mode(not self.framing) or self._inspector())
            box.add(b)
            if self.framing:
                box.add(label("Камера плавно идёт от рамки «Начало» к рамке «Конец». Тяните рамки за середину и за углы." if c["fit"] == "move" else
                              "Тяните любую сторону, угол или всю рамку за середину. В фильм войдёт то, что внутри, остальное отбросится. Угол с Shift сохраняет пропорции.", "dim", wrap=True, max_width_chars=28))
            row = Gtk.Box(spacing=6, homogeneous=True)
            back = button(None, "Вернуть обычную рамку", lambda: self._reset_frame(c), "Сбросить")
            back.set_sensitive(bool(c["crop"] or c["crop2"]))
            row.add(back)
            if c["fit"] == "move":
                row.add(button(None, "Поменять начало и конец: наезд станет отъездом", lambda: self._swap(c), "Наоборот"))
            box.add(row)
            if c["fit"] == "fill" and len(c["crop"] or ()) == 4:
                self._free_frame(box, c)
        self._section(box, "Поворот")
        row = Gtk.Box(spacing=6, homogeneous=True)
        row.add(button("rotate", "Повернуть на 90°", lambda: self._change(c, rotate=(c["rotate"] + 90) % 360, crop=None, crop2=None), "Повернуть"))
        flip = button(None, "Отразить слева направо", None, "Отразить", toggle=True)
        flip.set_active(c["flip"])
        flip.connect("clicked", lambda w: self._change(c, flip=not c["flip"]))
        row.add(flip)
        box.add(row)
        if c["kind"] == "photo" and c["fit"] != "move":
            self._check(box, "Плавное движение", c["burns"], lambda v: self._change(c, burns=v))
        if c["kind"] == "video":
            self._section(box, "Дрожание рук")
            self._check(box, "Стабилизация", c["stab"], lambda v: self._change(c, stab=v))
            if c["stab"] and not media.stable(c["path"]):
                box.add(label("Готовлю в фоне. Экспорт дождётся сам.", "dim", wrap=True, max_width_chars=28))

    def _crop_aspect(self, c):
        """Форма фильма, в которую рамка клипа войдёт без полей."""
        sw, sh = render.turned(media.probe(c["path"]), c)
        _, _, w, h = render.crop_rect(c["crop"], sw, sh, 1)
        return aspect_of(sw * w, sh * h)

    def _free_frame(self, box, c):
        """Кнопки для свободной рамки, когда в фильме несколько клипов или его форму поменяли."""
        try:
            aspect = self._crop_aspect(c)
        except ValueError:
            return
        if aspect != self.project.data["aspect"]:
            box.add(button(None, "Фильм примет форму рамки: у этого клипа не будет полей", lambda: self._film(aspect=aspect), "Фильм по форме рамки"))
        same = [x for x in self.project.clips if x["path"] == c["path"] and x["rotate"] == c["rotate"]]
        if any((x["fit"], x["crop"]) != (c["fit"], c["crop"]) for x in same):
            def apply():
                self._finish_edit()
                self.project.edit(lambda: [x.update(fit="fill", crop=list(c["crop"]), crop2=None) for x in self.project.clips
                                           if x["path"] == c["path"] and x["rotate"] == c["rotate"]])
                self.changed()
            box.add(button(None, "Та же рамка у всех кусков этого видео", apply, "Ко всем кускам видео"))

    def _reset_frame(self, c):
        self._finish_edit()

        def work():
            item = self.project.find(c["id"])[2]
            if len(item["crop"] or ()) == 4 and len(self.project.clips) == 1:  # форму фильма задала рамка: вернуть форму видео
                w, h = render.turned(media.probe(c["path"]), c)
                self.project.data["aspect"] = min(ASPECTS, key=lambda a: abs(ASPECTS[a][0] / ASPECTS[a][1] - w / h))
            item.update(crop=None, crop2=None)
        try:
            self.project.edit(work)
        except ValueError:
            return self.say("Файл этого клипа не открывается")
        self.changed()

    def _clip_look(self, box, c):
        self.look_areas = []
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=3, max_children_per_line=3, valign=Gtk.Align.START)
        for i, (id, (name, _)) in enumerate(render.LOOKS.items()):
            b = css(Gtk.ToggleButton(can_focus=False, active=c["look"] == id, tooltip_text=name), "flat", "look")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            area = Gtk.DrawingArea(width_request=62, height_request=38, halign=Gtk.Align.CENTER)

            def draw(area, cr, i=i):
                from timeline import rounded
                w, h = area.get_allocated_width(), area.get_allocated_height()
                rounded(cr, 0, 0, w, h, 5)
                cr.clip()
                cr.set_source_rgb(0.1, 0.1, 0.12)
                cr.paint()
                if self.sheet and self.sheet[0] == c["id"]:
                    sheet = self.sheet[2]
                    one = sheet.get_width() / len(render.LOOKS)
                    k = max(w / one, h / sheet.get_height())
                    cr.scale(k, k)
                    cr.set_source_surface(sheet, -i * one, 0)
                    cr.rectangle(0, 0, one, sheet.get_height())
                    cr.fill()
            area.connect("draw", draw)
            self.look_areas.append(area)
            inner.add(area)
            inner.add(Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=9))
            b.add(inner)
            b.connect("clicked", lambda w, id=id: GLib.idle_add(lambda: self._change(c, look=id) and False))
            grid.add(b)
        box.add(grid)
        self._everywhere(box, c, ("look",))
        self._sheet(c)

    def _sheet(self, c):
        """Образцы эффектов на кадре самого клипа."""
        key = c["path"], round(self._second(c)), c["rotate"], c["flip"], c["fit"], c["crop"] and tuple(c["crop"])
        if self.sheet and self.sheet[:2] == (c["id"], key) or self.sheet_wait == (c["id"], key):
            return
        self.sheet_wait = id, _ = c["id"], key
        clip, second = {**c, "look": "none", "crop": c["crop"] and c["crop"][:3] if c["fit"] in ("fill", "move") else None}, self._second(c)

        def done(surface):
            if self.sheet_wait == (id, key):
                self.sheet, self.sheet_wait = (id, key, surface), None
                for area in self.look_areas:
                    area.queue_draw()

        def failed(e):
            self.sheet_wait = None
            print("Образцы не вышли:", e, file=sys.stderr)
        later(lambda: render.look_sheet(render.whole(clip, second, 148, 90, "fill")), done, failed, True)

    def _clip_color(self, box, c):
        def auto(v):
            if not v:
                return self._change(c, auto=None)
            self.say("Подбираю цвет и свет…")
            later(lambda: media.analyse(c["path"], c["start"], c["end"]), lambda found: self._later_change(c, auto=found),
                  lambda e: self.say("Не удалось разобрать картинку этого файла"), True)
        self._check(box, "Автоулучшение", bool(c["auto"]), auto)
        percent = lambda v: f"{(v - 1) * 100:+.0f}" if abs(v - 1) > 0.004 else "0"  # noqa: E731
        zero = lambda k: lambda v: f"{v * k:+.0f}" if abs(v * k) >= 0.5 else "0"  # noqa: E731
        self._slider(box, "Яркость", -0.4, 0.4, c["brightness"], zero(250), lambda v: c.update(brightness=v), mark=0)
        self._slider(box, "Контраст", 0.4, 1.6, c["contrast"], percent, lambda v: c.update(contrast=v), mark=1)
        self._slider(box, "Насыщенность", 0, 2, c["saturation"], percent, lambda v: c.update(saturation=v), mark=1)
        self._slider(box, "Холоднее — теплее", -1, 1, c["temp"], zero(100), lambda v: c.update(temp=v), mark=0)
        self._slider(box, "Резкость", 0, 1, c["sharp"], zero(100), lambda v: c.update(sharp=v), mark=0)
        reset = button("undo", None, lambda: self._change(c, **{k: CLIP[k] for k in render.COLORS}), "Вернуть цвета", size=14)
        reset.set_sensitive(any(c[k] != CLIP[k] for k in render.COLORS))
        box.add(reset)
        self._everywhere(box, c, [k for k in render.COLORS if k != "auto"])

    def _everywhere(self, box, c, keys):
        """Одинаковый вид всему фильму."""
        others = [x for x in self.project.clips if x["kind"] != "color" and x["id"] != c["id"]]
        if not others:
            return

        def apply():
            self._finish_edit()
            now = self.project.find(c["id"])[2]
            self.project.edit(lambda: [x.update({k: now[k] for k in keys}) for x in self.project.clips if x["kind"] != "color"])
            self.changed()
            self.say("Готово: так теперь у всех клипов")
        box.add(button(None, "Поставить то же самое всем клипам фильма", apply, "Ко всем клипам"))

    def _later_change(self, item, **values):
        """Правка по итогу фоновой работы: предмета уже может не быть."""
        if self.project.find(item["id"])[2]:
            self._change(item, **values)

    def _clip_sound(self, box, c):
        self._slider(box, "Громкость", 0, 2, c["volume"], lambda v: f"{v * 100:.0f}%", lambda v: c.update(volume=v), mark=1)
        self._check(box, "Без звука", c["mute"], lambda v: self._change(c, mute=v))
        if not c["mute"]:
            self._sound_tools(box, c, c["start"], c["end"])
            box.add(button("music", "Положить звук отдельной полосой", self.detach, "Отделить звук"))

    def _sound_tools(self, box, x, start, end):
        def even(v):
            if not v:
                return self._change(x, gain=1.0)

            def done(level):
                if level is None:
                    self._inspector()
                    return self.say("Здесь тишина, выравнивать нечего")
                self._later_change(x, gain=round(max(0.1, min(8.0, 10 ** ((-16 - level) / 20))), 3))
            later(lambda: media.loudness(x["path"], start, end), done, lambda e: self.say("Не удалось послушать этот файл"), True)
        self._check(box, "Выровнять громкость", x["gain"] != 1.0, even)
        self._slider(box, "Убрать шум", 0, 1, x["denoise"], lambda v: f"{v * 100:.0f}%", lambda v: x.update(denoise=v), mark=0)
        self._combo(box, "Тембр", {k: v[0] for k, v in render.TONES.items()}, x["eq"], lambda v: self._change(x, eq=v))

    def _clip_speed(self, box, c):
        if c["kind"] == "photo":
            self._length(box, c)
        else:
            row = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)  # два ряда: шесть кнопок в один распирают панель
            for i, v in enumerate((0.25, 0.5, 1, 1.5, 2, 4)):
                b = button(None, None, None, f"{v:g}×".replace(".", ","), toggle=True, cls=("tight",))
                b.set_active(c["speed"] == v)
                b.connect("clicked", lambda w, v=v: self._change(c, True, speed=float(v)))
                b.set_hexpand(True)
                row.attach(b, i % 3, i // 3, 1, 1)
            box.add(row)
        try:
            info = media.probe(c["path"])
        except ValueError:
            return
        self._section(box, "О файле")
        facts = [f"{info['w']}×{info['h']}"]
        if c["kind"] == "video":
            facts += [f"{info['fps']:.0f} кадров/с", clock(info["dur"], True)] + (["HDR"] if info.get("hdr") else [])
        box.add(label(" · ".join(facts), "dim", wrap=True, max_width_chars=28))

    # --- рамка на экране ---
    def _frame_mode(self, on):
        if self.framing != on:
            self.framing = on
            self.request_still()
            self.screen.queue_draw()

    def _framed(self):
        """Клип, рамку которого сейчас настраивают."""
        if not self.framing or self.play:
            return None
        kind, _, c = self.project.find(self.selected or "")
        return c if kind == "clips" and c["kind"] != "color" and c["fit"] in ("fill", "move") else None

    def _second(self, c):
        """Какое место файла под указателем. Указатель вне клипа — ближайший край."""
        p = next((p for p in self.line.places if p.clip["id"] == c["id"]), None)
        done = (self.head - p.at) / self.project.fps * c["speed"] if p else 0
        return max(c["start"], min(c["start"] + done, c["end"] - 0.12))

    def _whole_size(self, c):
        sw, sh = render.turned(media.probe(c["path"]), c)
        w, h = max(64, self.screen.get_allocated_width() - 28), max(64, self.screen.get_allocated_height() - 28)
        k = min(w / sw, h / sh, 960 / max(sw, sh))
        return max(32, int(sw * k / 2) * 2), max(32, int(sh * k / 2) * 2)

    def _rects(self, c, w, h):
        a, b = sides(self.project.data["aspect"])
        return list(render.move_rects(c, w, h, a / b)) if c["fit"] == "move" else [render.crop_rect(c["crop"], w, h, a / b)]

    def _whole_view(self):
        """Клип, левый верхний угол картинки, её размер и рамки — если они сейчас на экране."""
        c = self._framed()
        if not c or not self.whole or self.whole[0][0] != c["id"]:
            return None
        s = self.whole[1]
        w, h = s.get_width(), s.get_height()
        x, y = (round((a - b) / 2) for a, b in ((self.screen.get_allocated_width(), w), (self.screen.get_allocated_height(), h)))
        return c, x, y, w, h, self._rects(c, w, h)

    def _draw_whole(self, cr, view):
        c, x0, y0, w, h, rects = view
        cr.save()
        cr.translate(x0, y0)
        cr.set_source_surface(self.whole[1], 0, 0)
        cr.paint()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        shade = rects[0] if len(rects) == 1 else rects[self.grab["i"] if self.grab and "i" in self.grab else 0]
        cr.rectangle(0, 0, w, h)
        cr.rectangle(shade[0] * w, shade[1] * h, shade[2] * w, shade[3] * h)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.fill()
        for i, r in enumerate(rects):
            x, y, rw, rh = r[0] * w, r[1] * h, r[2] * w, r[3] * h
            color = (0.30, 0.72, 0.50) if i == 0 else (0.72, 0.56, 1.0)
            if self.grab and self.grab.get("i") == i:  # трети: удобно ставить лицо
                cr.set_source_rgba(1, 1, 1, 0.35)
                for k in (1 / 3, 2 / 3):
                    cr.rectangle(x + rw * k, y, 1, rh)
                    cr.rectangle(x, y + rh * k, rw, 1)
                cr.fill()
            cr.set_line_width(4)
            cr.set_source_rgba(0, 0, 0, 0.4)
            cr.rectangle(x, y, rw, rh)
            cr.stroke()
            cr.set_line_width(2)
            cr.set_source_rgb(*color)
            cr.rectangle(x, y, rw, rh)
            cr.stroke()
            for cx in (x, x + rw):
                for cy in (y, y + rh):
                    cr.arc(cx, cy, 6.5, 0, 7)
                    cr.set_source_rgb(*color)
                    cr.fill_preserve()
                    cr.set_source_rgb(1, 1, 1)
                    cr.stroke()
        if c["fit"] == "fill":  # ручки на серединах сторон
            x, y, rw, rh = rects[0][0] * w, rects[0][1] * h, rects[0][2] * w, rects[0][3] * h
            for cx, cy, a, b in ((x, y + rh / 2, 6, 24), (x + rw, y + rh / 2, 6, 24), (x + rw / 2, y, 24, 6), (x + rw / 2, y + rh, 24, 6)):
                cr.rectangle(cx - a / 2, cy - b / 2, a, b)
                cr.set_source_rgb(0.30, 0.72, 0.50)
                cr.fill_preserve()
                cr.set_source_rgb(1, 1, 1)
                cr.stroke()
        if len(rects) == 2:
            from gi.repository import PangoCairo
            for i, r in enumerate(rects):  # подписи поверх обеих рамок: одна на верхней кромке, другая на нижней
                x, y, rw, rh = r[0] * w, r[1] * h, r[2] * w, r[3] * h
                lay = self.screen.create_pango_layout("Начало" if i == 0 else "Конец")
                tw, th = lay.get_pixel_size()
                tx, ty = x + (rw - tw) / 2, y + (4 if i == 0 else rh - th - 4)
                cr.rectangle(tx - 6, ty - 3, tw + 12, th + 6)
                cr.set_source_rgb(*((0.13, 0.42, 0.28) if i == 0 else (0.38, 0.26, 0.66)))
                cr.fill()
                cr.set_source_rgb(1, 1, 1)
                cr.move_to(tx, ty)
                PangoCairo.show_layout(cr, lay)
        cr.restore()

    @staticmethod
    def _hit(view, x, y):
        """(номер рамки, угол, сторона или None) под мышью: у стороны вместо одной из координат None. Меньшая рамка важнее: иначе её не взять."""
        c, x0, y0, w, h, rects = view
        order = sorted(range(len(rects)), key=lambda i: rects[i][2])
        for i in order:
            r = rects[i]
            for cx in (0, 1):
                for cy in (0, 1):
                    if abs(x0 + (r[0] + r[2] * cx) * w - x) < 14 and abs(y0 + (r[1] + r[3] * cy) * h - y) < 14:
                        return i, (cx, cy)
        if c["fit"] == "fill":
            r = rects[0]
            left, top, right, bottom = x0 + r[0] * w, y0 + r[1] * h, x0 + (r[0] + r[2]) * w, y0 + (r[1] + r[3]) * h
            if top <= y <= bottom:
                side = min((0, 1), key=lambda k: abs((left, right)[k] - x))
                if abs((left, right)[side] - x) < 10:
                    return 0, (side, None)
            if left <= x <= right:
                side = min((0, 1), key=lambda k: abs((top, bottom)[k] - y))
                if abs((top, bottom)[side] - y) < 10:
                    return 0, (None, side)
        for i in order:
            r = rects[i]
            if 0 <= (x - x0) / w - r[0] <= r[2] and 0 <= (y - y0) / h - r[1] <= r[3]:
                return i, None
        return None

    def _pull_free(self, g, x, y):
        """Свободная рамка: тянется только взятая сторона или угол, остальные стоят. Единственный клип задаёт и форму фильма."""
        c, _, _, w, h, _ = g["view"]
        rect = g["rects"][0]
        edges = [[rect[0], rect[0] + rect[2]], [rect[1], rect[1] + rect[3]]]
        for pair, side, d in zip(edges, g["corner"], ((x - g["at"][0]) / w, (y - g["at"][1]) / h)):
            if side == 0:
                pair[0] = max(0.0, min(pair[1] - 0.1, pair[0] + d))
            elif side == 1:
                pair[1] = min(1.0, max(pair[0] + 0.1, pair[1] + d))
        (left, right), (top, bottom) = edges
        self._set_free(c, [left, top, right - left, bottom - top])

    def _set_free(self, c, rect):
        item = self.project.find(c["id"])[2]

        def work():
            item.update(crop=[round(v, 5) for v in rect], crop2=None)
            if len(self.project.clips) == 1:
                self.project.data["aspect"] = self._crop_aspect(item)
        self.tweak(work)

    def _pull(self, g, x, y, keep=False):
        """Потянули рамку: середина двигает, угол меняет размер, противоположный угол стоит на месте."""
        c, _, _, w, h, _ = g["view"]
        if c["fit"] == "fill" and g["corner"] and (None in g["corner"] or not keep):
            return self._pull_free(g, x, y)
        rx, ry, rw, rh = g["rects"][g["i"]]
        dx, dy = (x - g["at"][0]) / w, (y - g["at"][1]) / h
        if g["corner"] is None:
            new = max(0, min(1 - rw, rx + dx)), max(0, min(1 - rh, ry + dy)), rw
        else:
            cx, cy = g["corner"]
            shape = rh / rw
            ax, ay = rx + rw * (1 - cx), ry + rh * (1 - cy)  # угол, который стоит
            room = min(1 - ax if cx else ax, (1 - ay if cy else ay) / shape)
            grow = max((dx if cx else -dx), (dy if cy else -dy) / shape, key=abs)
            size = max(min(0.1, room), min(room, rw + grow))
            new = ax - (0 if cx else size), ay - (0 if cy else size * shape), size
        if c["fit"] == "fill" and len(c["crop"] or ()) == 4:
            return self._set_free(c, [*new, new[2] * rh / rw])
        rects = [list(r[:3]) for r in g["rects"]]
        rects[g["i"]] = [round(v, 5) for v in new]
        item = self.project.find(c["id"])[2]
        self.tweak(lambda: item.update(crop=rects[0], crop2=rects[1] if len(rects) == 2 else None))

    def _swap(self, c):
        w, h = render.turned(media.probe(c["path"]), c)
        a, b = self._rects(c, w, h)
        self._change(c, crop=list(b[:3]), crop2=list(a[:3]))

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
        self._font(box, t)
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
        if not s["mute"]:
            self._sound_tools(box, s, s["in"], s["out"])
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
        a, b = sides(self.project.data["aspect"])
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
        if c := self._framed():
            try:
                clip, second, size = dict(c), self._second(c), self._whole_size(c)
            except ValueError:
                return
            for k in ("crop", "crop2", "end", "volume"):  # от них картинка целиком не зависит
                clip[k] = CLIP[k]
            key = c["id"], json.dumps(clip, sort_keys=True), round(second, 2), size, bool(c["stab"] and media.stable(c["path"]))
            self.still_job = None
            if self.whole and self.whole[0] == key:
                return self.screen.queue_draw()
            self.still_job = lambda: render.whole(clip, second, *size), lambda s: setattr(self, "whole", (key, s))
        else:
            snap, head, size = self.project.snapshot(), self.head, self._view_size()
            self.still_job = lambda: render.still(Project(json.loads(snap)), head, *size, draft=True), lambda s: setattr(self, "surface", s)
        if not self.still_busy:
            self._next_still()

    def _next_still(self):
        job, self.still_job = self.still_job, None
        if not job:
            return
        self.still_busy = True

        def work():
            try:
                surface = job[0]()
            except Exception as e:
                print("Кадр не собран:", e, file=sys.stderr)
                surface = None
            GLib.idle_add(done, surface)

        def done(surface):
            self.still_busy = False
            if surface and not self.play and self.line.total:
                job[1](surface)
                self.screen.queue_draw()
            self._next_still()
        threading.Thread(target=work, daemon=True).start()

    def _draw_screen(self, area, cr):
        cr.set_source_rgb(0.055, 0.055, 0.066)
        cr.paint()
        w, h = area.get_allocated_width(), area.get_allocated_height()
        if view := self._whole_view():
            return self._draw_whole(cr, view)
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
        if self._framed():
            view = self._whole_view()
            if view and e.type == Gdk.EventType.BUTTON_PRESS and (hit := self._hit(view, e.x, e.y)):
                self.grab = {"at": (e.x, e.y), "moved": False, "title": None, "i": hit[0], "corner": hit[1], "view": view, "rects": view[5]}
                area.queue_draw()
            return
        if e.type == Gdk.EventType._2BUTTON_PRESS:
            self.grab = None
            return self.toggle_full()
        kind, _, t = self.project.find(self.selected or "")
        self.grab = {"at": (e.x, e.y), "moved": False, "title": t if kind == "titles" and not self.play else None, "was": t and (t.get("x"), t.get("y"))}

    def _screen_move(self, area, e):
        g = self.grab
        if not g:
            view = self._whole_view()
            hit = view and self._hit(view, e.x, e.y)
            name = None if not hit else "move" if hit[1] is None else "ns-resize" if hit[1][0] is None else "ew-resize" if hit[1][1] is None else "nwse-resize" if hit[1][0] == hit[1][1] else "nesw-resize"
            if name != getattr(self, "_cursor", None):
                self._cursor = name
                area.get_window().set_cursor(Gdk.Cursor.new_from_name(area.get_display(), name) if name else None)
            return
        if "i" in g:
            if g["moved"] or abs(e.x - g["at"][0]) + abs(e.y - g["at"][1]) > 2:
                g["moved"] = True
                self._pull(g, e.x, e.y, bool(e.state & Gdk.ModifierType.SHIFT_MASK))
            return
        if not g["title"]:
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
        elif g and "i" in g:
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
        def done():
            self._frame_mode(False)
            self._inspector()
        actions = {"z": lambda: self.step("redo" if shift else "undo"), "y": lambda: self.step("redo"), "e": self.export_dialog, "b": self.split,
                   "d": self.duplicate, "c": self.copy, "v": self.paste, "o": self.import_dialog, "i": self.import_dialog, "n": self.new_project, "s": self.save} if ctrl else {
                   "z": self.fit if shift else None, "s": self.split, "f": self.toggle_full, "m": self.mute, "space": self.toggle, "Delete": self.delete, "BackSpace": self.delete,
                   "Left": lambda: self.seek(self.head - (10 if shift else 1), True), "Right": lambda: self.seek(self.head + (10 if shift else 1), True),
                   "Home": lambda: self.seek(0, True), "End": lambda: self.seek(self.line.total - 1, True),
                   "Up": lambda: self._jump(-1), "Down": lambda: self._jump(1),
                   "Return": done if self._framed() else None,
                   "Escape": done if self._framed() else self.toggle_full if self.full else lambda: self.select(None)}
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
        self._remember_window()
        if self.copying or self.pieces:  # окно прячется, а файлы дописываются до конца
            self.closing = True
            self.stop()
            self.save()
            self.hide()
            return True
        self.steady_stop.set()
        if self.light_busy and self.light_busy[0] == "stable":
            self.light_thread.join(2)  # иначе ffmpeg останется работать один
        self.stop()
        self.save()
        self._leave(self.project)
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
        windows[0].closing = False
        windows[0].present()
        GLib.idle_add(lambda: (windows[0].name.select_region(0, 0), windows[0].screen.grab_focus()) and False)
        return windows[0]
    app.connect("activate", lambda a: window())
    app.connect("open", lambda a, files, n, hint: window().add_files([f.get_path() for f in files if f.get_path()]))
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
