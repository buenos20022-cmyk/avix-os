"""Сетка миниатюр, холст просмотра, рамка обрезки и дорожка видео."""
import math
import os
import threading
import time
from bisect import bisect_right
from collections import OrderedDict

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Pango, PangoCairo  # noqa: E402

import core  # noqa: E402

BLUE = (0.10, 0.45, 0.91)
EVENTS = (Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK
          | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)


def run_async(work, done, failed=lambda e: None):
    """work идёт в потоке, done и failed вызываются в потоке окна."""
    def job():
        try:
            result = work()
        except Exception as e:
            GLib.idle_add(lambda error=e: failed(error) and False)
        else:
            GLib.idle_add(lambda: done(result) and False)
    threading.Thread(target=job, daemon=True).start()


def surface_of(im):
    """Картинка Pillow → поверхность cairo."""
    if im.mode == "RGBA":
        pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(im.tobytes()), GdkPixbuf.Colorspace.RGB, True, 8,
                                             im.width, im.height, im.width * 4)
        return Gdk.cairo_surface_create_from_pixbuf(pb, 1, None)
    data = bytearray(im.convert("RGB").convert("RGBX").tobytes("raw", "BGRX"))
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, im.width, im.height, im.width * 4)


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
    cr.close_path()


LAYOUTS = OrderedDict()  # разметка надписи стоит дороже всего остального в кадре сетки


