#!/bin/bash
# Шрифты и рамка выделения для темы меню загрузки GRUB (нужен grub-mkfont из пакета grub-common).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
INTER="${INTER_DIR:-/usr/share/fonts/opentype/inter}"
RANGE="0x20-0x7E,0xA0-0xFF,0x400-0x4FF,0x2013-0x2014,0x2026-0x2026,0x2192-0x2192"
for T in "$HERE/../iso-template/boot/grub/themes/avix" "$HERE/../overlay/boot/grub/themes/avix"; do
    mkdir -p "$T"
    grub-mkfont -s 16 -n "AVIX Sans" -r "$RANGE" -o "$T/avix-16.pf2" "$INTER/Inter-Regular.otf" 2>/dev/null
    grub-mkfont -s 22 -n "AVIX Sans" -r "$RANGE" -o "$T/avix-22.pf2" "$INTER/Inter-Medium.otf" 2>/dev/null
    grub-mkfont -s 26 -b -n "AVIX Sans" -r "$RANGE" -o "$T/avix-26b.pf2" "$INTER/Inter-SemiBold.otf" 2>/dev/null
    python3 -I - "$T" <<'PY'
import sys
from PIL import Image, ImageDraw
t = sys.argv[1]
r = 10
fill = (255, 255, 255, 46)
big = Image.new("RGBA", (r * 2 + 1, r * 2 + 1), (0, 0, 0, 0))
ImageDraw.Draw(big).rounded_rectangle((0, 0, r * 2, r * 2), r, fill=fill)
parts = {
    "nw": (0, 0, r, r), "n": (r, 0, r + 1, r), "ne": (r + 1, 0, 2 * r + 1, r),
    "w": (0, r, r, r + 1), "c": (r, r, r + 1, r + 1), "e": (r + 1, r, 2 * r + 1, r + 1),
    "sw": (0, r + 1, r, 2 * r + 1), "s": (r, r + 1, r + 1, 2 * r + 1), "se": (r + 1, r + 1, 2 * r + 1, 2 * r + 1),
}
for k, box in parts.items():
    big.crop(box).save(f"{t}/select_{k}.png")
PY
done
