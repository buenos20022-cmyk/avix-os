#!/usr/bin/env python3
"""Рисует фирменную графику AVIX OS из птицы-оригами (branding/bird.png).

Запуск: python3 branding/make-branding.py   (нужны Pillow и шрифт Inter)
Готовые картинки уже лежат в overlay/, запускать нужно только если меняете дизайн.
"""
import math
import os
import sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OV = os.path.join(ROOT, "overlay")
FONT_DIR = os.environ.get("INTER_DIR", "/usr/share/fonts/opentype/inter")

NAVY = (20, 24, 58)          # тёмно-синий, как надпись CODEX
NAVY2 = (49, 33, 110)        # фиолетовый, как кнопки IMEX
WARM = (255, 249, 242)       # тёплый белый фон IMEX (#fff9f2)
LAV = (241, 236, 255)        # лавандовый
X_GRAD = [(255, 46, 150), (150, 70, 255), (0, 170, 255)]   # градиент буквы X

BIRD = Image.open(os.path.join(HERE, "bird.png")).convert("RGBA")
# убираем почти прозрачный "туман" вокруг птицы, оставшийся от фона исходной иконки
BIRD.putalpha(BIRD.getchannel("A").point(lambda v: 0 if v < 70 else min(255, int((v - 70) * 255 / 150))))


def font(name, size):
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


def out(path):
    full = os.path.join(OV, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    return full


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def multi_lerp(colors, t):
    if t <= 0:
        return colors[0]
    if t >= 1:
        return colors[-1]
    seg = t * (len(colors) - 1)
    i = int(seg)
    return lerp(colors[i], colors[i + 1], seg - i)


def gradient(size, c1, c2, angle=135, extra=None):
    """Плавный диагональный градиент."""
    w, h = size
    small = Image.new("RGB", (256, 256))
    px = small.load()
    rad = math.radians(angle)
    dx, dy = math.cos(rad), math.sin(rad)
    for y in range(256):
        for x in range(256):
            t = ((x / 255 - 0.5) * dx + (y / 255 - 0.5) * dy) / (abs(dx) * 0.5 + abs(dy) * 0.5) * 0.5 + 0.5
            px[x, y] = multi_lerp([c1, c2] if extra is None else [c1, extra, c2], t)
    return small.resize(size, Image.BICUBIC).convert("RGBA")


def glow(img, center, radius, color, strength=0.55):
    """Мягкое цветное свечение (как на сайте IMEX)."""
    w, h = img.size
    layer = Image.new("RGBA", (w, h), color + (0,))
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    cx, cy = center
    d.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=int(255 * strength))
    mask = mask.filter(ImageFilter.GaussianBlur(radius * 0.6))
    layer.putalpha(mask)
    img.alpha_composite(layer)


def bird(width):
    h = round(BIRD.height * width / BIRD.width)
    return BIRD.resize((width, h), Image.LANCZOS)


def wordmark(height, color=NAVY, text="AVI", suffix="X", spacing=0.08):
    """Надпись AVIX: буквы AVI сплошным цветом, X с радужным градиентом."""
    f = font("InterDisplay-Black.otf", height)
    tmp = ImageDraw.Draw(Image.new("L", (1, 1)))
    letters = list(text + suffix)
    widths = [tmp.textlength(ch, font=f) for ch in letters]
    gap = height * spacing
    total = int(sum(widths) + gap * (len(letters) - 1)) + 4
    asc, desc = f.getmetrics()
    img = Image.new("RGBA", (total, asc + desc), (0, 0, 0, 0))
    x = 0
    for i, ch in enumerate(letters):
        if i < len(text):
            ImageDraw.Draw(img).text((x, 0), ch, font=f, fill=color + (255,))
        else:
            mask = Image.new("L", img.size, 0)
            ImageDraw.Draw(mask).text((x, 0), ch, font=f, fill=255)
            bx = mask.getbbox()
            grad = gradient((bx[2] - bx[0], bx[3] - bx[1]), X_GRAD[0], X_GRAD[2], angle=20, extra=X_GRAD[1])
            img.paste(grad, (bx[0], bx[1]), mask.crop(bx))
        x += widths[i] + gap
    return img.crop(img.getbbox())


