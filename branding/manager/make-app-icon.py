#!/usr/bin/env python3
"""Иконка Менеджера приложений из картинки владельца (фон уже прозрачный, по краям — голубое свечение).
python3 make-app-icon.py icon-src.webp OUT_HICOLOR   (нужен Pillow)
Обрезает пустые края до квадрата и пишет OUT/{48,64,128,256,512}x…/apps/avix-manager.png."""
import os
import sys
from PIL import Image

src, out = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("RGBA")
# края по почти невидимому свечению (alpha > 6) — чтобы иконка не была меньше соседей в доке
box = im.getchannel("A").point(lambda a: 255 if a > 6 else 0).getbbox()
l, t, r, b = box
side = max(r - l, b - t)
cx, cy = (l + r) // 2, (t + b) // 2
sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
sq.paste(im.crop((cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)), (0, 0))
print("source", im.size, "box", box, "square", side)
for s in (48, 64, 128, 256, 512):
    d = os.path.join(out, f"{s}x{s}", "apps")
    os.makedirs(d, exist_ok=True)
    sq.resize((s, s), Image.LANCZOS).save(os.path.join(d, "avix-manager.png"), optimize=True)
