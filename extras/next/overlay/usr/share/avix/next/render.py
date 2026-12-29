"""Картинка и звук фильма. Просмотр и экспорт собирает один и тот же код, поэтому они совпадают.

Каждый видимый клип декодирует отдельный ffmpeg, кадры склеивает cairo: переходы, титры, движение по фото.
Одновременно работают один-два ffmpeg, сколько бы клипов ни было в фильме. Звук целиком собирает ещё один.
"""
import fcntl
import math
import os
import queue
import re
import subprocess
import threading
from pathlib import Path

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

import media  # noqa: E402
from model import CLIP, SOUND, Project, sides  # noqa: E402

BURNS = 1.2  # запас размера фото, по которому едет камера
LOOKS = {  # фильтр: (название, цепочка ffmpeg)
    "none": ("Без фильтра", ""),
    "vivid": ("Сочный", "eq=contrast=1.08:saturation=1.45"),
    "warm": ("Тёплый", "colortemperature=temperature=5000"),
    "cold": ("Холодный", "colortemperature=temperature=8600"),
    "bw": ("Чёрно-белое", "hue=s=0"),
    "noir": ("Нуар", "hue=s=0,eq=contrast=1.45:brightness=-0.04,vignette=PI/4.5"),
    "sepia": ("Сепия", "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"),
    "vintage": ("Плёнка", "curves=preset=vintage,eq=saturation=0.85,vignette=PI/6"),
    "teal": ("Кино", "colorbalance=rs=-.12:bs=.12:rh=.12:bh=-.12,eq=contrast=1.08"),
    "fade": ("Выцветший", "curves=all='0/0.12 0.5/0.52 1/0.9',eq=saturation=0.75"),
    "sunset": ("Закат", "colorbalance=rs=.1:gs=-.03:bs=-.12:rm=.12:bm=-.1:rh=.1:bh=-.15,eq=saturation=1.2"),
    "night": ("Ночь", "colorbalance=rs=-.15:bs=.2:rm=-.15:bm=.18,eq=brightness=-0.12:contrast=1.1:saturation=0.7"),
    "neon": ("Неон", "colorbalance=rs=.2:gs=-.15:bs=.25:rh=.1:bh=.15,eq=saturation=1.35:contrast=1.12"),
    "silver": ("Серебро", "eq=saturation=0.4:contrast=1.4"),
    "dream": ("Мечта", "gblur=sigma={1.7},eq=brightness=0.06:contrast=0.92:saturation=1.1"),
    "old": ("Старое кино", "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131,noise=alls=22:allf=t,vignette=PI/4,eq=contrast=1.12"),
    "comic": ("Комикс", "eq=saturation=1.7:contrast=1.35,unsharp=7:7:2"),
    "sketch": ("Набросок", "edgedetect=low=0.06:high=0.16,negate"),
    "green": ("Код", "hue=s=0,colorchannelmixer=.2:0:0:0:0:1:0:0:0:0:.35,eq=contrast=1.25"),
    "tv": ("Сбой ТВ", "rgbashift=rh=-{5!}:bh={5!},noise=alls=12:allf=t"),
    "pixel": ("Пиксели", "pixelize=w={13!}:h={13!}"),
    "negative": ("Негатив", "negate"),
}
COLORS = ("auto", "temp", "brightness", "contrast", "saturation", "sharp")  # что относится к цвету и улучшениям
TONES = {  # эквалайзер
    "none": ("Как есть", ""),
    "voice": ("Голос", "highpass=f=90,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3200:t=q:w=1:g=4"),
    "bass": ("Больше басов", "bass=g=7:f=110"), "thin": ("Меньше басов", "bass=g=-9:f=140"), "treble": ("Звонче", "treble=g=5:f=6000"),
    "phone": ("Телефон", "highpass=f=350,lowpass=f=3200"), "hall": ("Эхо в зале", "aecho=0.8:0.75:70|130:0.3|0.2"),
}
TRANSITIONS = {
    "fade": "Растворение", "black": "Через чёрный", "white": "Вспышка", "whip": "Рывок", "slide": "Сдвиг",
    "wipe": "Шторка", "zoom": "Наезд", "circle": "Круг",
}
STYLES = {
    "title": "Заголовок", "focus": "Фокус", "dissolve": "Растворение", "zoom": "Приближение", "spread": "Разлёт", "words": "По словам",
    "wave": "Волна", "reveal": "Проявление", "line": "Из-под черты", "slide": "Вылет", "type": "Печать", "glitch": "Помехи",
    "gradient": "Градиент", "outline": "Контур", "neon": "Неон", "bold": "Крупно", "lower": "Плашка снизу", "sub": "Субтитры",
    "box": "На подложке", "ticker": "Бегущая строка", "credits": "Титры вверх",
}


