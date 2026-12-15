#!/usr/bin/env python3
"""Тема иконок AVIX: векторные (SVG) иконки в стиле «стеклянных» плиток AVIX OS.

Стиль: насыщенная плитка с глубоким градиентом, стеклянный блик сверху,
светлая кромка, мягкая тень; символ объёмный (свой градиент и тень).
Часть иконок — цветной символ на тёмной плитке.

Рисует основные приложения, категории меню и папки. Всё, чего здесь нет
(типы файлов, значки панели, сторонние программы), берётся из темы Papirus:
она указана в index.theme как запасная.

Результат: overlay/usr/share/icons/AVIX/ (index.theme и scalable/*).
Маленькие PNG 16-48 px делает сборка (scripts/chroot-configure.sh, rsvg-convert).
Запуск: python3 branding/make-icons.py   (нужен Pillow для иконки браузера)
"""
import base64
import io
import math
import os
import shutil
from xml.dom import minidom

HERE = os.path.dirname(os.path.abspath(__file__))
DST = os.path.join(HERE, "..", "overlay", "usr", "share", "icons", "AVIX")
BIRD = os.path.join(HERE, "bird.png")
FONT = "Noto Sans, DejaVu Sans, sans-serif"

W = "#fff"  # «основной цвет» символа в описаниях глифов; при отрисовке заменяется на градиент

# Плитки: (верх, низ)
TILES = {
    "blue": ("#3FA0FF", "#0A3FD6"),
    "sky": ("#4CC4FF", "#0B6FE0"),
    "cyan": ("#3FE3F5", "#0784C8"),
    "teal": ("#36E0C2", "#078C8F"),
    "green": ("#3FEA86", "#07964A"),
    "yellow": ("#FFE070", "#F09A0C"),
    "orange": ("#FF9A4A", "#E2400C"),
    "red": ("#FF5A6E", "#C8102E"),
    "pink": ("#FF62D0", "#B4109A"),
    "violet": ("#A463FF", "#5112D8"),
    "indigo": ("#6C7BFF", "#2A22C8"),
    "steel": ("#9DB4E8", "#4B5E9E"),
    "navy": ("#2C3866", "#0A1130"),
    "white": ("#FFFFFF", "#D8E4F6"),
}

# Заливки символов (сверху вниз, в координатах иконки)
PAINTS = {
    "white": ("#FFFFFF", "#D3E4FF"),
    "gold": ("#FFE37A", "#F59A0B"),
    "orange": ("#FFB25C", "#F2560F"),
    "green": ("#7CF59E", "#14A54E"),
    "cyan": ("#8DF3FF", "#1B9CF0"),
    "pink": ("#FF9BE0", "#E0259C"),
    "beige": ("#FFF1DA", "#E9C99A"),
    "violet": ("#D7B6FF", "#8A4DF5"),
    "steel": ("#E6EEFF", "#9FB3DA"),
}


# ---------------------------------------------------------------- глифы
# Глифы на сетке 128x128 с центром (64, 64). Основной цвет W (заменяется
# заливкой символа), детали цветом ink (тёмный тон плитки).

def poly(pts):
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)


def star_pts(cx, cy, r1, r2, n=5, rot=-90):
    pts = []
    for i in range(n * 2):
        r = r1 if i % 2 == 0 else r2
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def gear_path(cx=64, cy=64, ro=32, ri=24, hole=10, teeth=8):
    d = []
    step = 2 * math.pi / teeth
    for i in range(teeth):
        a = i * step
        for da, r in ((-0.30, ri), (-0.16, ro), (0.16, ro), (0.30, ri)):
            x = cx + r * math.cos(a + da * step * 1.6)
            y = cy + r * math.sin(a + da * step * 1.6)
            d.append(f"{'M' if not d else 'L'}{x:.2f} {y:.2f}")
    d.append("Z")
    d.append(f"M{cx + hole} {cy} A{hole} {hole} 0 1 0 {cx - hole} {cy} A{hole} {hole} 0 1 0 {cx + hole} {cy} Z")
    return " ".join(d)


SR = 'stroke-linecap="round" stroke-linejoin="round"'


def g_home(ink):
    return (f'<path d="M64 28 L26 60 Q23 64 28 64 H36 V92 Q36 98 42 98 H56 V76 H72 V98 H86 '
            f'Q92 98 92 92 V64 H100 Q105 64 102 60 Z" fill="{W}"/>')


def g_mail(ink):
    return (f'<rect x="26" y="38" width="76" height="54" rx="9" fill="{W}"/>'
            f'<path d="M30 44 L64 68 L98 44" fill="none" stroke="{ink}" stroke-width="5" {SR} opacity="0.7"/>')


def g_landscape(ink):
    return (f'<path d="M24 92 L52 54 Q55 50 58 54 L70 70 L78 60 Q81 56 84 60 L104 92 Z" fill="{W}"/>'
            '<circle cx="84" cy="40" r="9" fill="url(#p_gold)"/>')


def g_music(ink):
    return (f'<path d="M52 42 L96 30 V80" fill="none" stroke="{W}" stroke-width="9" stroke-linejoin="round"/>'
            f'<path d="M52 42 V88" stroke="{W}" stroke-width="9"/>'
            f'<ellipse cx="42" cy="88" rx="13" ry="11" fill="{W}"/>'
            f'<ellipse cx="86" cy="80" rx="13" ry="11" fill="{W}"/>')


def g_play(ink):
    return f'<path d="M50 34 L96 64 L50 94 Z" fill="{W}" stroke="{W}" stroke-width="10" stroke-linejoin="round"/>'


def g_camcorder(ink):
    return (f'<rect x="22" y="40" width="62" height="48" rx="11" fill="{W}"/>'
            f'<path d="M88 58 L106 46 V82 L88 70 Z" fill="{W}" stroke="{W}" stroke-width="4" stroke-linejoin="round"/>')


def g_gear(ink):
    return f'<path d="{gear_path()}" fill="{W}" fill-rule="evenodd"/>'


def g_terminal(ink):
    return (f'<rect x="22" y="30" width="84" height="68" rx="10" fill="none" stroke="{W}" stroke-width="4" opacity="0.55"/>'
            f'<path d="M38 50 L54 63 L38 76" fill="none" stroke="{W}" stroke-width="8" {SR}/>'
            f'<path d="M62 80 H88" stroke="{W}" stroke-width="8" stroke-linecap="round"/>')


