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


CONF = os.path.expanduser("~/.config/avix/screensaver.json")
MATRIX_DEFAULTS = {"speed": 50, "depth": 65, "fog": 50, "top": True, "clock": True}   # как в видео владельца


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


def make_glyphs(rnd, n=44):
    """Знаки «цифрового дождя» из штрихов: свои, похожие на зеркальные слоговые знаки, + цифры.
    Каждый — список отрезков в клетке 0…1 (ширина 0,7)."""
    W = 0.7
    parts = [
        [(0, 0.08, W, 0.08)], [(0.05, 0.45, W - 0.05, 0.45)], [(0, 0.92, W, 0.92)],
        [(W, 0.08, W, 0.92)], [(0, 0.08, 0, 0.6)], [(W * 0.5, 0.08, W * 0.5, 0.92)],
        [(W, 0.3, 0.05, 0.92)], [(0.1, 0.25, W * 0.5, 0.55)], [(W * 0.5, 0.45, W, 0.92)],
        [(0, 0.08, W, 0.08), (W, 0.08, W * 0.4, 0.92)], [(0.1, 0.3, 0.3, 0.45), (0.1, 0.6, 0.3, 0.75)],
        [(W * 0.5, 0.0, W * 0.5, 0.3)], [(0, 0.65, W, 0.65)],
    ]
    out = []
    while len(out) < n:
        k = rnd.choice((2, 2, 3, 3, 4))
        g = [seg for part in rnd.sample(parts, k) for seg in part]
        if g not in out:
            out.append(g)
    digits = {  # те же штрихи: цифры как на табло
        "0": [(0, 0.08, W, 0.08), (W, 0.08, W, 0.92), (W, 0.92, 0, 0.92), (0, 0.92, 0, 0.08)],
        "1": [(W * 0.5, 0.08, W * 0.5, 0.92), (W * 0.2, 0.25, W * 0.5, 0.08)],
        "2": [(0, 0.08, W, 0.08), (W, 0.08, W, 0.5), (W, 0.5, 0, 0.5), (0, 0.5, 0, 0.92), (0, 0.92, W, 0.92)],
        "3": [(0, 0.08, W, 0.08), (W, 0.08, W, 0.92), (0, 0.5, W, 0.5), (0, 0.92, W, 0.92)],
        "5": [(W, 0.08, 0, 0.08), (0, 0.08, 0, 0.5), (0, 0.5, W, 0.5), (W, 0.5, W, 0.92), (W, 0.92, 0, 0.92)],
        "7": [(0, 0.08, W, 0.08), (W, 0.08, W * 0.3, 0.92)],
        "9": [(W, 0.5, 0, 0.5), (0, 0.5, 0, 0.08), (0, 0.08, W, 0.08), (W, 0.08, W, 0.92)],
    }
    return out + list(digits.values())


