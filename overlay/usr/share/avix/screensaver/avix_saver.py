#!/usr/bin/env python3
"""Хранители экрана AVIX OS для xscreensaver: «Волны» и «Матрица».

Запуск: avix-screensaver --mode waves|matrix
  xscreensaver передаёт окно в переменной XSCREENSAVER_WINDOW (или -window-id):
  заставка рисует прямо в него. Без окна открывается на весь экран (Esc — выход).
  --snapshot FILE [--size WxH] [--seconds N] — нарисовать кадр в файл (для проверки).

Работает на PyQt6 из AVIX Браузера (/opt/avix-browser/venv). Волны рисуются в
половинном разрешении и растягиваются: на слабом железе это в разы дешевле.
"""
import argparse
import math
import os
import random
import sys
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap, QRadialGradient, QWindow)
from PyQt6.QtWidgets import QApplication, QWidget

BIRD = "/usr/share/avix-browser/bird.png"


class Waves:
    """Светящиеся волны в цветах AVIX и плывущая птица-оригами."""
    fps = 30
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


class Matrix:
    """Падающие символы: латиница, кириллица и цифры."""
    fps = 20
    scale = 1.0
    CHARS = "0123456789ABCDEFXZ+-*=<>:АБВГДЕЖЗИКЛМНПРСТУФХЦЧШЭЮЯλΣΩ"

    def __init__(self, seed=None):
        self.rnd = random.Random(seed)
        self.buf = None

    def _setup(self, w, h):
        self.cell = max(12, int(h / 48))
        self.font = QFont("DejaVu Sans Mono")
        self.font.setPixelSize(self.cell)
        self.font.setBold(True)
        self.cols = w // self.cell + 1
        self.rows = h // self.cell + 1
        self.drops = [self.rnd.uniform(-self.rows, 0) for _ in range(self.cols)]
        self.speed = [self.rnd.uniform(0.35, 1.0) for _ in range(self.cols)]
        self.last = [None] * self.cols
        self.buf = QImage(w, h, QImage.Format.Format_RGB32)
        self.buf.fill(QColor(0, 0, 0))

    def draw(self, p, w, h, t):
        if self.buf is None or self.buf.width() != w or self.buf.height() != h:
            self._setup(w, h)
        q = QPainter(self.buf)
        q.fillRect(QRect(0, 0, w, h), QColor(0, 0, 0, 28))  # след гаснет
        q.setFont(self.font)
        c = self.cell
        for i in range(self.cols):
            prev = int(self.drops[i])
            self.drops[i] += self.speed[i]
            row = int(self.drops[i])
            if row != prev and row >= 0:
                if self.last[i]:
                    q.setPen(QColor(40, 230, 110))
                    q.drawText(QRect(i * c, (row - 1) * c, c, c), Qt.AlignmentFlag.AlignCenter, self.last[i])
                ch = self.rnd.choice(self.CHARS)
                q.setPen(QColor(215, 255, 225))
                q.drawText(QRect(i * c, row * c, c, c), Qt.AlignmentFlag.AlignCenter, ch)
                self.last[i] = ch
            if row > self.rows and self.rnd.random() > 0.97:
                self.drops[i] = self.rnd.uniform(-20, 0)
                self.speed[i] = self.rnd.uniform(0.35, 1.0)
                self.last[i] = None
        q.end()
        p.drawImage(0, 0, self.buf)


class Saver(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.scene = scene
        self.t0 = time.monotonic()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(int(1000 / scene.fps))

    def paintEvent(self, _):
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
        if e.key() == Qt.Key.Key_Escape and self.windowHandle().parent() is None:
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("waves", "matrix"), default="waves")
    ap.add_argument("-window-id", "--window-id", dest="wid")
    ap.add_argument("-root", action="store_true")
    ap.add_argument("--snapshot")
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--seconds", type=float, default=4)
    args, _ = ap.parse_known_args()
    make = Waves if args.mode == "waves" else Matrix  # сцену создаём после приложения Qt (картинки)

    if args.snapshot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QGuiApplication(sys.argv[:1])
        scene = make()
        if args.mode == "waves" and not os.path.exists(BIRD):
            here = os.path.dirname(os.path.abspath(__file__))
            alt = os.path.join(here, "..", "..", "avix-browser", "bird.png")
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