def g_calc(ink):
    keys = ""
    for x, y in ((26, 26), (66, 26), (26, 66), (66, 66)):
        keys += f'<rect x="{x}" y="{y}" width="36" height="36" rx="9" fill="url(#p_steel)"/>'
    s = f'stroke="#16224A" stroke-width="5" stroke-linecap="round"'
    return (keys +
            f'<path d="M35 44 H53 M44 35 V53" {s}/><path d="M75 44 H93" {s}/>'
            f'<path d="M37 78 L51 92 M51 78 L37 92" {s}/><path d="M75 85 H93" {s}/>'
            '<circle cx="84" cy="77" r="3.2" fill="#16224A"/><circle cx="84" cy="93" r="3.2" fill="#16224A"/>')


def g_shield(ink):
    return (f'<path d="M64 26 L96 38 V62 C96 83 82 95 64 102 C46 95 32 83 32 62 V38 Z" fill="{W}"/>'
            f'<path d="M49 64 L60 75 L81 53" fill="none" stroke="{ink}" stroke-width="9" {SR}/>')


def g_download(ink):
    s = f'fill="none" stroke="{W}" stroke-width="10" {SR}'
    return f'<path d="M64 28 V72" {s}/><path d="M43 53 L64 74 L85 53" {s}/><path d="M34 94 H94" {s}/>'


def g_trash(ink):
    return (f'<rect x="32" y="34" width="64" height="10" rx="5" fill="{W}"/>'
            f'<path d="M53 34 V29 Q53 26 56 26 H72 Q75 26 75 29 V34" fill="none" stroke="{W}" stroke-width="6"/>'
            f'<path d="M38 50 H90 L86 96 Q85 102 79 102 H49 Q43 102 42 96 Z" fill="{W}"/>'
            f'<path d="M55 60 L56 92 M64 60 V92 M73 60 L72 92" stroke="{ink}" stroke-width="5" stroke-linecap="round" opacity="0.75"/>')


def g_bag(ink):
    return (f'<path d="M50 48 V42 A14 14 0 0 1 78 42 V48" fill="none" stroke="{W}" stroke-width="7"/>'
            f'<path d="M34 48 H94 L98 94 Q99 102 91 102 H37 Q29 102 30 94 Z" fill="{W}"/>'
            f'<path d="M64 88 C50 78 48 70 54 65 C58 62 62 64 64 67 C66 64 70 62 74 65 C80 70 78 78 64 88 Z" fill="{ink}"/>')


def g_user(ink):
    return (f'<circle cx="64" cy="46" r="17" fill="{W}"/>'
            f'<path d="M30 98 C30 76 46 68 64 68 C82 68 98 76 98 98 Z" fill="{W}"/>')


def g_users(ink):
    return (f'<circle cx="82" cy="46" r="13" fill="{W}" opacity="0.8"/>'
            f'<path d="M72 94 C72 76 80 66 92 66 C102 66 108 76 108 94 Z" fill="{W}" opacity="0.8"/>'
            f'<circle cx="54" cy="48" r="16" fill="{W}"/>'
            f'<path d="M22 98 C22 78 36 70 54 70 C72 70 86 78 86 98 Z" fill="{W}"/>')


def g_monitor(ink):
    return (f'<rect x="22" y="30" width="84" height="56" rx="8" fill="{W}"/>'
            '<rect x="29" y="37" width="70" height="42" rx="3" fill="url(#p_cyan)"/>'
            f'<path d="M58 86 H70 V94 H58 Z" fill="{W}"/><rect x="42" y="94" width="44" height="7" rx="3.5" fill="{W}"/>')


def g_laptop(ink):
    return (f'<rect x="28" y="34" width="72" height="48" rx="6" fill="{W}"/>'
            '<rect x="34" y="40" width="60" height="36" rx="2" fill="url(#p_cyan)"/>'
            f'<path d="M18 88 H110 L104 96 Q102 98 98 98 H30 Q26 98 24 96 Z" fill="{W}"/>')


def g_phone(ink):
    return (f'<rect x="40" y="22" width="48" height="84" rx="10" fill="{W}"/>'
            '<rect x="45" y="30" width="38" height="64" rx="4" fill="url(#p_cyan)"/>'
            f'<rect x="56" y="97" width="16" height="4" rx="2" fill="{ink}"/>')


def g_printer(ink):
    return (f'<rect x="40" y="26" width="48" height="24" rx="4" fill="{W}"/>'
            f'<rect x="22" y="46" width="84" height="38" rx="11" fill="{W}"/>'
            f'<rect x="38" y="70" width="52" height="30" rx="4" fill="{W}" stroke="{ink}" stroke-width="4"/>'
            f'<path d="M47 80 H81 M47 89 H73" stroke="{ink}" stroke-width="4" stroke-linecap="round"/>'
            '<circle cx="93" cy="58" r="4" fill="url(#p_cyan)"/>')


def g_search(ink):
    return (f'<circle cx="57" cy="57" r="22" fill="none" stroke="{W}" stroke-width="10"/>'
            f'<path d="M74 74 L96 96" stroke="{W}" stroke-width="13" stroke-linecap="round"/>')


def g_refresh(ink):
    s = f'fill="none" stroke="{W}" stroke-width="10" stroke-linecap="round"'
    return (f'<path d="M90 56 A28 28 0 0 0 40 50" {s}/>'
            f'<path d="M97 38 L95 63 L73 56 Z" fill="{W}" stroke="{W}" stroke-width="3" stroke-linejoin="round"/>'
            f'<path d="M38 72 A28 28 0 0 0 88 78" {s}/>'
            f'<path d="M31 90 L33 65 L55 72 Z" fill="{W}" stroke="{W}" stroke-width="3" stroke-linejoin="round"/>')


def g_power(ink):
    return (f'<path d="M47 40 A30 30 0 1 0 81 40" fill="none" stroke="{W}" stroke-width="10" stroke-linecap="round"/>'
            f'<path d="M64 26 V62" stroke="{W}" stroke-width="10" stroke-linecap="round"/>')


def g_globe(ink):
    s = f'fill="none" stroke="{W}"'
    return (f'<circle cx="64" cy="64" r="32" {s} stroke-width="7"/>'
            f'<ellipse cx="64" cy="64" rx="14" ry="32" {s} stroke-width="5"/>'
            f'<path d="M32 64 H96 M37 47 H91 M37 81 H91" {s} stroke-width="5"/>')


