#!/usr/bin/python3 -I
"""Лист 4x2 с позами помощника -> src/NAME.png 512x512, поза по центру.

Позы на листе стоят не строго по сетке: корзина «удаления» и звёзды «успеха» заходят друг к другу. Поэтому лист
делится на связные куски (робот, звезда, корзина, «!»), и каждый кусок уходит к позе, в чью четверть попала его середина.
python3 split-sheet.py ЛИСТ.png ПАПКА_src [имя1,имя2,…]   (8 имён слева направо, сверху вниз)
"""
import sys
from collections import deque

import cairo
import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf  # noqa: E402

NAMES = ["idle", "greeting", "search", "thinking", "install", "remove", "success", "error"]
src, out = sys.argv[1], sys.argv[2]
if len(sys.argv) > 3:
    NAMES = sys.argv[3].split(",")
    assert len(NAMES) == 8, "нужно 8 имён"
pb = GdkPixbuf.Pixbuf.new_from_file(src)
W, H, st, px = pb.get_width(), pb.get_height(), pb.get_rowstride(), pb.get_pixels()
solid = bytearray(1 if px[(i // W) * st + (i % W) * 4 + 3] > 8 else 0 for i in range(W * H))
owner = [-1] * (W * H)
boxes = [[W, H, -1, -1] for _ in NAMES]
seen = bytearray(W * H)
for i in range(W * H):
    if solid[i] and not seen[i]:
        seen[i] = 1
        q, part = deque([i]), []
        while q:
            j = q.popleft()
            part.append(j)
            x = j % W
            for m in (j - W, j + W, j - 1 if x else -1, j + 1 if x < W - 1 else -1):
                if 0 <= m < W * H and solid[m] and not seen[m]:
                    seen[m] = 1
                    q.append(m)
        if len(part) < 30:              # пылинки от вырезания фона
            continue
        cx = sum(j % W for j in part) / len(part)
        cy = sum(j // W for j in part) / len(part)
        cell = min(3, int(cx * 4 / W)) + 4 * (cy >= H / 2)
        b = boxes[cell]
        for j in part:
            owner[j] = cell
        xs, ys = [j % W for j in part], [j // W for j in part]
        b[:] = [min(b[0], min(xs)), min(b[1], min(ys)), max(b[2], max(xs)), max(b[3], max(ys))]

for cell, name in enumerate(NAMES):
    x0, y0, x1, y1 = boxes[cell]
    # только свои куски: чужие точки в той же рамке прозрачны
    w, h = x1 - x0 + 1, y1 - y0 + 1
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    data, sst = s.get_data(), s.get_stride()
    for y in range(h):
        for x in range(w):
            j = (y0 + y) * W + x0 + x
            if owner[j] == cell:
                k = (y0 + y) * st + (x0 + x) * 4
                a = px[k + 3]
                o = y * sst + x * 4
                data[o:o + 4] = bytes((px[k + 2] * a // 255, px[k + 1] * a // 255, px[k] * a // 255, a))   # BGRA, premultiplied
    s.mark_dirty()
    k = min(1, 480 / w, 480 / h)
    full = cairo.ImageSurface(cairo.FORMAT_ARGB32, 512, 512)
    cr = cairo.Context(full)
    cr.translate((512 - w * k) / 2, (512 - h * k) / 2)
    cr.scale(k, k)
    cr.set_source_surface(s, 0, 0)
    cr.paint()
    full.write_to_png(f"{out}/{name}.png")
    print(f"{name:9} {x0}-{x1} x {y0}-{y1}  уменьшено {k:.2f}")