def label(widget, cr, text, x, y, size=10, bold=False, width=None, center=False):
    key = (widget, text, size, bold, width, center)
    layout = LAYOUTS.get(key)
    if layout:
        LAYOUTS.move_to_end(key)
    else:
        layout = LAYOUTS[key] = widget.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription(f"Sans {'Bold ' if bold else ''}{size}"))
        if width:
            layout.set_width(int(width * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            if center:
                layout.set_alignment(Pango.Alignment.CENTER)
        if len(LAYOUTS) > 600:
            LAYOUTS.popitem(last=False)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    return layout.get_pixel_size()


def scroll_delta(event):
    if event.direction == Gdk.ScrollDirection.SMOOTH:
        return event.delta_y
    return {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.DOWN: 1}.get(event.direction, 0)


class Thumbs:
    """Готовит миниатюры в двух потоках. Сначала то, что сейчас на экране.

    Новые миниатюры (а это чтение снимка или видео целиком) ждут, пока прокрутка остановится.
    В простое по одной, с паузами, готовятся и остальные: тогда прокручивать можно сразу."""
    MEMORY = 150_000_000
    QUIET = 0.25

    def __init__(self, library, ready):
        self.library, self.ready = library, ready
        self.cache, self.used = OrderedDict(), 0
        self.moved, self.soon = 0, None
        self.ahead, self.hold = [], lambda: False  # что приготовить заранее и когда с этим подождать
        self.wanted, self.busy = OrderedDict(), set()
        self.cond = threading.Condition()
        for _ in range(2):
            threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._prepare, daemon=True).start()

    def get(self, item, px):
        """Поверхность, False — файл не читается, None — ещё не готова."""
        key = (item.path, item.mtime, px)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        return None

    def want(self, items, px):
        with self.cond:
            self.wanted = OrderedDict((k, i) for i in items
                                      if (k := (i.path, i.mtime, px)) not in self.cache and k not in self.busy)
            self.cond.notify_all()

    def prepare(self, items):
        with self.cond:
            self.ahead = list(reversed(items))
            self.cond.notify_all()

    def _prepare(self):
        core.calm()
        while True:
            with self.cond:
                while not self.ahead:
                    self.cond.wait()
                if self.wanted or self.busy or self.hold() or time.monotonic() - self.moved < 1:
                    self.cond.wait(0.5)
                    continue
                item = self.ahead.pop()
            if self.library.has_thumb(item.path, item.mtime):
                continue
            started = time.monotonic()
            try:
                self.library.thumb(item.path, item.mtime, item.duration)
            except Exception:  # не читается — сетка покажет это сама
                pass
            time.sleep(min(3, 2 * (time.monotonic() - started)))  # не больше трети одного ядра

    def _work(self):
        core.calm()
        while True:
            with self.cond:
                while not self.wanted:
                    self.cond.wait()
                rest = self.moved + self.QUIET - time.monotonic()
                key = next((k for k in self.wanted if rest <= 0 or self.library.has_thumb(*k[:2])), None)
                if not key:
                    self.cond.wait(rest)
                    continue
                item = self.wanted.pop(key)
                self.busy.add(key)
            px = key[2]
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(self.library.thumb(item.path, item.mtime, item.duration))
                w, h = pb.get_width(), pb.get_height()
                k = px / min(w, h)
                # Вытянутые картинки (полоски, чертежи) заполнили бы квадрат кашей, а мелкие размылись бы
                if max(w, h) > 3 * min(w, h) or k > 2:
                    k = min(px / max(w, h), 2)
                w, h = max(1, round(w * k)), max(1, round(h * k))
                pb = pb.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
                cw, ch = min(w, px), min(h, px)
                pb = pb.new_subpixbuf((w - cw) // 2, (h - ch) // 2, cw, ch)
            except Exception:
                pb = None
            GLib.idle_add(self._done, key, pb)

    def _done(self, key, pb):
        with self.cond:
            self.busy.discard(key)
        self.cache[key] = Gdk.cairo_surface_create_from_pixbuf(pb, 1, None) if pb else False
        self.used += self._size(self.cache[key])
        while self.used > self.MEMORY:
            self.used -= self._size(self.cache.popitem(last=False)[1])
        if not self.soon:  # одна перерисовка на все миниатюры, готовые за это время: каждая идёт по сети
            self.soon = GLib.timeout_add(70, self._show)
        return False

    @staticmethod
    def _size(surface):
        return surface.get_stride() * surface.get_height() if surface else 0

    def _show(self):
        self.soon = None
        self.ready()
        return False


class Grid(Gtk.Box):
    """Сетка с заголовками. Рисует только видимое, поэтому десятки тысяч файлов ей не страшны."""
    __gsignals__ = {
        "open-item": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "selection": (GObject.SignalFlags.RUN_LAST, None, ()),
        "menu": (GObject.SignalFlags.RUN_LAST, None, (object, object)),
        "dropped": (GObject.SignalFlags.RUN_LAST, None, (int,)),
    }
    GAP, PAD, HEAD = 4, 12, 42
    HOLD = 300  # мс: столько подержать кнопку на файле, чтобы взять его

    def __init__(self, library):
        super().__init__()
        self.area = Gtk.DrawingArea(can_focus=True, hexpand=True, vexpand=True, has_tooltip=True)
        self.area.add_events(EVENTS)
        self.adj = Gtk.Adjustment()
        self.bar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.adj)
        self.pack_start(self.area, True, True, 0)
        self.pack_start(self.bar, False, False, 0)
        self.thumbs = Thumbs(library, self.area.queue_draw)
        self.groups, self.flat, self.rows, self.tops = [], [], [], []
        self.tile, self.want_tile, self.cols, self.total = 160, 160, 1, 0
        self.selected, self.cursor, self.anchor, self.hover = set(), -1, -1, -1
        self.press = None
        self.hold_timer, self.lifted = 0, -1  # файл, который «подняли» удержанием
        self.drag_items, self.drag_failed, self.drag_inside = [], False, False
        self.band = None    # рамка выделения: [x, y начала в сетке, x, y курсора в окне, что было выбрано и остаётся]
        self.band_before = set()  # весь прежний выбор, его возвращает Esc
        self.band_timer = 0
        self.show_time, self.time_of = False, "taken"
        self.empty = ""
        self.adj.connect("value-changed", lambda a: self._moved())
        a = self.area
        a.connect("size-allocate", lambda w, r: self.layout())
        a.connect("draw", self._draw)
        a.connect("scroll-event", self._scroll)
        a.connect("button-press-event", self._press)
        a.connect("button-release-event", self._release)
        a.connect("motion-notify-event", self._motion)
        a.connect("grab-broken-event", lambda w, e: self._let_go())
        a.connect("leave-notify-event", lambda w, e: self._set_hover(-1))
        a.connect("key-press-event", self._key)
        a.connect("query-tooltip", self._tooltip)
        a.connect("drag-data-get", self._drag_data)
        a.connect("drag-failed", self._drag_fail)
        a.connect("drag-end", self._drag_end)

    def set_groups(self, groups, keep=True):
        paths = {i.path for _, items in groups for i in items}
        current = self.flat[self.cursor].path if 0 <= self.cursor < len(self.flat) else None
        self.groups = groups
        self.flat = [i for _, items in groups for i in items]
        self.cursor = next((n for n, i in enumerate(self.flat) if i.path == current), -1) if current else -1
        self.anchor, self.hover = self.cursor, -1
        self.press = None  # номера файлов сменились: под нажатой кнопкой может быть уже другой
        self._let_go()
        if self.band:
            self.band[4] &= paths
            self.band_before &= paths
        if self.selected - paths:
            self.selected &= paths
            self.emit("selection")
        if not keep:
            self.adj.set_value(0)
        self.layout()

    def _moved(self):
        self.thumbs.moved = time.monotonic()
        if self.band:
            self._band_select()
        self.area.queue_draw()

    def set_tile(self, size):
        self.want_tile = size
        self.layout()

    def layout(self):
        width = self.area.get_allocated_width() - 2 * self.PAD
        height = self.area.get_allocated_height()
        self.cols = max(1, (width + self.GAP) // (self.want_tile + self.GAP))
        self.tile = max(40, (width - self.GAP * (self.cols - 1)) // self.cols)
        self.rows, y, n = [], self.PAD if not (self.groups and self.groups[0][0]) else 0, 0
        for title, items in self.groups:
            if title:
                self.rows.append((y, None, title, len(items)))
                y += self.HEAD
            for start in range(0, len(items), self.cols):
                count = min(self.cols, len(items) - start)
                self.rows.append((y, n, None, count))
                n += count
                y += self.tile + self.GAP
            y += 6
        self.tops = [r[0] for r in self.rows]
        self.total = y + self.PAD
        self.adj.configure(min(self.adj.get_value(), max(0, self.total - height)), 0, max(self.total, height),
                           self.tile / 2, height * 0.9, height)
        self.bar.set_visible(self.total > height)
        self.area.queue_draw()

    def _draw(self, area, cr):
        ctx = area.get_style_context()
        ctx.save()
        ctx.add_class("view")
        w, h = area.get_allocated_width(), area.get_allocated_height()
        Gtk.render_background(ctx, cr, 0, 0, w, h)
        ink = ctx.get_color(Gtk.StateFlags.NORMAL)
        ctx.restore()
        if not self.flat:
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.6)
            label(area, cr, self.empty, 20, h / 2 - 12, 12, width=w - 40, center=True)
            return
        top = self.adj.get_value()
        px = self.tile * area.get_scale_factor()
        visible = []
        for y, start, title, count in self.rows[max(0, bisect_right(self.tops, top) - 1):]:
            y -= top
            if y > h:
                break
            if title:
                cr.set_source_rgba(ink.red, ink.green, ink.blue, 1)
                tw, _ = label(area, cr, title, self.PAD, y + 13, 12, True)
                cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.55)
                label(area, cr, str(count), self.PAD + tw + 10, y + 16, 9)
                continue
            for c in range(count):
                item = self.flat[start + c]
                visible.append(item)
                self._draw_tile(area, cr, start + c, item, self.PAD + c * (self.tile + self.GAP), y, px)
        self.thumbs.want(visible, px)
        if self.band:
            x0, y0, x1, y1 = self._band_rect()
            cr.rectangle(x0 + 0.5, y0 - top + 0.5, x1 - x0, y1 - y0)
            cr.set_source_rgba(*BLUE, 0.18)
            cr.fill_preserve()
            cr.set_source_rgba(*BLUE, 0.9)
            cr.set_line_width(1)
            cr.stroke()

    def _draw_tile(self, area, cr, n, item, x, y, px):
        t = self.tile
        picked = item.path in self.selected
        inset = 8 if picked or n == self.lifted else 0
        cr.save()
        if picked:
            cr.set_source_rgba(*BLUE, 0.22)
            cr.rectangle(x, y, t, t)
            cr.fill()
        cr.rectangle(x + inset, y + inset, t - 2 * inset, t - 2 * inset)
        cr.clip()
        surface = self.thumbs.get(item, px)
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.13)
        cr.paint()
        if surface:
            k = t / px * (t - 2 * inset) / t
            cr.translate(x + t / 2, y + t / 2)
            cr.scale(k, k)
            cr.set_source_surface(surface, -surface.get_width() / 2, -surface.get_height() / 2)
            cr.paint()
        cr.restore()
        if surface is False:
            cr.set_source_rgba(0.5, 0.5, 0.5, 1)
            label(area, cr, item.type_name, x, y + t / 2 - 18, 11, True, t, True)
            label(area, cr, item.name, x + 8, y + t / 2 + 2, 8, False, t - 16, True)
        marks = item.kind == "video" or item.fav or self.show_time
        if marks and surface:
            shade = cairo.LinearGradient(0, y + t - 34, 0, y + t)
            shade.add_color_stop_rgba(0, 0, 0, 0, 0)
            shade.add_color_stop_rgba(1, 0, 0, 0, 0.6)
            cr.set_source(shade)
            cr.rectangle(x + inset, y + t - 34, t - 2 * inset, 34 - inset)
            cr.fill()
        light = 1 if surface else 0.45
        if item.kind == "video":
            cr.set_source_rgb(light, light, light)
            text = core.time_text(item.duration) if item.duration else "Видео"
            cr.move_to(x + t - 64 - inset, y + t - 19 - inset)
            cr.rel_line_to(8, 5)
            cr.rel_line_to(-8, 5)
            cr.close_path()
            cr.fill()
            label(area, cr, text, x + t - 50 - inset, y + t - 22 - inset, 9, True)
        if self.show_time:
            cr.set_source_rgb(light, light, light)
            label(area, cr, core.date_text(getattr(item, self.time_of))[-5:], x + 8 + inset + (20 if item.fav else 0), y + t - 22 - inset, 9)
        if item.fav:
            cr.set_source_rgb(light, light, light)
            self._heart(cr, x + 15 + inset, y + t - 15 - inset, 6)
        if picked or n == self.hover or self.selected:
            cx, cy = x + t - 17, y + 17
            cr.new_path()  # иначе от подписи видео к кружку тянется черта
            cr.arc(cx, cy, 10, 0, 2 * math.pi)
            cr.set_source_rgba(*(BLUE if picked else (0, 0, 0)), 1 if picked else 0.35)
            cr.fill_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.8)
            cr.stroke()
            if picked:
                cr.move_to(cx - 4.5, cy)
                cr.line_to(cx - 1, cy + 4)
                cr.line_to(cx + 5, cy - 3.5)
                cr.stroke()
        if n == self.lifted or n == self.cursor and area.has_focus() and not picked:
            cr.set_source_rgb(*BLUE)
            cr.set_line_width(3)
            cr.rectangle(x + 1.5, y + 1.5, t - 3, t - 3)
            cr.stroke()

    @staticmethod
    def _heart(cr, x, y, s):
        cr.move_to(x, y + s)
        cr.curve_to(x - 2 * s, y - s * 0.3, x - s * 0.9, y - s * 1.5, x, y - s * 0.4)
        cr.curve_to(x + s * 0.9, y - s * 1.5, x + 2 * s, y - s * 0.3, x, y + s)
        cr.fill()

    def hit(self, x, y):
        """(номер файла, попали ли в кружок выбора)"""
        y += self.adj.get_value()
        r = bisect_right(self.tops, y) - 1
        if r < 0 or self.rows[r][1] is None:
            return -1, False
        top, start, _, count = self.rows[r]
        c, dx = divmod(x - self.PAD, self.tile + self.GAP)
        dy = y - top
        if not 0 <= c < count or dx >= self.tile or dy >= self.tile:
            return -1, False
        return start + int(c), dx > self.tile - 34 and dy < 34

    def _scroll(self, w, e):
        if e.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        self.adj.set_value(self.adj.get_value() + scroll_delta(e) * 90)
        return True

    def _set_hover(self, n):
        if n != self.hover:
            self.hover = n
            self.area.queue_draw()

    # ---------- Рамка выделения ----------

    def _band_rect(self):
        x, y, px, py, _ = self.band
        py += self.adj.get_value()
        return min(x, px), min(y, py), max(x, px), max(y, py)

    def _band_select(self):
        x0, y0, x1, y1 = self._band_rect()
        step = self.tile + self.GAP
        first = max(0, math.ceil((x0 - self.PAD - self.tile) / step))
        last = math.floor((x1 - self.PAD) / step)
        paths = set(self.band[4])
        for top, start, _, count in self.rows[max(0, bisect_right(self.tops, y0) - 1):bisect_right(self.tops, y1)]:
            if start is not None and top + self.tile >= y0:
                paths.update(i.path for i in self.flat[start + first:start + min(last + 1, count)])
        self.select(paths)

    def _band_start(self, x, y, state):
        more = state & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK)
        self.band_before = set(self.selected)
        self.band = [x, y + self.adj.get_value(), x, y, set(self.selected) if more else set()]
        self.band_timer = GLib.timeout_add(30, self._band_tick)
        self._set_hover(-1)

    def _band_move(self, x, y, state):
        if not state & Gdk.ModifierType.BUTTON1_MASK:
            self.band_end()  # кнопку отпустили за пределами сетки
        elif [x, y] != self.band[2:4]:
            self.band[2:4] = x, y
            self._band_select()
            self.area.queue_draw()

    def _band_tick(self):
        """Курсор спрашиваем сами: движение за пределами сетки до неё не доходит.
        Рамку довели до края — сетка едет, тем быстрее, чем дальше курсор."""
        win = self.area.get_window()
        if not win or not self.area.get_mapped():
            self.band_end()
            return False
        _, x, y, state = win.get_device_position(win.get_display().get_default_seat().get_pointer())
        self._band_move(x, y, state)
        if not self.band:
            return False
        y, height = self.band[3], self.area.get_allocated_height()
        over = min(y - 16, 0) or max(y - height + 16, 0)
        if over:
            self.adj.set_value(self.adj.get_value() + max(-60, min(60, over * 0.6)))
        return True

    def band_end(self, cancel=False):
        if not self.band:
            return
        self.band = None
        GLib.source_remove(self.band_timer)
        if cancel:
            self.select(self.band_before)
        self.area.queue_draw()

    # ---------- Взять файл удержанием ----------

    def _lift(self):
        self.hold_timer = 0
        if self.press and 0 <= self.press[0] < len(self.flat):
            self.lifted = self.press[0]
            self._set_cursor("grabbing")
            self.area.queue_draw()
        return False

    def _let_go(self):
        if self.hold_timer:
            GLib.source_remove(self.hold_timer)
            self.hold_timer = 0
        if self.lifted >= 0:
            self.lifted = -1
            self._set_cursor(None)
            self.area.queue_draw()
        return False

    def _set_cursor(self, name):
        win = self.area.get_window()
        if win:
            win.set_cursor(Gdk.Cursor.new_from_name(win.get_display(), name) if name else None)

    def _press(self, w, e):
        self.area.grab_focus()
        if e.type != Gdk.EventType.BUTTON_PRESS:
            return True
        n, circle = self.hit(e.x, e.y)
        if e.button == 3 and n >= 0:
            item = self.flat[n]
            if item.path not in self.selected:
                self.select([])
            self.cursor = n
            self.area.queue_draw()
            self.emit("menu", self.chosen() or [item], e)
        elif e.button == 1:
            self._let_go()
            self.press = (n, circle, e.x, e.y, e.state)
            if n >= 0 and not circle:
                self.hold_timer = GLib.timeout_add(self.HOLD, self._lift)
        return True

    def _release(self, w, e):
        press, self.press = self.press, None
        self._let_go()
        if e.button == 1 and self.band:
            self.band_end()
            return True
        if e.button != 1 or not press:
            return False
        n, circle = self.hit(e.x, e.y)
        if n != press[0]:
            return True
        if n < 0:
            self.select([])
            return True
        shift, ctrl = (bool(press[4] & m) for m in (Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.CONTROL_MASK))
        if shift and self.anchor >= 0:
            a, b = sorted((self.anchor, n))
            self.select([i.path for i in self.flat[a:b + 1]], add=True)
        elif ctrl or circle or self.selected:
            self.toggle(n)
        else:
            self.cursor = self.anchor = n
            self.emit("open-item", self.flat[n])
        return True

    def _motion(self, w, e):
        if self.band:
            self._band_move(e.x, e.y, e.state)
            return True
        if self.press and math.hypot(e.x - self.press[2], e.y - self.press[3]) > 10:
            (n, _, x, y, state), self.press = self.press, None
            lifted = n >= 0 and n == self.lifted
            self._let_go()
            # С выбранного или поднятого удержанием файла — вынести копии наружу, с любого другого места — рамка
            chosen = 0 <= n < len(self.flat) and self.flat[n].path in self.selected
            if not (chosen or lifted):
                if self.flat:
                    self._band_start(x, y, state)
                    self._band_move(e.x, e.y, e.state)
                return True
            self.drag_items = self.chosen() if chosen else [self.flat[n]]  # прочий выбор при этом не меняется
            targets = Gtk.TargetList.new([])
            targets.add_uri_targets(0)
            # Только копирование: переместить исходный файл перетаскиванием нельзя
            ctx = self.area.drag_begin_with_coordinates(targets, Gdk.DragAction.COPY, 1, e, -1, -1)
            self.drag_failed = self.drag_inside = False
            hint = Gtk.Window(type=Gtk.WindowType.POPUP)
            hint.add(Gtk.Label(label=f"Скопировать {core.files_text(len(self.drag_items))}", margin=8))
            hint.show_all()
            Gtk.drag_set_icon_widget(ctx, hint, -14, -14)
            return True
        self._set_hover(self.hit(e.x, e.y)[0])
        return False

    def _drag_data(self, w, ctx, data, info, time):
        data.set_uris([GLib.filename_to_uri(i.path) for i in self.drag_items])

    def _drag_fail(self, w, ctx, result):
        self.drag_failed = True
        return False

    def _drag_end(self, w, ctx):
        if not (self.drag_failed or self.drag_inside):  # о копии в папку слева расскажет само копирование
            self.emit("dropped", len(self.drag_items))

    def chosen(self):
        return [i for i in self.flat if i.path in self.selected]

    def select(self, paths, add=False):
        new = (self.selected if add else set()) | set(paths)
        if new != self.selected:
            self.selected = new
            self.emit("selection")
            self.area.queue_draw()

    def toggle(self, n):
        self.selected = self.selected ^ {self.flat[n].path}
        self.cursor = self.anchor = n
        self.emit("selection")
        self.area.queue_draw()

    def focus_item(self, path):
        n = next((n for n, i in enumerate(self.flat) if i.path == path), -1)
        self.cursor = self.anchor = n
        if n >= 0:
            self._reveal(n)
        self.area.grab_focus()

    def _reveal(self, n):
        row = next(r for r in self.rows if r[1] is not None and r[1] <= n < r[1] + r[3])
        self.adj.clamp_page(row[0] - 8, row[0] + self.tile + 8)
        self.area.queue_draw()

    def _key(self, w, e):
        key, ctrl = Gdk.keyval_name(e.keyval), e.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and e.hardware_keycode == 38:  # Ctrl+A в любой раскладке
            self.select([i.path for i in self.flat])
            return True
        if ctrl or not self.flat:
            return False
        if key in ("Page_Up", "Page_Down"):
            self.adj.set_value(self.adj.get_value() + (1 if key == "Page_Down" else -1) * self.adj.get_page_increment())
            return True
        if self.cursor >= 0 and key in ("Return", "KP_Enter"):
            self.emit("open-item", self.flat[self.cursor])
            return True
        if self.cursor >= 0 and key == "space":
            self.toggle(self.cursor)
            return True
        n = max(self.cursor, 0)
        step = {"Left": -1, "Right": 1, "Home": -len(self.flat), "End": len(self.flat)}.get(key)
        if key in ("Up", "Down"):
            rows = [r for r in self.rows if r[1] is not None]
            at = next(i for i, r in enumerate(rows) if r[1] <= n < r[1] + r[3])
            to = min(max(at + (1 if key == "Down" else -1), 0), len(rows) - 1)
            step = rows[to][1] + min(n - rows[at][1], rows[to][3] - 1) - n
        if step is None:
            return False
        self.cursor = self.anchor = 0 if self.cursor < 0 and key != "End" else min(max(n + step, 0), len(self.flat) - 1)
        self._reveal(self.cursor)
        return True

    def _tooltip(self, w, x, y, keyboard, tip):
        n = self.hit(x, y)[0]
        if n < 0 or self.band or self.press:
            return False
        i = self.flat[n]
        tip.set_text(f"{i.name}\n{core.date_text(i.taken)}\n{core.size_text(i.size)}"
                     + (f", {i.width}×{i.height}" if i.width else ""))
        return True


