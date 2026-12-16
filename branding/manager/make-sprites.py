#!/usr/bin/python3 -I
"""Кадры помощника Менеджера приложений: из src/*.png (512x512, прозрачный фон) делает NAME.png 320x256.

Кадры нарисованы отдельно и стоят в клетке по-разному, поэтому при смене позы робот прыгал бы.
Опора — тёмный экран-лицо: самая большая тёмная область. Кадр масштабируется так, чтобы высота экрана была
как у «idle», и сдвигается, чтобы верх и середина экрана совпали с «idle». У «search» левую часть экрана
закрывает лупа: середина считается от правого края. Щели прозрачности внутри робота (следы вырезания фона)
заделываются цветом соседних точек.
Моргание («blink») делается из «idle»: вместо глаз светящиеся черты, остальное не двигается ни на точку.
У кадра можно задать масштаб вручную (SCALE), если экран-лицо закрыто свечением и мерится неверно.
python3 make-sprites.py ИСХОДНИКИ ПАПКА_ДЛЯ_КАДРОВ
(в проекте: branding/manager/src overlay/usr/share/avix/manager/robot)
"""
import math
import os
import sys
from collections import deque

import cairo
import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib  # noqa: E402

SRC, DIR = sys.argv[1], sys.argv[2]
OUT, WIDE = 256, 320            # высота и ширина клетки; лишняя ширина — для вещей в руках
FRAMES = ["idle", "greeting", "search", "thinking", "install", "remove", "success", "error"]
RIGHT_EDGE = {"search"}         # середина экрана — от правого края
SCALE = {"success": 1.07}       # имя -> масштаб вручную; у «success» лицо закрыто жёлтым свечением


def load(name):
    pb = GdkPixbuf.Pixbuf.new_from_file(os.path.join(SRC, name + ".png"))
    if pb.get_width() != 512 or pb.get_height() != 512:
        pb = pb.scale_simple(512, 512, GdkPixbuf.InterpType.HYPER)
    if not pb.get_has_alpha():
        sys.exit(name + ": нет прозрачности")
    return pb


