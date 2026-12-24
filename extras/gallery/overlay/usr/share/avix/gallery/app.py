#!/usr/bin/python3
"""Галерея AVIX: все фото и видео папки пользователя в одном окне (GTK 3)."""
import os
import sys
import threading
import time
import uuid
from collections import Counter

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # запуск с python3 -I свою папку не добавляет
import ai  # noqa: E402
import core  # noqa: E402
from player import Player  # noqa: E402
from widgets import Canvas, CropCanvas, Grid, Timeline, run_async, surface_of  # noqa: E402

APP_ID = "ru.avix.Gallery"
PRG = "avix-gallery"  # совпадает с именем ярлыка и StartupWMClass, иначе док не узнает окно
CSS = b"""
.dark { background: #1c1c1f; color: #f1f1f3; }
.dark label { color: #f1f1f3; }
.dark button { background: #2d2d32; color: #f1f1f3; border: 1px solid #3c3c42; box-shadow: none; text-shadow: none; }
.dark button:hover { background: #3a3a41; }
.dark button:checked, .dark button.main { background: #1a73e8; border-color: #1a73e8; }
.dark button:disabled, .dark button:disabled label { color: #85858c; }
.dark button.main:disabled { background: #2d2d32; border-color: #3c3c42; }
.dark progressbar text { color: #f1f1f3; font-size: 100%; }
.dark .dim { color: #a2a2aa; }
.dark button.changed > label { color: #8ab4f8; }
.dark menu { background: #2d2d32; }
button.off image { color: #e5534b; }
.dark menu menuitem, .dark menu menuitem label { color: #f1f1f3; }
.dark menu menuitem:hover { background: #1a73e8; }
.dark entry, .dark combobox button { background: #2d2d32; color: #f1f1f3; }
.side row { padding: 5px 10px; }
.side row.drop { background: #1a73e8; color: white; }
.side .head { font-weight: bold; font-size: 85%; opacity: 0.6; }
"""
RATIOS = (("Свободно", None), ("Как в исходном", 0), ("1:1 квадрат", 1), ("4:3", 4 / 3), ("3:4", 3 / 4), ("3:2", 3 / 2),
          ("2:3", 2 / 3), ("16:9", 16 / 9), ("9:16", 9 / 16))
VIEWS = (("all", "Вся медиатека", "view-grid-symbolic"), ("photo", "Фото", "image-x-generic-symbolic"),
         ("video", "Видео", "video-x-generic-symbolic"), ("fav", "Избранное", "emblem-favorite-symbolic"),
         ("shots", "Снимки экрана", "video-display-symbolic"), ("dups", "Дубли", "edit-copy-symbolic"))


SPEEDS = (0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2)


def speed_text(rate):
    return f"{rate:g}×".replace(".", ",")


def inside_home(path, home):
    return path != home and core.inside(path, home)


def button(icon=None, tip=None, handler=None, text=None, toggle=False):
    b = (Gtk.ToggleButton if toggle else Gtk.Button)()
    box = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
    if icon:
        box.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
    if text:
        box.add(Gtk.Label(label=text))
    b.add(box)
    b.set_tooltip_text(tip)
    b.set_can_focus(False)
    if handler:
        b.connect("toggled" if toggle else "clicked", lambda w: handler())
    return b


def bar(*widgets, dark=False, spacing=6):
    box = Gtk.Box(spacing=spacing, border_width=6)
    for w in widgets:
        box.pack_start(w, False, False, 0)
    if dark:
        box.get_style_context().add_class("dark")
    return box


def scale(low, high, value, handler, width=-1):
    s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, (high - low) / 100)
    s.set_draw_value(False)
    s.set_value(value)
    s.set_size_request(width, -1)
    s.connect("value-changed", lambda w: handler(w.get_value()))
    return s


def small_label(text="", dim=True):
    lab = Gtk.Label(label=text, xalign=0)
    if dim:
        lab.get_style_context().add_class("dim")
    return lab