class Canvas(Gtk.DrawingArea):
    """Показывает поверхность на тёмном фоне. Колесо приближает, перетаскивание двигает."""
    __gsignals__ = {"clicked": (GObject.SignalFlags.RUN_LAST, None, ()),
                    "zoomed": (GObject.SignalFlags.RUN_LAST, None, ()),
                    "moved": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self):
        super().__init__(can_focus=True, hexpand=True, vexpand=True)
        self.add_events(EVENTS)
        self.surface = self.small = None
        self.message = ""
        self.zoomable = True
        self.zoom, self.cx, self.cy, self.drag = None, 0.5, 0.5, None  # zoom None — вписать в окно
        self.connect("draw", self._draw)
        self.connect("scroll-event", self._scroll)
        self.connect("button-press-event", self._press)
        self.connect("button-release-event", self._release)
        self.connect("motion-notify-event", self._motion)
        self.connect("size-allocate", lambda w, r: setattr(self, "small", None))

    def put(self, surface, message="", keep=False):
        self.surface, self.small, self.message = surface, None, message
        if not keep:
            self.zoom, self.cx, self.cy, self.ratio = None, 0.5, 0.5, None
            self.emit("zoomed")
        self.queue_draw()

    def fit_scale(self):
        if not self.surface:
            return 1
        w, h = self.surface.get_width(), self.surface.get_height()
        k = min(self.get_allocated_width() / w, self.get_allocated_height() / h)
        return k if not self.zoomable else min(k, 1 / self.get_scale_factor() if max(w, h) > 300 else 2)

    def scale_now(self):
        return self.zoom or self.fit_scale()

    def room(self, surface):
        """Размер, в котором кадр видео встанет в окно точка в точку. Пропорции берутся от первого кадра."""
        w, h = self.ratio = getattr(self, "ratio", None) or (surface.get_width(), surface.get_height())
        f = self.get_scale_factor()
        aw, ah = self.get_allocated_width() * f, self.get_allocated_height() * f
        k = min(aw / w, ah / h)
        return max(16, round(w * k)), max(16, round(h * k))

    def set_zoom(self, value, x=None, y=None):
        if not self.surface or not self.zoomable:
            return
        fit, old = self.fit_scale(), self.scale_now()
        value = min(max(value, fit), max(8, fit))
        if x is not None:  # точка под курсором остаётся на месте
            sw, sh = self.surface.get_width(), self.surface.get_height()
            dx, dy = x - self.get_allocated_width() / 2, y - self.get_allocated_height() / 2
            self.cx += dx / sw * (1 / old - 1 / value)
            self.cy += dy / sh * (1 / old - 1 / value)
        self.zoom = None if value <= fit * 1.001 else value
        self._clamp()
        self.emit("zoomed")
        self.queue_draw()

    def _clamp(self):
        k = self.scale_now()
        for name, size, room in (("cx", self.surface.get_width(), self.get_allocated_width()),
                                 ("cy", self.surface.get_height(), self.get_allocated_height())):
            half = room / (size * k) / 2
            setattr(self, name, 0.5 if half >= 0.5 else min(max(getattr(self, name), half), 1 - half))

    def _draw(self, area, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.09, 0.09, 0.1)
        cr.paint()
        if not self.surface:
            cr.set_source_rgb(0.75, 0.75, 0.75)
            label(self, cr, self.message, 20, h / 2 - 12, 12, width=w - 40, center=True)
            return
        sw, sh, k = self.surface.get_width(), self.surface.get_height(), self.scale_now()
        if self.surface.get_content() != cairo.CONTENT_COLOR:
            # Прозрачное — на сером: видно и белый рисунок, и чёрный
            cr.set_source_rgb(0.42, 0.42, 0.44)
            cr.rectangle(w / 2 - self.cx * sw * k, h / 2 - self.cy * sh * k, sw * k, sh * k)
            cr.fill()
        if self.zoomable and not self.zoom and k < 1:
            # Уменьшенная копия: большое фото не пересчитывается при каждой перерисовке
            f = self.get_scale_factor()
            size = max(1, round(sw * k * f)), max(1, round(sh * k * f))
            if not self.small:
                self.small = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
                c = cairo.Context(self.small)
                c.scale(size[0] / sw, size[1] / sh)
                c.set_source_surface(self.surface)
                c.get_source().set_filter(cairo.FILTER_GOOD)
                c.paint()
            cr.translate(round((w - size[0] / f) / 2), round((h - size[1] / f) / 2))
            cr.scale(1 / f, 1 / f)
            cr.set_source_surface(self.small)
            cr.paint()
            return
        f = self.get_scale_factor()
        if not self.zoomable and abs(k * f - 1) < 0.002:  # кадр видео уже нужного размера: без пересчёта точек
            cr.translate(round((w * f - sw) / 2) / f, round((h * f - sh) / 2) / f)
            cr.scale(1 / f, 1 / f)
            cr.set_source_surface(self.surface)
            cr.get_source().set_filter(cairo.FILTER_NEAREST)
            cr.paint()
            return
        cr.translate(w / 2 - self.cx * sw * k, h / 2 - self.cy * sh * k)
        cr.scale(k, k)
        cr.set_source_surface(self.surface)
        cr.get_source().set_filter(cairo.FILTER_NEAREST if k >= 4 else cairo.FILTER_BILINEAR)
        cr.paint()

    def _scroll(self, w, e):
        self.set_zoom(self.scale_now() * 1.2 ** -scroll_delta(e), e.x, e.y)
        return True

    def _press(self, w, e):
        self.grab_focus()
        if e.button != 1 or not self.surface:
            return False
        if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and self.zoomable:
            self.set_zoom(0.01 if self.zoom else max(1, self.fit_scale() * 2), e.x, e.y)
        elif e.type == Gdk.EventType.BUTTON_PRESS:
            self.drag = (e.x, e.y, self.cx, self.cy)
        return True

    def _release(self, w, e):
        if self.drag and math.hypot(e.x - self.drag[0], e.y - self.drag[1]) < 5:
            self.emit("clicked")
        self.drag = None
        return True

    def _motion(self, w, e):
        self.emit("moved")
        if self.drag and self.zoom:
            x, y, cx, cy = self.drag
            self.cx = cx - (e.x - x) / self.surface.get_width() / self.zoom
            self.cy = cy - (e.y - y) / self.surface.get_height() / self.zoom
            self._clamp()
            self.queue_draw()
        return True


