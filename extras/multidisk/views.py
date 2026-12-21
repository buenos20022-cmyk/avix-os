"""Видео и PDF на экране просмотра."""
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from player import Player  # noqa: E402

GAP = 14
PAGE_WIDTH = 1000  # шире страницу без просьбы не растягиваем


def clock(seconds) -> str:
    s = int(seconds or 0)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


class VideoView(Gtk.Box):
    def __init__(self, ready, failed):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ready, self.failed = ready, failed
        self.player = self.surface = self.timer = None
        self.updating = False
        self.area = Gtk.DrawingArea()
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.area.connect("draw", self._draw)
        self.area.connect("button-press-event", lambda w, e: self.play_pause())
        self.pack_start(self.area, True, True, 0)
        row = Gtk.Box(spacing=8, margin=8, margin_bottom=0)
        self.play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic", Gtk.IconSize.BUTTON)
        self.play.set_tooltip_text("Пуск и пауза (пробел)")
        self.play.connect("clicked", lambda b: self.play_pause())
        self.time = Gtk.Label(label="0:00")
        self.seeker = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.1)
        self.seeker.set_draw_value(False)
        self.seeker.connect("value-changed", self._seek)
        self.volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.05)
        self.volume.set_draw_value(False)
        self.volume.set_value(0.8)
        self.volume.set_size_request(110, -1)
        self.volume.set_tooltip_text("Громкость")
        self.volume.connect("value-changed", lambda w: self._volume())
        row.pack_start(self.play, False, False, 0)
        row.pack_start(self.time, False, False, 0)
        row.pack_start(self.seeker, True, True, 0)
        row.pack_start(Gtk.Image.new_from_icon_name("audio-volume-high-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        row.pack_start(self.volume, False, False, 0)
        self.pack_start(row, False, False, 0)

    def open(self, uri):
        self.close()
        self.player = Player(uri)
        self._volume()
        self.player.play()
        self.timer = GLib.timeout_add(12, self._poll)

    def close(self):
        if self.timer:
            GLib.source_remove(self.timer)
        if self.player:
            self.player.close()
        self.player = self.surface = self.timer = None

    def _poll(self):
        p = self.player
        surface = p.poll()
        if p.error:
            self.timer = None
            self.failed(RuntimeError(p.error))
            return False
        if surface:
            first, self.surface = self.surface is None, surface
            if first:
                self.ready()
            self.area.queue_draw()
        self._show_time()
        return True

    def _show_time(self):
        p = self.player
        name = "media-playback-pause-symbolic" if p.playing else "media-playback-start-symbolic"
        if self.play.get_image().get_icon_name()[0] != name:
            self.play.set_image(Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON))
        length, at = p.duration(), p.position()
        if not length or at is None or p.pending is not None:
            return
        at = length if p.ended else at
        self.updating = True
        self.seeker.set_range(0, length)
        self.seeker.set_value(at)
        self.updating = False
        text = f"{clock(at)} / {clock(length)}"
        if text != self.time.get_text():
            self.time.set_text(text)

    def _seek(self, widget):
        if self.player and not self.updating:
            self.player.seek(self.seeker.get_value())

    def _volume(self):
        if self.player:
            self.player.volume(self.volume.get_value() ** 3)  # ухо слышит громкость неравномерно

    def play_pause(self):
        if self.player:
            self.player.play(not self.player.playing)

    def skip(self, by):
        at = self.player and self.player.position()
        if at is not None:
            self.player.seek(min(at + by, self.player.duration() or at + by))

    def _draw(self, widget, cr):
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        if self.surface:
            w, h = self.surface.get_width(), self.surface.get_height()
            scale = min(width / w, height / h)
            cr.translate((width - w * scale) / 2, (height - h * scale) / 2)
            cr.scale(scale, scale)
            cr.set_source_surface(self.surface, 0, 0)
            cr.paint()
        return True

    def key(self, name):
        if name == "space":
            self.play_pause()
        elif name in ("comma", "period"):
            self.skip(-5 if name == "comma" else 5)
        else:
            return False
        return True


class PdfView(Gtk.Grid):
    """Страницы одной лентой. Рисуются только видимые и соседние, в отдельном потоке."""

    def __init__(self):
        super().__init__()
        self.doc, self.zoom, self.tops, self.size = None, 1, [], None
        self.pages, self.working = {}, False  # номер страницы: (ширина, картинка)
        self.area = Gtk.DrawingArea(expand=True)
        self.area.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.down, self.side = Gtk.Adjustment(), Gtk.Adjustment()
        for a in (self.down, self.side):
            a.connect("value-changed", lambda a: self.area.queue_draw())
        self.area.connect("draw", self._draw)
        self.area.connect("scroll-event", self._scroll)
        self.area.connect("size-allocate", lambda w, a: self._resized(a))
        self.side_bar = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.side)
        self.attach(self.area, 0, 0, 1, 1)
        self.attach(Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.down), 1, 0, 1, 1)
        self.attach(self.side_bar, 0, 1, 1, 1)
        row = Gtk.Box(spacing=8, margin=8, margin_bottom=0, halign=Gtk.Align.CENTER)
        for icon, tip, by in (("zoom-out-symbolic", "Мельче (−)", 1 / 1.25), ("zoom-in-symbolic", "Крупнее (+)", 1.25)):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(tip)
            b.connect("clicked", lambda b, by=by: self.set_zoom(self.zoom * by))
            row.add(b)
        self.number = Gtk.Label()
        row.add(self.number)
        row.reorder_child(self.number, 1)
        self.attach(row, 0, 2, 2, 1)

    def open(self, doc):
        self.close()
        self.doc, self.zoom = doc, 1
        self.down.set_value(0)
        self._layout()

    def close(self):
        if self.doc:
            # Если страница ещё рисуется, закрытие дождалось бы её и остановило окно
            threading.Thread(target=self.doc.close, daemon=True).start()
        self.doc, self.tops, self.pages = None, [], {}

    def _resized(self, area):
        """Не сразу: если показать полосу прямо во время расстановки, GTK перестаёт двигать ползунки."""
        if self.size != (area.width, area.height):
            self.size = area.width, area.height
            GLib.idle_add(lambda: self._layout() and False)

    def _layout(self):
        """Место каждой страницы. Открытое место остаётся на экране."""
        if not self.doc:
            return
        width, height = self.area.get_allocated_width(), self.area.get_allocated_height()
        if width < 2 or height < 2:
            return
        old, place = self.tops, 0
        if old:
            n = self._page_at(self.down.get_value())
            place = n + (self.down.get_value() - old[n]) / (old[n + 1] - old[n])
        self.page_width = max(80, round(min(width - 2 * GAP, PAGE_WIDTH) * self.zoom))
        self.tops = [0]
        for w, h in self.doc.sizes:
            self.tops.append(self.tops[-1] + self.page_width * h / w + GAP)
        n = min(int(place), len(self.doc.sizes) - 1)
        top = self.tops[n] + (place - n) * (self.tops[n + 1] - self.tops[n])
        total, wide = self.tops[-1] + GAP, self.page_width + 2 * GAP
        self.down.configure(max(0, min(top, total - height)), 0, total, 60, height * 0.9, height)
        self.side.configure(max(0, (wide - width) / 2), 0, max(wide, width), 60, width * 0.9, width)
        self.side_bar.set_visible(wide > width)
        self.area.queue_draw()

    def _page_at(self, y):
        return next((n for n in range(len(self.tops) - 1) if y < self.tops[n + 1]), max(0, len(self.tops) - 2))

    def _visible(self):
        y = self.down.get_value()
        return self._page_at(y), self._page_at(y + self.area.get_allocated_height())

    def _draw(self, widget, cr):
        cr.set_source_rgb(0.32, 0.34, 0.36)
        cr.paint()
        if not self.tops:
            return True
        width = widget.get_allocated_width()
        x = round((width - self.page_width) / 2) if self.page_width + 2 * GAP <= width else GAP - round(self.side.get_value())
        first, last = self._visible()
        for n in range(first, last + 1):
            y = round(self.tops[n] + GAP - self.down.get_value())
            h = self.tops[n + 1] - self.tops[n] - GAP
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(x, y, self.page_width, h)
            cr.fill()
            if n in self.pages:
                picture = self.pages[n][1]
                cr.save()
                cr.translate(x, y)
                cr.scale(self.page_width / picture.get_width(), h / picture.get_height())
                cr.set_source_surface(picture, 0, 0)
                cr.paint()
                cr.restore()
        middle = self._page_at(self.down.get_value() + self.area.get_allocated_height() / 2)
        text = f"Страница {middle + 1} из {len(self.doc.sizes)}"
        if text != self.number.get_text():
            GLib.idle_add(lambda: self.number.set_text(text) and False)
        self._render()
        return True

    def _render(self):
        """Следующая страница, которой ещё нет в нужном размере. Далёкие выбрасывает."""
        if self.working or not self.doc:
            return
        first, last = self._visible()
        near = [n for n in (*range(first, last + 1), last + 1, first - 1) if 0 <= n < len(self.doc.sizes)]
        self.pages = {n: p for n, p in self.pages.items() if n in near}
        width = self.page_width * self.get_scale_factor()
        number = next((n for n in near if self.pages.get(n, (0,))[0] != width), None)
        if number is None:
            return
        self.working = True
        doc = self.doc

        def finish(picture):
            self.working = False
            if doc is self.doc and picture:
                self.pages[number] = (width, picture)
                self.area.queue_draw()
            self._render()
            return False

        threading.Thread(target=lambda: GLib.idle_add(finish, doc.render(number, width)), daemon=True).start()

    def set_zoom(self, zoom):
        self.zoom = max(0.4, min(zoom, 3))
        self._layout()

    def move(self, by):
        self.down.set_value(self.down.get_value() + by)

    def _scroll(self, widget, event):
        smooth, dx, dy = event.get_scroll_deltas()
        if not smooth:
            found, direction = event.get_scroll_direction()
            dy = {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.DOWN: 1}.get(direction, 0)
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if dy:
                self.set_zoom(self.zoom * (1.1 if dy < 0 else 1 / 1.1))
        else:
            self.move(dy * 90)
            self.side.set_value(self.side.get_value() + dx * 90)
        return True

    def key(self, name):
        page = self.down.get_page_increment()
        steps = {"Up": -60, "Down": 60, "Page_Up": -page, "Page_Down": page, "space": page,
                 "Home": -self.down.get_upper(), "End": self.down.get_upper()}
        if name in steps:
            self.move(steps[name])
        elif name in ("plus", "equal", "KP_Add"):
            self.set_zoom(self.zoom * 1.25)
        elif name in ("minus", "KP_Subtract"):
            self.set_zoom(self.zoom / 1.25)
        else:
            return False
        return True
