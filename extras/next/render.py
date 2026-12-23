"""Картинка и звук фильма. Просмотр и экспорт собирает один и тот же код, поэтому они совпадают.

Каждый видимый клип декодирует отдельный ffmpeg, кадры склеивает cairo: переходы, титры, движение по фото.
Одновременно работают один-два ffmpeg, сколько бы клипов ни было в фильме. Звук целиком собирает ещё один.
"""
import fcntl
import math
import os
import queue
import subprocess
import threading
from pathlib import Path

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

import media  # noqa: E402
from model import ASPECTS  # noqa: E402

BURNS = 1.2  # запас размера фото, по которому едет камера
LOOKS = {  # фильтр: (название, цепочка ffmpeg)
    "none": ("Без фильтра", ""),
    "vivid": ("Сочный", "eq=contrast=1.08:saturation=1.45"),
    "warm": ("Тёплый", "colortemperature=temperature=5000"),
    "cold": ("Холодный", "colortemperature=temperature=8600"),
    "bw": ("Чёрно-белый", "hue=s=0"),
    "noir": ("Нуар", "hue=s=0,eq=contrast=1.45:brightness=-0.04,vignette=PI/4.5"),
    "sepia": ("Сепия", "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"),
    "vintage": ("Плёнка", "curves=preset=vintage,eq=saturation=0.85,vignette=PI/6"),
    "teal": ("Кино", "colorbalance=rs=-.12:bs=.12:rh=.12:bh=-.12,eq=contrast=1.08"),
    "fade": ("Выцветший", "curves=all='0/0.12 0.5/0.52 1/0.9',eq=saturation=0.75"),
}
TRANSITIONS = {
    "fade": "Растворение", "black": "Через чёрный", "white": "Вспышка", "whip": "Рывок", "slide": "Сдвиг",
    "wipe": "Шторка", "zoom": "Наезд", "circle": "Круг",
}
STYLES = {
    "title": "Заголовок", "lower": "Плашка снизу", "sub": "Субтитры", "box": "На подложке", "bold": "Крупно",
    "neon": "Неон", "type": "Печать", "slide": "Вылет", "credits": "Титры вверх",
}


def size_of(project, short):
    """Размер кадра по короткой стороне, чётный."""
    a, b = ASPECTS[project.data["aspect"]]
    k = short / min(a, b)
    return round(a * k / 2) * 2, round(b * k / 2) * 2