class CropCanvas(Gtk.DrawingArea):
    """Холст правки: картинка и рамка обрезки поверх неё."""
    __gsignals__ = {"crop-changed": (GObject.SignalFlags.RUN_LAST, None, ())}
    PAD = 28

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, can_focus=True)
        self.add_events(EVENTS)
        self.surface, self.edit = None, core.Edit()
        self.baked = True  # повороты уже в картинке (фото); иначе их рисует cairo (видео)
        self.ratio = None
        self.message = "Загрузка…"
        self.drag = None
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)
        self.connect("button-release-event", lambda w, e: setattr(self, "drag", None))
        self.connect("motion-notify-event", self._motion)

    def image_size(self):
        size = self.surface.get_width(), self.surface.get_height()
        return size if self.baked else self.edit.size(*size)

    def frame(self):
        """Где на холсте лежит картинка: x, y, ширина, высота."""
        w, h = self.image_size()
        aw, ah = self.get_allocated_width() - 2 * self.PAD, self.get_allocated_height() - 2 * self.PAD
        k = max(0.01, min(aw / w, ah / h))
        return self.PAD + (aw - w * k) / 2, self.PAD + (ah - h * k) / 2, w * k, h * k

    def rect(self):
        x, y, w, h = self.frame()
        l, t, r, b = self.edit.crop
        return x + l * w, y + t * h, x + r * w, y + b * h

    def _draw(self, area, cr):
        cr.set_source_rgb(0.09, 0.09, 0.1)
        cr.paint()
        if not self.surface:
            cr.set_source_rgb(0.75, 0.75, 0.75)
            label(self, cr, self.message, 20, self.get_allocated_height() / 2 - 12, 12,
                  width=self.get_allocated_width() - 40, center=True)
            return
        x, y, w, h = self.frame()
        sw, sh = self.surface.get_width(), self.surface.get_height()
        cr.save()
        cr.translate(x + w / 2, y + h / 2)
        if self.baked:
            cr.scale(w / sw, h / sh)
        else:
            cr.rotate(math.pi / 2 * self.edit.quarter)
            k = w / self.image_size()[0]
            cr.scale(-k if self.edit.flip else k, k)
        cr.set_source_surface(self.surface, -sw / 2, -sh / 2)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()
        l, t, r, b = self.rect()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(x - 1, y - 1, w + 2, h + 2)
        cr.rectangle(l, t, r - l, b - t)
        cr.set_source_rgba(0.05, 0.05, 0.06, 0.68)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.35)
        cr.set_line_width(1)
        for n in (1, 2):
            cr.move_to(l + (r - l) * n / 3, t)
            cr.line_to(l + (r - l) * n / 3, b)
            cr.move_to(l, t + (b - t) * n / 3)
            cr.line_to(r, t + (b - t) * n / 3)
        cr.stroke()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(l, t, r - l, b - t)
        cr.stroke()
        cr.set_line_width(4)
        n = min(22, (r - l) / 3, (b - t) / 3)
        for px, py, dx, dy in ((l, t, n, n), (r, t, -n, n), (r, b, -n, -n), (l, b, n, -n)):
            cr.move_to(px + dx, py)
            cr.line_to(px, py)
            cr.line_to(px, py + dy)
        mx, my = (l + r) / 2, (t + b) / 2
        for px, py, dx, dy in ((mx, t, n / 2, 0), (mx, b, n / 2, 0), (l, my, 0, n / 2), (r, my, 0, n / 2)):
            cr.move_to(px - dx, py - dy)
            cr.line_to(px + dx, py + dy)
        cr.stroke()

    def _grip(self, x, y):
        l, t, r, b = self.rect()
        if not (l - 16 < x < r + 16 and t - 16 < y < b + 16):
            return None
        near = lambda v, low, high: -1 if abs(v - low) < 16 and abs(v - low) <= abs(v - high) else 1 if abs(v - high) < 16 else 0
        return near(x, l, r), near(y, t, b)

    def _press(self, w, e):
        self.grab_focus()
        grip = self._grip(e.x, e.y) if self.surface and e.button == 1 else None
        if grip:
            self.drag = (grip, e.x, e.y, self.edit.crop)
        return True

    def _motion(self, w, e):
        if not self.surface:
            return True
        if not self.drag:
            grip = self._grip(e.x, e.y)
            name = {None: "default", (0, 0): "move", (-1, 0): "w-resize", (1, 0): "e-resize", (0, -1): "n-resize",
                    (0, 1): "s-resize", (-1, -1): "nw-resize", (1, 1): "se-resize", (1, -1): "ne-resize",
                    (-1, 1): "sw-resize"}[grip]
            self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))
            return True
        (gx, gy), x0, y0, crop = self.drag
        _, _, w, h = self.frame()
        self.set_crop(move_crop(crop, gx, gy, (e.x - x0) / w, (e.y - y0) / h, self._norm_ratio(), (24 / w, 24 / h)))
        return True

    def _norm_ratio(self):
        w, h = self.image_size()
        return self.ratio * h / w if self.ratio else None

    def set_crop(self, crop):
        self.edit = core.replace(self.edit, crop=crop)
        self.emit("crop-changed")
        self.queue_draw()

    def set_ratio(self, ratio):
        """Пропорции рамки. Рамка ужимается вокруг своего центра."""
        self.ratio = ratio
        if ratio and self.surface:
            l, t, r, b = self.edit.crop
            n, w, h = self._norm_ratio(), r - l, b - t
            w, h = (h * n, h) if w / h > n else (w, w / n)
            cx, cy = (l + r) / 2, (t + b) / 2
            self.set_crop((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))