def text_img(text, size, color, fname="Inter-Medium.otf", spacing=0):
    f = font(fname, size)
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    if spacing:
        w = int(sum(d.textlength(c, font=f) for c in text) + spacing * (len(text) - 1)) + 4
    else:
        w = int(d.textlength(text, font=f)) + 4
    asc, desc = f.getmetrics()
    img = Image.new("RGBA", (w, asc + desc), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    if spacing:
        x = 0
        for c in text:
            dr.text((x, 0), c, font=f, fill=color + (255,))
            x += d.textlength(c, font=f) + spacing
    else:
        dr.text((0, 0), text, font=f, fill=color + (255,))
    return img.crop(img.getbbox())


def paste_center(base, img, cx, cy):
    base.alpha_composite(img, (int(cx - img.width / 2), int(cy - img.height / 2)))


def rounded_mask(size, radius):
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius, fill=255)
    return m


def app_tile(size=512):
    """Значок-плитка, как иконки IMEX и CODEX MINT: светлая плитка, птица и надпись."""
    s = size * 2
    tile = gradient((s, s), (255, 255, 255), (232, 234, 246), angle=120)
    glow(tile, (s * 0.3, s * 0.2), s * 0.45, (255, 236, 214), 0.6)
    glow(tile, (s * 0.8, s * 0.75), s * 0.45, (230, 222, 255), 0.6)
    b = bird(int(s * 0.62))
    paste_center(tile, b, s * 0.5, s * 0.40)
    wm = wordmark(int(s * 0.17))
    paste_center(tile, wm, s * 0.5, s * 0.80)
    mask = rounded_mask((s, s), int(s * 0.22))
    res = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    res.paste(tile, (0, 0), mask)
    return res.resize((size, size), Image.LANCZOS)


def square_bird(size, pad=0.06):
    canvas = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
    b = bird(int(size * 2 * (1 - 2 * pad)))
    paste_center(canvas, b, size, size)
    return canvas.resize((size, size), Image.LANCZOS)


def wallpaper(size, dark=False):
    w, h = size
    if dark:
        bg = gradient(size, NAVY, NAVY2, angle=135)
        glow(bg, (w * 0.5, h * 0.42), h * 0.45, (140, 80, 255), 0.35)
        glow(bg, (w * 0.15, h * 0.9), h * 0.4, (255, 60, 150), 0.18)
        glow(bg, (w * 0.9, h * 0.1), h * 0.4, (0, 170, 255), 0.18)
    else:
        bg = gradient(size, WARM, LAV, angle=135)
        glow(bg, (w * 0.25, h * 0.15), h * 0.5, (255, 232, 205), 0.55)
        glow(bg, (w * 0.8, h * 0.85), h * 0.5, (222, 212, 255), 0.55)
    # лёгкие треугольники-оригами на фоне
    shapes = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(shapes)
    a = 18 if dark else 22
    col = (255, 255, 255, a) if dark else (120, 90, 220, 10)
    d.polygon([(0, h * 0.72), (w * 0.33, h), (0, h)], fill=col)
    d.polygon([(w, 0), (w * 0.62, 0), (w, h * 0.42)], fill=col)
    d.polygon([(w * 0.70, h), (w, h * 0.55), (w, h)], fill=col)
    bg.alpha_composite(shapes)
    b = bird(int(h * 0.36))
    m = int(h * 0.08)   # запас вокруг тени, чтобы размытие не обрезалось краем
    sh_alpha = Image.new("L", (b.width + 2 * m, b.height + 2 * m), 0)
    sh_alpha.paste(b.getchannel("A").point(lambda v: int(v * (0.35 if dark else 0.12))), (m, m))
    shadow = Image.new("RGBA", sh_alpha.size, (0, 0, 0, 0))
    shadow.putalpha(sh_alpha.filter(ImageFilter.GaussianBlur(h * 0.02)))
    paste_center(bg, shadow, w * 0.5, h * 0.43 + h * 0.02)
    paste_center(bg, b, w * 0.5, h * 0.41)
    wm = wordmark(int(h * 0.075), color=(255, 255, 255) if dark else NAVY)
    paste_center(bg, wm, w * 0.5, h * 0.66)
    return bg.convert("RGB")