class Clip:
    """Видео на экране: проигрыватель и таймер, который забирает кадры."""

    STUCK = 4  # секунд без первого кадра
    alive = 0

    @classmethod
    def _hurry(cls, n):
        """Соседнее видео открывается сразу после закрытия прежнего: приоритет меняем чуть позже и один раз."""
        cls.alive += n
        if cls.alive == max(n, 0):
            GLib.timeout_add(150, lambda: not core.hurry(cls.alive > 0))

    def __init__(self, item, frame, tick, failed):
        self.failed, self.item = failed, item
        self.player = Player(item.path)
        self.frame, self.tick = frame, tick
        self.started, self.copy = time.monotonic(), None
        self.timer = GLib.timeout_add(12, self._poll)
        self.count = 0
        self._hurry(1)

    def _poll(self):
        surface = self.player.poll()
        if surface:
            self.started = None
            self.frame(surface)
        elif self.started and time.monotonic() - self.started > self.STUCK:
            self._retry()
        if self.player.error:
            self.timer = None
            self.failed("Не удалось воспроизвести видео: " + self.player.error)
            return False
        self.count += 1
        if surface or self.count % 10 == 0:
            self.tick()
        return True

    def _retry(self):
        """Редкие видео с iPhone не начинаются: играем временную копию без служебных дорожек."""
        self.started = None
        if self.copy:
            self.player.error = "файл не читается"
            return
        folder = core.Path(GLib.get_user_cache_dir(), PRG, "video")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.copy = copy = str(folder / f"{uuid.uuid4().hex}.mov")

        def done(_):
            if not self.timer:
                core.remove(copy)
                return
            playing, volume, rate = self.player.playing, self.loud, self.player.rate
            self.player.close()
            self.player = Player(copy)
            self.player.volume(volume)
            self.player.speed(rate)
            self.player.play(playing)
            self.started = time.monotonic()

        def failed(e):
            core.remove(copy)
            if self.timer:
                self.player.error = str(e)
        run_async(lambda: core.plain_video(self.item.path, copy), done, failed)

    loud, closed = 1, False

    def volume(self, value):
        self.loud = value
        self.player.volume(value)

    def close(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if not self.closed:
            self.closed = True
            self._hurry(-1)
        self.player.close()
        if self.copy:
            core.remove(self.copy)


class Viewer(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win, self.item, self.clip, self.animation, self.ticket = win, None, None, None, 0
        self.get_style_context().add_class("dark")
        self.title, self.sub = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE), small_label()
        self.sub.set_xalign(0.5)
        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        center.add(self.title)
        center.add(self.sub)
        self.fav = button("emblem-favorite-symbolic", "В избранное", self._fav, toggle=True)
        self.info = button("dialog-information-symbolic", "Сведения (I)", self._info, toggle=True)
        self.revert = button(tip="Вернуть файл, каким он был до правок", text="Вернуть исходный",
                             handler=lambda: win.revert(self.item))
        self.wall = button("preferences-desktop-wallpaper-symbolic", "Сделать обоями", lambda: win.wallpaper(self.item))
        self.top = bar(button("go-previous-symbolic", "Назад к медиатеке (Esc)", win.back, "Медиатека"), dark=True)
        self.top.set_center_widget(center)
        for b in (button("user-trash-symbolic", "В корзину (Delete)", lambda: win.trash([self.item])),
                  button("folder-symbolic", "Показать в папке", lambda: win.show_in_folder(self.item)),
                  button("view-fullscreen-symbolic", "Во весь экран (F)", win.toggle_fullscreen),
                  self.info, self.wall, self.fav, button("document-edit-symbolic", "Изменить (E)", lambda: win.edit(self.item), "Изменить"),
                  self.revert):
            self.top.pack_end(b, False, False, 0)
        self.canvas = Canvas()
        self.canvas.connect("clicked", lambda c: self.play_pause())
        self.canvas.connect("zoomed", lambda c: self._zoom_text())
        self.canvas.connect("size-allocate", lambda c, r: self._fit_later())
        self.fit_timer = None
        overlay = Gtk.Overlay()
        overlay.add(self.canvas)
        self.prev = button("go-previous-symbolic", "Предыдущее (←)", lambda: self.step(-1))
        self.next = button("go-next-symbolic", "Следующее (→)", lambda: self.step(1))
        for b, side in ((self.prev, Gtk.Align.START), (self.next, Gtk.Align.END)):
            b.set_halign(side)
            b.set_valign(Gtk.Align.CENTER)
            b.set_property("margin", 12)
            b.set_size_request(40, 60)
            overlay.add_overlay(b)
        self.leave_full = button("view-restore-symbolic", "Esc или F", win.toggle_fullscreen, "Выйти из полного экрана")
        self.leave_full.set_halign(Gtk.Align.END)
        self.leave_full.set_valign(Gtk.Align.START)
        self.leave_full.set_property("margin", 14)
        self.leave_full.get_child().show_all()
        self.leave_full.set_no_show_all(True)
        overlay.add_overlay(self.leave_full)
        self.canvas.connect("moved", lambda c: self.controls())
        self.hider = None
        overlay.get_style_context().add_class("dark")
        self.details = Gtk.Label(xalign=0, yalign=0, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                 max_width_chars=30, width_chars=30, margin=14)
        self.details.set_can_focus(False)
        self.panel = Gtk.Box()
        self.panel.get_style_context().add_class("dark")
        self.panel.add(self.details)
        self.details.show()
        self.panel.set_no_show_all(True)
        middle = Gtk.Box()
        middle.pack_start(overlay, True, True, 0)
        middle.pack_start(self.panel, False, False, 0)
        # Управление видео
        self.play_button = button("media-playback-start-symbolic", "Пуск и пауза (пробел)", self.play_pause)
        self.clock, self.length = small_label("0:00"), small_label("0:00")
        self.updating = False
        self.seeker = scale(0, 1, 0, self._seek)
        self.volume = scale(0, 1, win.lib.setting("volume", 0.8), self._volume, 110)
        self.muted, self.heard = False, self.volume.get_value() or 0.8  # heard — последняя слышимая громкость
        self.sound_button = button("audio-volume-high-symbolic", None, self.mute)
        self.video_bar = bar(self.play_button, self.clock, dark=True)
        self.video_bar.pack_start(self.seeker, True, True, 0)
        self.rate, self.speed_items = 1, {}
        speeds, group = Gtk.Menu(), None
        for rate in reversed(SPEEDS):
            entry = Gtk.RadioMenuItem.new_with_label_from_widget(group, "Обычная" if rate == 1 else speed_text(rate))
            group = group or entry
            speeds.append(entry)
            self.speed_items[rate] = entry
        self.speed_items[1].set_active(True)
        for rate, entry in self.speed_items.items():
            entry.connect("toggled", lambda m, r=rate: m.get_active() and self.set_speed(r))
        speeds.show_all()
        self.speed_label = Gtk.Label(label=speed_text(1), width_chars=5)
        self.speed_button = Gtk.MenuButton(popup=speeds, direction=Gtk.ArrowType.UP,
                                           tooltip_text="Скорость воспроизведения ( [ медленнее, ] быстрее )")
        self.speed_button.remove(self.speed_button.get_child())
        self.speed_button.add(self.speed_label)
        self.speed_button.set_can_focus(False)
        for w in (self.length, self.speed_button,
                  self.sound_button, self.volume):
            self.video_bar.pack_start(w, False, False, 0)
        self.full_button = button("view-fullscreen-symbolic", "Во весь экран и обратно (F)", win.toggle_fullscreen)
        self.video_bar.pack_start(self.full_button, False, False, 0)
        # Управление масштабом
        self.percent = Gtk.Label(width_chars=6)
        zoom = lambda k: lambda: self.canvas.set_zoom(self.canvas.scale_now() * k)
        self.photo_bar = bar(dark=True)
        self.photo_bar.set_center_widget(bar(
            button("zoom-out-symbolic", "Мельче (−)", zoom(1 / 1.25)), self.percent,
            button("zoom-in-symbolic", "Крупнее (+)", zoom(1.25)),
            button("zoom-fit-best-symbolic", "Вписать в окно (0)", zoom(0)), dark=True))
        for w, grow in ((self.top, False), (middle, True), (self.video_bar, False), (self.photo_bar, False)):
            self.pack_start(w, grow, grow, 0)

    def open(self, item):
        self.close()
        self.item = item
        ticket = self.ticket
        video = item.kind == "video"
        self.title.set_text(item.name)
        self.sub.set_text(core.date_text(item.taken))
        self.loading = True
        self.fav.set_active(item.fav)
        self.loading = False
        self.revert.set_visible(self.win.lib.has_original(item.path))
        self.video_bar.set_visible(video)
        self.photo_bar.set_visible(not video and not self.win.full)
        self.wall.set_visible(not video)
        index, flat = self._index(), self.win.grid.flat
        self.prev.set_visible(index > 0)
        self.next.set_visible(0 <= index < len(flat) - 1)
        self._show_details()
        self.canvas.zoomable = not video
        self.canvas.put(None, "Загрузка…")
        self.canvas.grab_focus()
        if not os.path.exists(item.path):
            self.canvas.put(None, "Файл удалён или перемещён. Нажмите «Сканировать» в медиатеке")
            return
        failed = lambda e: ticket == self.ticket and self.canvas.put(None, str(e))
        if video:
            first = [True]

            def frame(surface):
                self.canvas.put(surface, keep=not first[0])
                if first[0]:
                    first[0] = False
                    self._fit()
            try:
                self.clip = Clip(item, frame, self._tick, failed)
            except (OSError, RuntimeError) as e:
                failed(e)
                return
            self.clip.volume(self.loud())
            self.clip.player.speed(self.rate)
            self.length.set_text(core.time_text(item.duration))
            self._playing(True)
            return
        if item.ext == "gif" and self._open_animation(item.path):
            return

        def done(im):
            if ticket == self.ticket:
                self.canvas.put(surface_of(im))

        def work():
            im = core.load_image(item.path)
            im.thumbnail((8000, 8000))
            return im
        run_async(work, done, failed)

    def _fit_later(self):
        """Окно тянут мышью — размеров десятки, пересчитываем кадр на последнем."""
        if self.fit_timer:
            GLib.source_remove(self.fit_timer)
        self.fit_timer = GLib.timeout_add(150, self._fit)

    def _fit(self):
        if self.fit_timer:
            GLib.source_remove(self.fit_timer)
            self.fit_timer = None
        if self.clip and self.canvas.surface:
            self.clip.player.resize(*self.canvas.room(self.canvas.surface))
        return False

    def _open_animation(self, path):
        try:
            animation = GdkPixbuf.PixbufAnimation.new_from_file(path)
        except GLib.Error:
            return False
        if animation.is_static_image():
            return False
        frames = animation.get_iter(None)

        def show(keep=True):
            self.canvas.put(Gdk.cairo_surface_create_from_pixbuf(frames.get_pixbuf(), 1, None), keep=keep)
            delay = frames.get_delay_time()
            self.animation = GLib.timeout_add(max(20, delay), step) if delay >= 0 else None

        def step():
            frames.advance(None)
            show()
            return False
        show(False)
        return True

    def close(self):
        self.ticket += 1
        if self.animation:
            GLib.source_remove(self.animation)
            self.animation = None
        if self.clip:
            self.clip.close()
            self.clip = None
        self.canvas.surface = self.canvas.small = None

    def controls(self):
        """На полном экране кнопки гаснут через 3 секунды и возвращаются от движения мыши."""
        if self.hider:
            GLib.source_remove(self.hider)
            self.hider = None
        self._opacity(1)
        if self.win.full:
            self.hider = GLib.timeout_add_seconds(3, self._fade)

    def _fade(self):
        self.hider = None
        self._opacity(0)
        return False

    def _opacity(self, value):
        for b in (self.leave_full, self.prev, self.next):
            if b.get_opacity() != value:
                b.set_opacity(value)

    def _index(self):
        return next((n for n, i in enumerate(self.win.grid.flat) if i.path == self.item.path), -1)

    def step(self, by):
        n, flat = self._index(), self.win.grid.flat
        if n >= 0 and 0 <= n + by < len(flat):
            self.open(flat[n + by])

    # Видео

    def play_pause(self):
        if self.clip:
            self._playing(not self.clip.player.playing)

    def _playing(self, on):
        self.clip.player.play(on)
        self._play_icon()

    def _play_icon(self):
        name = "media-playback-pause-symbolic" if self.clip.player.playing else "media-playback-start-symbolic"
        self.play_button.get_child().get_children()[0].set_from_icon_name(name, Gtk.IconSize.BUTTON)

    def _tick(self):
        p = self.clip.player if self.clip else None
        if not p or p.pending is not None:
            return
        length, at = p.duration() or self.item.duration, p.position()
        self._play_icon()
        if length and at is not None:
            self.updating = True
            self.seeker.set_range(0, length)
            self.seeker.set_value(length if p.ended else at)
            self.updating = False
            self.clock.set_text(core.time_text(at))
            self.length.set_text(core.time_text(length))

    def _seek(self, value):
        if self.clip and not self.updating:
            self.clip.player.seek(value)
            self.clock.set_text(core.time_text(value))

    def skip(self, by):
        at = self.clip.player.position()
        if at is not None:
            self.clip.player.seek(min(at + by, self.item.duration or at + by))

    def set_speed(self, rate):
        """Выбранная скорость остаётся и для следующих видео, пока открыта «Галерея»."""
        self.rate = rate
        self.speed_items[rate].set_active(True)
        self.speed_label.set_text(speed_text(rate))
        style = self.speed_button.get_style_context()
        (style.remove_class if rate == 1 else style.add_class)("changed")
        if self.clip:
            self.clip.player.speed(rate)

    def loud(self):
        return 0 if self.muted else self.volume.get_value() ** 3  # ухо слышит громкость неравномерно

    def _volume(self, value):
        self.muted = False  # взялись за ползунок — звук нужен
        self.heard = value or self.heard
        self.show_sound()

    def mute(self):
        """Выключает звук и возвращает прежнюю громкость. Действует и на следующие видео, пока открыта «Галерея»."""
        if not self.muted and not self.volume.get_value():
            self.volume.set_value(self.heard)  # ползунок стоял на нуле
            return
        self.muted = not self.muted
        self.show_sound()

    def show_sound(self):
        silent = not self.loud()
        for b in (self.sound_button, self.win.editor.sound_button):
            b.get_child().get_children()[0].set_from_icon_name(
                "audio-volume-muted-symbolic" if silent else "audio-volume-high-symbolic", Gtk.IconSize.BUTTON)
            b.set_tooltip_text("Включить звук (M)" if silent else "Без звука (M)")
            (b.get_style_context().add_class if silent else b.get_style_context().remove_class)("off")
        for clip in (self.clip, self.win.editor.clip):
            if clip:
                clip.volume(self.loud())

    # Фото

    def _zoom_text(self):
        self.percent.set_text(f"{self.canvas.scale_now() * 100:.0f}%" if self.canvas.surface else "")

    def _fav(self):
        if not self.loading:
            self.win.set_fav([self.item], self.fav.get_active())

    def _info(self):
        self.panel.set_visible(self.info.get_active())

    def _show_details(self):
        i = self.item
        rows = [("Имя", i.name), ("Папка", i.folder.replace(self.win.lib.home, "Папка пользователя", 1)), ("Тип", i.type_name),
                ("Размер файла", core.size_text(i.size)), ("Размеры", f"{i.width} × {i.height}" if i.width else ""),
                ("Длительность", core.time_text(i.duration) if i.duration else ""),
                ("Создано", core.date_text(i.taken)), ("Изменено", core.date_text(i.mtime)), ("Камера", i.camera), ("На снимке", i.content)]
        esc = GLib.markup_escape_text
        self.details.set_markup("\n\n".join(f"<small>{k}</small>\n{esc(v)}" for k, v in rows if v))

    def key(self, name, code):
        if name in ("Left", "Right"):
            self.step(-1 if name == "Left" else 1)
        elif name in ("comma", "period") and self.clip:
            self.skip(-5 if name == "comma" else 5)
        elif code in (34, 35) and self.clip:  # [ и ]
            self.set_speed(SPEEDS[min(max(SPEEDS.index(self.rate) + (1 if code == 35 else -1), 0), len(SPEEDS) - 1)])
        elif code == 58 and self.clip:  # M
            self.mute()
        elif name == "space":
            self.play_pause()
        elif name in ("plus", "equal", "KP_Add"):
            self.canvas.set_zoom(self.canvas.scale_now() * 1.25)
        elif name in ("minus", "KP_Subtract"):
            self.canvas.set_zoom(self.canvas.scale_now() / 1.25)
        elif name in ("0", "KP_0"):
            self.canvas.set_zoom(0)
        elif name == "Delete":
            self.win.trash([self.item])
        elif code == 31:  # I
            self.info.set_active(not self.info.get_active())
        elif code == 26:  # E
            self.win.edit(self.item)
        else:
            return False
        return True


class Editor(Gtk.Box):
    """Правка фото и видео."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win, self.item, self.clip, self.base, self.saving = win, None, None, None, False
        self.ticket, self.render_busy, self.render_again, self.cancel_event = 0, False, False, None
        self.get_style_context().add_class("dark")
        self.canvas = CropCanvas()
        self.canvas.connect("crop-changed", lambda c: self._changed())
        self.cancel_button = button(text="Отмена", tip="Закрыть без сохранения (Esc)", handler=self.leave)
        self.copy_button = button(text="Сохранить копию", tip="Новый файл рядом, исходный не изменится",
                                  handler=lambda: self.save(True))
        self.save_button = button(text="Сохранить", tip="Заменить файл. Исходный можно будет вернуть",
                                  handler=lambda: self.save(False))
        self.save_button.get_style_context().add_class("main")
        self.title = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.top = bar(self.cancel_button)
        self.top.set_center_widget(self.title)
        self.top.pack_end(self.save_button, False, False, 0)
        self.top.pack_end(self.copy_button, False, False, 0)
        # Боковая панель
        turn = lambda f: lambda: self.transform(f)
        grid = Gtk.Grid(row_spacing=6, column_spacing=6, column_homogeneous=True)
        for n, (icon, text, name) in enumerate((("object-rotate-left-symbolic", "Влево", "rotate_left"),
                                                ("object-rotate-right-symbolic", "Вправо", "rotate_right"),
                                                ("object-flip-horizontal-symbolic", "Зеркально", "mirror"),
                                                ("object-flip-vertical-symbolic", "Вверх дном", "mirror_vertical"))):
            b = button(icon, None, turn(name), text)
            b.set_hexpand(True)
            grid.attach(b, n % 2, n // 2, 1, 1)
        self.ratio = Gtk.ComboBoxText()
        for text, _ in RATIOS:
            self.ratio.append_text(text)
        self.ratio.connect("changed", lambda c: self._set_ratio())
        self.size = small_label()
        self.side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=14)
        self.side.set_size_request(250, -1)
        for w in (small_label("Поворот и отражение"), grid, small_label("Пропорции рамки"), self.ratio, self.size):
            self.side.pack_start(w, False, False, 0)
        self.sliders, self.color_box = {}, Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for name, text, low, high, zero in (("angle", "Выравнивание", -45, 45, 0), ("brightness", "Яркость", 0.4, 1.6, 1),
                                            ("contrast", "Контраст", 0.4, 1.6, 1), ("color", "Насыщенность", 0, 2, 1)):
            s = scale(low, high, zero, lambda v, n=name: self._slide(n, v))
            s.add_mark(zero, Gtk.PositionType.BOTTOM, None)
            s.value_label = small_label("0")
            head = Gtk.Box()
            head.pack_start(small_label(text), False, False, 0)
            head.pack_end(s.value_label, False, False, 0)
            self.sliders[name] = (s, zero, (high - zero))
            self.color_box.pack_start(head, False, False, 0)
            self.color_box.pack_start(s, False, False, 0)
        self.side.pack_start(self.color_box, False, False, 0)
        self.reset_button = button(text="Сбросить всё", handler=self.reset)
        self.side.pack_end(self.reset_button, False, False, 0)
        middle = Gtk.Box()
        middle.pack_start(self.canvas, True, True, 0)
        side_scroll = Gtk.ScrolledWindow(hexpand=False, hexpand_set=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        side_scroll.add(self.side)
        side_scroll.get_child().get_style_context().add_class("dark")
        middle.pack_start(side_scroll, False, False, 0)
        # Обрезка видео по времени
        self.line = Timeline()
        self.line.connect("seek", lambda t, second: self._seek(second))
        self.line.connect("trimmed", lambda t: self._changed())
        self.play_button = button("media-playback-start-symbolic", "Проиграть отрезок (пробел)", self.play_pause)
        self.times = Gtk.Label(width_chars=22)
        self.video_bar = bar(self.play_button, spacing=10)
        self.video_bar.pack_start(self.line, True, True, 0)
        self.video_bar.pack_start(self.times, False, False, 0)
        self.sound_button = button("audio-volume-high-symbolic", None, win.viewer.mute)
        self.video_bar.pack_start(self.sound_button, False, False, 0)
        self.progress = Gtk.ProgressBar(show_text=True, margin=8, no_show_all=True)
        for w, grow in ((self.top, False), (middle, True), (self.video_bar, False), (self.progress, False)):
            self.pack_start(w, grow, grow, 0)

    def open(self, item):
        self.close()
        self.item, ticket, video = item, self.ticket, item.kind == "video"
        self.title.set_text(item.name)
        self.video_bar.set_visible(video)
        self.color_box.set_visible(not video)
        self.replaceable = core.can_replace(item.path)
        self.save_button.set_visible(self.replaceable)
        self.canvas.surface, self.canvas.message, self.canvas.baked = None, "Загрузка…", not video
        self.line.load(item.duration or 1)
        self.reset()
        self.canvas.grab_focus()
        failed = lambda e: ticket == self.ticket and self._fail(str(e))
        if video:
            try:
                self.clip = Clip(item, self._frame, self._tick, failed)
                self.clip.volume(self.win.viewer.loud())
            except (OSError, RuntimeError) as e:
                failed(e)
            threading.Thread(target=self._strip, args=(item, ticket), daemon=True).start()
            return

        def work():
            im = core.load_image(item.path)
            full = im.size
            im.thumbnail((1400, 1400))  # для показа; сохраняется полный размер
            return im, full

        def done(result):
            if ticket == self.ticket:
                self.base, self.full = result
                self._render()
        run_async(work, done, failed)

    def _fail(self, text):
        self.canvas.surface, self.canvas.message = None, text
        self.canvas.queue_draw()
        self._changed()

    def close(self):
        self.ticket += 1
        if self.clip:
            self.clip.close()
            self.clip = None
        self.base = self.canvas.surface = None

    def _strip(self, item, ticket):
        """Кадры для дорожки, по одному: длинное видео не читается целиком."""
        for n in range(Timeline.FRAMES):
            if ticket != self.ticket:
                return
            try:
                im = core.video_frame(item.path, item.duration * (n + 0.5) / Timeline.FRAMES, 160)
            except core.GalleryError:
                continue

            def put(n=n, im=im):
                if ticket == self.ticket:
                    self.line.frames[n] = surface_of(im)
                    self.line.queue_draw()
                return False
            GLib.idle_add(put)

    @property
    def edit(self):
        return self.canvas.edit

    def dirty(self):
        return self.edit != core.Edit() or (self.item.kind == "video" and
                                            (self.line.start > 0 or self.line.end < self.line.duration))

    def _changed(self):
        ready = self.canvas.surface is not None and not self.saving
        dirty = self.dirty()
        self.save_button.set_sensitive(ready and dirty)
        self.copy_button.set_sensitive(ready and dirty)
        self.reset_button.set_sensitive(dirty and not self.saving)
        if ready:
            full = (self.item.width, self.item.height) if self.item.kind == "video" else self.full
            l, t, r, b = core.crop_box(self.edit.crop, *self.edit.size(*full))
            self.size.set_text(f"Размер: {r - l} × {b - t}")
        a, b = self.line.start, self.line.end
        self.times.set_text(f"{core.time_text(a)} – {core.time_text(b)}  ({b - a:.1f} с)".replace(".", ","))

    def reset(self):
        self.canvas.edit = core.Edit()
        self.canvas.ratio = None
        self.ratio.set_active(0)
        for s, zero, _ in self.sliders.values():
            s.set_value(zero)
        self.line.start, self.line.end = 0.0, self.line.duration
        self.line.queue_draw()
        self._render()
        self._changed()

    def transform(self, name):
        if self.saving or not self.canvas.surface:
            return
        self.canvas.edit = getattr(self.edit, name)()
        if "rotate" in name and self.canvas.ratio:
            self.canvas.ratio = 1 / self.canvas.ratio  # рамка повернулась вместе с кадром
            n = next((n for n, (_, v) in enumerate(RATIOS) if v and abs(v - self.canvas.ratio) < 1e-6), None)
            if n is not None:
                self.quiet = True
                self.ratio.set_active(n)
                self.quiet = False
        self.quiet = True
        self.sliders["angle"][0].set_value(self.edit.angle)
        self.quiet = False
        self._render()
        self._changed()

    quiet = False

    def _set_ratio(self):
        if self.quiet or not self.canvas.surface:
            return
        value = RATIOS[self.ratio.get_active()][1]
        if value == 0:
            w, h = self.canvas.image_size()
            value = w / h
        self.canvas.set_ratio(value)

    def _slide(self, name, value):
        s, zero, span = self.sliders[name]
        if abs(value - zero) < span * 0.03:
            value = zero
        s.value_label.set_text(f"{value:+.0f}°" if name == "angle" and value else f"{(value - zero) / span * 100:+.0f}" if value != zero else "0")
        if self.quiet or not self.item:
            return
        self.canvas.edit = core.replace(self.edit, **{name: value})
        self._render()
        self._changed()

    def _render(self):
        """Пересчитывает фото в потоке. Пока считается, запоминается только последняя правка."""
        self.canvas.queue_draw()
        if self.base is None:
            return
        if self.render_busy:
            self.render_again = True
            return
        self.render_busy = True
        base, edit, ticket = self.base, self.edit, self.ticket

        def finish(im):
            self.render_busy = False
            if im and ticket == self.ticket:
                self.canvas.surface = surface_of(im)
                self.canvas.queue_draw()
                self._changed()
            if self.render_again:
                self.render_again = False
                self._render()
        run_async(lambda: core.apply_edit(base, edit, crop=False), finish, lambda e: finish(None))

    # Видео

    def _frame(self, surface):
        first = self.canvas.surface is None
        self.canvas.surface = surface
        self.canvas.queue_draw()
        if first:
            self._changed()

    def _tick(self):
        p = self.clip.player if self.clip else None
        if not p or p.pending is not None:
            return
        at = p.position()
        if p.playing and at is not None and at >= self.line.end:
            p.play(False)
        if at is not None and not self.line.drag:
            self.line.position = self.line.end if p.ended else at
            self.line.queue_draw()
        name = "media-playback-pause-symbolic" if p.playing else "media-playback-start-symbolic"
        self.play_button.get_child().get_children()[0].set_from_icon_name(name, Gtk.IconSize.BUTTON)

    def _seek(self, second):
        if self.clip:
            self.clip.player.play(False)
            self.clip.player.seek(min(second, max(0, self.line.duration - 0.05)))

    def play_pause(self):
        if not self.clip or self.saving:
            return
        p = self.clip.player
        if not p.playing and not self.line.start <= self.line.position < self.line.end - 0.1:
            p.seek(self.line.start)
        p.play(not p.playing)

    # Сохранение

    def _busy(self, on):
        self.saving = on
        for w in (self.side, self.video_bar, self.canvas):
            w.set_sensitive(not on)
        self.progress.set_visible(on)
        self.progress.set_fraction(0)
        self.progress.set_text("Сохраняю…")
        self._changed()

    def save(self, as_copy):
        if self.saving or not self.dirty():
            return
        item, edit, start, end = self.item, self.edit, self.line.start, self.line.end
        self.cancel_event = cancel = threading.Event()
        if self.clip:
            self.clip.player.play(False)
        self._busy(True)

        def progress(part):
            def show():
                self.progress.set_fraction(part)
                self.progress.set_text(f"Сохраняю видео… {part * 100:.0f}%")
                return False
            GLib.idle_add(show)

        def work():
            if item.kind == "video":
                return self.win.lib.save_video(item, edit, start, end, as_copy, progress, cancel)
            return self.win.lib.save_photo(item.path, edit, as_copy)

        def done(path):
            self._busy(False)
            self.close()
            self.win.saved(path)

        def failed(e):
            self._busy(False)
            if not cancel.is_set():
                self.win.error("Не удалось сохранить", e)
        run_async(work, done, failed)

    def leave(self):
        if self.saving:
            if self.item.kind == "video":
                self.cancel_event.set()
            return
        if self.dirty() and not self.win.ask("Закрыть без сохранения?", "Правки этого файла пропадут.", "Закрыть"):
            return
        item = self.item
        self.close()
        self.win.open(item)

    def key(self, name, code):
        if name == "space":
            self.play_pause()
            return True
        if code == 58 and self.clip:  # M
            self.win.viewer.mute()
            return True
        return False


class ContentSettings(Gtk.ApplicationWindow):
    """Настройки поиска по содержимому: ключ, какие папки описывать, описывать ли новые снимки сразу.

    Открываются из «Галереи» и из настроек AVIX (app.py --settings)."""

    def __init__(self, app, lib):
        super().__init__(application=app, title="Ключи и поиск по фото", icon_name=PRG, resizable=False,
                         window_position=Gtk.WindowPosition.CENTER)
        self.lib, self.items = lib, lib.items()
        self.keys = {i: ai.Key(v) for i, v in ai.SERVICES.items()}
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=14)
        about = Gtk.Label(xalign=0, wrap=True, max_width_chars=62)
        about.set_markup(
            "Нейросеть один раз опишет снимки, и их можно будет искать словами: «собака», «чек», «море».\n\n"
            "<b>Уменьшенные копии снимков уйдут в интернет</b>, в выбранный сервис и к владельцу модели. Они могут "
            "сохранить их у себя. Имена файлов, дата и место съёмки не отправляются. Не отмечайте папки с паспортами, "
            "документами и личными снимками. Описания хранятся на этом компьютере.")
        box.add(about)
        box.add(Gtk.Label(label="Чем описывать. Ключи хранятся оба, вводить их при переключении не нужно:", xalign=0))
        grid = Gtk.Grid(row_spacing=6, column_spacing=10, margin_start=12)
        self.radios, self.entries, self.models, first = {}, {}, {}, None
        for n, (i, service) in enumerate(ai.SERVICES.items()):
            radio = Gtk.RadioButton(label=service.name, group=first, active=i == ai.service(lib.setting("ai_service")).id)
            first = first or radio
            entry = Gtk.Entry(visibility=False, hexpand=True, input_purpose=Gtk.InputPurpose.PASSWORD, placeholder_text=(
                "Ключ сохранён. Заменить — вставьте новый" if self.keys[i].read() else "Вставьте ключ"))
            radio.connect("toggled", lambda c: c.get_active() and self._count())
            entry.connect("changed", lambda e: self._count())
            grid.attach(radio, 0, n * 2, 1, 1)
            grid.attach(entry, 1, n * 2, 1, 1)
            grid.attach(small_label(service.about), 1, n * 2 + 1, 1, 1)
            model, saved = Gtk.ComboBoxText(tooltip_text="Модель, которая описывает снимки. Цена примерная"), lib.setting("ai_model_" + i, "")
            model.get_cells()[0].set_properties(ellipsize=Pango.EllipsizeMode.END, width_chars=26)
            for id in dict.fromkeys(("", saved)):
                model.append(id, id.removesuffix(":free").split("/")[-1] or "Авто: подберёт сама")
            model.set_active_id(saved)
            grid.attach(model, 2, n * 2, 1, 1)
            self.models[i] = model
            self.radios[i], self.entries[i] = radio, entry
        box.add(grid)
        box.add(Gtk.Label(label="Какие папки описывать:", xalign=0))
        chosen = lib.setting("ai_folders") or []
        self.checks = []
        for folder in lib.folders():
            check = Gtk.CheckButton(label=folder.replace(lib.home + "/", "", 1), active=folder in chosen, margin_start=12)
            check.connect("toggled", lambda c: self._count())
            self.checks.append((folder, check))
            box.add(check)
        self.auto = Gtk.CheckButton(label="Описывать новые снимки сразу, пока открыта «Галерея»", active=lib.setting("ai_auto", True))
        self.auto.connect("toggled", lambda c: self._count())
        box.add(self.auto)
        self.count = small_label()
        self.count.set_line_wrap(True)
        self.count.set_max_width_chars(62)
        box.add(self.count)
        self.off = button(text="Отключить и стереть", handler=self._off, tip="Удалить с компьютера оба ключа и все описания")
        self.off.set_sensitive(any(k.read() for k in self.keys.values()) or any(i.content for i in self.items))
        self.save = button(text="Сохранить", handler=self._save)
        buttons = Gtk.Box(spacing=8, homogeneous=True)
        for b in (self.off, button(text="Отмена", handler=self.close), self.save):
            buttons.pack_start(b, True, True, 0)
        box.add(buttons)
        self.add(box)
        self.connect("key-press-event", lambda w, e: e.keyval == Gdk.KEY_Escape and (self.close() or True))
        self._count()
        self.show_all()
        run_async(lambda: ai.catalog(self.keys["openai"].read()), self._catalog, lambda e: None)  # без сети останется «Авто»

    def _catalog(self, found):
        for i, model in self.models.items():
            had, chosen = {row[1] for row in model.get_model()}, model.get_active_id()
            for id, text in found[i]:
                if id not in had:
                    model.append(id, text)
            model.set_active_id(chosen)

    def folders(self):
        return [f for f, check in self.checks if check.get_active()]

    def service(self):
        return next(ai.SERVICES[i] for i, radio in self.radios.items() if radio.get_active())

    def _count(self):
        service = self.service()
        limit = ("Бесплатно, до 1000 запросов в день, если счёт OpenRouter пополняли, иначе 50. " if service.id == "openrouter"
                 else "Платно: каждый запрос списывает деньги с баланса OpenAI API. ")
        n = sum(not i.content and any(core.inside(i.folder, f) for f in self.folders()) for i in self.items)
        text = "Отметьте хотя бы одну папку." if not self.folders() else "Здесь всё уже описано." if not n else (
            f"Осталось описать: {n}, это запросов: {-(-n // ai.BATCH)}. {limit}"
            + ("Начнётся само, когда открыта «Галерея»." if self.auto.get_active() else "Начать: в «Галерее» меню ⋮, «Описать снимки для поиска»."))
        self.count.set_text(text)
        self.save.set_sensitive(bool(self.folders() and (self.entries[service.id].get_text().strip() or self.keys[service.id].read())))

    def _save(self):
        texts = {i: e.get_text().strip() for i, e in self.entries.items()}
        models = {i: m.get_active_id() or "" for i, m in self.models.items()}
        chosen, folders, auto = self.service(), self.folders(), self.auto.get_active()
        self.save.set_sensitive(False)
        self.count.set_text("Проверяю ключ…")

        def work():
            for i, text in texts.items():  # прежний ключ остаётся, пока сервис не принял новый
                if text:
                    ai.check(ai.SERVICES[i], text)
                    self.keys[i].save(text)
            if not texts[chosen.id]:
                ai.check(chosen, self.keys[chosen.id].read())
            self.lib.set_setting("ai_service", chosen.id)
            for i, model in models.items():
                self.lib.set_setting("ai_model_" + i, model)
            self.lib.set_setting("ai_folders", folders)
            self.lib.set_setting("ai_auto", auto)

        def done(_):
            self._tell()
            self.close()

        def failed(e):
            self._count()
            self.count.set_markup(f"<b>Не сохранено.</b> {GLib.markup_escape_text(str(e))}")
        run_async(work, done, failed)

    def _off(self):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, text="Отключить поиск по содержимому?",
                              secondary_text="Оба ключа и все описания снимков будут удалены с этого компьютера.")
        d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Отключить", Gtk.ResponseType.OK)
        answer = d.run()
        d.destroy()
        if answer == Gtk.ResponseType.OK:
            for key in self.keys.values():
                key.remove()
            self.lib.set_setting("ai_folders", [])
            self.lib.clear_content()
            self._tell()
            self.close()

    def _tell(self):
        for w in self.get_application().get_windows():
            if isinstance(w, Window):
                w.content_changed()


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Галерея", icon_name=PRG)
        self.lib = core.Library()
        self.describing = None
        self.tried, self.paused = set(), False
        self.watches, self.fresh = {}, None
        self.items, self.view, self.opened = [], "all", set()
        self.scanning, self.stop = False, False
        self.dups, self.dup_paths, self.dup_search = [], set(), None  # дубли — списки путей, первый остаётся
        self.full = False
        width, height = self.lib.setting("window", [1120, 700])
        area = Gdk.Display.get_default().get_monitor(0).get_workarea()
        self.set_default_size(min(width, area.width - 20), min(height, area.height - 50))
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.grid = Grid(self.lib)
        self.grid.connect("open-item", lambda g, i: self.open(i))
        self.grid.connect("selection", lambda g: self._selection())
        self.grid.connect("menu", self._menu)
        self.grid.connect("dropped", self._dropped)
        self.viewer = Viewer(self)
        self.editor = Editor(self)
        self.viewer.show_sound()
        self.grid.thumbs.hold = lambda: self.scanning or bool(self.viewer.clip or self.editor.clip)
        self.stack = Gtk.Stack()
        for name, page in (("library", self._library()), ("viewer", self.viewer), ("editor", self.editor)):
            self.stack.add_named(page, name)
        self.add(self.stack)
        self.connect("key-press-event", self._key)
        self.connect("delete-event", lambda w, e: self._quit())
        self.connect("window-state-event", self._state)
        self.show_all()
        self._selection()
        self.viewer.panel.hide()
        self.reload()
        self.grid.area.grab_focus()
        self._scan_tip()
        self.rescan()  # при открытии; дальше — кнопкой или когда в папках с фото что-то появилось

    def _library(self):
        self.search = Gtk.SearchEntry(placeholder_text="Поиск", width_chars=18,
                                      tooltip_text="По имени, папке и содержимому, если оно описано")
        self.search.connect("search-changed", lambda e: self.rebuild(False))
        self.scales, group = {}, None
        scales = Gtk.Box()
        scales.get_style_context().add_class("linked")
        chosen = self.lib.setting("scale", "month")
        for name, text in (("year", "Годы"), ("month", "Месяцы"), ("day", "Дни"), ("all", "Все")):
            b = Gtk.RadioButton.new_with_label_from_widget(group, text)
            b.set_mode(False)
            b.set_can_focus(False)
            group = group or b
            self.scales[name] = b
            b.set_active(name == chosen)
            b.connect("toggled", lambda w, n=name: w.get_active() and self._set("scale", n))
            scales.add(b)
        self.scale_box = scales
        self.sort = Gtk.ComboBoxText()
        for name, text in core.SORTS:
            self.sort.append(name, text)
        self.sort.set_active_id(self.lib.setting("sort", "taken"))
        self.sort.connect("changed", lambda c: self._set("sort", c.get_active_id()))
        self.newest = self.lib.setting("newest", True)
        self.order = button("view-sort-descending-symbolic", None, self._flip_order)
        self.size = scale(100, 300, self.lib.setting("tile", 170), self._tile, 110)
        self.size.set_tooltip_text("Размер миниатюр")
        self.grid.want_tile = int(self.size.get_value())
        menu = Gtk.Menu()
        projects = Gtk.CheckMenuItem(label="Показывать картинки из папок с исходниками (git)")
        projects.set_active(self.lib.setting("projects", False))
        projects.connect("toggled", lambda m: (self.lib.set_setting("projects", m.get_active()), self.rescan()))
        menu.append(projects)
        self.unhide = Gtk.MenuItem(label="Вернуть скрытые папки")
        self.unhide.connect("activate", lambda m: self._hide(None))
        menu.append(self.unhide)
        self.content_item = Gtk.MenuItem(label="Описать снимки для поиска")
        self.content_item.connect("activate", lambda m: self.content_start())
        menu.append(self.content_item)
        content = Gtk.MenuItem(label="Ключи и поиск по фото…")
        content.connect("activate", lambda m: self.content_settings())
        menu.append(content)
        dups = Gtk.MenuItem(label="Найти дубли")
        dups.connect("activate", lambda m: (self._choose("dups"), self._fill_side(), self.find_dups()))
        menu.append(dups)
        default = Gtk.MenuItem(label="Только Изображения, Видео и Документы")
        default.connect("activate", lambda m: self._set_folders(None))
        menu.append(default)
        menu.show_all()
        self.unhide.set_sensitive(bool(self.lib.setting("hidden", [])))
        more = Gtk.MenuButton(popup=menu, image=Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        more.set_can_focus(False)
        self.find_button = button("system-search-symbolic", "Найти (Ctrl+F)", self.find)
        tools = bar(self.search, self.find_button, scales, Gtk.Label(label="Порядок:"), self.sort, self.order)
        tools.pack_end(more, False, False, 0)
        self.scan_button = button("view-refresh-symbolic", None, self.rescan, "Сканировать")
        tools.pack_end(self.scan_button, False, False, 0)
        tools.pack_end(self.size, False, False, 0)
        self.side = Gtk.ListBox()
        self.side.get_style_context().add_class("side")
        self.side.connect("row-activated", lambda b, row: self._choose(row.view))
        self.side.connect("button-press-event", self._side_menu)
        self.side.drag_dest_set(0, None, Gdk.DragAction.COPY)  # файлы из сетки можно бросить на папку слева
        self.side.connect("drag-motion", self._side_over)
        self.side.connect("drag-leave", lambda b, c, t: self._side_mark(None))
        self.side.connect("drag-drop", self._side_drop)
        self.drop_row = None
        side = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        side.add(self.side)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.set_size_request(225, -1)
        left.pack_start(side, True, True, 0)
        add = button("folder-new-symbolic", "Показать в галерее ещё одну папку", self.add_folder, "Добавить папку")
        add.set_property("margin", 6)
        left.pack_start(add, False, False, 0)
        middle = Gtk.Box()
        middle.pack_start(left, False, False, 0)
        middle.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        middle.pack_start(self.grid, True, True, 0)
        self.status = Gtk.Label(xalign=0, margin=6, ellipsize=Pango.EllipsizeMode.END)
        self.picked = bar(button("edit-copy-symbolic", "Выбрать папку и положить туда копии. Исходные файлы останутся на месте",
                                 lambda: self.copy_to(self.grid.chosen()), "Скопировать…"),
                          button("emblem-favorite-symbolic", None, lambda: self._fav_chosen(), "В избранное"),
                          button("user-trash-symbolic", None, lambda: self.trash(self.grid.chosen()), "В корзину"),
                          button(text="Снять выделение", handler=lambda: self.grid.select([])))
        self.content_text = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=70)
        self.content_stop = button(text="Остановить", handler=self._stop_content)
        self.content_bar = bar(self.content_text, self.content_stop)
        self.content_bar.show_all()
        self.content_bar.set_no_show_all(True)
        self.content_bar.hide()
        self.note = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.note_button = button(text="Открыть папку", handler=lambda: self.note_action())
        self.note_bar = bar(self.note_button, button("window-close-symbolic", "Скрыть", self._hide_note))
        self.note_bar.pack_start(self.note, True, True, 4)
        self.note_bar.reorder_child(self.note, 0)
        self.note_bar.show_all()
        self.note_bar.set_no_show_all(True)
        self.note_bar.hide()
        self.note_timer, self.copying = None, None
        bottom = Gtk.Box()
        bottom.pack_start(self.status, True, True, 4)
        self.merge_button = button("edit-copy-symbolic", "В каждой группе останется один файл, остальные — в корзину",
                                   self.merge_all, "Объединить дубли")
        self.merge_button.get_child().show_all()  # сама кнопка видна только в «Дублях»
        self.merge_button.set_no_show_all(True)
        bottom.pack_end(self.merge_button, False, False, 0)
        bottom.pack_end(self.content_bar, False, False, 0)
        bottom.pack_end(self.picked, False, False, 0)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w, grow in ((tools, False), (Gtk.Separator(), False), (middle, True), (Gtk.Separator(), False),
                        (self.note_bar, False), (bottom, False)):
            page.pack_start(w, grow, grow, 0)
        self._order_icon()
        return page

    # ---------- Медиатека ----------

    def _set(self, name, value):
        self.lib.set_setting(name, value)
        self._order_icon()
        self.rebuild(False)

    def _flip_order(self):
        self.newest = not self.newest
        self._set("newest", self.newest)

    def _order_icon(self):
        sort = self.sort.get_active_id()
        words = {"size": ("Сначала большие", "Сначала маленькие"), "name": ("От А до Я", "От Я до А")}.get(
            sort, ("Сначала новые", "Сначала старые"))
        self.order.set_tooltip_text(words[0 if self.newest else 1])
        self.order.get_child().get_children()[0].set_from_icon_name(
            "view-sort-descending-symbolic" if self.newest else "view-sort-ascending-symbolic", Gtk.IconSize.BUTTON)
        self.scale_box.set_sensitive(sort in ("taken", "mtime"))

    def _tile(self, value):
        self.grid.set_tile(int(value))

    def reload(self):
        self.items = self.lib.items()
        here = {i.path for i in self.items}
        self._set_dups([[p for p in g if p in here] for g in self.dups])
        self._fill_side()
        self.rebuild()

    def _scan_tip(self):
        last = self.lib.setting("last_scan", 0)
        self.scan_button.set_tooltip_text("Найти новые фото и видео в папках слева (F5)\nСамо — при открытии и когда в папках появляются файлы\n"
                                          + (f"Последний раз: {core.date_text(last)}" if last else "Ещё не сканировалось"))

    def rescan(self):
        if self.scanning:
            return
        self.scanning = True
        self.scan_button.set_sensitive(False)
        self.status.set_text("Сканирую папки…")
        scope = self.lib.scope()
        shown = [time.monotonic()]

        def progress(done, total):
            if time.monotonic() - shown[0] > 1.5:
                shown[0] = time.monotonic()
                GLib.idle_add(lambda: (self.reload(), self.status.set_text(f"Читаю файлы: {done} из {total}")) and False)

        def done(changed):
            self.scanning = False
            self.scan_button.set_sensitive(True)
            self.lib.set_setting("last_scan", time.time())
            self._scan_tip()
            if changed or not self.items:
                self.reload()
            self._status()
            if scope != self.lib.scope():  # папки поменяли, пока шёл поиск
                self.rescan()
            else:
                self.grid.thumbs.prepare(sorted(self.items, key=lambda i: -i.taken))
                self._watch()
                self.find_dups()
                self.content_auto()

        def failed(e):
            self.scanning = False
            self.scan_button.set_sensitive(True)
            self.status.set_text(f"Не удалось обновить медиатеку: {e}")
        projects = self.lib.setting("projects", False)

        def work():
            core.calm()
            return self.lib.refresh(projects, progress, lambda: self.stop)
        run_async(work, done, failed)

    # ---------- Поиск по содержимому ----------

    def service(self):
        return ai.service(self.lib.setting("ai_service"))

    def key_text(self):
        return ai.Key(self.service()).read()

    def content_left(self):
        """Что ещё не описано в отмеченных папках. Без сохранённых настроек и ключа ничего не отправляется."""
        folders = self.key_text() and self.lib.setting("ai_folders") or []
        return [i for i in self.items if not i.content and (i.path, i.mtime) not in self.tried
                and any(core.inside(i.folder, f) for f in folders)]

    def content_settings(self):
        self.get_application().settings(self)

    def content_changed(self):
        """Настройки сохранили или отключили."""
        self.tried.clear()
        self.paused = False
        if self.describing:
            self.describing.set()
        self.content_bar.hide()
        self.reload()
        self.content_auto()

    def find(self):
        """Лупа: обычный поиск по тому, что набрано. Ничего не отправляет и о ключах не спрашивает."""
        self.search.grab_focus()
        self.rebuild(False)

    def content_start(self):
        """Меню: описать оставшееся."""
        if self.describing:
            return
        if not (self.key_text() and self.lib.setting("ai_folders")):
            self.content_settings()
            return
        self.tried.clear()
        self.paused = False
        items = self.content_left()
        if items:
            self._describe(items)
        else:
            self.status.set_text("Все снимки в отмеченных папках описаны. Ищите словами в строке поиска")
            self.search.grab_focus()

    def content_auto(self):
        if self.lib.setting("ai_auto", True) and not (self.describing or self.paused or self.scanning or self.stop):
            items = self.content_left()
            if items:
                self._describe(sorted(items, key=lambda i: -i.taken), quiet=True)

    def _describe(self, items, quiet=False):
        self.describing = stop = threading.Event()
        service, key = self.service(), self.key_text()
        model = self.lib.setting("ai_model_" + service.id, "")
        self.content_item.set_sensitive(False)
        self.content_text.set_text(f"Связываюсь с {self.service().name}…")
        self.content_text.set_tooltip_text(None)
        self.content_stop.show()
        self.content_bar.show()

        def finish():
            self.describing = None
            self.content_item.set_sensitive(True)
            self.content_bar.hide()
            self.reload()

        def progress(done, seen, total):
            self.tried.update((i.path, i.mtime) for i in items[:seen])  # не вышло — не слать то же самое по кругу
            GLib.idle_add(lambda: self.content_text.set_text(f"Описываю снимки: {seen} из {total}, {service.used.removesuffix(':free').split('/')[-1]}") and False)

        def done(result):
            finish()
            self.status.set_text(f"Описано снимков: {result[0]}" + (f", не вышло: {result[1]}" if result[1] else ""))
            self.content_auto()  # за это время могли появиться новые

        def failed(e):
            finish()
            self.paused = "занято" if isinstance(e, ai.Busy) else True  # True — до меню, настроек или нового открытия
            if quiet and self.paused == "занято":
                GLib.timeout_add_seconds(900, self._again)
            text = str(e) if isinstance(e, ai.AiError) else f"Неожиданная ошибка: {type(e).__name__}"
            if quiet:
                self.content_text.set_text(f"Снимки не описаны. {text}")
                self.content_text.set_tooltip_text(f"{text}\nПовторить: меню ⋮, «Описать снимки для поиска»")
                self.content_stop.hide()
                self.content_bar.show()
            else:
                self.error("Поиск по содержимому не работает", text)

        def work():
            core.calm()
            return ai.run(self.lib, service, key, items, progress, stop, model)
        run_async(work, done, failed)

    def _again(self):
        if self.paused == "занято":
            self.paused = False
            self.content_auto()
        return False

    def _stop_content(self):
        self.paused = True
        self.describing.set()

    # ---------- Новые файлы ----------

    def _watch(self):
        """Следит за папками, где уже есть снимки: так дешевле, чем обходить диск. Новое видно через несколько секунд."""
        wanted = set(self.lib.folders())
        for i in self.items:
            if len(wanted) < 400:
                wanted.add(i.folder)
        for folder in set(self.watches) - wanted:
            self.watches.pop(folder).cancel()
        for folder in wanted - set(self.watches):
            try:
                watch = Gio.File.new_for_path(folder).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            except GLib.Error:
                continue
            watch.connect("changed", self._appeared)
            self.watches[folder] = watch

    def _appeared(self, watch, file, other, event):
        E = Gio.FileMonitorEvent
        if event not in (E.CHANGES_DONE_HINT, E.CREATED, E.DELETED, E.MOVED_IN, E.MOVED_OUT, E.RENAMED):
            return
        if self.fresh:
            GLib.source_remove(self.fresh)
        self.fresh = GLib.timeout_add(4000, self._fresh)  # пока файлы копируются, ждём

    def _fresh(self):
        if self.scanning or self.editor.saving:
            return True
        self.fresh = None
        self.rescan()
        return False

    def _found(self, i, word):
        return word in i.path[len(self.lib.home):].lower() or bool(i.content) and ai.matches(word, i.content)

    def _match(self, i, view):
        if view.startswith("/"):
            return core.inside(i.folder, view)
        return {"all": True, "photo": i.kind == "photo", "video": i.kind == "video", "fav": i.fav,
                "shots": i.screenshot, "dups": i.path in self.dup_paths}[view]

    def _fill_side(self):
        """Разделы и дерево папок. Число у папки — вместе со вложенными."""
        for row in self.side.get_children():
            self.side.remove(row)
        roots = self.lib.folders()
        counts = Counter()
        for i in self.items:
            folder = i.folder
            while inside_home(folder, self.lib.home):
                counts[folder] += 1
                folder = os.path.dirname(folder)
        if self.view.startswith("/") and not counts[self.view] and self.view not in roots:
            self.view = "all"

        def row(text, count=None, icon=None, view=None, tip=None, level=None, children=False):
            r = Gtk.ListBoxRow(activatable=bool(view), selectable=bool(view), tooltip_text=tip)
            box = Gtk.Box(spacing=8)
            if level is not None:
                box.set_spacing(4)
                box.set_margin_start(level * 14)
                arrow = Gtk.EventBox(width_request=20)
                if children:
                    arrow.add(Gtk.Image.new_from_icon_name("pan-down-symbolic" if view in self.opened else "pan-end-symbolic",
                                                           Gtk.IconSize.MENU))
                    arrow.connect("button-press-event", lambda w, e: self._unfold(view))
                box.add(arrow)
            if icon:
                box.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
            lab = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
            if not view:
                lab.get_style_context().add_class("head")
            box.pack_start(lab, True, True, 0)
            if count is not None:
                n = Gtk.Label(label=str(count))
                n.set_opacity(0.55)
                box.pack_end(n, False, False, 0)
            r.add(box)
            r.view = view
            self.side.add(r)
            if view == self.view:
                self.side.select_row(r)

        def branch(path, level):
            inner = sorted((p for p in counts if os.path.dirname(p) == path), key=core.natural)
            row(os.path.basename(path), counts[path], "folder-symbolic", path,
                os.path.relpath(path, self.lib.home), level, bool(inner))
            if path in self.opened:
                for p in inner:
                    branch(p, level + 1)
        for view, text, icon in VIEWS:
            row(text, sum(self._match(i, view) for i in self.items), icon, view)
        row("ПАПКИ")
        for path in roots:
            branch(path, 0)
        self.side.show_all()

    def _unfold(self, path):
        self.opened ^= {path}
        GLib.idle_add(lambda: self._fill_side() and False)
        return True

    def _side_menu(self, box, event):
        row = box.get_row_at_y(int(event.y)) if event.button == 3 else None
        if not row or not (row.view or "").startswith("/"):
            return False
        path = row.view
        entries = [("Открыть в проводнике", lambda: Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path), None))]
        if path in self.lib.folders():
            if len(self.lib.folders()) > 1:
                entries.append(("Убрать папку из галереи", lambda: self._set_folders(
                    [f for f in self.lib.folders() if f != path])))
        else:
            entries.append(("Скрыть папку из галереи", lambda: self._hide(path)))
        self.menu = Gtk.Menu()
        for text, handler in entries:
            entry = Gtk.MenuItem(label=text)
            entry.connect("activate", lambda m, h=handler: h())
            self.menu.append(entry)
        self.menu.show_all()
        self.menu.attach_to_widget(self)
        self.menu.popup_at_pointer(event)
        return True

    def _side_mark(self, row):
        if row is not self.drop_row:
            if self.drop_row:
                self.drop_row.get_style_context().remove_class("drop")
            if row:
                row.get_style_context().add_class("drop")
            self.drop_row = row

    def _side_target(self, ctx, y):
        """Строка папки, куда можно скопировать то, что тащат из сетки."""
        row = self.side.get_row_at_y(y)
        if Gtk.drag_get_source_widget(ctx) is not self.grid.area or self.copying or not row or not (row.view or "").startswith("/"):
            return None
        return row if any(i.folder != row.view for i in self.grid.drag_items) else None

    def _side_over(self, box, ctx, x, y, time):
        row = self._side_target(ctx, y)
        self._side_mark(row)
        Gdk.drag_status(ctx, Gdk.DragAction.COPY if row else 0, time)
        return True

    def _side_drop(self, box, ctx, x, y, time):
        row = self._side_target(ctx, y)
        self._side_mark(None)
        items = list(self.grid.drag_items)
        self.grid.drag_inside = bool(row)
        Gtk.drag_finish(ctx, bool(row), False, time)
        if row:
            self.copy_files([i for i in items if i.folder != row.view], row.view)
        return True

    def _set_folders(self, folders):
        self.lib.set_setting("folders", folders)
        self._fill_side()
        self.rescan()

    def add_folder(self):
        d = Gtk.FileChooserDialog(title="Добавить папку в галерею", transient_for=self, modal=True,
                                  action=Gtk.FileChooserAction.SELECT_FOLDER)
        d.add_button("Отмена", Gtk.ResponseType.CANCEL)
        d.add_button("Добавить", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        d.set_current_folder(self.lib.home)
        path = d.get_filename() if d.run() == Gtk.ResponseType.OK else None
        d.destroy()
        if path:
            self.use_folder(os.path.realpath(path))

    def use_folder(self, path):
        if not inside_home(path, self.lib.home):
            self.error("Эту папку добавить нельзя", "Выберите папку внутри папки пользователя, "
                       "а не её целиком: иначе в галерею попадут значки и картинки программ.")
            return
        self.lib.set_setting("hidden", [h for h in self.lib.setting("hidden", []) if not core.inside(path, h)])
        self.unhide.set_sensitive(bool(self.lib.setting("hidden", [])))
        folders = self.lib.folders()
        parent = next((f for f in folders if core.inside(path, f)), None)
        self.view = path
        if parent:  # уже входит в добавленную: просто раскрываем до неё
            while path != parent:
                path = os.path.dirname(path)
                self.opened.add(path)
            self._set_folders(folders)
        else:
            self._set_folders([f for f in folders if not core.inside(f, path)] + [path])
        self.rebuild(False)

    def _hide(self, folder):
        """Скрывает папку, а без имени возвращает все скрытые."""
        hidden = self.lib.setting("hidden", []) + [folder] if folder else []
        self.lib.set_setting("hidden", hidden)
        self.unhide.set_sensitive(bool(hidden))
        self.rescan()

    def _choose(self, view):
        self.view = view
        self.grid.select([])
        self.rebuild(False)

    def rebuild(self, keep=True):
        words = self.search.get_text().lower().split()
        items = [i for i in self.items if self._match(i, self.view) and all(self._found(i, w) for w in words)]
        sort = self.sort.get_active_id()
        size = next(n for n, b in self.scales.items() if b.get_active())
        self.grid.show_time = size == "day" and sort in ("taken", "mtime")
        self.grid.time_of = "mtime" if sort == "mtime" else "taken"
        self.grid.empty = ("Ничего не найдено" + ("" if any(i.content for i in self.items) else ". Искать по тому, что на снимке: настройки AVIX, «Ключи и поиск по фото»")
                           if words else "Отметьте сердечком то, что хотите видеть здесь"
                           if self.view == "fav" else ("Ищу дубли…" if self.dup_search else "Одинаковых файлов нет")
                           if self.view == "dups" else "Ищу фото и видео…" if self.scanning else "Здесь пока пусто")
        if self.view == "dups":  # каждая группа — одинаковые файлы, первым тот, что останется
            shown = {i.path: i for i in items}
            groups = [[shown[p] for p in g if p in shown] for g in self.dups]
            self.grid.set_groups([(f"{len(g)} одинаковых · {g[0].name}", g) for g in groups if g], keep)
        else:
            self.grid.set_groups(core.arrange(items, sort, self.newest, size), keep)
        self.merge_button.set_visible(self.view == "dups" and bool(self.dups))
        self._status()

    def _selection(self):
        self.picked.set_visible(bool(self.grid.selected))
        self._status()

    def _status(self):
        chosen = self.grid.chosen()
        shown = chosen or self.grid.flat
        photos = sum(i.kind == "photo" for i in shown)
        self.status.set_text(("Выбрано: " if chosen else "") + f"{photos} фото, {len(shown) - photos} видео, "
                             + core.size_text(sum(i.size for i in shown)))

    def _menu(self, grid, items, event):
        one = items[0] if len(items) == 1 else None
        entries = []
        if one:
            entries += [("Открыть", lambda: self.open(one)), ("Изменить", lambda: self.edit(one)),
                        ("Показать в папке", lambda: self.show_in_folder(one))]
            if one.kind == "photo":
                entries += [("Сделать обоями", lambda: self.wallpaper(one)),
                            ("Копировать изображение", lambda: self.copy(one))]
            if self.lib.has_original(one.path):
                entries.append(("Вернуть исходный", lambda: self.revert(one)))
        if self.key_text() and not self.describing and not all(i.content for i in items):
            entries.append(("Описать для поиска", lambda: self._describe([i for i in items if not i.content])))
        if one and self.view == "dups":
            entries.append(("Оставить только этот", lambda: self.keep_only(one)))
        on = not all(i.fav for i in items)
        entries += [("Скопировать в папку…", lambda: self.copy_to(items)),
                    ("В избранное" if on else "Убрать из избранного", lambda: self.set_fav(items, on)),
                    ("В корзину", lambda: self.trash(items))]
        self.menu = Gtk.Menu()
        for text, handler in entries:
            m = Gtk.MenuItem(label=text)
            m.connect("activate", lambda w, h=handler: h())
            self.menu.append(m)
        self.menu.show_all()
        self.menu.attach_to_widget(self)
        self.menu.popup_at_pointer(event)

    # ---------- Действия ----------

    def open(self, item):
        self.stack.set_visible_child_name("viewer")
        self.viewer.open(item)

    def open_path(self, path):
        """Файл из командной строки или проводника. Он может лежать и вне медиатеки."""
        path = os.path.abspath(path)
        if not core.kind_of(path) or not os.path.isfile(path):
            self.error("Не удалось открыть файл", f"{path}\nЭто не фото и не видео, или файла нет.")
            return
        item = next((i for i in self.items if i.path == path), None)
        if not item:
            self.lib.add(path)
            self.items = self.lib.items()
            item = next(i for i in self.items if i.path == path)
            self.rebuild()
        self.open(item)

    def edit(self, item):
        self.viewer.close()
        self.unfull()
        self.stack.set_visible_child_name("editor")
        self.editor.open(item)

    def back(self):
        path = self.viewer.item.path
        self.viewer.close()
        self.unfull()
        self.stack.set_visible_child_name("library")
        self.grid.focus_item(path)

    def saved(self, path):
        self.reload()
        item = next(i for i in self.items if i.path == path)
        self.open(item)

    def revert(self, item):
        if not self.ask("Вернуть исходный файл?", f"Все правки «{item.name}» пропадут.", "Вернуть"):
            return
        self.viewer.close()
        try:
            self.lib.revert(item.path)
        except (core.GalleryError, OSError) as e:
            self.error("Не удалось вернуть исходный файл", e)
        self.reload()
        if self.stack.get_visible_child_name() == "viewer":
            self.open(next(i for i in self.items if i.path == item.path))

    def set_fav(self, items, on):
        for i in items:
            i.fav = on
            self.lib.set_fav(i.path, on)
        self._fill_side()
        if self.view == "fav" and self.stack.get_visible_child_name() == "library":
            self.rebuild()
        self.grid.area.queue_draw()

    def _fav_chosen(self):
        items = self.grid.chosen()
        self.set_fav(items, not all(i.fav for i in items))

    # ---------- Копирование в папку ----------

    def _tell(self, text, label=None, action=None, seconds=0):
        """Полоса над нижней панелью: что произошло с файлами."""
        self._hide_note()
        self.note.set_text(text)
        self.note.set_tooltip_text(text)
        self.note_action = action
        self.note_button.get_child().get_children()[0].set_text(label or "")
        self.note_button.set_visible(bool(label))
        self.note_bar.show()
        if seconds:
            self.note_timer = GLib.timeout_add_seconds(seconds, self._hide_note)

    def _hide_note(self):
        if self.note_timer:
            GLib.source_remove(self.note_timer)
            self.note_timer = None
        self.note_bar.hide()
        return False

    def _dropped(self, grid, count):
        if not self.copying:
            self._tell(f"Перетащено копией: {core.files_text(count)}. Исходные остались на месте.", seconds=15)

    def copy_to(self, items):
        if not items:
            return
        if self.copying:
            self.error("Копирование ещё идёт", "Дождитесь его конца или остановите внизу окна.")
            return
        d = Gtk.FileChooserDialog(title=f"Куда скопировать {core.files_text(len(items))}?", transient_for=self,
                                  modal=True, action=Gtk.FileChooserAction.SELECT_FOLDER)
        d.add_button("Отмена", Gtk.ResponseType.CANCEL)
        d.add_button("Скопировать сюда", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        last = self.lib.setting("copy_to")
        d.set_current_folder(last if last and os.path.isdir(last) else self.lib.home)
        folder = d.get_filename() if d.run() == Gtk.ResponseType.OK else None
        d.destroy()
        if folder:
            self.copy_files(items, folder)

    def copy_files(self, items, folder):
        self.lib.set_setting("copy_to", folder)
        self.copying = stop = threading.Event()
        name = os.path.basename(folder) or folder
        self._tell(f"Копирую в «{name}»: {core.files_text(len(items))}", "Остановить", stop.set)

        def progress(done, total):
            text = f"Копирую в «{name}»: {done + 1} из {total}"
            GLib.idle_add(lambda: self.copying is stop and self.note.set_text(text) and False)

        def done(result):
            copies, problems = result
            self.copying = None
            show = lambda: Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(folder), None)
            if copies:
                part = f" из {len(items)}" if len(copies) < len(items) else ""
                count = f"{len(copies)}{part}" if part else core.files_text(len(copies))
                self._tell(f"Скопировано в «{name}»: {count}. Исходные остались на месте.", "Открыть папку", show, 30)
            else:
                self._tell("Ничего не скопировано. Исходные остались на месте.", seconds=15)
            if problems:
                path, why = problems[0]
                more = f"\nИ ещё: {len(problems) - 1}" if len(problems) > 1 else ""
                self.error("Не всё удалось скопировать", f"{os.path.basename(path)}: {why}{more}")
            if copies and any(core.inside(folder, f) for f in self.lib.folders()):
                self.rescan()

        def failed(e):
            self.copying = None
            self._hide_note()
            self.error("Не удалось скопировать", e)
        paths = [i.path for i in items]
        run_async(lambda: core.copy_files(paths, folder, progress, lambda: stop.is_set() or self.stop), done, failed)

    def trash(self, items):
        if not items:
            return
        what = f"«{items[0].name}»" if len(items) == 1 else f"Файлов: {len(items)}."
        if not self.ask("Переместить в корзину?", f"{what}\nИз корзины можно восстановить.", "В корзину"):
            return
        viewing = self.stack.get_visible_child_name() == "viewer"
        n = self.viewer._index() if viewing else 0
        self.viewer.close()
        gone, problem = set(), None
        for i in items:
            try:
                Gio.File.new_for_path(i.path).trash(None)
                self.lib.forget(i.path)
                gone.add(i.path)
            except GLib.Error as e:
                problem = e.message
        self.reload()
        if viewing:
            if self.grid.flat:
                self.open(self.grid.flat[min(max(n, 0), len(self.grid.flat) - 1)])
            else:
                self.unfull()
                self.stack.set_visible_child_name("library")
        if problem:
            self.error("Не всё удалось переместить в корзину", problem)

    # ---------- Дубли ----------

    def _set_dups(self, groups):
        self.dups = [g for g in groups if len(g) > 1]
        self.dup_paths = {p for g in self.dups for p in g}

    def find_dups(self):
        """Ищет одинаковые файлы в фоне. Читаются только файлы одного размера, и только раз."""
        if self.dup_search or self.scanning:
            return
        self.dup_search = stop = threading.Event()
        items = list(self.items)
        if self.view == "dups":
            self.rebuild()
        shown = [time.monotonic()]

        def progress(done, total):
            if self.view == "dups" and time.monotonic() - shown[0] > 1.5:
                shown[0] = time.monotonic()
                GLib.idle_add(lambda: self.status.set_text(f"Сравниваю похожие файлы: {done} из {total}") and False)

        def done(groups):
            self.dup_search = None
            if groups is not None:
                self._set_dups([[i.path for i in g] for g in groups])
            self.reload()

        def failed(e):
            self.dup_search = None
            self.status.set_text(f"Не удалось найти дубли: {e}")

        def work():
            core.calm()
            return self.lib.duplicates(items, progress, lambda: stop.is_set() or self.stop)
        run_async(work, done, failed)

    def keep_only(self, item):
        group = next((g for g in self.dups if item.path in g), None)
        if group:
            self._merge([[item.path] + [p for p in group if p != item.path]])

    def merge_all(self):
        self._merge(self.dups)

    def _merge(self, groups):
        """В каждой группе первый файл остаётся, копии уходят в корзину. Избранное и описание не теряются."""
        by_path = {i.path: i for i in self.items}
        groups = [[by_path[p] for p in g if p in by_path] for g in groups]
        groups = [g for g in groups if len(g) > 1]
        copies = sum(len(g) - 1 for g in groups)
        if not copies:
            return
        one = groups[0][0] if len(groups) == 1 else None
        what = (f"Останется «{one.name}» из папки {os.path.relpath(one.folder, self.lib.home)}."
                if one else f"Групп одинаковых файлов: {len(groups)}. В каждой останется один файл.")
        if not self.ask("Объединить дубли?", f"{what}\nВ корзину: {copies}, оттуда их можно вернуть.\n"
                        "Избранное и описание копий перейдут к оставшемуся файлу.", "Объединить"):
            return
        problem = None
        for keep, *rest in groups:
            self.lib.merge_into(keep, rest)
            for i in rest:
                try:
                    Gio.File.new_for_path(i.path).trash(None)
                    self.lib.forget(i.path)
                except GLib.Error as e:
                    problem = e.message
        self.reload()
        if problem:
            self.error("Не все копии удалось переместить в корзину", problem)

    def show_in_folder(self, item):
        uri = GLib.filename_to_uri(item.path)

        def done(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error:
                Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(item.folder), None)
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1",
                 "ShowItems", GLib.Variant("(ass)", ([uri], "")), None, Gio.DBusCallFlags.NONE, 5000, None, done)

    def wallpaper(self, item):
        def say(text):
            self.status.set_text(text)
            if self.viewer.item is item:
                self.viewer.sub.set_text(text)

        def failed(e):
            say("Обои не изменились")
            self.error("Не удалось сделать обоями", e)
        say("Ставлю обои…")
        run_async(lambda: self.lib.set_wallpaper(item.path), lambda r: say("Обои установлены"), failed)

    def copy(self, item):
        def done(im):
            surface = surface_of(im)
            pb = Gdk.pixbuf_get_from_surface(surface, 0, 0, im.width, im.height)
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(pb)
            self.status.set_text("Изображение скопировано")
        run_async(lambda: core.load_image(item.path), done, lambda e: self.error("Не удалось скопировать", e))

    def _dialog(self, kind, title, text):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind, text=title)
        d.format_secondary_text(str(text))
        return d

    def ask(self, title, text, yes):
        d = self._dialog(Gtk.MessageType.QUESTION, title, text)
        d.add_button("Отмена", Gtk.ResponseType.CANCEL)
        d.add_button(yes, Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        answer = d.run()
        d.destroy()
        return answer == Gtk.ResponseType.OK

    def error(self, title, text):
        d = self._dialog(Gtk.MessageType.ERROR, title, text)
        d.add_button("Закрыть", Gtk.ResponseType.CLOSE)
        d.connect("response", lambda w, r: w.destroy())
        d.show()

    # ---------- Окно ----------

    def toggle_fullscreen(self):
        self.unfullscreen() if self.full else self.fullscreen()

    def unfull(self):
        if self.full:
            self.unfullscreen()

    def _state(self, w, e):
        self.full = bool(e.new_window_state & Gdk.WindowState.FULLSCREEN)
        self.viewer.top.set_visible(not self.full)
        self.viewer.leave_full.set_visible(self.full)
        self.viewer.full_button.get_child().get_children()[0].set_from_icon_name(
            "view-restore-symbolic" if self.full else "view-fullscreen-symbolic", Gtk.IconSize.BUTTON)
        self.viewer.controls()
        if self.full:
            self.viewer.photo_bar.hide()
        elif self.viewer.item:
            self.viewer.photo_bar.set_visible(self.viewer.item.kind == "photo")

    def _key(self, w, e):
        name, code = Gdk.keyval_name(e.keyval), e.hardware_keycode
        page = self.stack.get_visible_child_name()
        ctrl = e.state & Gdk.ModifierType.CONTROL_MASK
        if page == "viewer":
            if name == "Escape":
                self.unfullscreen() if self.full else self.back()
            elif name == "F11" or code == 41:  # F
                self.toggle_fullscreen()
            else:
                return not ctrl and self.viewer.key(name, code)
            return True
        if page == "editor":
            if name == "Escape":
                self.editor.leave()
                return True
            return not ctrl and self.editor.key(name, code)
        if name == "F5":
            self.rescan()
        elif ctrl and code == 41:
            self.search.grab_focus()
        elif name == "Escape" and self.grid.band:
            self.grid.band_end(cancel=True)
        elif name == "Escape" and self.search.get_text():
            self.search.set_text("")
        elif name == "Escape" and self.grid.selected:
            self.grid.select([])
        elif name == "Delete" and not self.search.has_focus():
            cursor = self.grid.cursor
            self.trash(self.grid.chosen() or ([self.grid.flat[cursor]] if cursor >= 0 else []))
        else:
            return False
        return True

    def _quit(self):
        if self.editor.saving:
            if not self.ask("Прервать сохранение?", "Файл ещё сохраняется. Исходный останется как был.", "Прервать"):
                return True
            self.editor.cancel_event.set()
        if self.copying:
            if not self.ask("Прервать копирование?", "Готовые копии останутся в папке, исходные файлы не изменятся.", "Прервать"):
                return True
            if self.copying:  # пока спрашивали, могло закончиться
                self.copying.set()
        self.stop = True
        for watch in self.watches.values():
            watch.cancel()
        if self.fresh:
            GLib.source_remove(self.fresh)
            self.fresh = None
        if self.describing:
            self.describing.set()
        self.viewer.close()
        self.editor.close()
        self.lib.set_setting("volume", self.viewer.volume.get_value())
        self.lib.set_setting("tile", int(self.size.get_value()))
        if not self.full and not self.is_maximized():
            self.lib.set_setting("window", list(self.get_size()))
        return False


class App(Gtk.Application):
    def __init__(self, only_settings=False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.only_settings = only_settings

    def do_startup(self):
        Gtk.Application.do_startup(self)
        action = Gio.SimpleAction.new("settings", None)
        action.connect("activate", lambda a, p: self.settings())
        self.add_action(action)

    def _window(self, kind):
        return next((w for w in self.get_windows() if isinstance(w, kind)), None)

    def settings(self, parent=None):
        parent = parent or self._window(Window)
        window = self._window(ContentSettings) or ContentSettings(self, parent.lib if parent else core.Library())
        if parent:
            window.set_transient_for(parent)
        window.present()

    def do_activate(self):
        if self.only_settings:
            self.only_settings = False
            return self.settings()
        window = self._window(Window) or Window(self)
        window.present()
        return window

    def do_open(self, files, count, hint):
        window = self.do_activate()
        path = files[0].get_path()
        if path:
            window.open_path(path)


if __name__ == "__main__":
    core.behind()
    GLib.set_prgname(PRG)
    Gdk.set_program_class(PRG)
    GLib.set_application_name("Галерея")
    if "--settings" in sys.argv:
        app = App(only_settings=True)
        app.register(None)
        if app.get_is_remote():  # «Галерея» уже открыта — настройки покажет она
            app.activate_action("settings", None)
            app.get_dbus_connection().flush_sync(None)
            sys.exit()
        sys.exit(app.run(sys.argv[:1]))
    sys.exit(App().run(sys.argv))