def move_crop(crop, gx, gy, dx, dy, ratio=None, least=(0.02, 0.02)):
    """Новая рамка. gx, gy: -1 левый/верхний край, 1 правый/нижний, 0 — не тронут; (0, 0) двигает всю."""
    l, t, r, b = crop
    if not gx and not gy:
        dx, dy = min(max(dx, -l), 1 - r), min(max(dy, -t), 1 - b)
        return l + dx, t + dy, r + dx, b + dy
    lw, lh = min(least[0], r - l), min(least[1], b - t)
    if gx < 0:
        l = min(max(0, l + dx), r - lw)
    elif gx > 0:
        r = max(min(1, r + dx), l + lw)
    if gy < 0:
        t = min(max(0, t + dy), b - lh)
    elif gy > 0:
        b = max(min(1, b + dy), t + lh)
    if not ratio:
        return l, t, r, b
    # Неподвижны противоположный угол, а у края — середина поперёк
    w, h = r - l, b - t
    if gx and (not gy or w / h > ratio):
        h = w / ratio
    else:
        w = h * ratio
    ax, ay = (r if gx < 0 else l), (b if gy < 0 else t)
    cx, cy = (crop[0] + crop[2]) / 2, (crop[1] + crop[3]) / 2
    room_w = {-1: r, 1: 1 - l, 0: 2 * min(cx, 1 - cx)}[gx]
    room_h = {-1: b, 1: 1 - t, 0: 2 * min(cy, 1 - cy)}[gy]
    k = min(1, room_w / w, room_h / h)
    w, h = w * k, h * k
    l = ax - w if gx < 0 else ax if gx > 0 else cx - w / 2
    t = ay - h if gy < 0 else ay if gy > 0 else cy - h / 2
    return l, t, l + w, t + h