def g_grid(ink):
    return "".join(f'<circle cx="{x}" cy="{y}" r="9" fill="{W}"/>' for x in (40, 64, 88) for y in (40, 64, 88))


def g_gamepad(ink):
    return (f'<path d="M40 44 H88 C100 44 106 55 108 70 L110 84 C111 95 99 99 93 91 L85 81 H43 L35 91 '
            f'C29 99 17 95 18 84 L20 70 C22 55 28 44 40 44 Z" fill="{W}"/>'
            f'<path d="M38 57 V75 M29 66 H47" stroke="{ink}" stroke-width="7" stroke-linecap="round"/>'
            '<circle cx="85" cy="58" r="5" fill="#FF5A9E"/><circle cx="95" cy="67" r="5" fill="#FFC531"/>'
            '<circle cx="75" cy="67" r="5" fill="#35D07F"/><circle cx="85" cy="76" r="5" fill="#3FA0FF"/>')


def g_star(ink):
    return (f'<polygon points="{poly(star_pts(64, 67, 38, 17))}" fill="{W}" stroke="{W}" '
            'stroke-width="7" stroke-linejoin="round"/>')


def g_help(ink):
    return (f'<circle cx="64" cy="64" r="34" fill="{W}"/>'
            f'<text x="64" y="81" text-anchor="middle" font-family="{FONT}" font-weight="700" '
            f'font-size="48" fill="{ink}">?</text>')


def g_info(ink):
    return (f'<circle cx="64" cy="64" r="36" fill="none" stroke="{W}" stroke-width="7"/>'
            f'<circle cx="64" cy="44" r="6.5" fill="{W}"/>'
            f'<path d="M64 60 V88" stroke="{W}" stroke-width="11" stroke-linecap="round"/>')


def g_doc(ink):
    return (f'<path d="M36 24 H72 L94 46 V98 Q94 104 88 104 H42 Q36 104 36 98 Z" fill="{W}"/>'
            f'<path d="M72 24 V40 Q72 46 78 46 H94" fill="{ink}" opacity="0.3"/>'
            f'<path d="M48 60 H82 M48 72 H82 M48 84 H70" stroke="{ink}" stroke-width="6" stroke-linecap="round"/>')


def g_sheet(ink):
    return (f'<path d="M36 24 H72 L94 46 V98 Q94 104 88 104 H42 Q36 104 36 98 Z" fill="{W}"/>'
            f'<path d="M72 24 V40 Q72 46 78 46 H94" fill="{ink}" opacity="0.3"/>'
            f'<rect x="45" y="56" width="40" height="38" rx="3" fill="none" stroke="{ink}" stroke-width="4"/>'
            f'<path d="M45 69 H85 M45 81 H85 M60 56 V94" stroke="{ink}" stroke-width="4"/>')


def g_slides(ink):
    return (f'<path d="M36 24 H72 L94 46 V98 Q94 104 88 104 H42 Q36 104 36 98 Z" fill="{W}"/>'
            f'<path d="M72 24 V40 Q72 46 78 46 H94" fill="{ink}" opacity="0.3"/>'
            f'<path d="M64 60 A18 18 0 1 0 82 78 H64 Z" fill="{ink}"/>'
            f'<path d="M69 55 A18 18 0 0 1 87 73 H69 Z" fill="{ink}" opacity="0.55"/>')


def g_archive(ink):
    return (f'<rect x="26" y="30" width="76" height="18" rx="5" fill="{W}"/>'
            f'<path d="M32 52 H96 V94 Q96 100 90 100 H38 Q32 100 32 94 Z" fill="{W}"/>'
            f'<rect x="53" y="60" width="22" height="10" rx="5" fill="{ink}"/>')


def g_camera(ink):
    return (f'<path d="M48 38 L55 28 H73 L80 38 Z" fill="{W}"/>'
            f'<rect x="22" y="38" width="84" height="60" rx="12" fill="{W}"/>'
            f'<circle cx="64" cy="68" r="19" fill="{ink}"/><circle cx="64" cy="68" r="11" fill="url(#p_cyan)"/>'
            f'<circle cx="92" cy="50" r="4" fill="{ink}"/>')


def g_lens(ink):
    return ('<circle cx="64" cy="64" r="38" fill="#0A1028" stroke="url(#p_steel)" stroke-width="5"/>'
            '<circle cx="64" cy="64" r="26" fill="url(#p_cyan)" opacity="0.9"/>'
            '<circle cx="64" cy="64" r="14" fill="#0A1028"/>'
            '<circle cx="54" cy="52" r="6" fill="#FFFFFE" opacity="0.8"/>')


def g_disk(ink):
    return (f'<circle cx="64" cy="64" r="34" fill="{W}"/>'
            f'<circle cx="64" cy="64" r="10" fill="{ink}"/>'
            f'<path d="M64 40 A24 24 0 0 1 88 64" fill="none" stroke="{ink}" stroke-width="4" stroke-linecap="round" opacity="0.45"/>')


def g_pulse(ink):
    return (f'<path d="M22 68 H42 L51 42 L66 92 L77 56 L84 68 H106" fill="none" stroke="{W}" '
            f'stroke-width="9" {SR}/>')


def g_palette(ink):
    return (f'<path d="M64 26 C38 26 24 46 24 64 C24 86 42 102 62 102 C71 102 73 95 69 89 C65 83 69 76 78 76 '
            f'H88 C99 76 104 67 104 58 C104 40 87 26 64 26 Z" fill="{W}"/>'
            '<circle cx="46" cy="56" r="7" fill="#FF4D6D"/><circle cx="62" cy="42" r="7" fill="#FFC531"/>'
            '<circle cx="82" cy="46" r="7" fill="#2FD47E"/><circle cx="44" cy="78" r="7" fill="#3F8BFF"/>')


def g_code(ink):
    s = f'fill="none" stroke="{W}" {SR}'
    return (f'<path d="M44 40 L22 64 L44 88" {s} stroke-width="10"/>'
            f'<path d="M84 40 L106 64 L84 88" {s} stroke-width="10"/>'
            f'<path d="M72 34 L56 94" {s} stroke-width="8"/>')


def g_toolbox(ink):
    return (f'<path d="M50 46 V38 Q50 34 54 34 H74 Q78 34 78 38 V46" fill="none" stroke="{W}" stroke-width="7"/>'
            f'<rect x="22" y="46" width="84" height="52" rx="10" fill="{W}"/>'
            f'<path d="M22 66 H106" stroke="{ink}" stroke-width="4"/>'
            f'<rect x="55" y="59" width="18" height="14" rx="3" fill="{ink}"/>')


