#!/usr/bin/python3
"""Значки AVIX NEXT: один лист 6×4 у OpenAI (низкое качество) и нарезка на файлы.

make-icons.py order   — заказать лист (платно, один запрос), ключ берётся из настроек «Галереи»
make-icons.py cut     — нарезать tools/sheet.webp
"""
import base64
import io
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

HERE = Path(__file__).resolve().parent
SHARE = HERE.parent / "overlay/usr/share"
ICONS, SHEET = SHARE / "avix/next/icons", HERE / "sheet.webp"
NAMES = """app media music title transition background
play pause split undo redo trash
sound mute speed crop wand sliders
export folder plus duplicate rotate fullscreen""".split()
PROMPT = """Icon sprite sheet for a desktop video editor. Pure black background (#000000). Exactly 24 icons in a strict grid:
6 columns, 4 rows, equal square cells, every icon centered in its cell with wide empty margins, nothing touching, no grid lines,
no text, no labels, no shadows.
The FIRST icon (row 1, column 1) is a full-color app icon: a rounded square with a smooth violet to orange gradient, on it a white
film clapperboard with a play triangle, modern macOS style, bright, large, filling most of the cell.
All other 23 icons are flat solid pure white glyphs, one consistent set: bold rounded strokes of equal thickness, simple, readable at 20 pixels.
Row 1, columns 2-6: film strip; two joined music notes; capital letter T; two overlapping squares; painter palette.
Row 2: play triangle; pause bars; scissors; curved undo arrow pointing left; curved redo arrow pointing right; trash can.
Row 3: loudspeaker with sound waves; loudspeaker with a cross; speedometer gauge; crop tool; magic wand with sparkles; three horizontal sliders.
Row 4: arrow up out of a tray; open folder; plus sign; two stacked documents; circular rotate arrow; four corner arrows for fullscreen."""


def order():
    key = (Path.home() / ".config/avix-gallery/openai.key").read_text().strip()
    body = {"model": "gpt-image-2", "prompt": PROMPT, "size": "1536x1024", "quality": "low", "n": 1}
    request = urllib.request.Request("https://api.openai.com/v1/images/generations", json.dumps(body).encode(), {
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=300) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Ошибка {e.code}: {json.loads(e.read())['error'].get('message', '')[:300]}")
    im = Image.open(io.BytesIO(base64.b64decode(data["data"][0]["b64_json"])))
    im.convert("RGB").save(SHEET, quality=92)
    print(im.size, data.get("usage"))


def cut():
    sheet = Image.open(SHEET).convert("RGB")
    cw, ch = sheet.width / 6, sheet.height / 4
    for i, name in enumerate(NAMES):
        x, y = i % 6 * cw, i // 6 * ch
        cell = sheet.crop((round(x), round(y), round(x + cw), round(y + ch)))
        r, g, b = cell.split()
        light = ImageChops.lighter(ImageChops.lighter(r, g), b)
        box = light.point(lambda v: 255 if v > 70 else 0).getbbox()
        side = max(box[2] - box[0], box[3] - box[1])
        mx, my = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if name == "app":
            square = cell.crop(tuple(round(v) for v in (mx - side / 2, my - side / 2, mx + side / 2, my + side / 2)))
            big = square.resize((1024, 1024), Image.LANCZOS).crop((14, 14, 1010, 1010)).resize((1024, 1024), Image.LANCZOS)
            mask = Image.new("L", big.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 1023, 1023), 235, fill=255)
            big.putalpha(mask)
            for size in (16, 24, 32, 48, 64, 128, 256):
                pad = max(1, size // 16)
                out = Image.new("RGBA", (size, size))
                out.paste(big.resize((size - 2 * pad,) * 2, Image.LANCZOS), (pad, pad))
                out.save(SHARE / f"icons/hicolor/{size}x{size}/apps/avix-next.png")
        else:
            side *= 1.06
            mask = light.crop(tuple(round(v) for v in (mx - side / 2, my - side / 2, mx + side / 2, my + side / 2)))
            mask = mask.resize((96, 96), Image.LANCZOS).point(lambda v: max(0, min(255, int((v - 40) * 1.45))))
            out = Image.new("RGBA", mask.size, (255, 255, 255, 0))
            out.putalpha(mask)
            out.save(ICONS / f"{name}.png", optimize=True)


{"order": order, "cut": cut}[sys.argv[1]]()