def fill_holes(pb):
    """Прозрачные точки, до которых нельзя дойти от края кадра по прозрачному, становятся непрозрачными."""
    W, H, st = pb.get_width(), pb.get_height(), pb.get_rowstride()
    px = bytearray(pb.get_pixels())
    clear = lambda i: px[(i // W) * st + (i % W) * 4 + 3] < 128
    seen = bytearray(W * H)
    q = deque(i for i in list(range(W)) + list(range(W * (H - 1), W * H)) + list(range(0, W * H, W)) +
              list(range(W - 1, W * H, W)) if clear(i))
    for i in q:
        seen[i] = 1
    while q:
        i = q.popleft()
        x = i % W
        for j in (i - W, i + W, i - 1 if x else -1, i + 1 if x < W - 1 else -1):
            if 0 <= j < W * H and not seen[j] and clear(j):
                seen[j] = 1
                q.append(j)
    holes = [i for i in range(W * H) if clear(i) and not seen[i]]
    todo = set(holes)
    while todo:                                     # слоями от краёв щели внутрь
        layer = []
        for i in todo:
            x, k = i % W, (i // W) * st + (i % W) * 4
            near = [j for j in (i - W, i + W, i - 1 if x else -1, i + 1 if x < W - 1 else -1)
                    if 0 <= j < W * H and j not in todo and px[(j // W) * st + (j % W) * 4 + 3] >= 128]
            if near:
                for c in range(3):
                    px[k + c] = sum(px[(j // W) * st + (j % W) * 4 + c] for j in near) // len(near)
                layer.append(k)
        if not layer:
            break
        for k in layer:
            px[k + 3] = 255
        todo = {i for i in todo if px[(i // W) * st + (i % W) * 4 + 3] < 128}
    out = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(px)), GdkPixbuf.Colorspace.RGB, True, 8, W, H, st)
    return out, len(holes)


def visor(pb):
    """Рамка самой большой тёмной непрозрачной области и её середина на высоте верх+20."""
    W, H, st = pb.get_width(), pb.get_height(), pb.get_rowstride()
    px = pb.get_pixels()
    dark = bytearray(W * H)
    for y in range(H):
        for x in range(W):
            k = y * st + x * 4
            if px[k + 3] > 200 and max(px[k], px[k + 1], px[k + 2]) < 40:
                dark[y * W + x] = 1
    seen, best = bytearray(W * H), None
    for i in range(W * H):
        if dark[i] and not seen[i]:
            q, pts = deque([i]), []
            seen[i] = 1
            while q:
                j = q.popleft()
                pts.append(j)
                x = j % W
                for m in (j - W, j + W, j - 1 if x else -1, j + 1 if x < W - 1 else -1):
                    if 0 <= m < W * H and dark[m] and not seen[m]:
                        seen[m] = 1
                        q.append(m)
            if best is None or len(pts) > len(best):
                best = pts
    ys = [j // W for j in best]
    y0, y1 = min(ys), max(ys)
    row = [j % W for j in best if j // W == y0 + 20]
    return y0, y1, min(row), max(row)


def main():
    os.makedirs(DIR, exist_ok=True)
    frames = {n: load(n) for n in FRAMES if os.path.exists(os.path.join(SRC, n + ".png"))}
    if "idle" not in frames:
        sys.exit("нужен src/idle.png")
    info = {}
    for n, pb in frames.items():
        pb, holes = fill_holes(pb)
        frames[n] = pb
        info[n] = visor(pb), holes
    (iy0, iy1, il, ir), _h = info["idle"]
    ih, icx = iy1 - iy0, (il + ir) / 2
    scale = OUT / 512
    for n, pb in frames.items():
        (y0, y1, l, r), holes = info[n]
        k = SCALE.get(n) or ih / (y1 - y0)
        cx = r - (ir - icx) / k if n in RIGHT_EDGE else (l + r) / 2
        # точка (cx, y0) кадра встаёт на (icx, iy0) образца, всё в масштабе OUT
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDE, OUT)
        cr = cairo.Context(surf)
        cr.translate((WIDE - OUT) / 2, 0)
        cr.scale(scale, scale)
        cr.translate(icx, iy0)
        cr.scale(k, k)
        cr.translate(-cx, -y0)
        Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST)
        cr.paint()
        surf.write_to_png(os.path.join(DIR, n + ".png"))
        print(f"{n:9} масштаб {k:.3f} сдвиг {icx - cx * k:+.0f},{iy0 - y0 * k:+.0f}  щелей заделано {holes}")
    blink()


def blink():
    """blink.png: «idle» с закрытыми глазами: глаз закрашен цветом экрана, на его месте светящаяся черта."""
    img = cairo.ImageSurface.create_from_png(os.path.join(DIR, "idle.png"))
    W, H, st = img.get_width(), img.get_height(), img.get_stride()
    px = img.get_data()
    # глаза — яркие голубые точки в верхней половине; две самые крупные области
    bright = lambda x, y: (lambda b, g, r, a: a > 200 and b > 200 and g > 170 and r < 170)(*px[y * st + x * 4:y * st + x * 4 + 4])
    seen, blobs = set(), []
    for y in range(H // 2):
        for x in range(W):
            if (x, y) not in seen and bright(x, y):
                q, pts = deque([(x, y)]), []
                seen.add((x, y))
                while q:
                    p = q.popleft()
                    pts.append(p)
                    for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        n = (p[0] + d[0], p[1] + d[1])
                        if 0 <= n[0] < W and 0 <= n[1] < H // 2 and n not in seen and bright(*n):
                            seen.add(n)
                            q.append(n)
                blobs.append(pts)
    eyes = sorted(blobs, key=len)[-2:]
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(out)
    cr.set_source_surface(img, 0, 0)
    cr.paint()
    for pts in eyes:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs) - 11, max(xs) + 11, min(ys) - 11, max(ys) + 11      # с ореолом свечения
        # закрасить глаз цветом экрана рядом с ним (слева от глаза)
        k = ((y0 + y1) // 2) * st + (x0 - 2) * 4
        b, g, r = px[k], px[k + 1], px[k + 2]
        cr.save()
        cr.translate((x0 + x1) / 2, (y0 + y1) / 2)
        cr.scale((x1 - x0) / 2, (y1 - y0) / 2)
        soft = cairo.RadialGradient(0, 0, 0, 0, 0, 1)        # край мягкий: заплатка не видна
        soft.add_color_stop_rgba(0, r / 255, g / 255, b / 255, 1)
        soft.add_color_stop_rgba(0.72, r / 255, g / 255, b / 255, 1)
        soft.add_color_stop_rgba(1, r / 255, g / 255, b / 255, 0)
        cr.set_source(soft)
        cr.arc(0, 0, 1, 0, 2 * math.pi)
        cr.fill()
        cr.restore()
        # закрытый глаз: светящаяся черта цвета глаза чуть ниже середины, с мягким свечением
        mx, my = (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2
        k = my * st + mx * 4
        eb, eg, er = px[k], px[k + 1], px[k + 2]
        cy = my + (max(ys) - min(ys)) * 0.18
        half = (max(xs) - min(xs)) * 0.42
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for width, alpha in ((9, 0.18), (6, 0.35), (3.2, 1.0)):
            cr.set_source_rgba(er / 255, eg / 255, eb / 255, alpha)
            cr.set_line_width(width)
            cr.move_to(mx - half, cy)
            cr.curve_to(mx - half / 2, cy + 2.5, mx + half / 2, cy + 2.5, mx + half, cy)
            cr.stroke()
    out.write_to_png(os.path.join(DIR, "blink.png"))
    print("blink    глаз найдено", len(eyes), [len(e) for e in eyes])


main()
