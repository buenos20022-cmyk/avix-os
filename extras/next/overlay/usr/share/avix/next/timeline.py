"""Монтажная лента: титры сверху, клипы посередине, звук внизу. Рисуется только видимая часть."""
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo  # noqa: E402

import media  # noqa: E402
import render  # noqa: E402
from model import ASPECTS, SHORT  # noqa: E402

PAD, RULER, TITLE_H, CLIP_H, SOUND_H, GAP = 14, 24, 26, 78, 40, 5
EDGE, SNAP = 10, 8  # точек: ширина края для протяжки, притяжение
TARGET = "application/x-avix-next"
BG, LANE, TEXT, DIM = (0.098, 0.098, 0.114), (0.129, 0.129, 0.149), (0.93, 0.93, 0.95), (0.55, 0.55, 0.6)
ACCENT, SELECT = (0.62, 0.43, 1.0), (0.24, 0.62, 0.42)  # выделение — спокойный зелёный
TITLE_C, SOUND_C, LINK_C = (0.49, 0.36, 0.86), (0.10, 0.40, 0.46), (0.16, 0.42, 0.66)


def clock(seconds, tenths=False):
    s = max(0, seconds)
    text = f"{int(s) // 60}:{int(s) % 60:02}" if s < 3600 else f"{int(s) // 3600}:{int(s) // 60 % 60:02}:{int(s) % 60:02}"
    return text + (f",{int(s * 10) % 10}" if tenths else "")


def ease(p):
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def rounded(cr, x, y, w, h, r):
    r = max(0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -0.5), (x + w - r, y + h - r, 0), (x + r, y + h - r, 0.5), (x + r, y + r, 1)):
        cr.arc(cx, cy, r, a * math.pi, (a + 0.5) * math.pi)
    cr.close_path()