class Timeline(Gtk.DrawingArea):
    """Дорожка видео: кадры, жёлтые края отрезка и место воспроизведения."""
    __gsignals__ = {"seek": (GObject.SignalFlags.RUN_LAST, None, (float,)),
                    "trimmed": (GObject.SignalFlags.RUN_LAST, None, ())}
    EDGE, FRAMES = 14, 10

    def __init__(self):
        super().__init__(height_request=64, hexpand=True)
        self.add_events(EVENTS)
        self.load(1)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)
        self.connect("motion-notify-event", self._motion)
        self.connect("button-release-event", lambda w, e: setattr(self, "drag", None))

    def load(self, duration):
        self.duration, self.start, self.end, self.position = duration, 0.0, duration, 0.0
        self.frames, self.drag = {}, None
        self.queue_draw()

    def _x(self, second):
        return self.EDGE + second / self.duration * (self.get_allocated_width() - 2 * self.EDGE)

    def _second(self, x):
        return min(max(0, (x - self.EDGE) / (self.get_allocated_width() - 2 * self.EDGE)), 1) * self.duration

    def _draw(self, w, cr):
        width, h = self.get_allocated_width(), self.get_allocated_height()
        step = (width - 2 * self.EDGE) / self.FRAMES
        cr.set_source_rgb(0.2, 0.2, 0.22)
        cr.rectangle(self.EDGE, 4, width - 2 * self.EDGE, h - 8)
        cr.fill()
        for n, s in self.frames.items():
            cr.save()
            cr.rectangle(self.EDGE + n * step, 4, step + 1, h - 8)
            cr.clip()
            k = max((step + 1) / s.get_width(), (h - 8) / s.get_height())
            cr.translate(self.EDGE + (n + 0.5) * step, h / 2)
            cr.scale(k, k)
            cr.set_source_surface(s, -s.get_width() / 2, -s.get_height() / 2)
            cr.paint()
            cr.restore()
        a, b = self._x(self.start), self._x(self.end)
        cr.set_source_rgba(0.05, 0.05, 0.06, 0.7)
        cr.rectangle(self.EDGE, 4, a - self.EDGE, h - 8)
        cr.rectangle(b, 4, width - self.EDGE - b, h - 8)
        cr.fill()
        cr.set_source_rgb(1, 0.8, 0.1)
        rounded(cr, a - self.EDGE, 0, b - a + 2 * self.EDGE, h, 6)
        cr.rectangle(a, 4, b - a, h - 8)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.fill()
        cr.set_source_rgb(0.2, 0.15, 0)
        cr.set_line_width(2)
        for x, d in ((a - self.EDGE / 2, 3), (b + self.EDGE / 2, -3)):
            cr.move_to(x + d / 2, h / 2 - 7)
            cr.line_to(x - d / 2, h / 2)
            cr.line_to(x + d / 2, h / 2 + 7)
            cr.stroke()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(self._x(min(max(self.position, self.start), self.end)) - 1.5, 2, 3, h - 4)
        cr.fill()

    def _press(self, w, e):
        if e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS:
            a, b = self._x(self.start), self._x(self.end)
            if e.x <= a + 4 and e.x >= a - self.EDGE - 8:
                self.drag = "start"
            elif b - 4 <= e.x <= b + self.EDGE + 8:
                self.drag = "end"
            else:
                self.drag = "position"
            self._motion(w, e)
        return True

    def _motion(self, w, e):
        if not self.drag:
            return True
        second, least = self._second(e.x), min(0.3, self.duration)
        if self.drag == "start":
            second = self.start = min(second, max(0, self.end - least))
        elif self.drag == "end":
            second = self.end = max(second, min(self.duration, self.start + least))
        else:
            second = min(max(second, self.start), self.end)
        self.position = second
        if self.drag != "position":
            self.emit("trimmed")
        self.emit("seek", second)
        self.queue_draw()
        return True
