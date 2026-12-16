#!/usr/bin/python3 -I
"""Значок Менеджера приложений из кадра Викса «idle»: квадрат вокруг робота, размеры для темы hicolor.
python3 make-icon.py overlay/usr/share/avix/manager/robot/idle.png overlay/usr/share/icons/hicolor"""
import os
import sys

import cairo

src, out = sys.argv[1], sys.argv[2]
img = cairo.ImageSurface.create_from_png(src)          # 320x256, середина лица на x=168
for size in (48, 64, 128, 256):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(s)
    cr.scale(size / 256, size / 256)
    cr.translate(-40, 0)
    cr.set_source_surface(img, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    d = os.path.join(out, f"{size}x{size}", "apps")
    os.makedirs(d, exist_ok=True)
    s.write_to_png(os.path.join(d, "avix-manager.png"))
print("ok")
