"""Нарезать лист смайликов на белом фоне: cut-smiles.py лист.webp папка x,y,x2,y2|all 6,6,5,6 имя1 имя2 …

Фон убирается только снаружи (зубы, маска и блики остаются белыми), край сглажен.
Третий параметр — какая часть листа, четвёртый — сколько картинок в каждой строке. Имя «-» — пропустить.
Имя с «+» — внутри есть просветы (ручки кубка), с «@» — ровный круг, всё за кругом лишнее.
Имена — слева направо, сверху вниз; номер в начале имени файла задаёт порядок в виджете.
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SIDE = 192


def cut(sheet, folder, part_of, counts, names):
    im = Image.open(sheet).convert("RGB")
    if part_of != "all":
        im = im.crop(tuple(map(int, part_of.split(","))))
    counts = list(map(int, counts.split(",")))
    rows = len(counts)
    w, h = im.size
    assert len(names) == sum(counts), (len(names), sum(counts))
    # фон: всё почти белое, что соединяется с краем листа
    a = np.asarray(im).astype(int)
    near = Image.fromarray(((a.min(axis=2) >= 244) * 255).astype("uint8"))
    framed = Image.new("L", (w + 2, h + 2), 255)
    framed.paste(near, (1, 1))
    ImageDraw.floodfill(framed, (0, 0), 128)
    solid = np.asarray(framed)[1:-1, 1:-1] != 128
    # отдельные куски (буквы Z, конфетти, слёзы) отходят к ближайшему смайлику
    left = Image.fromarray((solid * 255).astype("uint8"))
    owner = np.full((h, w), -1)
    for y, x in zip(*np.nonzero(solid)):
        if left.getpixel((int(x), int(y))) != 255:
            continue
        ImageDraw.floodfill(left, (int(x), int(y)), 100)
        part = np.asarray(left) == 100
        ys, xs = np.nonzero(part)
        if len(ys) >= 25:
            cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
            row = min(int(cy * rows / h), rows - 1)
            owner[part] = sum(counts[:row]) + min(int(cx * counts[row] / w), counts[row] - 1)
        left.paste(0, mask=Image.fromarray((part * 255).astype("uint8")))
    os.makedirs(folder, exist_ok=True)
    number = max([int(f[:3]) for f in os.listdir(folder) if f.endswith(".png")] or [0])
    for i, name in enumerate(names):
        if name == "-":
            continue
        number += 1
        mask = owner == i
        ys, xs = np.nonzero(mask)
        assert len(ys) > 600, (name, len(ys))
        if name.endswith("+"):
            holes = Image.fromarray(((mask & (a.min(axis=2) >= 244)) * 255).astype("uint8"))
            for y, x in zip(ys, xs):
                if holes.getpixel((int(x), int(y))) == 255:
                    ImageDraw.floodfill(holes, (int(x), int(y)), 100)
                    part = np.asarray(holes) == 100
                    if part.sum() > 40:
                        mask = mask & ~part
                    holes.paste(0, mask=Image.fromarray((part * 255).astype("uint8")))
        elif name.endswith("@"):
            half = (ys.max() - ys.min()) / 2
            yy, xx = np.ogrid[:h, :w]
            mask = mask & ((xx - xs.min() - half) ** 2 + (yy - ys.min() - half) ** 2 <= half ** 2)
            ys, xs = np.nonzero(mask)
        # край чуть внутрь и мягкий: иначе остаются зубцы и белая кайма
        m = Image.fromarray((mask * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(1.6))
        m = m.point(lambda v: min(max(int((v - 140) * 2.6), 0), 255))
        # в край подмешан белый фон листа: берём цвет изнутри смайлика
        inner = np.asarray(Image.fromarray((mask * 255).astype("uint8")).filter(ImageFilter.MinFilter(7))) / 255
        soft = ImageFilter.GaussianBlur(2.5)

        def blur(x):
            return np.asarray(Image.fromarray(x.astype("uint8")).filter(soft)).astype(float)
        weight = blur(inner * 255) / 255
        rgb = a.astype(float)
        ring = (inner == 0) & (weight > 0.04)
        for c in range(3):
            rgb[..., c][ring] = (blur(rgb[..., c] * inner) / np.maximum(weight, 0.04))[ring]
        s = Image.fromarray(rgb.clip(0, 255).astype("uint8")).convert("RGBA")
        s.putalpha(m)
        s = s.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
        s.thumbnail((SIDE, SIDE), Image.LANCZOS)
        side = max(s.size)
        out = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        out.paste(s, ((side - s.width) // 2, (side - s.height) // 2))
        out.save(os.path.join(folder, f"{number:03d}-{name.strip('+@')}.png"), optimize=True)


if __name__ == "__main__":
    cut(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:])