def g_tools(ink):
    return (f'<path d="M84 26 A18 18 0 0 0 66 48 L30 84 A8 8 0 0 0 44 98 L80 62 A18 18 0 0 0 102 44 L90 52 '
            f'L78 50 L76 38 Z" fill="{W}"/>'
            f'<path d="M34 30 L46 42 L86 82 L92 98 L76 92 L36 52 L26 38 Z" fill="{W}" opacity="0.75"/>')


def g_sliders(ink):
    s = f'stroke="{W}" stroke-width="7" stroke-linecap="round"'
    return (f'<path d="M30 42 H98 M30 64 H98 M30 86 H98" {s} opacity="0.5"/>'
            f'<circle cx="80" cy="42" r="10" fill="{W}"/><circle cx="46" cy="64" r="10" fill="{W}"/>'
            f'<circle cx="70" cy="86" r="10" fill="{W}"/>')


def g_lock(ink):
    return (f'<path d="M44 56 V46 A20 20 0 0 1 84 46 V56" fill="none" stroke="{W}" stroke-width="9"/>'
            f'<rect x="32" y="54" width="64" height="48" rx="10" fill="{W}"/>'
            f'<circle cx="64" cy="74" r="7" fill="{ink}"/><rect x="60.5" y="76" width="7" height="14" rx="3.5" fill="{ink}"/>')


def g_volume(ink):
    return (f'<path d="M26 52 H42 L62 34 V94 L42 76 H26 Z" fill="{W}" stroke="{W}" stroke-width="5" stroke-linejoin="round"/>'
            f'<path d="M76 50 A18 18 0 0 1 76 78 M86 38 A32 32 0 0 1 86 90" fill="none" stroke="{W}" '
            'stroke-width="8" stroke-linecap="round"/>')


def g_battery(ink):
    return ('<rect x="22" y="38" width="76" height="52" rx="11" fill="none" stroke="url(#p_steel)" stroke-width="7"/>'
            '<rect x="100" y="54" width="8" height="20" rx="3" fill="url(#p_steel)"/>'
            f'<rect x="31" y="47" width="58" height="34" rx="5" fill="{W}"/>'
            '<path d="M66 50 L52 66 H62 L58 78 L74 61 H64 Z" fill="#0A1130" opacity="0.55"/>')


def g_waves(ink):
    s = f'fill="none" stroke="{W}" stroke-linecap="round"'
    return (f'<path d="M20 52 C36 36 50 36 64 52 S92 68 108 52" {s} stroke-width="8"/>'
            f'<path d="M20 74 C36 58 50 58 64 74 S92 90 108 74" {s} stroke-width="8" opacity="0.7"/>'
            f'<path d="M20 96 C36 80 50 80 64 96 S92 112 108 96" {s} stroke-width="7" opacity="0.45"/>')


def g_media(ink):
    return (f'<path d="M30 38 L66 60 L30 82 Z" fill="{W}" stroke="{W}" stroke-width="7" stroke-linejoin="round"/>'
            f'<path d="M78 50 L100 44 V84" fill="none" stroke="{W}" stroke-width="7" stroke-linejoin="round"/>'
            f'<path d="M78 50 V90" stroke="{W}" stroke-width="7"/>'
            f'<ellipse cx="71" cy="90" rx="9" ry="8" fill="{W}"/><ellipse cx="93" cy="84" rx="9" ry="8" fill="{W}"/>')


def g_office(ink):
    return (f'<path d="M36 24 H72 L94 46 V98 Q94 104 88 104 H42 Q36 104 36 98 Z" fill="{W}"/>'
            f'<rect x="46" y="76" width="9" height="16" rx="2" fill="{ink}"/>'
            f'<rect x="60" y="64" width="9" height="28" rx="2" fill="{ink}"/>'
            f'<rect x="74" y="54" width="9" height="38" rx="2" fill="{ink}"/>')


def g_cloud(ink):
    return (f'<path d="M38 92 C24 92 18 82 18 74 C18 63 27 55 38 56 C41 42 52 34 66 34 C82 34 94 46 95 61 '
            f'C104 62 110 70 110 78 C110 86 104 92 94 92 Z" fill="{W}"/>')


def g_pin(ink):
    return ('<path d="M20 92 L46 80 L82 92 L108 80 V104 L82 114 L46 102 L20 114 Z" fill="url(#p_green)"/>'
            f'<path d="M64 98 C48 78 38 66 38 52 A26 26 0 0 1 90 52 C90 66 80 78 64 98 Z" fill="{W}"/>'
            '<circle cx="64" cy="52" r="10" fill="#FFFFFE"/>')


def g_wifi(ink):
    s = f'fill="none" stroke="{W}" stroke-width="9" stroke-linecap="round"'
    return (f'<path d="M24 54 A56 56 0 0 1 104 54" {s}/><path d="M38 68 A36 36 0 0 1 90 68" {s}/>'
            f'<path d="M51 82 A18 18 0 0 1 77 82" {s}/><circle cx="64" cy="96" r="7" fill="{W}"/>')


def g_bluetooth(ink):
    return (f'<path d="M44 46 L82 80 L64 96 V32 L82 48 L44 82" fill="none" stroke="{W}" stroke-width="8" {SR}/>')


def g_mic(ink):
    return (f'<rect x="50" y="24" width="28" height="52" rx="14" fill="{W}"/>'
            f'<path d="M38 62 A26 26 0 0 0 90 62" fill="none" stroke="{W}" stroke-width="7" stroke-linecap="round"/>'
            f'<path d="M64 88 V100 M50 102 H78" stroke="{W}" stroke-width="7" stroke-linecap="round"/>'
            f'<path d="M58 40 H70 M58 50 H70" stroke="{ink}" stroke-width="4" stroke-linecap="round" opacity="0.6"/>')


def g_usb(ink):
    return (f'<g transform="rotate(40 64 64)"><rect x="44" y="40" width="40" height="62" rx="10" fill="{W}"/>'
            f'<rect x="52" y="22" width="24" height="20" rx="3" fill="{W}" opacity="0.8"/>'
            f'<rect x="57" y="28" width="5" height="6" fill="{ink}"/><rect x="66" y="28" width="5" height="6" fill="{ink}"/></g>')