class Assets:
    """Киноплёнки и громкость файлов: готовятся в фоне, лента перерисовывается, когда готово."""

    def __init__(self, changed):
        self.ready, self.waiting, self.changed = {}, set(), changed
        # Плёнки с эффектами: готовые, последняя показанная у каждого клипа. Своя очередь: общую надолго занимают лёгкие копии
        self.films, self.shown, self.busy, self.painter = {}, {}, False, ThreadPoolExecutor(1)

    def get(self, what, path):
        key = what, path
        if key in self.ready:
            return self.ready[key]
        if key not in self.waiting:
            self.waiting.add(key)
            media.pool.submit(self._work, key)
        return None

    def film(self, clip, aspect):
        """Киноплёнка клипа в том виде, в каком он будет в фильме. Пока эффект готовится — прежняя."""
        base, id = self.get("strip", clip["path"]), clip["id"]
        look = render.film_look(clip, base[0].get_width() // base[1], base[0].get_height(), aspect) if base else None
        if not base or not look[0]:
            self.shown.pop(id, None)
            return base
        key = clip["path"], look
        if key in self.films:
            self.shown[id] = key
        elif not self.busy:  # по одной: пока тянут ползунок, промежуточные значения пропускаются
            self.busy = True
            self.painter.submit(self._paint, key, base)
        return self.films.get(self.shown.get(id)) or base

    def _paint(self, key, base):
        try:
            value = render.film(base[0], base[1], key[1]), *base[1:]
        except Exception as e:
            print("Эффект на ленте не вышел:", e, file=sys.stderr)
            value = base
        GLib.idle_add(self._painted, key, value)

    def _painted(self, key, value):
        self.busy, self.films[key] = False, value
        spare = [k for k in self.films if k != key and k not in self.shown.values()]
        for k in spare[:-12]:  # немного про запас, для отмены правок
            del self.films[k]
        self.changed()

    def keep(self, ids):
        """Забыть клипы, которых в фильме больше нет."""
        self.shown = {id: key for id, key in self.shown.items() if id in ids}

    def _work(self, key):
        what, path = key
        try:
            if what == "strip":
                file = media.strip(path)
                info = media.probe(path)
                n = 1 if info["kind"] == "photo" else media.strip_plan(info)[0]
                value = GdkPixbuf.Pixbuf.new_from_file(file), n, info["dur"] / n
            else:
                value = media.peaks(path)
        except Exception:
            value = ()
        GLib.idle_add(self._done, key, value)

    def _done(self, key, value):
        if key[0] == "strip" and value:
            value = (Gdk.cairo_surface_create_from_pixbuf(value[0], 1, None), *value[1:])
        self.waiting.discard(key)
        self.ready[key] = value
        self.changed()


class Timeline(Gtk.Box):
    """on: seek(кадр), select(id), changed(), drop(данные, кадр, полоса, место среди клипов), menu(событие)."""

    def __init__(self, on, icon):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.on, self.icon = on, icon
        self.project, self.pps, self.head, self.selected = None, 60.0, 0, None
        self.drag = self.hover = self.insert = self.guide = None
        self.shift = 0  # сдвиг картинки, пока тянут левый край клипа
        # Анимация: где что стоит (target), откуда едет (moves), что исчезает. Места — в секундах, чтобы не мешал масштаб
        self.target, self.objects, self.moves, self.lift = {}, {}, None, None
        self.push = 0
        self.assets = Assets(lambda: self.area.queue_draw())
        self.area = Gtk.DrawingArea(can_focus=True)
        M = Gdk.EventMask
        self.area.add_events(M.BUTTON_PRESS_MASK | M.BUTTON_RELEASE_MASK | M.POINTER_MOTION_MASK | M.SCROLL_MASK | M.SMOOTH_SCROLL_MASK
                             | M.LEAVE_NOTIFY_MASK)
        for name, f in (("draw", self._draw), ("button-press-event", self._press), ("button-release-event", self._release),
                        ("motion-notify-event", self._motion), ("scroll-event", self._scroll), ("size-allocate", self._sized),
                        ("leave-notify-event", self._leave)):
            self.area.connect(name, f)
        self.adj = Gtk.Adjustment()
        self.adj.connect("value-changed", lambda a: self.area.queue_draw())
        view = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        view.add(self.area)
        self.pack_start(view, True, True, 0)
        self.pack_start(Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.adj), False, False, 0)
        self.area.drag_dest_set(Gtk.DestDefaults.DROP, [Gtk.TargetEntry.new(TARGET, Gtk.TargetFlags.SAME_APP, 0),
                                                       Gtk.TargetEntry.new("text/uri-list", 0, 1)], Gdk.DragAction.COPY)
        self.area.connect("drag-motion", self._drag_motion)
        self.area.connect("drag-leave", lambda *a: self._set_insert(None))
        self.area.connect("drag-data-received", self._dropped)
        self._font = Pango.FontDescription("Sans 8")

    # --- размеры ---
    def rebuild(self, animate=False):
        """После любой правки проекта. animate — показать, что изменилось, движением."""
        p = self.project
        old = {id: self._where(id) for id in self.target} if animate else {}
        old, gone = {id: (x + self.push, w) for id, (x, w, _) in old.items()}, self.objects
        self.push = 0
        self.places = p.layout()
        self.total = p.total()
        self.title_rows = self._rows([(t, t["start"], t["dur"]) for t in p.titles])
        self.sound_rows = self._rows([(s, s["start"], s["out"] - s["in"]) for s in p.sounds])
        self.nt = max([1, *(r + 1 for r in self.title_rows.values())])
        self.ns = max([1, *(r + 1 for r in self.sound_rows.values())])
        self.y_clip = RULER + GAP + self.nt * (TITLE_H + 3) + 2
        self.y_sound = self.y_clip + CLIP_H + GAP
        self.area.set_size_request(-1, self.y_sound + self.ns * (SOUND_H + 3) + 2)
        self._range()
        self.objects = {q.clip["id"]: ("clips", q, 0) for q in self.places}
        self.assets.keep(self.objects)
        self.objects.update({t["id"]: ("titles", t, self.title_y(t)) for t in p.titles})
        self.objects.update({x["id"]: ("sounds", x, self.sound_y(x)) for x in p.sounds})
        self.lift, self.target = None, self._targets()
        self.moves = None
        if old:
            self._animate(old, [(gone[id], old[id]) for id in old if id not in self.target])
        self.area.queue_draw()

    # --- движение ---
    def _targets(self):
        """Где всё должно стоять. Пока клип держат мышью, соседи расступаются под него."""
        p, fps = self.project, self.project.fps
        out = {t["id"]: (t["start"], t["dur"]) for t in p.titles}
        out.update({x["id"]: (x["start"], x["out"] - x["in"]) for x in p.sounds})
        lifted = next((i for i, q in enumerate(self.places) if self.lift and q.clip["id"] == self.lift["id"]), None)
        order = 0
        for i, q in enumerate(self.places):
            at = q.at
            if lifted is not None and i != lifted:
                held = self.places[lifted]
                span = self.places[lifted + 1].at - held.at if lifted + 1 < len(self.places) else held.n
                at += (span if order >= self.lift["to"] else 0) - (span if i > lifted else 0)
                order += 1
            out[q.clip["id"]] = at / fps, q.n / fps
        return out

    def _where(self, id):
        """Где предмет сейчас: начало и длина в секундах, видимость."""
        if self.lift and id == self.lift["id"]:
            return self.lift["at"], self.target[id][1], 1.0
        x, w = self.target[id]
        m = self.moves
        if not m:
            return x, w, 1.0
        p = self._progress()
        slide = ease((p - 0.35) / 0.65) if m["gone"] else ease(p)  # сначала растворится лишнее, потом сомкнётся лента
        if id not in m["old"]:
            return x, w, slide
        a, b = m["old"][id]
        x, w = a + (x - a) * slide, b + (w - b) * slide
        if id in m["cut"]:  # половинки расходятся от разреза и встают на место
            gap = min(w * 0.4, math.sin(math.pi * p) * 11 / self.pps)
            x, w = x + (gap if id == m["cut"][1] else 0), w - gap
        return x, w, 1.0

    def _progress(self):
        m = self.moves
        if m["began"] is None:
            return 0.0
        return min(1.0, (time.monotonic() - m["began"]) / m["time"])

    def _animate(self, old, gone=()):
        cut = ()
        for id, (x, w) in self.target.items():
            if id not in old:
                for k, (a, b) in self.target.items():
                    if k in old and self.objects[k][0] == self.objects[id][0] and abs(a + b - x) < 0.05 and x + w <= sum(old[k]) + 0.05:
                        cut, old[id], old[k] = (k, id), (x, w), (a, b)
                        break
        near = lambda a, b: abs(a[0] - b[0]) + abs(a[1] - b[1]) < 1e-3  # noqa: E731
        if not gone and not cut and all(id in old and near(old[id], t) for id, t in self.target.items()):
            return
        self.moves = move = {"old": old, "gone": list(gone), "cut": cut, "began": None, "time": 0.38 if gone or cut else 0.2}

        def step():
            if self.moves is not move:
                return False
            if move["began"] is not None and self._progress() >= 1:
                self.moves = None
            self.area.queue_draw()
            return self.moves is move
        GLib.timeout_add(33, step)

    @staticmethod
    def _rows(items):
        rows, ends = {}, []
        for item, start, dur in sorted(items, key=lambda x: x[1]):
            row = next((i for i, e in enumerate(ends) if e <= start + 1e-3), len(ends))
            ends[row:row + 1] = [start + dur]
            rows[item["id"]] = row
        return rows

    def _range(self):
        width = self.area.get_allocated_width()
        ends = [self.total] + [round((s["start"] + s["out"] - s["in"]) * self.project.fps) for s in self.project.sounds]
        full = max(ends) / self.project.fps * self.pps + PAD * 2 + width * 0.25
        self.adj.configure(max(0, min(self.adj.get_value(), full - width)), 0, max(full, width), 40, width * 0.8, width)

    def _sized(self, w, a):
        if self.project:
            GLib.idle_add(lambda: self._range() and False)

    def x(self, frame):
        return PAD + frame / self.project.fps * self.pps - round(self.adj.get_value()) + self.shift

    def frame(self, x):
        return max(0, round((x - PAD + self.adj.get_value() - self.shift) / self.pps * self.project.fps))

    def set_zoom(self, pps, anchor=None):
        pps = max(1.5, min(400, pps))
        if anchor is None:
            anchor = self.x(self.head)
            if not 0 <= anchor <= self.area.get_allocated_width():
                anchor = self.area.get_allocated_width() / 2
        second = (anchor - PAD + self.adj.get_value()) / self.pps
        self.pps = pps
        self._range()
        self.adj.set_value(second * pps - anchor + PAD)
        self.area.queue_draw()

    def fit(self):
        seconds = max(3, self.total / self.project.fps) if self.total else 20
        self.set_zoom(min(90, (max(300, self.area.get_allocated_width()) - PAD * 3) / seconds))
        self.adj.set_value(0)

    def whole(self):
        """Весь фильм виден: тогда и после добавления клипа он должен остаться виден."""
        return self.adj.get_value() < 1 and self.x(self.total) <= self.area.get_allocated_width()

    def set_head(self, frame, follow=False):
        old, self.head = self.x(self.head), frame
        x, width = self.x(frame), self.area.get_allocated_width()
        if follow and self.drag is None and not 0 <= x <= width - 30:
            self.adj.set_value(self.adj.get_value() + x - (60 if follow == "play" else width / 2))
            return
        for at in (old, x):
            self.area.queue_draw_area(int(at) - 8, 0, 17, self.area.get_allocated_height())

    # --- рисование ---
    def _text(self, cr, text, x, y, width, color=TEXT):
        if width < 14:
            return
        lay = PangoCairo.create_layout(cr)
        lay.set_font_description(self._font)
        lay.set_text(text.replace("\n", " "), -1)
        lay.set_width(int(width * Pango.SCALE))
        lay.set_ellipsize(Pango.EllipsizeMode.END)
        cr.set_source_rgb(*color)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, lay)

    def _draw(self, area, cr):
        if not self.project:
            return
        left, _, right, _ = cr.clip_extents()
        width, height = area.get_allocated_width(), area.get_allocated_height()
        cr.set_source_rgb(*BG)
        cr.paint()
        cr.set_source_rgb(*LANE)
        cr.rectangle(0, self.y_clip, width, CLIP_H)
        cr.fill()
        self._ruler(cr, left, right)
        if self.moves and self.moves["began"] is None:
            self.moves["began"] = time.monotonic()  # отсчёт с первого кадра: подготовка не съедает движение
        for kind in ("titles", "clips", "sounds"):
            for id, (k, item, y) in sorted(self.objects.items(), key=lambda o: o[0] == self.selected):  # выделенный поверх соседей
                if k == kind and not (self.lift and self.lift["id"] == id):
                    self._item(cr, k, item, y, self._where(id), left, right)
        if self.moves:
            fade = 1 - ease(self._progress() / 0.6)
            for (k, item, y), (at, length) in self.moves["gone"]:
                self._item(cr, k, item, y, (at, length, fade), left, right)
            if cut := self.moves["cut"]:
                kind, _, y = self.objects[cut[1]]
                x = self.x(self.target[cut[1]][0] * self.project.fps)
                y, h = (self.y_clip - 5, CLIP_H + 10) if kind == "clips" else (y - 2, (TITLE_H if kind == "titles" else SOUND_H) + 4)
                cr.set_source_rgba(1, 1, 1, 1 - self._progress())
                cr.rectangle(x - 1, y, 2, h)
                cr.fill()
        if not self.lift:
            for i, p in enumerate(self.places[:-1]):
                x = self.x((self._where(self.places[i + 1].clip["id"])[0]) * self.project.fps + p.tout / 2)
                if left - 20 < x < right + 20:
                    self._joint(cr, p, x)
        else:
            k, item, y = self.objects[self.lift["id"]]
            self._item(cr, k, item, y, (*self._where(self.lift["id"])[:2], 0.88), left, right, rise=7)
        if not self.places:
            self._text(cr, "Перетащите сюда видео и фото или нажмите «+» в медиатеке", PAD + 8, self.y_clip + 31, width, DIM)
        if not self.project.sounds:
            self._text(cr, "♪  Музыка", PAD + 8, self.y_sound + 12, 200, (0.36, 0.36, 0.41))
        if not self.project.titles:
            self._text(cr, "T  Титры", PAD + 8, RULER + GAP + 6, 200, (0.36, 0.36, 0.41))
        if self.insert is not None:
            cr.set_source_rgb(*SELECT)
            cr.rectangle(self.insert - 2, self.y_clip - 4, 4, CLIP_H + 8)
            cr.fill()
        if self.guide is not None:
            cr.set_source_rgb(*SELECT)
            cr.rectangle(self.x(self.guide), RULER, 1, height)
            cr.fill()
        x = self.x(self.head)
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(round(x) - 0.75, 12, 1.5, height)
        cr.fill()
        rounded(cr, round(x) - 6, 3, 12, 12, 4)
        cr.fill()

    def _item(self, cr, kind, item, y, where, left, right, rise=0):
        """Нарисовать предмет там, где он сейчас. rise — насколько приподнят над лентой."""
        at, length, alpha = where
        x, w = self.x(at * self.project.fps), length * self.pps
        if x > right or x + w < left or alpha <= 0:
            return
        if rise:
            for k in (6, 3):  # тень под поднятым клипом
                rounded(cr, x - k + 2, self.y_clip - k + 3, w + k * 2, CLIP_H + k * 2, 9)
                cr.set_source_rgba(0, 0, 0, 0.28)
                cr.fill()
        cr.save()
        cr.translate(0, -rise)
        if alpha < 1:
            cr.push_group()
        if kind == "clips":
            self._clip(cr, item, x, w, left, right)
        elif kind == "titles":
            self._title(cr, item, x, w - 1, y)
        else:
            self._sound(cr, item, x, w - 1, y, left, right)
        if alpha < 1:
            cr.pop_group_to_source()
            cr.paint_with_alpha(alpha)
        cr.restore()

    def _ruler(self, cr, left, right):
        step = next((s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800) if s * self.pps >= 64), 3600)
        origin = PAD - round(self.adj.get_value()) + self.shift
        i = max(0, int((left - 60 - origin) / self.pps / step))
        while (x := origin + i * step * self.pps) < right:
            cr.set_source_rgb(0.3, 0.3, 0.34)
            cr.rectangle(round(x), 15, 1, 8)
            for k in range(1, 5):
                cr.rectangle(round(x + step * self.pps * k / 5), 20, 1, 3)
            cr.fill()
            self._text(cr, clock(i * step, step < 1), x + 4, 4, 60, DIM)
            i += 1

    def _frame_line(self, cr, id, x, y, w, h, r=6):
        """Выделение: толстая рамка с ручками по бокам, за которые тянут край."""
        if id != self.selected:
            return
        handle = min(7, w / 4)
        cr.save()
        rounded(cr, x, y, w, h, r)
        cr.clip()
        cr.set_source_rgb(*SELECT)
        cr.rectangle(x, y, w, 2.5)
        cr.rectangle(x, y + h - 2.5, w, 2.5)
        cr.rectangle(x, y, handle, h)
        cr.rectangle(x + w - handle, y, handle, h)
        cr.fill()
        cr.set_source_rgba(0, 0, 0, 0.6)  # тёмная кромка внутри: рамка видна и на зелёном, и на светлом кадре
        cr.set_line_width(1)
        cr.rectangle(x + handle + 0.5, y + 3, max(0, w - handle * 2 - 1), h - 6)
        cr.stroke()
        if w > 30:
            for hx in (x + handle / 2 - 1, x + w - handle / 2 - 1):
                rounded(cr, hx, y + h * 0.3, 2, h * 0.4, 1)
            cr.set_source_rgb(1, 1, 1)
            cr.fill()
        cr.restore()
        rounded(cr, x - 0.5, y - 0.5, w + 1, h + 1, r + 0.5)
        cr.set_source_rgba(1, 1, 1, 0.85)
        cr.set_line_width(1)
        cr.stroke()

    def _clip(self, cr, p, x, w, left, right):
        c, y, w = p.clip, self.y_clip, max(3, w - 1)
        cr.save()
        rounded(cr, x, y, w, CLIP_H, 6)
        cr.clip()
        a, b = max(left, x), min(right, x + w)
        if c["kind"] == "color":
            g = cairo.LinearGradient(x, y, x + min(w, 140), y + CLIP_H)
            for i, color in enumerate((c["colors"][0], c["colors"][-1])):
                g.add_color_stop_rgb(i, *(int(color[k:k + 2], 16) / 255 for k in (1, 3, 5)))
            cr.set_source(g)
            cr.paint()
        else:
            cr.set_source_rgb(0.2, 0.2, 0.24)
            cr.paint()
            aspect = ASPECTS[self.project.data["aspect"]]
            aspect = aspect[0] / aspect[1]
            film = self.assets.film(c, aspect)
            if film:
                surface, n, step = film
                fw = cw = surface.get_width() / n
                ways = None
                if c["fit"] == "move":  # камера едет: у каждого кадра своя рамка
                    ways, cw = render.move_rects(c, fw, media.STRIP_H, aspect), media.STRIP_H * aspect
                k = max(0, int((a - x) / cw))
                while x + k * cw < b:
                    at = c["start"] + k * cw / self.pps * c["speed"]
                    i = min(n - 1, max(0, int(at / step))) if step else 0
                    cr.save()
                    cr.rectangle(x + k * cw, y, cw + 0.5, CLIP_H)
                    cr.clip()
                    cr.translate(x + k * cw, y)
                    cr.scale(1, CLIP_H / media.STRIP_H)
                    if ways:
                        t = render._ease((k + 0.5) * cw / w)
                        rx, ry, rw, rh = (p + (q - p) * t for p, q in zip(*ways))
                        cr.scale(1 / rw * cw / fw, 1 / rh)
                        cr.translate(-rx * fw, -ry * media.STRIP_H)
                    cr.set_source_surface(surface, -i * fw, 0)
                    cr.paint()
                    cr.restore()
                    k += 1
            elif film == ():
                cr.set_source_rgb(0.45, 0.13, 0.15)
                cr.paint()
                self._text(cr, "Файл не открывается", x + 8, y + 30, w - 12)
        if c["kind"] == "video":
            waves = self.assets.get("peaks", c["path"])
            if waves:
                cr.set_source_rgba(0, 0, 0, 0.45)
                cr.rectangle(x, y + CLIP_H - 20, w, 20)
                cr.fill()
                volume = 0 if c["mute"] else c["volume"]
                self._wave(cr, waves, a, b, x, c["start"], c["speed"], y + CLIP_H, 19, volume)
        marks = [m for m, on in ((f"×{c['speed']:g}", c["speed"] != 1), ("без звука", c["kind"] == "video" and c["mute"])) if on]
        if marks and w > 58:
            text = " · ".join(marks)
            cr.set_source_rgba(0, 0, 0, 0.6)
            rounded(cr, x + 14, y + 8, min(w - 28, len(text) * 6.2 + 12), 17, 8)
            cr.fill()
            self._text(cr, text, x + 20, y + 9, w - 38)
        cr.restore()
        self._frame_line(cr, c["id"], x, y, w, CLIP_H)

    def _wave(self, cr, waves, a, b, x, start, speed, base, height, volume):
        cr.set_source_rgba(1, 1, 1, 0.75 if volume else 0.25)
        k, volume = media.PEAKS * speed / self.pps, volume or 0.6
        px = int(a - (a - x) % 2)
        while px < b:
            i = int(start * media.PEAKS + (px - x) * k)
            part = waves[max(0, i):max(0, i) + max(1, int(2 * k))]
            if part:
                h = max(1, min(1, max(part) / 255 * volume) * height)
                cr.rectangle(px, base - h, 1.3, h)
            px += 2
        cr.fill()

    def _joint(self, cr, p, x):
        t, y = p.clip["trans"], self.y_clip + CLIP_H / 2
        on, chosen = bool(t and p.tout), self.selected == "trans:" + p.clip["id"]
        if on:
            w = p.tout / self.project.fps * self.pps
            cr.set_source_rgba(*ACCENT, 0.35)
            cr.rectangle(x - w / 2, self.y_clip, w, CLIP_H)
            cr.fill()
        hot = self.hover == ("trans", p.clip["id"])
        r = 11 if on or hot or chosen else 6
        cr.new_path()
        cr.arc(x, y, r, 0, 7)
        cr.set_source_rgb(*(SELECT if chosen else ACCENT if on else (0.24, 0.24, 0.28)))
        cr.fill_preserve()
        cr.set_source_rgb(*BG)
        cr.set_line_width(2)
        cr.stroke()
        if r > 6:
            pb = self.icon("transition" if on else "plus", 12)
            Gdk.cairo_set_source_pixbuf(cr, pb, x - 6, y - 6)
            cr.paint()

    def _title(self, cr, t, x, w, y):
        rounded(cr, x, y, w, TITLE_H, 6)
        cr.set_source_rgb(*TITLE_C)
        cr.fill()
        self._text(cr, "T  " + t["text"], x + 15, y + 6, w - 28)
        self._frame_line(cr, t["id"], x, y, w, TITLE_H)

    def _sound(self, cr, s, x, w, y, left, right):
        cr.save()
        rounded(cr, x, y, w, SOUND_H, 6)
        cr.clip()
        cr.set_source_rgb(*(LINK_C if s["link"] else SOUND_C))
        cr.paint()
        waves = self.assets.get("peaks", s["path"])
        if waves:
            self._wave(cr, waves, max(left, x), min(right, x + w), x, s["in"], 1, y + SOUND_H, SOUND_H - 14, 0 if s["mute"] else s["volume"])
        cr.set_source_rgba(0, 0, 0, 0.45)
        for size, start, end in ((s["fade_in"], x, x), (s["fade_out"], x + w, x + w)):
            if size:
                d = size * self.pps * (1 if start == x else -1)
                cr.move_to(start, y + SOUND_H)
                cr.line_to(start, y)
                cr.line_to(start + d, y)
                cr.fill()
        name = "Звук клипа" if s["link"] else s["path"].rsplit("/", 1)[-1]
        self._text(cr, "♪  " + name, x + 15, y + 4, w - 28)
        cr.restore()
        self._frame_line(cr, s["id"], x, y, w, SOUND_H)

    def title_y(self, t):
        return RULER + GAP + (self.nt - 1 - self.title_rows.get(t["id"], 0)) * (TITLE_H + 3)

    def sound_y(self, s):
        return self.y_sound + self.sound_rows.get(s["id"], 0) * (SOUND_H + 3)

    # --- мышь ---
    def hit(self, x, y):
        """Что под мышью: (вид, номер, часть)."""
        fps = self.project.fps
        if y < RULER:
            return "ruler", None, "body"

        def part(a, w):
            edge = min(EDGE, w / 4)
            return "left" if x < a + edge else "right" if x > a + w - edge else "body"
        for t in reversed(self.project.titles):
            a, w = self.x(t["start"] * fps), t["dur"] * self.pps
            if a <= x <= a + w and 0 <= y - self.title_y(t) <= TITLE_H:
                return "titles", t["id"], part(a, w)
        for s in reversed(self.project.sounds):
            a, w = self.x(s["start"] * fps), (s["out"] - s["in"]) * self.pps
            if a <= x <= a + w and 0 <= y - self.sound_y(s) <= SOUND_H:
                return "sounds", s["id"], part(a, w)
        if self.y_clip <= y <= self.y_clip + CLIP_H:
            for i, p in enumerate(self.places[:-1]):
                if math.hypot(x - self.x(self.places[i + 1].at + p.tout / 2), y - self.y_clip - CLIP_H / 2) <= 12:
                    return "trans", p.clip["id"], "body"
            for p in reversed(self.places):
                a, w = self.x(p.at), p.n / fps * self.pps
                if a <= x <= a + w:
                    return "clips", p.clip["id"], part(a, w)
        return None, None, None

    def _press(self, area, e):
        area.grab_focus()
        if not self.project or e.type != Gdk.EventType.BUTTON_PRESS or self.drag:
            return True
        kind, id, part = self.hit(e.x, e.y)
        if e.button == 3:
            if id:
                self.on.select("trans:" + id if kind == "trans" else id)
                self.on.menu(e)
            return True
        if e.button != 1:
            return True
        if kind == "trans":
            self.on.select("trans:" + id)
            return True
        self.on.select(id)
        if kind in ("ruler", None):
            self.drag = {"part": "head", "id": None}
            self.on.seek(min(self.frame(e.x), max(0, self.total - 1)))
            return True
        _, i, item = self.project.find(id)
        self.drag = {"part": part, "kind": kind, "id": id, "x": e.x, "scroll": self.adj.get_value(), "was": dict(item), "moved": False}
        return True

    def _motion(self, area, e):
        d = self.drag
        if not self.project:
            return True
        if not d:
            kind, id, part = self.hit(e.x, e.y)
            cursor = {"left": "ew-resize", "right": "ew-resize", "body": "pointer" if kind == "trans" else "default"}.get(part, "default")
            area.get_window().set_cursor(Gdk.Cursor.new_from_name(area.get_display(), cursor))
            if (kind, id) != self.hover:
                old, self.hover = self.hover, (kind, id)
                if "trans" in (kind, old and old[0]):
                    area.queue_draw()
            return True
        if d["part"] == "head":
            self.on.seek(min(self.frame(e.x), max(0, self.total - 1)))
            return True
        if d["part"] == "body" and d["kind"] != "titles" and self._outside(e):
            self.drag, self.lift, self.guide = None, None, None
            self.project.cancel()
            self.rebuild(True)
            self.on.pull(d["id"], e)
            return True
        dx = e.x - d["x"] + (self.adj.get_value() - d["scroll"])
        if not d["moved"] and abs(dx) < 4:
            return True
        d["moved"] = True
        if d["kind"] == "clips" and d["part"] == "body":
            to, i = self.place_at(e.x), self.project.find(d["id"])[1]
            to, held = to - (to > i), self.lift
            at = self.places[i].at / self.project.fps + dx / self.pps
            if not held or held["to"] != to:  # соседи расступаются на новом месте
                old = {id: self._where(id)[:2] for id in self.target}
                self.lift = {"id": d["id"], "at": at, "to": to}
                self.target = self._targets()
                self._animate(old)
            self.lift["at"] = at
            area.queue_draw()
            return True
        self.project.begin()
        item = self.project.find(d["id"])[2]
        (self._trim if d["kind"] == "clips" else self._move)(item, d, dx / self.pps)
        self.rebuild()
        return True

    def _outside(self, e, far=24):
        """Клип вытащили за окно. Небольшой промах мимо края не в счёт."""
        window = self.get_toplevel().get_window()
        _, x, y = window.get_origin()
        return not (-far < e.x_root - x < window.get_width() + far and -far < e.y_root - y < window.get_height() + far)

    def _trim(self, c, d, move):
        was, speed = d["was"], c["speed"]
        if d["part"] == "right":
            end = was["end"] + move * speed
            if c["kind"] == "video":
                end = min(end, self._length(c["path"], was["end"]))
            c["end"] = max(c["start"] + SHORT * speed, end)
        elif c["kind"] == "video":
            c["start"] = max(0.0, min(c["end"] - SHORT * speed, was["start"] + move * speed))
            self.shift = (c["start"] - was["start"]) / speed * self.pps
        else:
            c["end"] = max(SHORT, was["end"] - move)
            self.shift = (was["end"] - c["end"]) * self.pps
        place = next(p for p in self.project.layout() if p.clip is c)
        self.on.seek(place.at + place.tin if d["part"] == "left" else place.end - 1 - place.tout)

    @staticmethod
    def _length(path, default):
        try:
            return media.probe(path)["dur"] or default
        except ValueError:
            return default

    def _snap(self, seconds, skip):
        """Притянуть момент к стыку, указателю или краю соседа."""
        fps, points = self.project.fps, [0, self.head / self.project.fps]
        for p in self.places:
            points += [p.at / fps, (p.end - p.tout) / fps]
        for i in self.project.titles + self.project.sounds:
            if i["id"] != skip:
                points += [i["start"], i["start"] + (i["dur"] if "dur" in i else i["out"] - i["in"])]
        best = min(points, key=lambda p: abs(p - seconds))
        return best if abs(best - seconds) * self.pps <= SNAP else None

    def _move(self, item, d, move):
        was, self.guide = d["was"], None
        sound = d["kind"] == "sounds"
        length = was["out"] - was["in"] if sound else was["dur"]
        if d["part"] == "body":
            start = max(0.0, was["start"] + move)
            for edge in (0, length):
                if (s := self._snap(start + edge, item["id"])) is not None and s - edge >= 0:
                    start, self.guide = s - edge, s * self.project.fps
                    break
            item["start"] = start
        elif d["part"] == "right":
            end = was["start"] + length + move
            if (s := self._snap(end, item["id"])) is not None:
                end, self.guide = s, s * self.project.fps
            new = max(SHORT, end - was["start"])
            if sound:
                item["out"] = min(was["in"] + new, self._length(item["path"], was["out"]))
            else:
                item["dur"] = new
        else:
            start = was["start"] + move
            if (s := self._snap(start, item["id"])) is not None:
                start, self.guide = s, s * self.project.fps
            low = max(0.0, was["start"] - was["in"]) if sound else 0.0
            start = max(low, min(start, was["start"] + length - SHORT))
            item["start"] = start
            if sound:
                item["in"] = was["in"] + start - was["start"]
            else:
                item["dur"] = was["start"] + length - start
        if sound:  # нарастание и затухание не длиннее куска
            half = (item["out"] - item["in"]) / 2
            item["fade_in"], item["fade_out"] = min(was["fade_in"], half), min(was["fade_out"], half)

    def _release(self, area, e):
        d, self.drag, self.guide = self.drag, None, None
        if not d or e.button != 1:
            self.drag = d if d and e.button != 1 else None
            return True
        if d["part"] == "head":
            return True
        if not d["moved"]:
            if e.y >= RULER:
                self.on.seek(min(self.frame(e.x), max(0, self.total - 1)))
            return True
        if d["kind"] == "clips" and d["part"] == "body":
            to, i = self.place_at(e.x), self.project.find(d["id"])[1]
            to -= to > i
            if to != i:
                clips = self.project.clips
                self.project.edit(lambda: clips.insert(to, clips.pop(i)), ripple=True)
                self.on.changed()
            else:
                self.rebuild(True)
            return True
        self.push, self.shift = self.shift / self.pps, 0
        if d["kind"] == "clips":
            self.project.ripple()
        self.project.commit()
        self.on.changed()
        return True

    def _leave(self, area, e):
        if self.hover and not self.drag:
            self.hover = None
            area.queue_draw()

    def _scroll(self, area, e):
        dy, dx = 0, 0
        if e.direction == Gdk.ScrollDirection.SMOOTH:
            dx, dy = e.delta_x, e.delta_y
        else:
            dy = {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.DOWN: 1}.get(e.direction, 0)
            dx = {Gdk.ScrollDirection.LEFT: -1, Gdk.ScrollDirection.RIGHT: 1}.get(e.direction, 0)
        if e.state & Gdk.ModifierType.CONTROL_MASK:
            self.set_zoom(self.pps * 1.25 ** -dy, e.x)
            self.on.zoomed()
        else:
            self.adj.set_value(self.adj.get_value() + (dx + dy) * 60)
        return True

    # --- перетаскивание из медиатеки и файлового менеджера ---
    def place_at(self, x):
        """Место вставки среди клипов."""
        return sum(1 for p in self.places if x > self.x(p.at + p.n / 2))

    def _set_insert(self, x):
        if x is not None:
            i = self.place_at(x)
            x = self.x(self.places[i].at + self.places[i].tin / 2) if i < len(self.places) else self.x(self.places[-1].end) if self.places else self.x(0)
        if x != self.insert:
            self.insert = x
            self.area.queue_draw()

    def _drag_motion(self, area, context, x, y, when):
        Gdk.drag_status(context, Gdk.DragAction.COPY, when)
        self._set_insert(x)
        return True

    def _dropped(self, area, context, x, y, data, info, when):
        try:
            what = {"files": list(data.get_uris())} if info == 1 else json.loads(data.get_data())
        except (ValueError, TypeError):
            what = None
        place = self.place_at(x)
        self._set_insert(None)
        if what:
            self.on.drop(what, self.frame(x), place)