def size_of(project, short):
    """Размер кадра по короткой стороне, чётный."""
    a, b = sides(project.data["aspect"])
    k = min(short / min(a, b), short * 16 / 9 / max(a, b))  # узкая полоса по рамке: длинная сторона не больше, чем у 16:9
    return round(a * k / 2) * 2, round(b * k / 2) * 2


def _hex(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _ease(p):
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


def turned(info, clip):
    """Размер исходника после поворота, выбранного в программе."""
    return (info["h"], info["w"]) if clip["rotate"] % 180 else (info["w"], info["h"])


def frame_rect(rect, sw, sh, aspect):
    """Рамка обрезки в долях исходника (x, y, ширина, высота) точно по форме фильма. None — самая большая."""
    shape = sw / sh / aspect  # высота рамки = ширина × shape
    top = min(1.0, 1 / shape)
    x, y, w = rect[:3] if rect else ((1 - top) / 2, (1 - top * shape) / 2, top)
    new = max(0.08 * top, min(top, w))
    x, y = x + (w - new) / 2, y + (w - new) * shape / 2
    return max(0.0, min(1 - new, x)), max(0.0, min(1 - new * shape, y)), new, new * shape


def crop_rect(rect, sw, sh, aspect):
    """Рамка «Обрезки рамкой»: из четырёх чисел — свободная, из трёх или None — по форме фильма."""
    if not rect or len(rect) < 4:
        return frame_rect(rect, sw, sh, aspect)
    w, h = (max(0.02, min(1.0, v)) for v in rect[2:])
    return max(0.0, min(1 - w, rect[0])), max(0.0, min(1 - h, rect[1])), w, h


def move_rects(clip, sw, sh, aspect):
    """Начало и конец движения камеры."""
    a = frame_rect(clip["crop"], sw, sh, aspect)
    if clip["crop2"]:
        return a, frame_rect(clip["crop2"], sw, sh, aspect)
    x, y, w, h = a
    return a, frame_rect((x + w * 0.12, y + h * 0.12, w * 0.76), sw, sh, aspect)


def look_chain(look, h):
    """Фильтр под высоту кадра: {5} — размер при 540 точках, {5!} — он же целым числом."""
    return re.sub(r"\{([\d.]+)(!?)\}", lambda m: str(max(1, round(float(m[1]) * h / 540))) if m[2] else f"{float(m[1]) * h / 540:.2f}",
                  LOOKS.get(look, LOOKS["none"])[1])


def turns(clip):
    """Поворот и отражение."""
    f = []
    turn = clip["rotate"] % 360
    if turn:
        f.append({90: "transpose=clock", 180: "hflip,vflip", 270: "transpose=cclock"}[turn])
    if clip["flip"]:
        f.append("hflip")
    return f


def colors(clip, h):
    """Улучшение, цвет, эффект и резкость под высоту кадра h."""
    f = []
    if a := clip["auto"]:
        f.append("colorlevels=" + ":".join(f"{c}imin={lo}:{c}imax={hi}" for c, lo, hi in zip("rgb", a["lo"], a["hi"]))
                 + f",eq=gamma={a['gamma']}:saturation={a['sat']}")
    if abs(clip["temp"]) > 0.01:
        f.append(f"colortemperature=temperature={6500 - clip['temp'] * (2700 if clip['temp'] > 0 else 5000):.0f}:pl=0.6")
    if clip["brightness"] or clip["contrast"] != 1 or clip["saturation"] != 1:
        f.append(f"eq=brightness={clip['brightness']:.3f}:contrast={clip['contrast']:.3f}:saturation={clip['saturation']:.3f}")
    if look := look_chain(clip["look"], h):
        f.append(look)
    if clip["sharp"] > 0.01:
        f.append(f"unsharp=5:5:{clip['sharp'] * 1.8:.2f}:5:5:0")
    return f


def film_look(clip, w, h, aspect):
    """Чем кадры клипа (w × h) на ленте отличаются от исходных: цепочка ffmpeg и новая ширина кадра. Пустая — ничем."""
    f, sw, sh = turns(clip), *((h, w) if clip["rotate"] % 180 else (w, h))
    shape = sw / sh
    if clip["fit"] == "fill":
        x, y, cw, ch = crop_rect(clip["crop"], sw, sh, aspect)
        if min(cw, ch) < 0.98:  # разницу в точку-другую не видно
            f.append(f"crop=w=iw*{cw:.5f}:h=ih*{ch:.5f}:x=iw*{x:.5f}:y=ih*{y:.5f}")
            shape = cw * sw / (ch * sh)
    out = w if shape == w / h else max(16, min(240, round(h * shape / 2) * 2))
    if f:
        f.append(f"scale={out}:{h}")
    # Кадр мелкий: размытие и пиксели чуть крупнее настоящих, иначе их не разглядеть
    return ",".join(f + colors(clip, 160)), out


def film(surface, n, look):
    """Киноплёнка из n кадров в новом виде: каждый кадр обрабатывается отдельно, как в фильме."""
    f, out = look
    w, h = surface.get_width() // n, surface.get_height()
    graph = f"untile={n}x1,{f},scale={out}:{h},tile={n}x1,format=bgr0"
    r = subprocess.run([*media.FFMPEG, "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{w * n}x{h}", "-i", "pipe:0", "-vf", graph,
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr0", "-"], input=bytes(surface.get_data()), capture_output=True,
                       timeout=60, preexec_fn=media.low)
    if len(r.stdout) != out * n * h * 4:
        raise ValueError(r.stderr.decode("utf-8", "replace")[-300:])
    return cairo.ImageSurface.create_for_data(bytearray(r.stdout), cairo.FORMAT_RGB24, out * n, h, out * n * 4)


def chain(clip, info, w, h, fps, lead=0.0):
    """Цепочка ffmpeg: скорость, поворот, цвета, подгонка под кадр."""
    f = []
    photo = clip["kind"] == "photo"
    if not photo:
        f += [f"setpts=(PTS-{lead:.4f}/TB)/{clip['speed']:.5f}", f"fps={fps}:start_time=0"]
    f += turns(clip)
    matrix = "" if photo or info.get("matrix") or info["h"] < 720 else ":in_color_matrix=bt709"
    if clip["fit"] == "fill" and clip["crop"]:
        sw, sh = turned(info, clip)
        x, y, cw, ch = crop_rect(clip["crop"], sw, sh, w / h)
        scale = f"crop=w=iw*{cw:.5f}:h=ih*{ch:.5f}:x=iw*{x:.5f}:y=ih*{y:.5f},"
        if len(clip["crop"]) < 4:
            scale += f"scale={w}:{h}{matrix}"
        elif abs(cw * sw / (ch * sh) / (w / h) - 1) < 0.03:  # форма та же, разница от округления: без полосок по краям
            scale += f"scale={w}:{h}:force_original_aspect_ratio=increase{matrix},crop={w}:{h}"
        else:  # фильм другой формы: рамка целиком, пропорции не меняются
            scale += f"scale={w}:{h}:force_original_aspect_ratio=decrease{matrix},pad={w}:{h}:-1:-1"
    elif clip["fit"] in ("move", "whole"):  # картинка целиком, рамку по ней ведёт cairo
        scale = f"scale={w}:{h}{matrix}"
    elif clip["fit"] == "fill":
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
    f += colors(clip, h)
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
            if clip["stab"] and not self.still and (steady := media.stable(self.path)):
                self.path, self.info = steady, {**self.info, "hdr": False, "matrix": "bt709"}
            if clip["fit"] == "move":
                sw, sh = turned(self.info, clip)
                least = min(r[2] for r in move_rects(clip, sw, sh, w / h))
                k = min(max(sw, w), w / least)  # ширина всей картинки, при которой рамка не теряет резкости
                k *= min(1.0, math.sqrt((2.0 if draft else 4.5) * w * h / (k * k * sh / sw)))
                self.w, self.h = round(k / 2) * 2, round(k * sh / sw / 2) * 2
            if draft and not self.still and (copy := media.light(self.path)):
                self.path, self.info = copy, {**self.info, "hdr": False, "matrix": "bt709"}
            if self.still:
                if clip["burns"] and clip["fit"] not in ("move", "whole"):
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
        if len(live) == 1 and not titles and not live[0][0].clip["burns"] and live[0][0].clip["fit"] != "move":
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
        if p.clip["fit"] == "move" and p.clip["kind"] != "color":
            sw, sh = surface.get_width(), surface.get_height()
            t = _ease((n - p.at) / max(1, p.n - 1))
            x, y, w, h = (a + (b - a) * t for a, b in zip(*move_rects(p.clip, sw, sh, self.w / self.h)))
            cr.scale(self.w / (w * sw), self.h / (h * sh))
            cr.translate(-x * sw, -y * sh)
        elif p.clip["burns"] and p.clip["kind"] == "photo":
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


def whole(clip, second, w, h, fit="whole"):
    """Исходный кадр целиком, без обрезки: по нему двигают рамку. second — время в файле."""
    clip = {**clip, "fit": fit, "start": second, "speed": 1.0}
    r = Reader(clip, w, h, 30, 0, True)
    try:
        return r.get(0)
    finally:
        r.close()


def look_sheet(surface):
    """Один кадр во всех фильтрах, слева направо."""
    w, h = surface.get_width(), surface.get_height()
    n = len(LOOKS)
    graph = f"[0:v]split={n}" + "".join(f"[a{i}]" for i in range(n)) + ";"
    # Мелкий образец: размытие и пиксели чуть крупнее настоящих, иначе их не разглядеть
    graph += ";".join(f"[a{i}]{look_chain(k, 160) or 'null'},scale={w}:{h},format=bgr0[b{i}]" for i, k in enumerate(LOOKS))
    graph += ";" + "".join(f"[b{i}]" for i in range(n)) + f"hstack=inputs={n}[v]"
    r = subprocess.run([*media.FFMPEG, "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{w}x{h}", "-i", "pipe:0", "-filter_complex", graph, "-map", "[v]",
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr0", "-"], input=bytes(surface.get_data()), capture_output=True, timeout=60,
                       env={**os.environ})
    if len(r.stdout) != w * n * h * 4:
        raise ValueError(r.stderr.decode("utf-8", "replace")[-300:])
    return cairo.ImageSurface.create_for_data(bytearray(r.stdout), cairo.FORMAT_RGB24, w * n, h, w * n * 4)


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


FONTS = {  # вид: (шрифт, размер от короткой стороны кадра); остальные — как у заголовка
    "dissolve": ("Noto Sans Light", 0.11), "spread": ("Noto Sans Medium", 0.075), "words": ("Noto Sans Black", 0.105),
    "wave": ("Noto Sans Black", 0.11), "reveal": ("Noto Sans Medium", 0.1), "line": ("Noto Sans Bold", 0.09),
    "slide": ("Noto Sans Black Italic", 0.12), "type": ("DejaVu Sans Mono Bold", 0.06), "glitch": ("DejaVu Sans Mono Bold", 0.1),
    "gradient": ("Noto Sans Black", 0.13), "outline": ("Noto Sans Black", 0.15), "neon": ("Noto Sans Medium", 0.11),
    "bold": ("Noto Sans Black", 0.17), "lower": ("Noto Sans Bold", 0.052), "sub": ("Noto Sans Semi-Bold", 0.05),
    "box": ("Noto Sans Bold", 0.062), "ticker": ("Noto Sans Semi-Bold", 0.05), "credits": ("Noto Sans Medium", 0.055),
}
SLOW = {"focus": 0.9, "dissolve": 1.2, "reveal": 0.9, "zoom": 0.7, "spread": 0.8, "line": 0.8}  # сколько длится появление, секунды


def fonts():
    """Семейства шрифтов с русскими буквами, что есть в системе."""
    r = subprocess.run(["fc-list", ":lang=ru:scalable=true", "--format", "%{family[0]}\n"], capture_output=True, timeout=30)
    names = {x.replace("\\", "") for x in r.stdout.decode("utf-8", "replace").splitlines() if x and not x.startswith(".")}
    return sorted(names - {"Noto Mono", "MotoyaLCedar", "Nimbus Sans", "Nimbus Roman", "Nimbus Mono PS"}, key=str.lower)  # двойники других


def _blurred(cr, draw, radius, w, h):
    """Нарисовать не в фокусе: уменьшенная картинка, сложенная со сдвигами по кругу."""
    k = max(1.0, radius / 3)
    sw, sh = int(w / k) + 1, int(h / k) + 1
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
    c = cairo.Context(small)
    c.scale(1 / k, 1 / k)
    draw(c)
    soft = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
    c = cairo.Context(soft)
    c.set_operator(cairo.OPERATOR_ADD)
    spots = [(0, 0)] + [(q * radius / k * math.cos(a), q * radius / k * math.sin(a))
                        for q, n in ((0.5, 6), (1.0, 12)) for a in (2 * math.pi * i / n for i in range(n))]
    for x, y in spots:
        c.set_source_surface(small, x, y)
        c.paint_with_alpha(1 / len(spots))
    cr.save()
    cr.scale(k, k)
    cr.set_source_surface(soft, 0, 0)
    cr.paint()
    cr.restore()


def _pieces(lay, text, letters):
    """Места слов или букв в строке: (x, y, ширина, высота) в точках."""
    out, at = [], 0
    for part in (list(text) if letters else re.split(r"(\s+)", text)):
        end = at + len(part.encode())
        if part.strip():
            a, b = lay.index_to_pos(at), lay.index_to_pos(end - len(part[-1].encode()))
            x, right = a.x / Pango.SCALE, (b.x + b.width) / Pango.SCALE
            if b.y != a.y:  # длинное слово перенесено: берём обе строки целиком
                x, right = 0, lay.get_width() / Pango.SCALE
            out.append((x, a.y / Pango.SCALE, right - x, (b.y + b.height - a.y) / Pango.SCALE))
        at = end
    return out


def draw_title(cr, t, w, h, second):
    """Титр в момент second от его начала."""
    style, unit = t["style"], min(w, h) * t["size"]
    text, dur = t["text"], t["dur"]
    if not text.strip():
        return
    edge = min(SLOW.get(style, 0.5), dur / 3)
    into, out = _ease(second / edge), _ease((dur - second) / edge)
    alpha = {"type": out, "words": out, "wave": out, "glitch": 1.0, "credits": 1.0, "ticker": 1.0,
             "focus": min(1.0, 1.8 * min(into, out))}.get(style, min(into, out))
    if style == "type":
        text = text[:max(0, math.ceil(second / min(dur * 0.6, len(text) * 0.07 + 0.01) * len(text)))]
        if not text:
            return
    elif style in ("bold", "outline"):
        text = text.upper()
    elif style == "ticker":
        text = "   •   ".join(x.strip() for x in text.splitlines() if x.strip())
    color, width = _hex(t["color"]), w * 0.86
    font, size = FONTS.get(style, ("Noto Sans Bold", 0.1))
    if t["font"]:  # насыщенность и наклон остаются от вида титра
        font = Pango.FontDescription(font)
        font.set_family(t["font"])
        font = font.to_string()
    em = size * unit
    lay = _layout(cr, text, font, em, width, Pango.Alignment.LEFT if style == "lower" else Pango.Alignment.CENTER)
    if style == "credits":
        lay.set_spacing(int(em * 0.45 * Pango.SCALE))
    elif style == "ticker":
        lay.set_width(-1)
    elif style == "spread":
        def space(v):
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_letter_spacing_new(int(em * v * Pango.SCALE)))
            lay.set_attributes(attrs)
        # Строки разбиваются один раз, по самому широкому виду: иначе слова прыгали бы по ходу движения
        space(0.42)
        raw = text.encode()
        lines = [raw[s.start_index:s.start_index + s.length].decode() for s in (lay.get_line_readonly(i) for i in range(lay.get_line_count()))]
        lay.set_text("\n".join(x.strip() for x in lines), -1)
        lay.set_width(int(w * 2 * Pango.SCALE))
        width = w * 2
        space(0.02 + 0.4 * min(1, second / dur))
    lw, lh = lay.get_pixel_size()
    x, y = (w - width) / 2, (h - lh) / 2
    ink = lay.get_pixel_extents()[1]  # где текст на самом деле внутри строки
    if style in ("sub", "box"):
        y = h * 0.92 - lh
    elif style == "ticker":
        x, y = w - (w + lw) * second / dur, h * 0.93 - lh
    elif style == "lower":
        x, y = w * 0.07 - (1 - min(into, out)) * w * 0.06, h * 0.86 - lh
    elif style == "credits":
        y = h - (h + lh) * min(1, second / dur)
    elif style in ("title", "gradient"):
        y += (1 - into) * unit * 0.03
    elif style == "slide":
        x += (1 - into) ** 2 * w * 0.7 - (1 - out) ** 2 * w * 0.7
    y += t["y"] * h
    if style != "ticker":
        x += t["x"] * w

    def text_only(c, dx=0, dy=0):
        c.move_to(x + dx, y + dy)
        PangoCairo.show_layout(c, lay)

    def outline(c, line, dy=0):
        c.move_to(x, y + dy)
        PangoCairo.layout_path(c, lay)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.set_line_width(em * line)

    def face(c):
        """Сам текст: тень и заливка."""
        if style in ("box", "lower"):
            pad = em * 0.45
            bx, by, bw, bh = x + ink.x - pad, y - pad * 0.5, ink.width + pad * 2, lh + pad
            _round(c, bx, by, bw, bh, pad * 0.5)
            c.set_source_rgba(0.06, 0.06, 0.09, 0.78)
            c.fill()
            if style == "lower":
                c.set_source_rgb(*color)
                _round(c, bx, by, max(3, pad * 0.22), bh, pad * 0.1)
                c.fill()
        elif style == "ticker":
            c.set_source_rgba(0.06, 0.06, 0.09, 0.8)
            c.rectangle(0, y - em * 0.3, w, lh + em * 0.6)
            c.fill()
        elif style == "neon":
            outline(c, 0.3)
            for k, a in ((0.34, 0.07), (0.22, 0.12), (0.12, 0.25), (0.05, 0.6)):
                c.set_source_rgba(*color, a)
                c.set_line_width(em * k)
                c.stroke_preserve()
            c.set_source_rgb(*(1 - (1 - v) * 0.25 for v in color))
            c.fill()
            return
        elif style == "outline":
            outline(c, 0.09)
            c.set_source_rgba(0, 0, 0, 0.45)
            c.stroke_preserve()
            c.set_line_width(em * 0.045)
            c.set_source_rgb(*color)
            c.stroke()
            return
        elif style == "sub":
            outline(c, 0.16)
            c.set_source_rgba(0, 0, 0, 0.9)
            c.stroke()
        else:  # мягкая тень со всех сторон: читается и на светлом
            outline(c, 0.2, em * 0.03)
            for k, a in ((0.2, 0.07), (0.12, 0.12), (0.05, 0.25)):
                c.set_source_rgba(0, 0, 0, a)
                c.set_line_width(em * k)
                c.stroke_preserve()
            c.new_path()
        if style == "gradient":
            g = cairo.LinearGradient(x + ink.x, 0, x + ink.x + max(1, ink.width), 0)
            stops = [(0.54, 0.3, 1.0), (1.0, 0.33, 0.55), (1.0, 0.62, 0.24)] if t["color"].lower() == "#ffffff" else [color, tuple(v * 0.45 + 0.55 for v in color), color]
            for i, stop in enumerate(stops):
                g.add_color_stop_rgb(i / 2, *stop)
            c.set_source(g)
        else:
            c.set_source_rgb(*color)
        text_only(c)

    group = alpha < 1
    cr.save()
    if group:
        cr.push_group()
    mx, my = x + width / 2, y + lh / 2
    if style == "focus" and (soft := 1 - min(into, out)) > 0.02:
        _blurred(cr, face, soft * em * 0.55, w, h)
    elif style == "zoom":
        s = 0.55 + 0.45 * into + 0.08 * second / dur + 0.5 * (1 - out)
        cr.translate(mx * (1 - s), my * (1 - s))
        cr.scale(s, s)
        face(cr)
    elif style in ("words", "wave"):
        pieces = _pieces(lay, text, style == "wave")
        one = 0.35 if style == "words" else 0.45
        gap = min(0.28 if style == "words" else 0.06, max(0.0, dur * 0.5 - one) / max(1, len(pieces)))
        if second >= one + gap * len(pieces):
            face(cr)
        else:
            cr.push_group()
            face(cr)
            whole = cr.pop_group()
            for i, (px, py, pw, ph) in enumerate(pieces):
                p = _ease((second - i * gap) / one)
                if p <= 0:
                    break
                cr.save()
                cr.translate(0, (1 - p) * em * (0.25 if style == "words" else 0.8))
                cr.rectangle(x + px, y + py - em * 0.1, pw + (em * 0.12 if style == "words" else 0), ph + em * 0.2)
                cr.clip()
                cr.set_source(whole)
                cr.paint_with_alpha(p)
                cr.restore()
    elif style == "reveal" and into < 1:
        cr.push_group()
        face(cr)
        cr.pop_group_to_source()
        left, span, soft = x + ink.x - em * 0.3, ink.width + em * 0.6, em * 1.2
        front = left + (span + soft) * min(1, second / edge)
        g = cairo.LinearGradient(front - soft, 0, front, 0)
        g.add_color_stop_rgba(0, 0, 0, 0, 1)
        g.add_color_stop_rgba(1, 0, 0, 0, 0)
        cr.mask(g)
    elif style == "line":
        half, base = (ink.width / 2 + em * 0.3) * min(1, into * 1.6), y + lh + em * 0.12
        cx = x + ink.x + ink.width / 2
        _round(cr, cx - half, base, half * 2, max(2, em * 0.07), em)
        cr.set_source_rgb(*color)
        cr.fill()
        cr.rectangle(0, 0, w, base)
        cr.clip()
        cr.translate(0, (1 - _ease((into - 0.3) / 0.7)) * (lh + em * 0.2))
        face(cr)
    elif style == "glitch":
        near = min(second, dur - second) / 0.45
        tick = int(second * 14)
        jolt = (1 - near) if near < 1 else 0.35 if tick % 23 in (0, 1) else 0
        if jolt <= 0 or tick * 7 % 5 or near >= 0.8:  # иначе кадр пустой: мигание на входе и выходе
            d = em * 0.16 * jolt * (1 if tick % 2 else -1)
            if jolt > 0:
                for tint, k in (((0.0, 0.95, 1.0), 1), ((1.0, 0.1, 0.4), -1)):
                    cr.set_source_rgba(*tint, 0.8)
                    text_only(cr, d * k, d * k * 0.25)
            face(cr)
            if jolt > 0:  # полоса, съехавшая вбок
                by = y + lh * ((tick * 37 % 80) / 100)
                cr.rectangle(0, by, w, lh * 0.18)
                cr.clip()
                cr.set_source_rgb(*color)
                text_only(cr, d * 3)
    else:
        face(cr)
    if group:
        cr.pop_group_to_source()
        cr.paint_with_alpha(max(0, alpha))
    cr.restore()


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


def _tone(item):
    """Шум и эквалайзер."""
    out = [f"highpass=f=70,afftdn=nr={6 + 24 * item['denoise']:.1f}:nf=-38:tn=1"] if item["denoise"] > 0.01 else []
    return out + ([t] if (t := TONES.get(item["eq"], TONES["none"])[1]) else [])


def sound_graph(project, start=0.0, first=0):
    """Входы и граф ffmpeg для звука от секунды start до конца фильма. Метка результата — [sound]."""
    fps, total = project.fps, project.total() / project.fps
    items = []  # файл, место на ленте, начало и длина в файле, скорость, громкость, нарастание, затухание
    for p in project.layout():
        c = p.clip
        if c["kind"] != "video" or c["mute"] or c["volume"] <= 0:
            continue
        items.append((c["path"], p.at / fps, c["start"], p.n / fps, c["speed"], c["volume"] * c["gain"],
                      p.tin / fps or 0.008, p.tout / fps or 0.008, _tone(c)))
    for s in project.sounds:
        if not s["mute"] and s["volume"] > 0:
            items.append((s["path"], s["start"], s["in"], s["out"] - s["in"], 1.0, s["volume"] * s["gain"],
                          s["fade_in"] or 0.008, s["fade_out"] or 0.008, _tone(s)))
    inputs, graph, names = [], [], []
    for path, at, source, length, speed, volume, fin, fout, tone in items:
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
        steps = (_tempo(speed) if speed != 1 else []) + tone + [f"volume={volume:.3f}"]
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


def export(project, out, short=1080, quality="good", progress=lambda done, total: None, stop=None, size=None):
    """Собрать фильм в MP4 (H.264 + AAC). Пишется во временный файл, готовый появляется под своим именем."""
    stop = stop or threading.Event()
    w, h = size or size_of(project, short)
    total, fps = project.total(), project.fps
    if not total:
        raise ValueError("Фильм пустой")
    for c in project.clips + project.sounds:
        if c.get("kind") != "color" and not os.path.exists(c["path"]):
            raise ValueError(f"Не найден файл: {c['path']}")
    for path in dict.fromkeys(c["path"] for c in project.clips if c["kind"] == "video" and c["stab"]):
        try:
            media.make_stable(path, stop)
        except media.Stopped:
            raise Cancelled from None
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


# --- один предмет с ленты отдельным файлом ---
def piece(kind, item):
    """(имя файла, готовый файл или None). Нетронутый клип — это сам исходник, пересобирать его незачем."""
    path = item.get("path") or ""
    stem, tail = os.path.splitext(os.path.basename(path))
    if item.get("kind") == "color":
        return "Фон.mp4", None
    free = {"id", "path", "kind", "start", "end", "in", "out", "trans", "fit", "burns", "link", "fade_out", "colors"}
    base = SOUND if kind == "sounds" else CLIP
    same = all(item[k] == base[k] for k in base if k not in free)
    if kind == "clips" and (item["fit"] in ("move", "fill")):
        same = False
    if item.get("kind") == "photo":
        return (os.path.basename(path), path) if same else (stem + ".png", None)
    a, b = (item["in"], item["out"]) if kind == "sounds" else (item["start"], item["end"])
    if same and a < 0.05 and b > media.probe(path)["dur"] - 0.05 and (kind == "clips") == (media.kind_of(path) == "video"):
        return os.path.basename(path), path
    return (stem + ".m4a" if kind == "sounds" else stem + ".mp4"), None


def save_piece(project, kind, item, out, progress=lambda done, total: None, stop=None):
    """Клип таким, каков он на ленте: обрезан, с эффектами, скоростью и звуком, но без титров и соседей."""
    out, ready = Path(out), piece(kind, item)[1]
    if ready:
        made = media.bring(ready, out.parent / f".{media.new_part()}", lambda part: progress(part, 1), stop)
        try:
            os.replace(made, out)
        finally:
            os.rmdir(os.path.dirname(made))
        return
    if kind == "sounds":
        length = item["out"] - item["in"]
        steps = _tone(item) + [f"volume={item['volume'] * item['gain']:.3f}", f"afade=t=in:st=0:d={item['fade_in'] or 0.008:.3f}",
                               f"afade=t=out:st={length - (item['fade_out'] or 0.008):.3f}:d={item['fade_out'] or 0.008:.3f}", "alimiter=limit=0.97:level=disabled"]
        part = out.with_name(f".{media.new_part()}.m4a")
        try:
            media._run([*media.FFMPEG, "-ss", f"{item['in']:.3f}", "-t", f"{length:.3f}", "-i", "file:" + item["path"], "-vn", "-af", ",".join(steps),
                        "-c:a", "aac", "-b:a", "256k", "-y", "file:" + str(part)], timeout=900)
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
        return
    single = Project({**project.data, "media": [], "clips": [{**item, "trans": None}], "titles": [], "sounds": []})
    size = size_of(project, 1080)
    if item["kind"] != "color" and item["fit"] in ("fit", "blur") and not item["crop"]:  # форма исходника: без полей по краям
        sw, sh = turned(media.probe(item["path"]), item)
        k = min(1.0, 1920 / max(sw, sh))
        size = max(2, round(sw * k / 2) * 2), max(2, round(sh * k / 2) * 2)
        single.clips[0]["fit"] = "fit"
    elif item["kind"] != "color" and item["fit"] == "fill" and len(item["crop"] or ()) == 4:  # форма рамки
        sw, sh = turned(media.probe(item["path"]), item)
        _, _, cw, ch = crop_rect(item["crop"], sw, sh, 1)
        k = min(1.0, 1920 / max(sw * cw, sh * ch))
        size = max(16, round(sw * cw * k / 2) * 2), max(16, round(sh * ch * k / 2) * 2)
    if item["kind"] == "photo":
        single.clips[0]["burns"] = False
        part = out.with_name(f".{media.new_part()}.png")
        try:
            still(single, 0, *size).write_to_png(str(part))
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
        return
    export(single, out, progress=progress, stop=stop, size=size)