def g_sd(ink):
    return (f'<path d="M42 24 H84 Q92 24 92 32 V96 Q92 104 84 104 H44 Q36 104 36 96 V38 Z" fill="{W}"/>'
            f'<path d="M50 30 V44 M58 30 V44 M66 30 V44 M74 30 V44 M82 30 V44" stroke="{ink}" stroke-width="5"/>'
            f'<rect x="46" y="60" width="36" height="30" rx="5" fill="{ink}" opacity="0.45"/>')


def g_clock(ink):
    return (f'<circle cx="64" cy="64" r="38" fill="none" stroke="{W}" stroke-width="7"/>'
            f'<path d="M64 40 V64 L80 74" fill="none" stroke="{W}" stroke-width="8" {SR}/>'
            f'<circle cx="64" cy="64" r="5" fill="{W}"/>')


def g_weather(ink):
    rays = "".join(
        f'<path d="M{50 + 22 * math.cos(math.radians(a)):.1f} {50 + 22 * math.sin(math.radians(a)):.1f} '
        f'L{50 + 30 * math.cos(math.radians(a)):.1f} {50 + 30 * math.sin(math.radians(a)):.1f}" '
        'stroke="url(#p_gold)" stroke-width="6" stroke-linecap="round"/>'
        for a in range(150, 360, 45))
    return (rays + '<circle cx="50" cy="50" r="16" fill="url(#p_gold)"/>'
            f'<path d="M48 98 C38 98 32 91 32 84 C32 76 39 70 47 71 C50 61 58 56 68 56 C80 56 89 65 90 76 '
            f'C97 77 102 83 102 89 C102 94 98 98 92 98 Z" fill="{W}"/>')


def g_broom(ink):
    return ('<path d="M86 20 L66 66" stroke="url(#p_beige)" stroke-width="9" stroke-linecap="round"/>'
            f'<path d="M50 60 L80 74 L66 108 Q40 104 28 90 Z" fill="{W}"/>'
            f'<path d="M44 82 L56 100 M52 76 L62 102 M60 78 L66 104" stroke="{ink}" stroke-width="3" opacity="0.4"/>')


def g_calendar(ink):
    # особая плитка: белый лист с синей шапкой и числом
    return ('<rect x="12" y="12" width="104" height="104" rx="26" fill="url(#calbody)"/>'
            '<path d="M12 38 A26 26 0 0 1 38 12 H90 A26 26 0 0 1 116 38 V42 H12 Z" fill="url(#calhead)"/>'
            '<rect x="40" y="6" width="8" height="18" rx="4" fill="#2457E8"/>'
            '<rect x="80" y="6" width="8" height="18" rx="4" fill="#2457E8"/>'
            f'<text x="64" y="98" text-anchor="middle" font-family="{FONT}" font-weight="700" '
            'font-size="52" fill="#18264A">31</text>')


GLYPHS = {k[2:]: v for k, v in globals().items() if k.startswith("g_")}


# ---------------------------------------------------------------- плитки и папки

def grad(gid, c1, c2, x1=0, y1=0, x2=0, y2=1, user=False):
    if user:
        return (f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{x1}" y1="{y1}" '
                f'x2="{x2}" y2="{y2}"><stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/>'
                '</linearGradient>')
    return (f'<linearGradient id="{gid}" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}"><stop offset="0" '
            f'stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient>')


def common_defs():
    d = "".join(grad(f"p_{k}", a, b, 0, 22, 0, 106, user=True) for k, (a, b) in PAINTS.items())
    d += ('<filter id="soft" x="-30%" y="-30%" width="160%" height="170%">'
          '<feGaussianBlur stdDeviation="3.2"/></filter>'
          '<filter id="gsh" x="-30%" y="-30%" width="160%" height="170%">'
          '<feGaussianBlur stdDeviation="2.2"/></filter>')
    return d


def svg(body, defs=""):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="128" height="128" viewBox="0 0 128 128"><defs>{common_defs()}{defs}</defs>{body}</svg>\n')


TILE = 'x="12" y="12" width="104" height="104" rx="26"'


def tile_base(color):
    c1, c2 = TILES[color]
    defs = (grad("bg", c1, c2, 0.15, 0, 0.85, 1)
            + '<radialGradient id="glow" cx="0.5" cy="0.12" r="0.75"><stop offset="0" stop-color="#fff" '
              'stop-opacity="0.32"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>'
            + '<linearGradient id="gloss" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" '
              'stop-opacity="0.42"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
            + '<linearGradient id="shade" x1="0" y1="0" x2="0" y2="1"><stop offset="0.55" stop-color="#000" '
              'stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.22"/></linearGradient>'
            + '<linearGradient id="rim" gradientUnits="userSpaceOnUse" x1="0" y1="12" x2="0" y2="116">'
              '<stop offset="0" stop-color="#fff" stop-opacity="0.75"/><stop offset="0.45" stop-color="#fff" '
              'stop-opacity="0.12"/><stop offset="1" stop-color="#fff" stop-opacity="0.3"/></linearGradient>'
            + f'<clipPath id="tc"><rect {TILE}/></clipPath>')
    body = (f'<rect x="14" y="18" width="100" height="100" rx="26" fill="#020820" opacity="0.5" filter="url(#soft)"/>'
            f'<rect {TILE} fill="url(#bg)"/>'
            f'<rect {TILE} fill="url(#glow)"/>'
            f'<rect {TILE} fill="url(#shade)"/>'
            '<path d="M12 38 A26 26 0 0 1 38 12 H90 A26 26 0 0 1 116 38 V56 Q64 46 12 60 Z" '
            'fill="url(#gloss)" clip-path="url(#tc)"/>'
            '<rect x="13" y="13" width="102" height="102" rx="25" fill="none" stroke="url(#rim)" stroke-width="2"/>')
    return defs, body


def glyph_markup(glyph, ink, paint):
    g = GLYPHS[glyph](ink)
    fill = f"url(#p_{paint})"
    shadow = g.replace(W, "#020820")
    for p in ("p_gold", "p_cyan", "p_green", "p_steel", "p_beige"):
        shadow = shadow.replace(f"url(#{p})", "#020820")
    return (f'<g transform="translate(0 3)" opacity="0.38" filter="url(#gsh)">{shadow}</g>'
            f'<g>{g.replace(W, fill)}</g>')