def _hex(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _ease(p):
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


def chain(clip, info, w, h, fps, lead=0.0):
    """Цепочка ffmpeg: скорость, поворот, цвета, подгонка под кадр."""
    f = []
    photo = clip["kind"] == "photo"
    if not photo:
        f += [f"setpts=(PTS-{lead:.4f}/TB)/{clip['speed']:.5f}", f"fps={fps}:start_time=0"]
    turn = clip["rotate"] % 360
    if turn:
        f.append({90: "transpose=clock", 180: "hflip,vflip", 270: "transpose=cclock"}[turn])
    if clip["flip"]:
        f.append("hflip")
    matrix = "" if photo or info.get("matrix") or info["h"] < 720 else ":in_color_matrix=bt709"
    if clip["fit"] == "fill":
        scale = f"scale={w}:{h}:force_original_aspect_ratio=increase{matrix},crop={w}:{h}"
    elif clip["fit"] == "blur":
        sw, sh = max(16, w // 16 * 2), max(16, h // 16 * 2)
        scale = (f"split[a][b];[a]scale={sw}:{sh}:force_original_aspect_ratio=increase{matrix},crop={sw}:{sh},gblur=sigma={sh / 22:.1f},"
                 f"eq=brightness=-0.08,scale={w}:{h}[bg];[b]scale={w}:{h}:force_original_aspect_ratio=decrease{matrix}[fg];"
                 "[bg][fg]overlay=(W-w)/2:(H-h)/2")
    else:
        scale = f"scale={w}:{h}:force_original_aspect_ratio=decrease{matrix},pad={w}:{h}:-1:-1"
    f.append(scale)
    if info.get("hdr"):  # HDR с iPhone: без этого цвета блёклые
        f.append(media.HDR)
    if clip["brightness"] or clip["contrast"] != 1 or clip["saturation"] != 1:
        f.append(f"eq=brightness={clip['brightness']:.3f}:contrast={clip['contrast']:.3f}:saturation={clip['saturation']:.3f}")
    if look := LOOKS.get(clip["look"], LOOKS["none"])[1]:
        f.append(look)
    f += [f"scale={w}:{h}", "setsar=1"]
    return ",".join(f)


def _blank(w, h):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    return s


class Reader:
    """Кадры одного клипа по порядку, начиная с кадра first."""

    def __init__(self, clip, w, h, fps, first=0, draft=False):
        self.clip, self.w, self.h, self.fps = clip, w, h, fps
        self.index, self.surface, self.proc, self.over = first - 1, None, None, False
        self.still = clip["kind"] != "video"
        if clip["kind"] == "color":
            self.surface = _blank(w, h)
            cr = cairo.Context(self.surface)
            g = cairo.LinearGradient(0, 0, w * 0.6, h)
            g.add_color_stop_rgb(0, *_hex(clip["colors"][0]))
            g.add_color_stop_rgb(1, *_hex(clip["colors"][-1]))
            cr.set_source(g)
            cr.paint()
            return
        try:
            self.info, self.path = media.probe(clip["path"]), clip["path"]
            if draft and not self.still and (copy := media.light(clip["path"])):
                self.path, self.info = copy, {**self.info, "hdr": False, "matrix": "bt709"}
            if self.still:
                if clip["burns"]:
                    self.w, self.h = round(w * BURNS / 2) * 2, round(h * BURNS / 2) * 2
                self._open(0)
                self.surface = self._read()
                self.close()
            else:
                self._open(clip["start"] + first / fps * clip["speed"])
        except (ValueError, OSError, subprocess.SubprocessError):
            self.over = True  # файл пропал: чёрный кадр вместо падения

    def _open(self, second):
        clip = self.clip
        source = media.photo_file(clip["path"]) if self.still else self.path
        # Декодер стартует чуть раньше: иначе кадр, который начался до нужного момента, теряется
        second = max(0.0, second)
        lead = 0.0 if self.still else min(second, 0.12)
        args = [*media.FFMPEG] + ([] if self.still else ["-ss", f"{second - lead:.4f}"])
        self.proc = subprocess.Popen([*args, "-i", "file:" + source, "-an", "-sn", "-dn",
                                      "-vf", chain(clip, self.info, self.w, self.h, self.fps, lead), *(["-frames:v", "1"] if self.still else []),
                                      "-f", "rawvideo", "-pix_fmt", "bgr0", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL, bufsize=0)
        try:
            fcntl.fcntl(self.proc.stdout, 1031, 1 << 20)  # F_SETPIPE_SZ: ffmpeg работает наперёд
        except OSError:
            pass

    def _read(self):
        data = bytearray(self.w * self.h * 4)
        view, got = memoryview(data), 0
        while got < len(data):
            n = self.proc.stdout.readinto(view[got:])
            if not n:
                return None
            got += n
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, self.w, self.h, self.w * 4)

    def get(self, index):
        while not self.still and not self.over and self.index < index:
            frame = self._read()
            if frame is None:
                # Кадров чуть меньше, чем обещал файл. Держим последний; если не было ни одного — берём с запасом раньше
                if self.surface is None:
                    self.close()
                    self._open(self.clip["start"] + max(0, index) / self.fps * self.clip["speed"] - 0.7)
                    while (frame := self._read()) is not None:
                        self.surface = frame
                self.over = True
                self.close()
                break
            self.surface = frame
            self.index += 1
        if self.surface is None:
            self.surface = _blank(self.w, self.h)
        return self.surface

    def close(self):
        if p := self.proc:
            self.proc = None
            p.kill()
            p.stdout.close()
            p.wait()


class Composer:
    """Кадры фильма по порядку."""

    def __init__(self, project, w, h, start=0, draft=False):
        self.draft = draft  # просмотр: брать лёгкие копии
        self.w, self.h, self.fps = w, h, project.fps
        self.places, self.titles, self.total = project.layout(), project.titles, project.total()
        self.n, self.readers = start, {}

    def _reader(self, p, local):
        key = p.clip["id"]
        if key not in self.readers:
            self.readers[key] = Reader(p.clip, self.w, self.h, self.fps, local, self.draft)
        return self.readers[key]

    def _layer(self, p, n):
        return p, self._reader(p, n - p.at).get(n - p.at)

    def next(self, skip=False):
        n, ahead = self.n, self.fps
        self.n += 1
        live = []
        for p in self.places:
            if p.end <= n:
                if r := self.readers.pop(p.clip["id"], None):
                    r.close()
            elif p.at <= n:
                live.append(self._layer(p, n))
            elif p.at - ahead <= n and n + 1 < p.at and p.clip["kind"] == "video":
                self._reader(p, 0)  # следующий клип готовится заранее, чтобы на стыке не было заминки
            elif p.at > n + ahead:
                break
        if skip:
            return None
        titles = [t for t in self.titles if round(t["start"] * self.fps) <= n < round((t["start"] + t["dur"]) * self.fps)]
        if len(live) == 1 and not titles and not live[0][0].clip["burns"]:
            return live[0][1]
        out = _blank(self.w, self.h)
        cr = cairo.Context(out)
        if len(live) == 1:
            self._paint(cr, live[0], n)
        elif live:
            self._mix(cr, live[0], live[1], n)
        for t in titles:
            draw_title(cr, t, self.w, self.h, n / self.fps - t["start"])
        out.flush()
        return out

    def _paint(self, cr, layer, n, alpha=1.0):
        p, surface = layer
        cr.save()
        if p.clip["burns"] and p.clip["kind"] == "photo":
            t = (n - p.at) / max(1, p.n - 1)
            if sum(map(ord, p.clip["id"])) % 2:  # соседние фото едут в разные стороны
                t = 1 - t
            zoom = (1 + (BURNS - 1) * t) / BURNS
            dx, dy = self.w - self.w * BURNS * zoom, self.h - self.h * BURNS * zoom
            cr.translate(dx * 0.5, dy * (0.35 + 0.3 * t))
            cr.scale(self.w * BURNS * zoom / surface.get_width(), self.h * BURNS * zoom / surface.get_height())
        cr.set_source_surface(surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint_with_alpha(alpha) if alpha < 1 else cr.paint()
        cr.restore()

    def _mix(self, cr, a, b, n):
        kind, w, h = a[0].clip["trans"]["kind"], self.w, self.h
        p = (n - b[0].at + 1) / (b[0].tin + 1)
        e = _ease(p)

        def shifted(layer, x, alpha=1.0):
            cr.save()
            cr.translate(x, 0)
            cr.rectangle(0, 0, w, h)
            cr.clip()
            self._paint(cr, layer, n, alpha)
            cr.restore()
        if kind in ("black", "white"):
            self._paint(cr, a if p < 0.5 else b, n)
            cr.set_source_rgba(*((0, 0, 0) if kind == "black" else (1, 1, 1)), 1 - abs(2 * p - 1))
            cr.paint()
        elif kind == "slide":
            shifted(a, round(-w * e))
            shifted(b, round(w * (1 - e)))
        elif kind == "whip":  # быстрый сдвиг со смазом
            q = 4 * p ** 3 if p < 0.5 else 1 - (2 - 2 * p) ** 3 / 2
            blur = w * 0.22 * (1 - abs(2 * p - 1))
            for i in range(6):
                x = -w * q + blur * (i / 5 - 0.5)
                shifted(a, x, 1 / (i + 1))
                shifted(b, x + w, 1 / (i + 1))
        elif kind == "wipe":
            self._paint(cr, a, n)
            cr.rectangle(0, 0, w * e, h)
            cr.clip()
            self._paint(cr, b, n)
            cr.reset_clip()
        elif kind == "circle":
            self._paint(cr, a, n)
            cr.arc(w / 2, h / 2, math.hypot(w, h) / 2 * e, 0, 7)
            cr.clip()
            self._paint(cr, b, n)
            cr.reset_clip()
        elif kind == "zoom":
            self._paint(cr, b, n)
            cr.save()
            s = 1 + 0.6 * e
            cr.translate(w / 2 * (1 - s), h / 2 * (1 - s))
            cr.scale(s, s)
            self._paint(cr, a, n, 1 - e)
            cr.restore()
        else:
            self._paint(cr, a, n)
            self._paint(cr, b, n, p)

    def close(self):
        for r in self.readers.values():
            r.close()
        self.readers = {}


def still(project, n, w, h, draft=False):
    """Один кадр фильма."""
    c = Composer(project, w, h, max(0, n), draft)
    try:
        return c.next()
    finally:
        c.close()


# --- титры ---
def _layout(cr, text, font, size, width, align=Pango.Alignment.CENTER):
    lay = PangoCairo.create_layout(cr)
    d = Pango.FontDescription(font)
    d.set_absolute_size(size * Pango.SCALE)
    lay.set_font_description(d)
    lay.set_width(int(width * Pango.SCALE))
    lay.set_wrap(Pango.WrapMode.WORD_CHAR)
    lay.set_alignment(align)
    lay.set_text(text, -1)
    return lay


def _round(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -0.5), (x + w - r, y + h - r, 0), (x + r, y + h - r, 0.5), (x + r, y + r, 1)):
        cr.arc(cx, cy, r, a * math.pi, (a + 0.5) * math.pi)
    cr.close_path()


def draw_title(cr, t, w, h, second, quiet=False):
    """Титр в момент second от его начала. quiet — без анимации, для образцов."""
    style, unit = t["style"], min(w, h) * t["size"]
    text, dur = t["text"], t["dur"]
    if not text.strip():
        return
    edge = min(0.5, dur / 4)
    into = 1.0 if quiet else _ease(second / edge)
    out = 1.0 if quiet else _ease((dur - second) / edge)
    alpha = 1.0 if style in ("type", "credits") else min(into, out)
    if style == "type":
        alpha = out
        if not quiet:
            text = text[:max(0, math.ceil(second / min(dur * 0.6, len(text) * 0.07 + 0.01) * len(text)))]
            if not text:
                return
    ox, oy = t["x"] * w, t["y"] * h
    color, width = _hex(t["color"]), w * 0.86
    font, size, align, shade = "Noto Sans Bold", 0.1, Pango.Alignment.CENTER, 0.55
    if style == "lower":
        size, align = 0.052, Pango.Alignment.LEFT
    elif style == "sub":
        font, size = "Noto Sans Semi-Bold", 0.05
    elif style == "box":
        size = 0.062
    elif style == "bold":
        font, size, text = "Noto Sans Black", 0.17, text.upper()
    elif style == "neon":
        font, size = "Noto Sans Medium", 0.11
    elif style == "type":
        font, size = "DejaVu Sans Mono Bold", 0.06
    elif style == "slide":
        font, size = "Noto Sans Black Italic", 0.12
    elif style == "credits":
        font, size = "Noto Sans Medium", 0.055
    lay = _layout(cr, text, font, size * unit, width, align)
    if style == "credits":
        lay.set_spacing(int(size * unit * 0.45 * Pango.SCALE))
    lw, lh = lay.get_pixel_size()
    x, y = (w - width) / 2, (h - lh) / 2
    ink = lay.get_pixel_extents()[1]  # где текст на самом деле внутри строки
    if style in ("sub", "box"):
        y = h * 0.92 - lh
    elif style == "lower":
        x, y = w * 0.07, h * 0.86 - lh
    elif style == "credits":
        y = (h - lh) / 2 if quiet else h - (h + lh) * min(1, second / dur)
    x, y = x + ox, y + oy
    if not quiet:
        if style == "title":
            y += (1 - into) * unit * 0.03
        elif style == "lower":
            x -= (1 - min(into, out)) * w * 0.06
        elif style == "slide":
            x += (1 - into) ** 2 * w * 0.7 - (1 - out) ** 2 * w * 0.7
    group = alpha < 1
    if group:
        cr.push_group()
    if style in ("box", "lower"):
        pad = size * unit * 0.45
        bx, by, bw, bh = x + ink.x - pad, y - pad * 0.5, ink.width + pad * 2, lh + pad
        _round(cr, bx, by, bw, bh, pad * 0.5)
        cr.set_source_rgba(0.06, 0.06, 0.09, 0.78)
        cr.fill()
        if style == "lower":
            cr.set_source_rgb(*color)
            _round(cr, bx, by, max(3, pad * 0.22), bh, pad * 0.1)
            cr.fill()
        shade = 0
    cr.move_to(x, y)
    if style == "neon":
        PangoCairo.layout_path(cr, lay)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for k, a in ((0.34, 0.07), (0.22, 0.12), (0.12, 0.25), (0.05, 0.6)):
            cr.set_source_rgba(*color, a)
            cr.set_line_width(size * unit * k)
            cr.stroke_preserve()
        cr.set_source_rgb(*(1 - (1 - c) * 0.25 for c in color))
        cr.fill()
    else:
        if style == "sub":
            PangoCairo.layout_path(cr, lay)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_width(size * unit * 0.16)
            cr.set_source_rgba(0, 0, 0, 0.9)
            cr.stroke()
        elif shade:
            cr.move_to(x, y + size * unit * 0.03)
            PangoCairo.layout_path(cr, lay)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            for k, a in ((0.2, 0.07), (0.12, 0.12), (0.05, 0.25)):  # мягкая тень со всех сторон: читается и на светлом
                cr.set_source_rgba(0, 0, 0, a * shade / 0.55)
                cr.set_line_width(size * unit * k)
                cr.stroke_preserve()
            cr.new_path()
        cr.move_to(x, y)
        cr.set_source_rgb(*color)
        PangoCairo.show_layout(cr, lay)
    if group:
        cr.pop_group_to_source()
        cr.paint_with_alpha(max(0, alpha))


# --- звук ---
def _tempo(speed):
    out = []
    while speed > 2:
        out.append("atempo=2")
        speed /= 2
    while speed < 0.5:
        out.append("atempo=0.5")
        speed /= 0.5
    return out + ([f"atempo={speed:.5f}"] if abs(speed - 1) > 1e-4 else [])


def sound_graph(project, start=0.0, first=0):
    """Входы и граф ffmpeg для звука от секунды start до конца фильма. Метка результата — [sound]."""
    fps, total = project.fps, project.total() / project.fps
    items = []  # файл, место на ленте, начало и длина в файле, скорость, громкость, нарастание, затухание
    for p in project.layout():
        c = p.clip
        if c["kind"] != "video" or c["mute"] or c["volume"] <= 0:
            continue
        items.append((c["path"], p.at / fps, c["start"], p.n / fps, c["speed"], c["volume"],
                      p.tin / fps or 0.008, p.tout / fps or 0.008))
    for s in project.sounds:
        if not s["mute"] and s["volume"] > 0:
            items.append((s["path"], s["start"], s["in"], s["out"] - s["in"], 1.0, s["volume"],
                          s["fade_in"] or 0.008, s["fade_out"] or 0.008))
    inputs, graph, names = [], [], []
    for path, at, source, length, speed, volume, fin, fout in items:
        if path is None or at + length <= start or at >= total:
            continue
        try:
            if not media.probe(path)["audio"]:
                continue
        except ValueError:
            continue
        cut = max(0.0, start - at)
        left = min(length, total - at) - cut
        if left <= 0:
            continue
        n = len(names)
        inputs += ["-ss", f"{source + cut * speed:.4f}", "-t", f"{left * speed:.4f}", "-i", "file:" + path]
        # Затухание считается от начала клипа, даже если просмотр начат с середины
        shift = f"asetpts=PTS-STARTPTS+{cut:.4f}/TB," if cut else "asetpts=PTS-STARTPTS,"
        end = min(length, total - at)
        steps = _tempo(speed) + [f"volume={volume:.3f}"] if speed != 1 else [f"volume={volume:.3f}"]
        graph.append(f"[{first + n}:a:0]aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     + ",".join(steps) + "," + shift + f"afade=t=in:st=0:d={fin:.4f},afade=t=out:st={end - fout:.4f}:d={fout:.4f},"
                     + "asetpts=PTS-STARTPTS," + f"adelay={max(0.0, at - start) * 1000:.0f}:all=1[s{n}]")
        names.append(f"[s{n}]")
    length = max(0.05, total - start)
    base = f"anullsrc=r=48000:cl=stereo,atrim=duration={length:.4f}"
    if names:
        graph.append(base + "[base]")
        graph.append(f"[base]{''.join(names)}amix=inputs={len(names) + 1}:duration=first:normalize=0:dropout_transition=0,"
                     "alimiter=limit=0.97:level=disabled:latency=1[sound]")
    else:
        graph.append(base + "[sound]")
    return inputs, ";".join(graph)


# --- экспорт ---
class Cancelled(Exception):
    pass


QUALITY = {"small": ("Компактный файл", 27, "96k"), "good": ("Хорошее", 22, "160k"), "best": ("Отличное", 17, "256k")}


def export(project, out, short=1080, quality="good", progress=lambda done, total: None, stop=None):
    """Собрать фильм в MP4 (H.264 + AAC). Пишется во временный файл, готовый появляется под своим именем."""
    stop = stop or threading.Event()
    w, h = size_of(project, short)
    total, fps = project.total(), project.fps
    if not total:
        raise ValueError("Фильм пустой")
    for c in project.clips + project.sounds:
        if c.get("kind") != "color" and not os.path.exists(c["path"]):
            raise ValueError(f"Не найден файл: {c['path']}")
    out = Path(out)
    part = out.with_name(f".{out.name}.part.mp4")
    inputs, graph = sound_graph(project, 0.0, 1)
    _, crf, rate = QUALITY[quality]
    cores = max(1, (os.cpu_count() or 2) // 2 + 1)
    proc = subprocess.Popen(
        [*media.FFMPEG, "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0", *inputs,
         "-filter_complex", graph + ";[0:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[v]", "-map", "[v]", "-map", "[sound]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-threads", str(cores), "-colorspace", "bt709",
         "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-c:a", "aac", "-b:a", rate, "-movflags", "+faststart",
         "-y", "file:" + str(part)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=media.low)
    errors = []
    listen = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
    listen.start()
    composer, ready, broken = Composer(project, w, h), queue.Queue(4), threading.Event()

    def feed():  # отдельный поток: пока кодируется один кадр, готовится следующий
        try:
            while frame := ready.get():
                proc.stdin.write(frame.get_data())
        except OSError:
            broken.set()
            while ready.get():
                pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    try:
        for n in range(total):
            if stop.is_set():
                raise Cancelled
            frame = composer.next()
            while not broken.is_set():
                try:
                    ready.put(frame, timeout=0.3)
                    break
                except queue.Full:
                    if stop.is_set():
                        raise Cancelled from None
            if broken.is_set():
                break
            if n % 10 == 0:
                progress(n, total)
        ready.put(None)
        while proc.poll() is None:
            if stop.wait(0.1):
                raise Cancelled
        listen.join(5)
        if proc.returncode:
            raise ValueError("Не удалось собрать фильм: " + (errors[0] if errors else b"").decode("utf-8", "replace").strip()[-300:])
        os.replace(part, out)
        progress(total, total)
    finally:
        composer.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
            broken.set()
            try:
                ready.put_nowait(None)
            except queue.Full:
                ready.get_nowait()
                ready.put(None)
        listen.join(5)
        proc.stderr.close()
        part.unlink(missing_ok=True)
