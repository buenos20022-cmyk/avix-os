#!/usr/bin/env python3
"""Темы рамок окон AVIX для xfwm4 (оконный менеджер Xfce).

Две темы, переключаются в «Настройки → Вид окон» (avix-window-style):
  AVIX-mac      — как в macOS: цветные кнопки-кружки слева (закрыть, свернуть, развернуть),
                  заголовок по центру; при наведении в кружках появляются значки.
  AVIX-windows  — как в Windows: кнопки справа, «свернуть/развернуть/закрыть» значками,
                  крестик при наведении становится красным.
Для экранов Retina — варианты *-xhdpi (всё вдвое крупнее), их выбирает avix-hidpi.
Заголовок светлый, в тон теме Greybird, чтобы окна программ выглядели цельно.

Запуск (нужен Pillow):  python make-window-themes.py
Результат: overlay/usr/share/themes/AVIX-mac[-xhdpi]/xfwm4, AVIX-windows[-xhdpi]/xfwm4
"""
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "overlay", "usr", "share", "themes")
SS = 4  # сглаживание: рисуем крупнее и уменьшаем

TITLE_H = 32
BORDER = 4
RADIUS = 9
CORNER_W = 12

PAL = {
    "active": {"top": (246, 246, 246), "bottom": (222, 222, 222), "edge": (163, 163, 163),
               "light": (255, 255, 255), "frame": (222, 222, 222), "text": "#2B2B2B"},
    "inactive": {"top": (244, 244, 244), "bottom": (236, 236, 236), "edge": (196, 196, 196),
                 "light": (252, 252, 252), "frame": (236, 236, 236), "text": "#8C8C8C"},
}
MAC = {  # заливка, обводка, значок
    "close": ((255, 95, 87), (224, 68, 62), (77, 0, 0)),
    "hide": ((254, 188, 46), (222, 161, 35), (153, 87, 0)),
    "maximize": ((40, 200, 64), (26, 171, 41), (0, 101, 0)),
}
MAC_OFF = ((214, 214, 214), (190, 190, 190))


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def title_column(state, h):
    """Полоса заголовка шириной 1 пиксель: градиент, светлая линия сверху, обводка сверху."""
    p = PAL[state]
    col = Image.new("RGBA", (1, h))
    for y in range(h):
        col.putpixel((0, y), lerp(p["top"], p["bottom"], y / max(1, h - 1)) + (255,))
    col.putpixel((0, 0), p["edge"] + (255,))
    col.putpixel((0, 1), p["light"] + (255,))
    return col


def title_strip(state, w, h):
    return title_column(state, h).resize((w, h), Image.NEAREST)


def rounded_corner(state, s, right):
    """Верхний угол заголовка со скруглением (снаружи прозрачно)."""
    w, h, r = CORNER_W * s, TITLE_H * s, RADIUS * s
    p = PAL[state]
    img = title_strip(state, w, h)
    # левая обводка
    for y in range(h):
        img.putpixel((0, y), p["edge"] + (255,))
    big = Image.new("L", (w * SS, h * SS), 0)
    d = ImageDraw.Draw(big)
    d.rounded_rectangle((0, 0, w * SS * 2, h * SS * 2), radius=r * SS, fill=255)
    mask = big.resize((w, h), Image.LANCZOS)
    edge = Image.new("L", (w * SS, h * SS), 0)
    ImageDraw.Draw(edge).rounded_rectangle((0, 0, w * SS * 2, h * SS * 2), radius=r * SS,
                                           outline=255, width=SS * s)
    edge = edge.resize((w, h), Image.LANCZOS)
    img = Image.composite(Image.new("RGBA", (w, h), p["edge"] + (255,)), img, edge)
    img.putalpha(mask)
    return img.transpose(Image.FLIP_LEFT_RIGHT) if right else img


def frame_piece(state, w, h, outer):
    """Боковые и нижние края рамки: цвет рамки и тёмная линия снаружи."""
    p = PAL[state]
    img = Image.new("RGBA", (w, h), p["frame"] + (255,))
    d = ImageDraw.Draw(img)
    if "left" in outer:
        d.line((0, 0, 0, h), fill=p["edge"])
    if "right" in outer:
        d.line((w - 1, 0, w - 1, h), fill=p["edge"])
    if "bottom" in outer:
        d.line((0, h - 1, w, h - 1), fill=p["edge"])
    return img