def tile(glyph, color, paint="white"):
    defs, body = tile_base(color)
    ink = TILES[color][1]
    if glyph == "calendar":
        defs += (grad("calbody", "#FFFFFF", "#D9E5F8") + grad("calhead", "#4FB0FF", "#1F55E6", 0, 0, 1, 1))
        body = (f'<rect x="14" y="18" width="100" height="100" rx="26" fill="#020820" opacity="0.5" filter="url(#soft)"/>'
                + g_calendar(ink)
                + '<rect x="13" y="13" width="102" height="102" rx="25" fill="none" stroke="#fff" '
                  'stroke-opacity="0.6" stroke-width="2"/>')
        return svg(body, defs)
    return svg(body + glyph_markup(glyph, ink, paint), defs)


FOLDER_COLORS = {
    "blue": ("#5CB6FF", "#1A62E8", "#0E43B8"),
    "cyan": ("#5FE6FF", "#0E9BE0", "#0A6FB0"),
    "yellow": ("#FFE27A", "#F7A814", "#D07A06"),
    "orange": ("#FFB25E", "#F2600F", "#BE3E06"),
    "green": ("#6CF08C", "#17A84E", "#0C7A36"),
    "pink": ("#FF82DA", "#E0259C", "#A9107A"),
    "violet": ("#C08CFF", "#7A35F0", "#5218C2"),
    "red": ("#FF7A86", "#D8203A", "#A40F26"),
    "gray": ("#B9C6E2", "#6B7AA6", "#4B5880"),
    "indigo": ("#8F9BFF", "#4A3FE0", "#2E24B0"),
}


def folder(color, glyph=None, open_=False):
    hi, mid, dark = FOLDER_COLORS[color]
    defs = (grad("back", mid, dark) + grad("front", hi, mid, 0.2, 0, 0.8, 1)
            + '<linearGradient id="fgloss" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" '
              'stop-opacity="0.45"/><stop offset="0.45" stop-color="#fff" stop-opacity="0"/></linearGradient>'
            + '<linearGradient id="paper" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/>'
              '<stop offset="1" stop-color="#DCE8FA"/></linearGradient>')
    body = ('<path d="M16 32 Q14 104 22 110 H106 Q114 108 114 98 V40 Z" fill="#020820" opacity="0.45" filter="url(#soft)" '
            'transform="translate(0 4)"/>'
            '<path d="M12 30 Q12 20 22 20 H48 Q53 20 57 24 L63 30 H106 Q116 30 116 40 V100 Q116 110 106 110 '
            'H22 Q12 110 12 100 Z" fill="url(#back)"/>'
            '<rect x="20" y="36" width="88" height="40" rx="5" fill="url(#paper)" opacity="0.92"/>')
    if open_:
        body += ('<path d="M18 52 Q19 45 27 45 H114 Q122 45 121 53 L115 102 Q114 110 106 110 H22 '
                 'Q14 110 13 102 Z" fill="url(#front)"/>')
    else:
        body += ('<rect x="12" y="46" width="104" height="64" rx="10" fill="url(#front)"/>'
                 '<rect x="12" y="46" width="104" height="64" rx="10" fill="url(#fgloss)"/>'
                 '<path d="M22 47 H106" stroke="#fff" stroke-opacity="0.75" stroke-width="2" stroke-linecap="round"/>')
    if glyph:
        g = GLYPHS[glyph](dark)
        body += (f'<g transform="translate(64 79) scale(0.44) translate(-64 -64)">'
                 f'<g transform="translate(0 4)" opacity="0.3">{g.replace(W, dark)}</g>'
                 f'<g>{g.replace(W, "#ffffff")}</g></g>')
    return svg(body, defs)


# Фирменные значки своих приложений (branding/apps/*.png) и рамка самой плитки на картинке
BRAND_APPS = {
    "codex-mint": ("codex-mint.png", (0, 4, 512, 508)),
    "imex": ("imex.png", (14, 12, 499, 499)),
    # AVIX Браузер: птица в кольце на стеклянной плитке (выбрана владельцем 14.12.2026)
    "avix-browser": ("avix-browser.png", (66, 63, 1188, 1185)),
}


def brand_icon(name):
    """Фирменная плитка приложения, вписанная в плитку AVIX: та же форма, тень, блик и кромка."""
    from PIL import Image, ImageChops, ImageDraw
    src, box = BRAND_APPS[name]
    im = Image.open(os.path.join(HERE, "apps", src)).convert("RGBA").crop(box).resize((256, 256), Image.LANCZOS)
    # скругление вшито в картинку: clip-path к <image> понимают не все программы
    big = Image.new("L", (1024, 1024), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, 1023, 1023), radius=256, fill=255)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), big.resize((256, 256), Image.LANCZOS)))
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode()
    defs = ('<linearGradient id="gloss" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" '
            'stop-opacity="0.35"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
            '<linearGradient id="rim" gradientUnits="userSpaceOnUse" x1="0" y1="12" x2="0" y2="116">'
            '<stop offset="0" stop-color="#fff" stop-opacity="0.9"/><stop offset="0.5" stop-color="#C9D6F2" '
            'stop-opacity="0.35"/><stop offset="1" stop-color="#8FA3CF" stop-opacity="0.55"/></linearGradient>'
            f'<clipPath id="tc"><rect {TILE}/></clipPath>')
    body = ('<rect x="14" y="18" width="100" height="100" rx="26" fill="#020820" opacity="0.5" filter="url(#soft)"/>'
            f'<image x="12" y="12" width="104" height="104" clip-path="url(#tc)" preserveAspectRatio="none" '
            f'xlink:href="data:image/png;base64,{b64}"/>'
            '<path d="M12 38 A26 26 0 0 1 38 12 H90 A26 26 0 0 1 116 38 V50 Q64 42 12 54 Z" '
            'fill="url(#gloss)" clip-path="url(#tc)"/>'
            '<rect x="13" y="13" width="102" height="102" rx="25" fill="none" stroke="url(#rim)" stroke-width="2"/>')
    return svg(body, defs)