class Matrix:
    """«Цифровой дождь» в объёме, в духе заставки RedPill (свой код): столбцы знаков на разной глубине —
    дальние мельче и тонут в тумане, у столбца белая светящаяся голова и гаснущий зелёный хвост,
    знаки на ходу меняются, экран заполняется сверху. Внизу слева — часы.
    Знаки заранее нарисованы в картинки по 10 размерам и трём цветам: на кадр только копирование."""
    fps = 24
    scale = 1.0
    SIZES = 10
    NEAR, FAR = 1.0, 7.0          # глубина ближнего и дальнего столбца

    def __init__(self, seed=None, conf=None):
        self.rnd = random.Random(seed)
        self.conf = conf or matrix_conf()
        self.size = None
        self.last_t = None
        self.shapes = make_glyphs(random.Random(7))

    # --- подготовка под размер экрана
    def _setup(self, w, h):
        self.size = (w, h)
        c = self.conf
        self.big = h / 20                                  # высота знака ближнего столбца
        fog = c["fog"] / 100
        self.far = self.NEAR + (self.FAR - self.NEAR) * (0.35 + 0.65 * c["depth"] / 100)
        self.cells, self.atlas = [], []
        for b in range(self.SIZES):
            z = self.NEAR * (self.far / self.NEAR) ** (b / (self.SIZES - 1))
            cell = max(5, round(self.big / z))
            # туман: дальние тусклее; без тумана глубину видно только по размеру
            light = math.exp(-fog * 2.6 * (z - self.NEAR) / (self.far - self.NEAR))
            self.cells.append(cell)
            self.atlas.append(self._render(cell, light))
        n = int(w / (self.big * 0.75) * 4.5 * (0.6 + 0.8 * c["depth"] / 100))
        self.streams = [self._stream(w, h, first=True) for _ in range(n)]
        self.font_clock = QFont("Noto Sans")
        self.font_clock.setPixelSize(max(18, int(h / 22)))
        self.font_clock.setWeight(QFont.Weight.Light)

    def _render(self, cell, light):
        """Картинки всех знаков одного размера: [зелёный по яркости 0…5][знак], белая голова, ореол головы."""
        def one(shape, color, width):
            pm = QPixmap(int(cell * 0.8) + 2, cell + 2)
            pm.fill(Qt.GlobalColor.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            ox = (pm.width() - cell * 0.7) / 2
            for x1, y1, x2, y2 in shape:     # зеркально, как в фильме
                q.drawLine(QPointF(ox + (0.7 - x1) * cell, 1 + y1 * cell), QPointF(ox + (0.7 - x2) * cell, 1 + y2 * cell))
            q.end()
            return pm
        width = max(1.0, cell * 0.11)
        greens = []
        for k in range(6):                                 # хвост: от яркого к тёмному
            a = light * (1.0 - k / 6.5)
            col = QColor(int(30 + 70 * a * (k == 0)), int(255 * a), int(70 * a))
            greens.append([one(s, col, width) for s in self.shapes])
        head = QColor(int(225 * light + 20), int(255 * light), int(225 * light + 20))
        heads = [one(s, head, width * 1.15) for s in self.shapes]
        halo = QPixmap(cell * 2, cell * 2)
        halo.fill(Qt.GlobalColor.transparent)
        q = QPainter(halo)
        g = QRadialGradient(QPointF(cell, cell), cell * 0.7)
        g.setColorAt(0, QColor(170, 255, 190, int(60 * light)))
        g.setColorAt(1, QColor(170, 255, 190, 0))
        q.fillRect(halo.rect(), g)
        q.end()
        return greens, heads, halo

    def _stream(self, w, h, first=False):
        """Столбец: глубина (номер размера), место по горизонтали, голова, скорость, длина, знаки."""
        r = self.rnd
        b = min(self.SIZES - 1, int(r.random() ** 0.8 * self.SIZES))   # дальних больше, как в объёме
        cell = self.cells[b]
        rows = int(h / cell) + 2
        length = r.randint(8, 28)
        speed = (3 + 9 * self.conf["speed"] / 100) * r.uniform(0.7, 1.3) * (0.45 + 0.55 * cell / self.big)
        if first and not self.conf["top"]:
            head = r.uniform(0, rows + length)
        else:   # сверху: столбцы выходят по очереди, экран заполняется постепенно
            head = -r.uniform(0, rows * (4.0 if first else 0.8))
        return {"b": b, "x": r.uniform(-cell, w), "head": head, "speed": speed, "len": length, "rows": rows,
                "g": [r.randrange(len(self.shapes)) for _ in range(rows + length + 2)]}

    def draw(self, p, w, h, t):
        if self.size != (w, h):
            self._setup(w, h)
            self.last_t = t
        dt = min(0.2, max(0.0, t - (self.last_t if self.last_t is not None else t)))
        self.last_t = t
        p.fillRect(QRectF(0, 0, w, h), QColor(0, 0, 0))
        r = self.rnd
        n_shapes = len(self.shapes)
        # дальние — первыми, ближние поверх
        for s in sorted(self.streams, key=lambda s: -s["b"]):
            s["head"] += s["speed"] * dt
            if s["head"] - s["len"] > s["rows"]:
                s.update(self._stream(w, h))
                continue
            greens, heads, halo = self.atlas[s["b"]]
            cell = self.cells[s["b"]]
            g = s["g"]
            if r.random() < 0.35:                          # знаки на ходу меняются
                g[r.randrange(len(g))] = r.randrange(n_shapes)
            top = int(s["head"])
            x = s["x"]
            for k in range(s["len"]):
                row = top - k
                if row < 0:
                    break
                if row >= s["rows"]:
                    continue
                y = row * cell
                if k == 0:
                    p.drawPixmap(QPointF(x - cell * 0.6, y - cell * 0.5), halo)
                    p.drawPixmap(QPointF(x, y), heads[g[row]])
                else:
                    shade = min(5, k * 6 // s["len"])
                    p.drawPixmap(QPointF(x, y), greens[shade][g[row]])
        if self.conf["clock"]:
            p.setFont(self.font_clock)
            p.setPen(QColor(235, 235, 235, 220))
            p.drawText(QPointF(w * 0.03, h * 0.70), time.strftime("%H:%M"))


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
    grid.setVerticalSpacing(14)
    sliders = {}
    soft = "color: palette(mid); font-size: 11px;"
    for i, (key, title, left, right) in enumerate([
            ("speed", "Скорость падения", "Медленно", "Быстро"),
            ("depth", "Глубина", "Мелко", "Глубоко"),
            ("fog", "Туман", "Нет", "Густой")]):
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
    grid.addLayout(checks, 3, 1)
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