def grub_background(size=(1920, 1200)):
    w, h = size
    bg = gradient(size, NAVY, NAVY2, angle=135)
    glow(bg, (w * 0.5, h * 0.22), h * 0.3, (140, 80, 255), 0.35)
    b = bird(int(h * 0.2))
    paste_center(bg, b, w * 0.5, h * 0.17)
    wm = wordmark(int(h * 0.05), color=(255, 255, 255))
    paste_center(bg, wm, w * 0.5, h * 0.33)
    return bg.convert("RGB")


def plymouth_logo():
    s = 360
    img = Image.new("RGBA", (s, int(s * 1.2)), (0, 0, 0, 0))
    b = bird(int(s * 0.8))
    paste_center(img, b, s / 2, s * 0.42)
    wm = wordmark(int(s * 0.16), color=(255, 255, 255))
    paste_center(img, wm, s / 2, s * 1.03)
    return img


def bar_image(w, h, colors, alpha=255):
    """Скруглённая полоска для индикатора загрузки Plymouth."""
    sc = 4
    img = Image.new("RGBA", (w * sc, h * sc), (0, 0, 0, 0))
    grad = Image.new("RGBA", (w * sc, h * sc))
    px = grad.load()
    for x in range(w * sc):
        c = multi_lerp(colors, x / max(1, w * sc - 1))
        for y in range(h * sc):
            px[x, y] = tuple(int(v) for v in c) + (alpha,)
    img.paste(grad, (0, 0), rounded_mask((w * sc, h * sc), h * sc // 2))
    return img.resize((w, h), Image.LANCZOS)


def calamares_welcome():
    w, h = 900, 300
    bg = gradient((w, h), WARM, LAV, angle=135)
    b = bird(230)
    paste_center(bg, b, 200, h / 2)
    wm = wordmark(96)
    bg.alpha_composite(wm, (360, 70))
    t = text_img("Лёгкая система для вашего компьютера", 30, (70, 70, 100))
    bg.alpha_composite(t, (362, 70 + wm.height + 34))
    return bg.convert("RGB")


def main():
    BR = "/usr/share/avix"
    tile = app_tile(512)
    tile.save(out(f"{BR}/avix-tile-512.png"))
    tile.save(os.path.join(HERE, "avix-tile-512.png"))
    for size in (16, 22, 24, 32, 48, 64, 128, 256, 512):
        square_bird(size).save(out(f"/usr/share/icons/hicolor/{size}x{size}/apps/avix-logo.png"))
    wallpaper((2560, 1600)).save(out("/usr/share/backgrounds/avix/avix-light.png"))
    wallpaper((2560, 1600), dark=True).save(out("/usr/share/backgrounds/avix/avix-dark.png"))
    grub_background().save(out("/boot/grub/themes/avix/background.png"))
    plymouth_logo().save(out("/usr/share/plymouth/themes/avix/logo.png"))
    bar_image(360, 6, [(255, 255, 255)] * 2, alpha=46).save(out("/usr/share/plymouth/themes/avix/track.png"))
    bar_image(360, 6, X_GRAD).save(out("/usr/share/plymouth/themes/avix/fill.png"))
    bar_image(300, 40, [(255, 255, 255)] * 2, alpha=235).save(out("/usr/share/plymouth/themes/avix/entry.png"))
    bird(256).save(out("/usr/share/avix-browser/bird.png"))
    cb = "/etc/calamares/branding/avix"
    calamares_welcome().save(out(f"{cb}/welcome.png"))
    app_tile(256).save(out(f"{cb}/logo.png"))
    square_bird(128).save(out(f"{cb}/icon.png"))
    # картинка для меню загрузки самого ISO
    grub_background().save(os.path.join(ROOT, "iso-template/boot/grub/themes/avix/background.png"))
    print("ok")


if __name__ == "__main__":
    sys.exit(main())