# ---------------------------------------------------------------- что рисуем
# ([имена], (глиф, плитка[, заливка символа]))
APPS = [
    (["avix-home", "go-home", "user-home-app"], ("home", "blue")),
    (["internet-mail", "mail-client", "mail-message", "mail-send-receive", "evolution"], ("mail", "sky")),
    (["org.xfce.ristretto", "ristretto", "image-viewer", "multimedia-photo-viewer", "eog", "org.gnome.eog",
      "shotwell"], ("landscape", "violet", "pink")),
    (["multimedia-audio-player", "audio-player", "rhythmbox", "org.gnome.Rhythmbox3", "lollypop"], ("music", "pink")),
    (["org.xfce.parole", "parole", "multimedia-video-player", "totem", "org.gnome.Totem", "vlc"], ("play", "violet")),
    (["camera-video", "cheese", "org.gnome.Cheese", "camera-web", "guvcview"], ("camcorder", "blue")),
    (["org.xfce.settings.manager", "preferences-system", "xfce4-settings-manager", "gnome-control-center",
      "org.gnome.Settings", "systemsettings", "preferences-desktop"], ("gear", "steel")),
    (["org.xfce.terminal", "org.xfce.terminalemulator", "utilities-terminal", "xfce4-terminal", "terminal",
      "org.gnome.Terminal", "org.gnome.Console"], ("terminal", "navy")),
    (["office-calendar", "x-office-calendar", "org.gnome.Calendar", "evolution-calendar"], ("calendar", "white")),
    (["accessories-calculator", "galculator", "org.gnome.Calculator", "gnome-calculator", "kcalc"], ("calc", "navy")),
    (["security-high", "preferences-system-privacy", "gufw", "firewall-config", "security-medium"], ("shield", "green")),
    (["system-software-install", "synaptic", "software-store", "basket", "org.gnome.Software", "gnome-software",
      "softwarecenter", "applications-store"], ("bag", "violet")),
    (["system-users", "users", "user-info", "preferences-desktop-user", "config-users", "avatar-default",
      "org.gnome.Contacts", "x-office-address-book"], ("users", "blue")),
    (["org.xfce.mousepad", "mousepad", "accessories-text-editor", "text-editor", "org.gnome.TextEditor",
      "gedit", "text-x-generic"], ("doc", "sky")),
    (["libreoffice-writer", "x-office-document", "libreoffice-main", "libreoffice-startcenter"], ("doc", "blue")),
    (["libreoffice-calc", "x-office-spreadsheet"], ("sheet", "green")),
    (["libreoffice-impress", "x-office-presentation"], ("slides", "orange")),
    (["org.xfce.screenshooter", "applets-screenshooter", "accessories-screenshot", "gnome-screenshot",
      "org.gnome.Screenshot", "screenshot", "camera-photo"], ("lens", "navy")),
    (["org.gnome.DiskUtility", "gnome-disks", "drive-harddisk-system", "baobab", "org.gnome.baobab"], ("disk", "steel")),
    (["gparted"], ("disk", "orange")),
    (["org.xfce.taskmanager", "xfce4-taskmanager", "utilities-system-monitor", "gnome-system-monitor",
      "org.gnome.SystemMonitor"], ("pulse", "green")),
    (["org.gnome.FileRoller", "file-roller", "ark", "utilities-file-archiver", "xarchiver"], ("archive", "orange")),
    (["help-browser", "help-contents", "system-help", "yelp", "org.gnome.Yelp"], ("help", "red")),
    (["help-about", "dialog-information-app", "hardinfo", "org.gnome.Settings-about"], ("info", "blue")),
    (["system-search", "org.xfce.appfinder", "xfce4-appfinder", "edit-find-app"], ("search", "sky")),
    (["system-software-update", "update-manager", "software-update-available", "software-properties",
      "view-refresh-app"], ("refresh", "green")),
    (["system-shutdown", "system-log-out", "xfsm-shutdown", "gnome-session-halt", "application-exit-app"],
     ("power", "red")),
    (["printer", "printer-network", "preferences-desktop-printer", "system-config-printer",
      "org.xfce.PrinterSettings"], ("printer", "sky")),
    (["computer", "preferences-desktop-display", "video-display", "org.xfce.settings.display", "display",
      "xfce-display-external"], ("monitor", "blue")),
    (["computer-laptop"], ("laptop", "blue")),
    (["phone", "smartphone", "multimedia-player-apple-ipod", "kdeconnect"], ("phone", "blue")),
    (["network-workgroup", "preferences-system-network", "nm-connection-editor", "applications-internet-app",
      "preferences-system-network-proxy", "web-browser"], ("globe", "blue")),
    (["network-wireless", "nm-device-wireless", "network-manager", "preferences-system-wireless"], ("wifi", "navy", "cyan")),
    (["bluetooth", "blueman", "preferences-system-bluetooth", "blueman-device", "bluetooth-active"], ("bluetooth", "blue")),
    (["audio-input-microphone", "gnome-sound-recorder", "org.gnome.SoundRecorder", "audacity"], ("mic", "violet")),
    (["drive-removable-media-usb", "media-removable", "usb-creator-gtk", "mintstick", "drive-removable-media"],
     ("usb", "blue")),
    (["media-flash-sd", "media-flash", "drive-removable-media-sd"], ("sd", "navy", "steel")),
    (["applications-games-app", "input-gaming", "gnome-games", "steam-generic"], ("gamepad", "violet")),
    (["preferences-desktop-screensaver", "xscreensaver", "org.xfce.ScreenSaver", "avix-screensaver"],
     ("waves", "indigo")),
    (["avix-apps", "view-app-grid", "view-grid", "applications-all", "xfce4-whiskermenu",
      "org.xfce.panel.whiskermenu"], ("grid", "blue")),
    (["org.xfce.powermanager", "xfce4-power-manager-settings", "preferences-system-power", "battery-full-app",
      "gnome-power-statistics"], ("battery", "navy", "green")),
    (["multimedia-volume-control", "org.pulseaudio.pavucontrol", "pavucontrol", "preferences-desktop-sound",
      "audio-volume-high-app", "org.xfce.volumed"], ("volume", "blue")),
    (["seahorse", "org.gnome.seahorse.Application", "system-lock-screen", "passwords-app",
      "org.xfce.lightlocker"], ("lock", "blue")),
    (["avix-lite-mode", "preferences-desktop-effects"], ("sliders", "teal")),
    (["applications-development-app"], ("code", "violet")),
    (["org.xfce.panel", "preferences-desktop-theme", "preferences-desktop-color", "org.xfce.settings.appearance",
      "preferences-desktop-wallpaper", "org.xfce.xfdesktop", "applications-graphics-app"],
     ("palette", "violet", "beige")),
    (["emblem-favorite-app", "starred-app", "applications-favorites"], ("star", "navy", "gold")),
    (["weather-overcast-app", "org.gnome.Weather", "weather-widget"], ("weather", "sky")),
    (["preferences-desktop-clock", "org.xfce.panel.clock", "preferences-system-time", "time-admin",
      "org.gnome.clocks", "avix-clock"], ("clock", "navy")),
    (["mark-location", "maps", "org.gnome.Maps"], ("pin", "navy", "orange")),
    (["system-cleaner", "bleachbit", "stacer"], ("broom", "navy", "gold")),
    (["applications-utilities-app", "preferences-other-app", "org.xfce.settings.editor", "xfce4-settings-editor"],
     ("tools", "steel")),
    (["cloud", "folder-cloud-app", "org.gnome.OnlineAccounts", "goa-panel"], ("cloud", "sky")),
]