def supersample(draw_fn, w, h):
    big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(big), SS)
    return big.resize((w, h), Image.LANCZOS)


def mac_button(kind, state, look, s):
    """Кнопка-кружок macOS. look: active | inactive | prelight | pressed."""
    w, h = 22 * s, TITLE_H * s
    img = title_strip(state, w, h)
    if kind not in MAC:  # меню, свернуть в заголовок, на всех столах — в теме не показываются
        return img
    fill, line, glyph = MAC[kind]
    if look == "inactive":
        fill, line = MAC_OFF
    if look == "pressed":
        fill, line = lerp(fill, (0, 0, 0), 0.18), lerp(line, (0, 0, 0), 0.18)
    dia = 13 * s
    cx, cy = w / 2, h / 2

    def draw(d, k):
        x0, y0 = (cx - dia / 2) * k, (cy - dia / 2) * k
        d.ellipse((x0, y0, x0 + dia * k, y0 + dia * k), fill=fill, outline=line, width=max(1, k * s // 2 + k // 2))
        if look in ("prelight", "pressed"):
            g, wd = glyph + (235,), max(1, round(1.4 * s * k))
            a = 3.2 * s * k
            X, Y = cx * k, cy * k
            if kind == "close":
                d.line((X - a, Y - a, X + a, Y + a), fill=g, width=wd)
                d.line((X - a, Y + a, X + a, Y - a), fill=g, width=wd)
            elif kind == "hide":
                d.line((X - a - k * s, Y, X + a + k * s, Y), fill=g, width=wd)
            else:  # развернуть: два треугольника по диагонали, как в macOS
                b = 3.6 * s * k
                d.polygon([(X - b, Y + b * 0.25), (X - b, Y - b), (X + b * 0.25, Y - b)], fill=g)
                d.polygon([(X + b, Y - b * 0.25), (X + b, Y + b), (X - b * 0.25, Y + b)], fill=g)

    img.alpha_composite(supersample(draw, w, h))
    return img


def win_button(kind, state, look, s, toggled=False):
    """Кнопка в стиле Windows: значок, при наведении — подложка (у «закрыть» красная)."""
    w, h = 44 * s, TITLE_H * s
    img = title_strip(state, w, h)
    if kind not in ("close", "hide", "maximize"):
        return img
    glyph = (51, 51, 51) if state == "active" else (150, 150, 150)
    bg = None
    if look == "prelight":
        bg, glyph = ((232, 17, 35), (255, 255, 255)) if kind == "close" else ((0, 0, 0, 28), glyph)
    elif look == "pressed":
        bg, glyph = ((241, 112, 122), (255, 255, 255)) if kind == "close" else ((0, 0, 0, 52), glyph)
    if bg is not None:
        layer = Image.new("RGBA", (w, h - 2 * s), bg if len(bg) == 4 else bg + (255,))
        img.alpha_composite(layer, (0, 2 * s))

    def draw(d, k):
        X, Y, a, wd = w / 2 * k, h / 2 * k, 5 * s * k, max(1, round(1.1 * s * k))
        if kind == "close":
            d.line((X - a, Y - a, X + a, Y + a), fill=glyph, width=wd)
            d.line((X - a, Y + a, X + a, Y - a), fill=glyph, width=wd)
        elif kind == "hide":
            d.line((X - a, Y, X + a, Y), fill=glyph, width=wd)
        elif toggled:  # два окошка друг на друге — «вернуть размер»
            o = 2 * s * k
            d.rectangle((X - a, Y - a + o, X + a - o, Y + a), outline=glyph, width=wd)
            d.line((X - a + o, Y - a + o, X - a + o, Y - a), fill=glyph, width=wd)
            d.line((X - a + o, Y - a, X + a, Y - a), fill=glyph, width=wd)
            d.line((X + a, Y - a, X + a, Y + a - o), fill=glyph, width=wd)
            d.line((X + a, Y + a - o, X + a - o, Y + a - o), fill=glyph, width=wd)
        else:
            d.rectangle((X - a, Y - a, X + a, Y + a), outline=glyph, width=wd)

    img.alpha_composite(supersample(draw, w, h))
    return img


THEMERC = """# AVIX — {desc}. Сгенерировано branding/make-window-themes.py
active_text_color={at}
inactive_text_color={it}
title_alignment={align}
full_width_title=true
title_shadow_active=false
title_shadow_inactive=false
title_vertical_offset_active=0
title_vertical_offset_inactive=0
button_offset={boff}
button_spacing=0
title_horizontal_offset=4
maximized_offset=0
shadow_delta_height=2
shadow_delta_width=0
shadow_delta_x=0
shadow_delta_y=-4
shadow_opacity=40
"""


def build(style, s):
    name = f"AVIX-{style}" + ("-xhdpi" if s == 2 else "")
    out = os.path.join(OUT, name, "xfwm4")
    os.makedirs(out, exist_ok=True)
    for state in ("active", "inactive"):
        save = lambda img, n: img.save(os.path.join(out, f"{n}-{state}.png"))  # noqa: E731
        save(rounded_corner(state, s, right=False), "top-left")
        save(rounded_corner(state, s, right=True), "top-right")
        for i in range(1, 6):
            save(title_strip(state, 2 * s, TITLE_H * s), f"title-{i}")
        save(frame_piece(state, BORDER * s, 1, {"left"}), "left")
        save(frame_piece(state, BORDER * s, 1, {"right"}), "right")
        save(frame_piece(state, 1, BORDER * s, {"bottom"}), "bottom")
        save(frame_piece(state, CORNER_W * s, BORDER * s, {"left", "bottom"}), "bottom-left")
        save(frame_piece(state, CORNER_W * s, BORDER * s, {"right", "bottom"}), "bottom-right")
        looks = ("active", "prelight", "pressed") if state == "active" else ("inactive",)
        for kind in ("close", "hide", "maximize", "menu", "shade", "stick"):
            for look in looks:
                for toggled in (False, True):
                    if toggled and kind not in ("maximize", "shade", "stick"):
                        continue
                    if style == "mac":
                        img = mac_button(kind, state, look, s)
                    else:
                        img = win_button(kind, state, look, s, toggled)
                    n = kind + ("-toggled" if toggled else "")
                    img.save(os.path.join(out, f"{n}-{look}.png"))
    with open(os.path.join(out, "themerc"), "w", encoding="utf-8", newline="\n") as f:
        f.write(THEMERC.format(
            desc="кнопки как в macOS" if style == "mac" else "кнопки как в Windows",
            at=PAL["active"]["text"], it=PAL["inactive"]["text"],
            align="center" if style == "mac" else "left",
            boff=(6 if style == "mac" else 0) * s))
    return name


def preview(style, s=2, width=300):
    """Картинка заголовка окна для окна настройки «Вид окон»."""
    name = f"AVIX-{style}" + ("-xhdpi" if s == 2 else "")
    src = os.path.join(OUT, name, "xfwm4")
    piece = lambda n: Image.open(os.path.join(src, n + ".png")).convert("RGBA")  # noqa: E731
    W, th = width * s, TITLE_H * s
    img = Image.new("RGBA", (W, th + 26 * s), (0, 0, 0, 0))
    img.paste(piece("title-3-active").resize((W, th)), (0, 0))
    img.alpha_composite(piece("top-left-active"), (0, 0))
    tr = piece("top-right-active")
    img.alpha_composite(tr, (W - tr.width, 0))
    if style == "mac":
        x = 6 * s
        for k in ("close", "hide", "maximize"):
            b = piece(f"{k}-active")
            img.alpha_composite(b, (x, 0))
            x += b.width
    else:
        x = W
        for k in ("close", "maximize", "hide"):
            b = piece(f"{k}-active")
            x -= b.width
            img.alpha_composite(b, (x, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((0, th, W - 1, th + 26 * s - 1), fill=(255, 255, 255, 255), outline=(163, 163, 163, 255))
    # условный «текст заголовка» серыми полосками, чтобы не зависеть от шрифтов
    bar_w = 90 * s
    bx = (W - bar_w) // 2 if style == "mac" else 12 * s
    d.rounded_rectangle((bx, th // 2 - 3 * s, bx + bar_w, th // 2 + 3 * s), radius=3 * s, fill=(120, 120, 120, 255))
    out = os.path.join(HERE, "..", "overlay", "usr", "share", "avix", "window-style")
    os.makedirs(out, exist_ok=True)
    img.save(os.path.join(out, f"{style}.png"))


if __name__ == "__main__":
    made = [build(style, s) for style in ("mac", "windows") for s in (1, 2)]
    for style in ("mac", "windows"):
        preview(style)
    sys.stdout.reconfigure(encoding="utf-8")
    print("готово:", ", ".join(made))
    sys.exit(0)
