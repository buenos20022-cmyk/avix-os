#!/usr/bin/env python3
"""Обои рабочего стола AVIX OS из исходных картинок в branding/wallpapers/src.

main.webp        — одиночное изображение, обои по умолчанию (avix-01.jpg)
set-2x2.png      — набор «Четыре полёта»: сетка 2x2, каждая клетка ~836x470.
nano/*           — отдельные обои: nano-00a..c (1672x941) и nano-01..16 (Nano Banana, 1344x756),
                   растяжение до 1920 в 1,15–1,43 раза.
nature/NN.webp   — пейзажи 1672x941, заменяют птиц с номером NN (список NATURE).

В систему идут только чёткие обои: клетка растягивается до 1920x1080 не больше чем
в ~2,3 раза. Сетки 3x4, 4x3, 4x4 и новые коллажи на 12 клеток (клетка ~400 пикселей,
растяжение в 5 раз — мыльно) лежат в src/ и src-new/, но не используются: ждём от авторов
каждую картинку отдельным файлом 3840x2160.

Результат: overlay/usr/share/backgrounds/avix/avix-NN.jpg (1920x1080).
Запуск: python3 branding/make-wallpapers.py   (нужен Pillow)
"""
import os
from PIL import Image, ImageFilter, ImageStat

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "wallpapers", "src")
DST = os.path.join(HERE, "..", "overlay", "usr", "share", "backgrounds", "avix")
SIZE = (1920, 1080)
# имя файла -> (столбцов, строк, пропустить первую клетку, где птица: доля обрезки слева/сверху)
GRIDS = [("set-2x2.png", 2, 2, False, 0.5, 0.5)]
# пейзажи владельца (nature/, 1672x941) стоят вместо самых мыльных птиц, номер файла — номер обоев
NATURE = (2, 3, 4, 5, 13, 16, 21, 22)
INSET = 4  # отступ от разделителя, чтобы светлая линия не попала в кадр


def line_score(im, axis, pos):
    w, h = im.size
    box = (pos, 0, pos + 1, h) if axis == "x" else (0, pos, w, pos + 1)
    st = ImageStat.Stat(im.crop(box).convert("L"))
    return st.mean[0] - 0.5 * st.stddev[0]  # разделитель светлый и ровный


def cuts(im, axis, n):
    length = im.size[0] if axis == "x" else im.size[1]
    res = [0]
    for i in range(1, n):
        nom = round(length * i / n)
        res.append(max(range(nom - 14, nom + 15), key=lambda p: line_score(im, axis, p)))
    res.append(length)
    return res


def cover(im, ax=0.5, ay=0.5):
    """Обрезать до 16:9 (ax, ay — какую долю лишнего срезать слева/сверху) и увеличить."""
    w, h = im.size
    tw, th = SIZE
    if w / h > tw / th:
        nw = round(h * tw / th)
        x = round((w - nw) * ax)
        im = im.crop((x, 0, x + nw, h))
    else:
        nh = round(w * th / tw)
        y = round((h - nh) * ay)
        im = im.crop((0, y, w, y + nh))
    scale = tw / im.size[0]
    im = im.resize(SIZE, Image.LANCZOS)
    if scale > 1.5:  # после заметного увеличения слегка подтягиваем резкость
        im = im.filter(ImageFilter.UnsharpMask(radius=1.6, percent=50, threshold=2))
    return im


def save(im, n):
    path = os.path.join(DST, f"avix-{n:02d}.jpg")
    im.convert("RGB").save(path, "JPEG", quality=92, optimize=True, progressive=True)
    return path


def nature():
    for n in NATURE:
        save(cover(Image.open(os.path.join(SRC, "nature", f"{n:02d}.webp")).convert("RGB")), n)


def main():
    os.makedirs(DST, exist_ok=True)
    for f in os.listdir(DST):
        if f.startswith("avix-") and f.endswith((".jpg", ".png")):
            os.remove(os.path.join(DST, f))
    n = 1
    save(cover(Image.open(os.path.join(SRC, "main.webp")).convert("RGB")), n)
    for name, cols, rows, skip_first, ax, ay in GRIDS:
        im = Image.open(os.path.join(SRC, name)).convert("RGB")
        xs, ys = cuts(im, "x", cols), cuts(im, "y", rows)
        for r in range(rows):
            for c in range(cols):
                if skip_first and r == 0 and c == 0:
                    continue  # повтор основного изображения
                tile = im.crop((xs[c] + INSET, ys[r] + INSET, xs[c + 1] - INSET, ys[r + 1] - INSET))
                n += 1
                save(cover(tile, ax=ax, ay=ay), n)
    # отдельные картинки (Nano Banana, 1344x756): только масштабируются до 1920x1080
    nano = os.path.join(SRC, "nano")
    for f in sorted(os.listdir(nano)) if os.path.isdir(nano) else []:
        if f.lower().endswith((".jpg", ".png", ".webp")):
            n += 1
            save(cover(Image.open(os.path.join(nano, f)).convert("RGB")), n)
    nature()
    print(f"{n} wallpapers -> {os.path.normpath(DST)}")


if __name__ == "__main__":
    main()