CATEGORIES = [
    (["applications-accessories", "accessories"], ("toolbox", "teal")),
    (["applications-utilities", "utilities"], ("tools", "steel")),
    (["applications-graphics", "graphics"], ("palette", "violet", "beige")),
    (["applications-internet", "internet", "applications-network"], ("globe", "blue")),
    (["applications-multimedia", "multimedia"], ("media", "orange")),
    (["applications-office", "office"], ("office", "sky")),
    (["applications-system", "system", "applications-administration"], ("gear", "navy")),
    (["applications-development", "development", "applications-engineering"], ("code", "violet")),
    (["applications-games", "games"], ("gamepad", "violet")),
    (["applications-science", "applications-education", "science", "education"], ("star", "navy", "gold")),
    (["applications-other", "applications-boxes"], ("grid", "indigo")),
    (["preferences-desktop-personal", "preferences-desktop-peripherals", "preferences-other",
      "preferences-system-hardware", "settings"], ("sliders", "steel")),
]

# папки: ([имена], цвет, глиф | None | "open")
FOLDERS = [
    (["folder", "inode-directory", "folder-blue", "gnome-fs-directory", "stock_folder"], "blue", None),
    (["folder-open", "folder-drag-accept", "folder-visiting"], "blue", "open"),
    (["folder-documents", "folder-blue-documents"], "blue", "doc"),
    (["folder-download", "folder-downloads", "folder-blue-download"], "green", "download"),
    (["folder-pictures", "folder-images", "folder-blue-pictures"], "cyan", "landscape"),
    (["folder-music", "folder-sound", "folder-blue-music"], "violet", "music"),
    (["folder-videos", "folder-video", "folder-blue-videos"], "blue", "camcorder"),
    (["user-desktop", "folder-desktop", "desktop", "folder-blue-desktop"], "indigo", "monitor"),
    (["folder-templates", "folder-blue-templates"], "cyan", "grid"),
    (["folder-publicshare", "folder-public", "folder-blue-public"], "cyan", "users"),
    (["user-home", "folder-home", "gnome-fs-home", "folder-blue-home"], "blue", "home"),
    (["folder-remote", "folder-network", "network-server", "gnome-fs-network"], "cyan", "globe"),
    (["folder-recent", "document-open-recent"], "cyan", "clock"),
    (["folder-favorites", "folder-bookmark", "user-bookmarks"], "yellow", "star"),
    (["folder-cloud"], "blue", "cloud"),
    (["folder-cyan"], "cyan", None),
    (["folder-violet"], "violet", None),
    (["folder-pink"], "pink", None),
    (["folder-yellow"], "yellow", None),
    (["folder-orange"], "orange", None),
    (["folder-green"], "green", None),
    (["folder-red"], "red", None),
    (["folder-grey", "folder-gray"], "gray", None),
]

INDEX = """[Icon Theme]
Name=AVIX
Comment=Иконки AVIX OS
Inherits=Papirus,hicolor
Example=folder
Directories={dirs}

"""


def write(ctx, names, data):
    minidom.parseString(data.encode())  # ошибка в разметке SVG останавливает генерацию
    d = os.path.join(DST, "scalable", ctx)
    os.makedirs(d, exist_ok=True)
    for n in names:
        with open(os.path.join(d, n + ".svg"), "w", encoding="utf-8", newline="\n") as f:
            f.write(data)


def main():
    shutil.rmtree(DST, ignore_errors=True)
    count = 0
    for names, spec in APPS:
        write("apps", names, tile(*spec)); count += 1
    write("apps", ["avix-browser"], brand_icon("avix-browser")); count += 1
    # свои приложения: Codex Mint и IMEX (имена — и ярлыков AVIX, и пакетов Tauri)
    write("apps", ["codex-mint", "avix-codex-mint", "uk.glun.codexmint"], brand_icon("codex-mint")); count += 1
    write("apps", ["imex", "avix-imex", "uk.inspired20000.imex"], brand_icon("imex")); count += 1
    # «Файлы»: жёлтая папка без плитки, как в макете
    write("apps", ["org.xfce.thunar", "thunar", "Thunar", "system-file-manager", "file-manager",
                   "org.gnome.Nautilus", "nemo", "pcmanfm"], folder("yellow")); count += 1
    write("apps", ["avix-trash", "user-trash-app"], tile("trash", "blue")); count += 1
    for names, spec in CATEGORIES:
        write("categories", names, tile(*spec)); count += 1
    for names, col, g in FOLDERS:
        write("places", names, folder(col, open_=True) if g == "open" else folder(col, g)); count += 1
    write("places", ["user-trash", "trashcan_empty", "gnome-stock-trash", "emptytrash"], tile("trash", "blue")); count += 1
    write("places", ["user-trash-full", "trashcan_full"], tile("trash", "sky")); count += 1

    sizes = (16, 24, 32, 48)
    ctxs = (("apps", "Applications"), ("categories", "Categories"), ("places", "Places"))
    dirs = [f"{s}x{s}/{c}" for s in sizes for c, _ in ctxs] + [f"scalable/{c}" for c, _ in ctxs]
    text = INDEX.format(dirs=",".join(dirs))
    for s in sizes:
        for c, ctx in ctxs:
            text += f"[{s}x{s}/{c}]\nSize={s}\nContext={ctx}\nType=Fixed\n\n"
    for c, ctx in ctxs:
        text += f"[scalable/{c}]\nSize=128\nMinSize=8\nMaxSize=512\nContext={ctx}\nType=Scalable\n\n"
    with open(os.path.join(DST, "index.theme"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    n = sum(len(fs) for _, _, fs in os.walk(DST)) - 1
    print(f"{count} drawings, {n} icon files -> {os.path.normpath(DST)}")


if __name__ == "__main__":
    main()
