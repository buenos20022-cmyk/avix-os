#!/usr/bin/env python3
"""Хранители экрана AVIX OS для xscreensaver: «Волны» и «Матрица».

Запуск: avix-screensaver --mode waves|matrix
  xscreensaver передаёт окно в переменной XSCREENSAVER_WINDOW (или -window-id):
  заставка рисует прямо в него. Без окна открывается на весь экран (Esc — выход).
  --snapshot FILE [--size WxH] [--seconds N] — нарисовать кадр в файл (для проверки).

Работает на PyQt6 из Ubuntu (пакет python3-pyqt6). Волны рисуются в
половинном разрешении и растягиваются: на слабом железе это в разы дешевле.
"""
import argparse
import math
import os
import random
import sys
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap, QRadialGradient, QWindow)
from PyQt6.QtWidgets import QApplication, QWidget

BIRD = "/usr/share/avix/bird.png"


class Waves:
    """Светящиеся волны в цветах AVIX и плывущая птица-оригами."""
    fps = 24      # владелец 17.12.2026: 30 кадров/с сервер не тянул (выходило 21–22, неровно)
    scale = 0.5

    def __init__(self, seed=None):
        rnd = random.Random(seed)
        hues = [212, 196, 262, 286, 226, 318]
        self.waves = []
        for i, hue in enumerate(hues):
            self.waves.append(dict(
                base=0.50 + 0.07 * (i - 2.5) / 2.5 + rnd.uniform(-0.03, 0.03),
                amp=rnd.uniform(0.05, 0.11), k=rnd.uniform(1.1, 2.2), k2=rnd.uniform(2.5, 4.0),
                speed=rnd.uniform(0.18, 0.38) * rnd.choice((-1, 1)), ph=rnd.uniform(0, 6.3),
                color=QColor.fromHsv(hue, 170, 255)))
        self.sparks = [[rnd.random(), rnd.random(), rnd.uniform(0.4, 1.6), rnd.uniform(0, 6.3)]
                       for _ in range(70)]
        self.bird = QPixmap(BIRD) if os.path.exists(BIRD) else QPixmap()

    def draw(self, p, w, h, t):
        bg = QLinearGradient(0, 0, w * 0.4, h)
        bg.setColorAt(0, QColor("#030824"))
        bg.setColorAt(0.6, QColor("#0A1A5E"))
        bg.setColorAt(1, QColor("#16106A"))
        p.fillRect(QRectF(0, 0, w, h), bg)
        glow = QRadialGradient(QPointF(w * 0.62, h * 0.45), h * 0.75)
        glow.setColorAt(0, QColor(70, 120, 255, 90))
        glow.setColorAt(1, QColor(70, 120, 255, 0))
        p.fillRect(QRectF(0, 0, w, h), glow)

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        step = max(4, w // 160)
        for wv in self.waves:
            path = QPainterPath()
            for i, x in enumerate(range(-step, w + 2 * step, step)):
                u = x / w
                y = h * (wv["base"]
                         + wv["amp"] * math.sin(wv["k"] * 6.283 * u + wv["ph"] + t * wv["speed"])
                         + 0.35 * wv["amp"] * math.sin(wv["k2"] * 6.283 * u - t * wv["speed"] * 1.7))
                path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
            c = wv["color"]
            for width, alpha in ((h * 0.045, 18), (h * 0.016, 45), (h * 0.005, 150), (max(1.0, h * 0.0016), 255)):
                # бледный ореол — без сглаживания краёв: его не видно, а стоило оно больше половины кадра
                p.setRenderHint(QPainter.RenderHint.Antialiasing, alpha >= 150)
                col = QColor(c)
                col.setAlpha(alpha)
                p.setPen(QPen(col, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(path)
        for sx, sy, size, ph in self.sparks:
            a = int(120 + 120 * math.sin(t * 1.3 + ph))
            x = (sx * w + t * 6 * size) % w
            y = (sy * h - t * 4 * size) % h
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(170, 200, 255, max(0, a)))
            r = size * h / 900
            p.drawEllipse(QPointF(x, y), r, r)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        if not self.bird.isNull():
            bh = h * 0.30
            bw = bh * self.bird.width() / self.bird.height()
            cx = w * (0.62 + 0.04 * math.sin(t * 0.21))
            cy = h * (0.36 + 0.025 * math.sin(t * 0.7))
            p.save()
            p.translate(cx, cy)
            p.rotate(3 * math.sin(t * 0.5))
            p.drawPixmap(QRectF(-bw / 2, -bh / 2, bw, bh), self.bird, QRectF(self.bird.rect()))
            p.restore()


CONF = os.path.expanduser("~/.config/avix/screensaver.json")
MATRIX_DEFAULTS = {"speed": 50, "depth": 65, "fog": 50, "sat": 75, "top": True, "clock": True}   # как в видео владельца; зелёный сочнее (владелец)


def matrix_conf():
    """Настройки «Матрицы» (0…100, как ползунки); нет файла — значения по умолчанию."""
    c = dict(MATRIX_DEFAULTS)
    try:
        import json
        with open(CONF, encoding="utf-8") as f:
            c.update({k: v for k, v in json.load(f).get("matrix", {}).items() if k in c})
    except (OSError, ValueError, AttributeError):
        pass
    return c


# Знаки «цифрового дождя»: катакана, немного хираганы, цифры и значки; рисуются зеркально.
GLYPHS = "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワン" \
         "せすちさ0123456789Z*+:=<"
GLYPH_FONTS = ("Motoya L Cedar", "MotoyaLCedar", "TakaoGothic", "IPAGothic", "Noto Sans CJK JP")


def zone_now_hm():
    """Часы как на рабочем столе: часовой пояс из виджета часов, иначе время компьютера."""
    try:
        import json
        import zoneinfo
        import datetime
        with open(os.path.expanduser("~/.config/avix/widgets.json"), encoding="utf-8") as f:
            tz = json.load(f).get("clock", {}).get("tz", "")
        if tz:
            return datetime.datetime.now(zoneinfo.ZoneInfo(tz)).strftime("%H:%M")
    except Exception:
        pass
    return time.strftime("%H:%M")


class Matrix:
    """«Цифровой дождь» в объёме, в духе заставки RedPill (свой код): столбцы знаков на разной глубине —
    дальние мельче и тонут в тумане, у столбца белая светящаяся голова и гаснущий зелёный хвост,
    знаки на ходу меняются, экран заполняется сверху. Внизу слева — часы.
    Знаки заранее нарисованы по 16 размерам; столбец — одна готовая картинка, её двигают и масштабируют (24 кадра/с)."""
    fps = 24      # как в кино (владелец): плавно и вдвое легче для процессора
    scale = 1.0
    SIZES = 16
    NEAR, FAR = 1.0, 7.0          # глубина ближнего (знак = big) и дальнего столбца
    ZMIN = 0.45                   # ближе этого столбец «пролетели» — он уходит за край

    def __init__(self, seed=None, conf=None):
        self.rnd = random.Random(seed)
        self.conf = conf or matrix_conf()
        self.size = None
        self.last_t = None
        self.shapes = GLYPHS
        self.clock_text, self.clock_at = "", -1.0
        from PyQt6.QtGui import QFontDatabase
        have = set(QFontDatabase.families())
        self.family = next((f for f in GLYPH_FONTS if f in have), "Noto Sans")

    # --- подготовка под размер экрана
    def _setup(self, w, h):
        self.size = (w, h)
        c = self.conf
        self.big = h / 20                                  # высота знака ближнего столбца
        fog = c["fog"] / 100
        self.far = self.NEAR + (self.FAR - self.NEAR) * (0.35 + 0.65 * c["depth"] / 100)
        self.cells, self.atlas, self.zs, self.meteors = [], [], [], {}
        self.lz0, self.lz1 = math.log(self.ZMIN), math.log(self.far)
        for b in range(self.SIZES):           # размеры от самого близкого до самого дальнего
            z = math.exp(self.lz0 + (self.lz1 - self.lz0) * b / (self.SIZES - 1))
            cell = max(5, round(self.big / z))
            # туман: дальние тусклее; без тумана глубину видно только по размеру
            light = math.exp(-fog * 2.6 * max(0.0, z - self.NEAR) / (self.far - self.NEAR))
            self.cells.append(cell)
            self.zs.append(z)
            self.atlas.append(self._render(cell, light))
        # камера летит вперёд: путь от дальнего края до «пролёта» — около 8 с на средней скорости (как у RedPill)
        self.fly = (self.far - self.ZMIN) / 8 * (0.4 + 1.2 * c["speed"] / 100)
        n = int(w / self.big * 6 * (0.6 + 0.8 * c["depth"] / 100))
        self.streams = [self._stream(w, h, first=True) for _ in range(n)]
        self.font_clock = QFont("Noto Sans")
        self.font_clock.setPixelSize(max(18, int(h / 13)))
        self.font_clock.setWeight(QFont.Weight.Light)

    def _render(self, cell, light):
        """Картинки всех знаков одного размера: [зелёный по яркости 0…5][знак], белая голова, ореол головы.
        Знак — жирный, зеркальный, с полосками строк, как на старом мониторе."""
        gw = max(4, int(cell * 0.82))
        font = QFont(self.family)
        font.setPixelSize(max(4, int(cell * 0.92)))
        font.setBold(True)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        period = max(2, round(cell / 11))           # шаг полосок: тонкие и частые
        stripes = QImage(gw, cell, QImage.Format.Format_ARGB32_Premultiplied)
        stripes.fill(QColor(0, 0, 0, 255))
        q = QPainter(stripes)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        for y in range(period - 1, cell, period):
            q.fillRect(QRect(0, y, gw, 1), QColor(0, 0, 0, 115))
        q.end()

        def one(ch, color):
            img = QImage(gw, cell, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            q = QPainter(img)
            q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            q.setFont(font)
            q.setPen(color)
            q.translate(gw, 0)
            q.scale(-0.86, 1)                     # зеркально и чуть уже, как в фильме
            d = max(0.6, cell * 0.045)          # толще: несколько оттисков со сдвигом
            for dx, dy in ((0, 0), (d, 0), (0, d * 0.6), (d, d * 0.6)):
                q.drawText(QRectF(dx, dy, gw / 0.86, cell), Qt.AlignmentFlag.AlignCenter, ch)
            if cell >= 9:                          # полоски видны только на крупных
                q.resetTransform()
                q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                q.drawImage(0, 0, stripes)
            q.end()
            return QPixmap.fromImage(img)

        # насыщенность: 0 — почти серый, 100 — чистый зелёный (было ~59)
        sat = 0.30 + 0.70 * max(0, min(100, self.conf.get("sat", 75))) / 100
        greens = []
        for k in range(6):                         # хвост: ровный зелёный, гаснет только к концу
            a = light * (1.0, 0.92, 0.82, 0.68, 0.48, 0.28)[k]
            col = QColor.fromHsvF(124 / 360, sat, 0.82 * a)
            greens.append([one(s, col) for s in self.shapes])
        head = QColor(int(215 * light + 25), int(240 * light + 15), int(215 * light + 25))
        heads = [one(s, head) for s in self.shapes]
        halo = QPixmap(cell * 2, cell * 2)
        halo.fill(Qt.GlobalColor.transparent)
        q = QPainter(halo)
        g = QRadialGradient(QPointF(cell, cell), cell * 0.8)
        g.setColorAt(0, QColor(200, 255, 210, int(45 * light)))
        g.setColorAt(1, QColor(200, 255, 210, 0))
        q.fillRect(halo.rect(), g)
        q.end()
        return greens, heads, halo

    def _stream(self, w, h, first=False):
        """Столбец в объёме. Координаты мира — в пикселях ближнего плана (z = 1) от центра экрана:
        X — по горизонтали, Y0 — верх столбца; строки идут вниз с шагом big. На экране:
        x = w/2 + X/z, y = h/2 + (Y0 + строка·big)/z, размер знака big/z."""
        r = self.rnd
        if first:   # с самого начала столбцы уже на всех глубинах (в объёме дальних больше)
            z0, z1 = self.ZMIN + 0.3, self.far
            z = r.uniform(z0, z1)              # камера летит ровно — по глубине столбцы поровну
        else:       # новые выходят из тумана на дальнем краю
            z = self.far * r.uniform(0.92, 1.0)
        X = r.uniform(-0.55, 0.55) * w * z
        Y0 = -h / 2 * self.far * 1.1                # столбец «бесконечный»: верх выше экрана на любой глубине
        rows = int(h * self.far * 1.1 / self.big) + 4
        length = r.randint(12, 42)
        speed = (4 + 9 * self.conf["speed"] / 100) * r.uniform(0.7, 1.3)     # строк в секунду
        if first and not self.conf["top"]:
            head = self._top_row(z, Y0) + r.uniform(0, h * z / self.big)
        else:       # сверху: голова выходит из-за верхнего края, экран заполняется постепенно
            head = self._top_row(z, Y0) - r.uniform(0, (h * z / self.big) * 3.0)
        if not first:   # из тумана столбец выходит, когда дождь в нём уже идёт
            head = self._top_row(z, Y0) + r.uniform(0, h * z / self.big + length)
        return {"z": z, "X": X, "Y0": Y0, "head": head, "speed": speed, "len": length, "rows": rows, "st": None,
                "g": [r.randrange(len(self.shapes)) for _ in range(rows + length + 2)]}

    def _top_row(self, z, Y0):
        """Строка столбца, которая сейчас на верхнем краю экрана."""
        return (-self.size[1] / 2 * z - Y0) / self.big

    EXTRA = 4     # столбец рисуется с запасом на 4 строки вперёд: перерисовка раз в 4 шага головы

    def _strip(self, s, b, top):
        """Зелёный хвост столбца — одна готовая картинка строк [top0-n+1 … top0+EXTRA]. Перерисовывается,
        только когда голова ушла за запас или сменился размер; в остальных кадрах из неё берут нужный
        кусок, двигают и масштабируют. Возвращает картинку и номер её первой строки."""
        n = s["len"]
        st = s.get("st")
        if st and st[0] == b and st[1] == n and st[2] <= top <= st[2] + self.EXTRA:
            return st[3], st[2] - n + 1
        greens = self.atlas[b][0]
        cell = self.cells[b]
        gw = greens[0][0].width()
        pm = QPixmap(gw, (n + self.EXTRA) * cell)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        g, first = s["g"], top - n + 1
        for i in range(n + self.EXTRA):
            row = first + i
            if 0 <= row < len(g):
                q.drawPixmap(QPointF(0, i * cell), greens[self._shade(top - row, n)][g[row]])
        q.end()
        s["st"] = (b, n, top, pm)
        return pm, first

    @staticmethod
    def _shade(k, n):
        return min(5, max(0, k) * 6 // n)

    def _set_glyph(self, s, row, gi):
        """Знак в хвосте сменился — дорисовать его прямо в готовой картинке, без перерисовки столбца."""
        s["g"][row] = gi
        st = s.get("st")
        if not st:
            return
        b, n, top0, pm = st
        i = row - (top0 - n + 1)
        if not 0 <= i < n + self.EXTRA:
            return
        cell = self.cells[b]
        greens = self.atlas[b][0]
        q = QPainter(pm)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        q.fillRect(QRect(0, i * cell, pm.width(), cell), Qt.GlobalColor.transparent)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        q.drawPixmap(QPointF(0, i * cell), greens[self._shade(top0 - row, n)][gi])
        q.end()

    def _head(self, p, s, x, y_base, cf, scale, dt):
        """Голова-«метеорит»: плавно скользит (не по строкам), знак в ней непрерывно перетекает в следующий,
        за ней тянется затухающий белый шлейф, который уходит в зелёный хвост."""
        y = y_base + (s["head"] - 0.7) * cf
        if y > self.size[1] or y < -cf * 2:
            return
        r = self.rnd
        if "hg" not in s:
            s["hg"], s["hg2"], s["hp"] = r.randrange(len(self.shapes)), r.randrange(len(self.shapes)), 0.0
        s["hp"] += dt * 9                         # ~9 перетеканий в секунду
        if s["hp"] >= 1:
            s["hg"], s["hg2"], s["hp"] = s["hg2"], r.randrange(len(self.shapes)), s["hp"] % 1
        b = self._bucket(s["z"])
        ma, mb = self._meteor(b, s["hg"]), self._meteor(b, s["hg2"])
        cell = self.cells[b]
        gw = self.atlas[b][1][0].width()
        f = s["hp"]
        w_, h_ = ma.width() * scale, ma.height() * scale
        tx = x + gw * scale / 2 - w_ / 2             # картинка: шлейф сверху, знак внизу, по центру столбца
        ty = y + cell * scale - h_ + cell * 0.5 * scale
        src = QRectF(ma.rect())
        p.setOpacity(1 - f)                       # знак перетекает: старый гаснет, новый проявляется
        p.drawPixmap(QRectF(tx, ty, w_, h_), ma, src)
        p.setOpacity(f)
        p.drawPixmap(QRectF(tx, ty, w_, h_), mb, src)
        p.setOpacity(1.0)

    def _meteor(self, b, gi):
        """Готовая картинка «метеорита» для знака: ореол, затухающий шлейф вверх и белый знак."""
        key = (b, gi)
        pm = self.meteors.get(key)
        if pm is not None:
            return pm
        greens, heads, halo = self.atlas[b]
        cell = self.cells[b]
        gw = heads[0].width()
        W = halo.width()
        H = int(cell * 1.5) + int(cell * 1.4) + cell
        img = QPixmap(W, H)
        img.fill(Qt.GlobalColor.transparent)
        q = QPainter(img)
        gx = (W - gw) / 2
        gy = H - cell - int(cell * 0.5)
        q.drawPixmap(QPointF(W / 2 - halo.width() / 2, gy + cell / 2 - halo.height() / 2), halo)
        ghosts = ((0.3, 0.5), (0.6, 0.32), (0.95, 0.18), (1.35, 0.08)) if cell >= 8 else ((0.4, 0.4),)
        for up, op in ghosts:                     # шлейф: размытые копии выше головы
            q.setOpacity(op)
            q.drawPixmap(QPointF(gx, gy - up * cell), heads[gi])
        q.setOpacity(1.0)
        q.drawPixmap(QPointF(gx, gy), heads[gi])
        q.end()
        self.meteors[key] = img
        return img

    def _bucket(self, z):
        b = round((math.log(max(self.ZMIN, min(self.far, z))) - self.lz0) / (self.lz1 - self.lz0) * (self.SIZES - 1))
        return min(self.SIZES - 1, max(0, b))

    def draw(self, p, w, h, t):
        if self.size != (w, h):
            self._setup(w, h)
            self.last_t = t
        dt = min(0.2, max(0.0, t - (self.last_t if self.last_t is not None else t)))
        self.last_t = t
        p.fillRect(QRectF(0, 0, w, h), QColor(0, 0, 0))
        r = self.rnd
        n_shapes = len(self.shapes)
        cx, cy, big = w / 2, h / 2, self.big
        for s in self.streams:                    # камера летит вперёд — все столбцы приближаются
            s["z"] -= self.fly * dt
            s["head"] += s["speed"] * dt
        # дальние — первыми, ближние поверх
        for s in sorted(self.streams, key=lambda s: -s["z"]):
            z = s["z"]
            x = cx + s["X"] / z
            cell_f = big / z
            if z < self.ZMIN or x < -cell_f * 2 or x > w + cell_f:   # пролетели или ушёл за край
                s.update(self._stream(w, h))
                continue
            bottom = (self.size[1] / 2 * z - s["Y0"]) / big
            if s["head"] - s["len"] > bottom:     # капля ушла за низ экрана — в этом столбце новая
                s["head"] = self._top_row(z, s["Y0"]) - r.uniform(0, 12)
                s["len"] = r.randint(12, 42)
            g = s["g"]
            top = int(s["head"])
            if r.random() < 4 * dt:               # знаки в хвосте на ходу меняются (~4 раза в секунду)
                i = top - 1 - r.randrange(max(1, s["len"] - 1))
                if 0 <= i < len(g):
                    self._set_glyph(s, i, r.randrange(n_shapes))
            scale = cell_f / self.cells[self._bucket(z)]
            first = top - s["len"] + 1             # верхний знак хвоста
            y0 = cy + s["Y0"] / z + first * cell_f
            if y0 > h or y0 + s["len"] * cell_f < 0:
                continue
            strip, srow = self._strip(s, self._bucket(z), top)
            cell = self.cells[self._bucket(z)]
            # показываем строки [first … top-1]: голова и будущие строки в картинке не видны
            src = QRectF(0, (first - srow) * cell, strip.width(), (s["len"] - 1) * cell)
            p.drawPixmap(QRectF(x - cell_f * 0.4, y0, strip.width() * scale, (s["len"] - 1) * cell_f),
                         strip, src)
            self._head(p, s, x - cell_f * 0.4, cy + s["Y0"] / z, cell_f, scale, dt)
        if self.conf["clock"]:
            p.setFont(self.font_clock)
            p.setPen(QColor(225, 225, 225, 235))
            if t - self.clock_at > 1 or t < self.clock_at:
                self.clock_text, self.clock_at = zone_now_hm(), t
            p.drawText(QPointF(w * 0.085, h * 0.585), self.clock_text)


def nobody():
    """Сеанс RDP, к которому никто не подключён. На обычном экране всегда False."""
    try:
        name = "/xrdp_display_" + os.environ["DISPLAY"].split(":")[1].split(".")[0]
        with open("/proc/net/unix") as f:
            states = [line.split()[5] for line in f if line.rstrip().endswith(name)]
    except (OSError, KeyError, IndexError):
        return False
    return bool(states) and "03" not in states  # 01 — ждёт подключения, 03 — подключён


class Saver(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.scene = scene
        self.t0 = time.monotonic()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        # точный таймер: обычный (CoarseTimer, ±5 %) иногда пропускал кадры — пауза до 155 мс вместо 41,
        # «рывки» заставки (замер 17.12.2026: с точным худший промежуток 53 мс)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.start(int(1000 / scene.fps))
        # никто не смотрит — не рисуем: иначе заставка занимала больше половины ядра сутками (замер 22.12.2026)
        self.idle = 0
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.check)
        self.watch.start(2000)
        self.stats = os.environ.get("AVIX_SAVER_STATS")      # для проверки: сколько кадров/с выходит
        self.frames, self.t_stat = 0, time.monotonic()

    def check(self):
        if nobody():
            if not self.idle:
                self.idle = time.monotonic()
                self.timer.stop()
        elif self.idle:
            self.t0 += time.monotonic() - self.idle  # картинка продолжается с того же места
            self.idle = 0
            self.timer.start()

    def paintEvent(self, _):
        if self.stats:
            self.frames += 1
            if time.monotonic() - self.t_stat >= 5:
                print("fps", round(self.frames / (time.monotonic() - self.t_stat), 1), file=sys.stderr, flush=True)
                self.frames, self.t_stat = 0, time.monotonic()
        w, h = self.width(), self.height()
        p = QPainter(self)
        s = self.scene.scale
        if s < 1:
            img = QImage(max(1, int(w * s)), max(1, int(h * s)), QImage.Format.Format_RGB32)
            q = QPainter(img)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.scene.draw(q, img.width(), img.height(), time.monotonic() - self.t0)
            q.end()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRect(0, 0, w, h), img)
        else:
            self.scene.draw(p, w, h, time.monotonic() - self.t0)
        p.end()

    def keyPressEvent(self, e):
        h = self.windowHandle()
        if e.key() == Qt.Key.Key_Escape and h is not None and h.parent() is None:
            QApplication.quit()


def snapshot(scene, path, size, seconds):
    w, h = size
    img = QImage(w, h, QImage.Format.Format_RGB32)
    frames = max(1, int(seconds * scene.fps))
    for f in range(frames):
        if scene.scale < 1 and f < frames - 1 and isinstance(scene, Waves):
            continue  # волнам история не нужна: рисуем только последний кадр
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scene.draw(p, w, h, f / scene.fps)
        p.end()
    img.save(path)


def save_matrix_conf(conf):
    import json
    data = {}
    try:
        with open(CONF, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(data, dict):
        data = {}
    data["matrix"] = conf
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = CONF + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CONF)


def settings_window():
    """Окно «Матрица — настройки»: живой предпросмотр и ползунки, как у RedPill."""
    from PyQt6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                                 QVBoxLayout)
    app = QApplication(sys.argv[:1])
    app.setApplicationDisplayName("Матрица — настройки")
    conf = matrix_conf()
    saved = dict(conf)

    win = QWidget()
    win.setWindowTitle("Матрица — настройки")
    win.setWindowIcon(QIcon.fromTheme("preferences-desktop-screensaver"))
    root = QVBoxLayout(win)
    root.setContentsMargins(18, 18, 18, 14)
    root.setSpacing(12)

    prev = Saver(Matrix(conf=dict(conf)))
    prev.setCursor(Qt.CursorShape.ArrowCursor)
    prev.setFixedSize(480, 270)
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(prev)
    row.addStretch(1)
    root.addLayout(row)

    def restart():   # предпросмотр начинается заново с новыми настройками
        prev.scene = Matrix(conf=dict(conf))
        prev.t0 = time.monotonic()

    grid = QGridLayout()
    grid.setHorizontalSpacing(28)
    grid.setVerticalSpacing(2)
    sliders = {}
    soft = "color: palette(mid); font-size: 11px;"
    for i, (key, title, left, right) in enumerate([
            ("speed", "Скорость падения", "Медленно", "Быстро"),
            ("depth", "Глубина", "Мелко", "Глубоко"),
            ("fog", "Туман", "Нет", "Густой"),
            ("sat", "Насыщенность зелёного", "Бледный", "Сочный")]):
        col = (i % 2) * 1
        r = (i // 2) * 3
        cell = QVBoxLayout()
        cell.setSpacing(2)
        cell.addWidget(QLabel(title))
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 100)
        s.setValue(int(conf[key]))
        s.setMinimumWidth(220)
        s.sliderReleased.connect(restart)
        s.valueChanged.connect(lambda v, k=key, s=s: (conf.__setitem__(k, v),
                                                      None if s.isSliderDown() else restart()))
        sliders[key] = s
        cell.addWidget(s)
        ends = QHBoxLayout()
        a, b = QLabel(left), QLabel(right)
        a.setStyleSheet(soft)
        b.setStyleSheet(soft)
        ends.addWidget(a)
        ends.addStretch(1)
        ends.addWidget(b)
        cell.addLayout(ends)
        grid.addLayout(cell, r, col)
    checks = QVBoxLayout()
    checks.setSpacing(6)
    boxes = {}
    for key, title in (("top", "Всегда начинать сверху"), ("clock", "Показывать часы")):
        c = QCheckBox(title)
        c.setChecked(bool(conf[key]))
        c.toggled.connect(lambda v, k=key: (conf.__setitem__(k, v), restart()))
        boxes[key] = c
        checks.addWidget(c)
    checks.addStretch(1)
    grid.addLayout(checks, 6, 0, 1, 2)
    root.addLayout(grid)

    btns = QHBoxLayout()
    reset = QPushButton("По умолчанию")
    cancel = QPushButton("Отмена")
    ok = QPushButton("Сохранить")
    ok.setDefault(True)
    btns.addWidget(reset)
    btns.addStretch(1)
    btns.addWidget(cancel)
    btns.addWidget(ok)
    root.addSpacing(6)
    root.addLayout(btns)

    def set_all(values):
        for k, s in sliders.items():
            s.blockSignals(True)
            s.setValue(int(values[k]))
            s.blockSignals(False)
        for k, c in boxes.items():
            c.blockSignals(True)
            c.setChecked(bool(values[k]))
            c.blockSignals(False)
        conf.update(values)
        restart()

    reset.clicked.connect(lambda: set_all(MATRIX_DEFAULTS))
    cancel.clicked.connect(win.close)

    def save():
        save_matrix_conf(dict(conf))
        win.close()
    ok.clicked.connect(save)

    win.setFixedSize(win.sizeHint())
    win.show()
    sys.exit(app.exec())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("waves", "matrix"), default="waves")
    ap.add_argument("--settings", action="store_true")
    ap.add_argument("-window-id", "--window-id", dest="wid")
    ap.add_argument("-root", action="store_true")
    ap.add_argument("--snapshot")
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--seconds", type=float, default=4)
    args, _ = ap.parse_known_args()
    make = Waves if args.mode == "waves" else Matrix  # сцену создаём после приложения Qt (картинки)
    if args.settings:
        settings_window()
        return

    if args.snapshot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QGuiApplication(sys.argv[:1])
        scene = make()
        if args.mode == "waves" and not os.path.exists(BIRD):
            here = os.path.dirname(os.path.abspath(__file__))
            alt = os.path.join(here, "..", "bird.png")
            if os.path.exists(alt):
                scene.bird = QPixmap(alt)
        w, h = (int(v) for v in args.size.split("x"))
        snapshot(scene, args.snapshot, (w, h), args.seconds)
        return

    app = QApplication(sys.argv[:1])
    win = Saver(make())
    wid = args.wid or os.environ.get("XSCREENSAVER_WINDOW")
    if wid:
        parent = QWindow.fromWinId(int(wid, 0))
        win.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        win.winId()
        win.windowHandle().setParent(parent)
        geo = parent.geometry() if parent is not None else QRect()
        if geo.width() < 2 or geo.height() < 2:
            geo = app.primaryScreen().geometry()
        win.setGeometry(0, 0, geo.width(), geo.height())
        win.show()

        def follow():  # окно xscreensaver может поменять размер (окно предпросмотра)
            g = parent.geometry()
            if g.width() > 1 and (g.width(), g.height()) != (win.width(), win.height()):
                win.resize(g.width(), g.height())
        t = QTimer(win)
        t.timeout.connect(follow)
        t.start(1000)
    else:
        win.showFullScreen()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
