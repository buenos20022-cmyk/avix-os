"""Бумажный листок-стикер для виджета «Заметка»: бумага четырёх видов и то, чем она прикреплена."""
import math

import cairo

SHEETS = (("curl", "Загнутый уголок"), ("lift", "Приподнятый край"), ("lines", "В линейку"), ("plain", "Простой"))
DECOR = (("", "Ничего"), ("pin", "Кнопка"), ("tape", "Скотч"), ("clip", "Скрепка"), ("binder", "Зажим"), ("pencil", "Карандаш"))
LEFT, RIGHT, BOTTOM = 10, 16, 18       # поля вокруг листа: тень и карандаш
ABOVE = {"": 8, "pin": 22, "tape": 16, "clip": 14, "binder": 42, "pencil": 8}
BAND = 30


def mix(c, to, part):
    return tuple(a + (b - a) * part for a, b in zip(c, to))


def light(c, part):
    return mix(c, (1, 1, 1), part)


def dark(c, part):
    return mix(c, (0.45, 0.30, 0), part)


def frame(w, h, decor):
    """Прямоугольник листа внутри виджета w x h."""
    top = ABOVE.get(decor, 8)
    return LEFT, top, w - LEFT - RIGHT, h - top - BOTTOM


def corner(w, h):
    return min(max(min(w, h) * 0.2, 14), 46)


def outline(cr, x, y, w, h, sheet):
    r, x1, y1 = min(11, w / 8), x + w, y + h
    cr.new_path()
    cr.arc(x + r, y + r, r, math.pi, math.pi * 1.5)
    cr.arc(x1 - r, y + r, r, -math.pi / 2, 0)
    if sheet == "curl":
        c = corner(w, h)
        cr.line_to(x1, y1 - 1.94 * c)
        cr.curve_to(x1, y1 - 1.35 * c, x1 - .05 * c, y1 - 1.15 * c, x1 - .19 * c, y1 - 1.06 * c)
        cr.curve_to(x1 - .4 * c, y1 - .94 * c, x1 - .7 * c, y1 - .97 * c, x1 - c, y1 - c)
        cr.curve_to(x1 - 1.03 * c, y1 - .6 * c, x1 - 1.15 * c, y1 - .3 * c, x1 - 1.35 * c, y1 - .16 * c)
        cr.curve_to(x1 - 1.6 * c, y1 - .02 * c, x1 - 1.85 * c, y1, x1 - 2.15 * c, y1)
    elif sheet == "lift":
        cr.line_to(x1, y + h * .55)
        cr.curve_to(x1, y + h * .8, x1 - 1, y1 - 2.4 * r, x1 - 3, y1 - 1.6 * r)
        cr.curve_to(x1 - 4, y1 - .8 * r, x1 - 5 - .4 * r, y1 - 4, x1 - 4 - 1.4 * r, y1 - 3)
        cr.curve_to(x + w * .8, y1 - 1, x + w * .7, y1, x + w * .5, y1)
    else:
        cr.arc(x1 - r, y1 - r, r, 0, math.pi / 2)
    cr.arc(x + r, y1 - r, r, math.pi / 2, math.pi)
    cr.close_path()


def shadow(cr, x, y, w, h, sheet):
    for i in range(7):
        outline(cr, x - 3 + i * .5, y + 1 + i * .4, w + 6 - i, h + 6 - i, "plain" if sheet == "curl" else sheet)
        cr.set_source_rgba(0, 0, 0, .035)
        cr.fill()
    if sheet in ("curl", "lift"):       # под поднятым углом тень гуще и шире
        c, x1, y1 = corner(w, h), x + w, y + h
        for i in range(6):
            cr.move_to(x1 - 2.4 * c, y1 - 1)
            cr.curve_to(x1 - 1.2 * c, y1 + 12 - i * 2, x1 + 9 - i * 2, y1 + 9 - i * 2, x1 + 11 - i * 2, y1 + 5 - i * 2)
            cr.curve_to(x1 + 8 - i * 2, y1 - .6 * c, x1 + 2, y1 - 1.2 * c, x1 - 1, y1 - 2.2 * c)
            cr.close_path()
            cr.set_source_rgba(0, 0, 0, .04)
            cr.fill()


def draw_sheet(cr, w, h, color, sheet, decor, band):
    """Лист бумаги без текста. Возвращает его прямоугольник."""
    x, y, pw, ph = frame(w, h, decor)
    x1, y1 = x + pw, y + ph
    shadow(cr, x, y, pw, ph, sheet)
    if sheet == "curl":         # изнанка загнутого уголка
        c = corner(pw, ph)
        cr.move_to(x1 - .19 * c, y1 - 1.06 * c)
        cr.curve_to(x1 - .4 * c, y1 - .94 * c, x1 - .7 * c, y1 - .97 * c, x1 - c, y1 - c)
        cr.curve_to(x1 - 1.03 * c, y1 - .6 * c, x1 - 1.15 * c, y1 - .3 * c, x1 - 1.35 * c, y1 - .16 * c)
        cr.curve_to(x1 - .95 * c, y1 - .36 * c, x1 - .5 * c, y1 - .7 * c, x1 - .19 * c, y1 - 1.06 * c)
        g = cairo.LinearGradient(x1 - c, y1 - c, x1 - .6 * c, y1 - .5 * c)
        g.add_color_stop_rgb(0, *light(dark(color, .12), .25))
        g.add_color_stop_rgb(.55, *dark(color, .32))
        g.add_color_stop_rgb(1, *dark(color, .16))
        cr.set_source(g)
        cr.fill()
    outline(cr, x, y, pw, ph, sheet)
    g = cairo.LinearGradient(x, y, x1, y1)
    g.add_color_stop_rgb(0, *light(color, .14))
    g.add_color_stop_rgb(.5, *color)
    g.add_color_stop_rgb(.72, *color)
    g.add_color_stop_rgb(1, *(light(color, .5) if sheet in ("curl", "lift") else color))
    cr.set_source(g)
    cr.fill_preserve()
    cr.save()
    cr.clip()
    if band:
        cr.rectangle(x, y, pw, BAND)
        cr.set_source_rgba(*dark(color, .5), .16)
        cr.fill()
    cr.restore()
    return x, y, pw, ph


def draw_decor(cr, decor, x, y, w, h):
    cr.save()
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    {"pin": pin, "tape": tape, "clip": clip, "binder": binder, "pencil": pencil}.get(decor, lambda *_a: None)(cr, x, y, w, h)
    cr.restore()


def tape(cr, x, y, w, _h):
    half = min(46, w * .3)
    cr.translate(x + w / 2, y + 2)
    cr.rotate(math.radians(-3.5))
    cr.move_to(-half, -15)
    cr.line_to(half, -15)
    for i in range(1, 11):
        cr.line_to(half - (3 if i % 2 else 0), -15 + i * 3)
    cr.line_to(-half, 15)
    for i in range(1, 11):
        cr.line_to(-half + (3 if i % 2 else 0), 15 - i * 3)
    cr.close_path()
    cr.set_source_rgba(.95, .93, .87, .82)
    cr.fill_preserve()
    cr.set_source_rgba(.55, .5, .4, .25)
    cr.set_line_width(.8)
    cr.stroke()
    for px, a in ((-.45, .35), (-.2, .25), (.3, .3)):
        cr.move_to(half * px, -14)
        cr.line_to(half * px - 7, 14)
        cr.set_source_rgba(1, 1, 1, a)
        cr.set_line_width(3)
        cr.stroke()


def pin(cr, x, y, w, _h):
    cr.translate(x + w / 2, y + 22)
    cr.save()                       # тень на бумаге
    cr.translate(9, 1)
    cr.rotate(math.radians(-12))
    cr.scale(1, .35)
    cr.arc(0, 0, 13, 0, 7)
    cr.set_source_rgba(0, 0, 0, .14)
    cr.fill()
    cr.restore()
    cr.rotate(math.radians(28))
    cr.move_to(0, 0)
    cr.line_to(0, -12)
    cr.set_source_rgb(.55, .56, .6)
    cr.set_line_width(2)
    cr.stroke()

    def oval(cy, rx, ry, c):
        cr.save()
        cr.translate(0, cy)
        cr.scale(rx, ry)
        cr.arc(0, 0, 1, 0, 7)
        cr.restore()
        cr.set_source_rgb(*c)
        cr.fill()
    body = cairo.LinearGradient(-9, 0, 9, 0)
    for at, c in ((0, (.80, .08, .08)), (.35, (1, .42, .38)), (.6, (.90, .13, .12)), (1, (.62, .03, .05))):
        body.add_color_stop_rgb(at, *c)
    oval(-13, 11, 5.5, (.66, .04, .06))
    oval(-15, 11, 5.5, (.90, .15, .14))
    cr.move_to(-6.5, -16)
    cr.curve_to(-4, -22, -4, -26, -7, -32)
    cr.line_to(7, -32)
    cr.curve_to(4, -26, 4, -22, 6.5, -16)
    cr.close_path()
    cr.set_source(body)
    cr.fill()
    oval(-32, 9, 4.6, (.72, .05, .07))
    oval(-33.5, 9, 4.6, (.95, .25, .22))
    oval(-34, 5, 2, (1, .5, .46))


def clip(cr, x, y, w, _h):
    cr.translate(x + min(44, w * .22), y + 2)
    cr.rotate(math.radians(-9))

    def wire():
        cr.new_path()
        cr.move_to(-4, 9)
        cr.line_to(-4, 34)
        cr.arc_negative(2, 34, 6, math.pi, 0)
        cr.line_to(8, -3)
        cr.arc_negative(0, -3, 8, 0, math.pi)
        cr.line_to(-8, -1)
    cr.save()
    cr.translate(1.5, 2)
    wire()
    cr.set_source_rgba(0, 0, 0, .18)
    cr.set_line_width(3)
    cr.stroke()
    cr.restore()
    for width, c in ((3, (.38, .40, .43)), (1.8, (.68, .70, .73)), (.7, (.95, .96, .98))):
        wire()
        cr.set_source_rgb(*c)
        cr.set_line_width(width)
        cr.stroke()


def binder(cr, x, y, w, _h):
    cr.translate(x + w / 2, y)
    g = cairo.LinearGradient(0, -8, 0, 24)
    for at, c in ((0, (.62, .63, .66)), (.3, (.86, .87, .89)), (.75, (.66, .67, .70)), (1, (.50, .51, .54))):
        g.add_color_stop_rgb(at, *c)
    cr.rectangle(-30, -5, 64, 32)
    cr.set_source_rgba(0, 0, 0, .13)
    cr.fill()
    cr.rectangle(-32, -8, 64, 32)
    cr.set_source(g)
    cr.fill()
    cr.rectangle(-32, 19, 64, 5)
    cr.set_source_rgba(1, 1, 1, .35)
    cr.fill()

    def wire():
        cr.new_path()
        cr.move_to(-18, 21)
        cr.curve_to(-11, 8, -10, -4, -8, -12)
        cr.curve_to(-22, -22, -14, -37, 0, -37)
        cr.curve_to(14, -37, 22, -22, 8, -12)
        cr.curve_to(10, -4, 11, 8, 18, 21)
    for width, c in ((4, (.40, .41, .44)), (2.6, (.72, .73, .76)), (1, (.97, .97, .98))):
        wire()
        cr.set_source_rgb(*c)
        cr.set_line_width(width)
        cr.stroke()


def pencil(cr, x, y, w, h):
    k = min(1, w / 190, h / 130)
    cr.translate(x + w - 62 * k, y + h - 12 * k)
    cr.scale(k, k)
    cr.rotate(math.radians(44))         # ось карандаша: от грифеля вверх

    def part(points, c):
        cr.move_to(*points[0])
        for p in points[1:]:
            cr.line_to(*p)
        cr.close_path()
        cr.set_source_rgba(*c)
        cr.fill()
    part(((4, 3), (12, -18), (12, -86), (-3, -86), (-3, -18)), (0, 0, 0, .16))
    part(((0, 0), (7, -20), (-7, -20)), (.93, .76, .58, 1))
    part(((0, 0), (2.5, -7), (-2.5, -7)), (.22, .22, .24, 1))
    part(((-7, -19), (-2.6, -21), (-2.6, -72), (-7, -72)), (1, .78, .25, 1))
    part(((-2.6, -21), (2.6, -21), (2.6, -72), (-2.6, -72)), (.98, .68, .13, 1))
    part(((2.6, -21), (7, -19), (7, -72), (2.6, -72)), (.86, .53, .06, 1))
    part(((-7, -72), (7, -72), (7, -81), (-7, -81)), (.76, .77, .80, 1))
    part(((-7, -74), (7, -74), (7, -75.5), (-7, -75.5)), (.50, .51, .55, 1))
    part(((-7, -78), (7, -78), (7, -79.5), (-7, -79.5)), (.50, .51, .55, 1))
    part(((-4, -72), (-2, -72), (-2, -81), (-4, -81)), (1, 1, 1, .6))
    cr.move_to(-7, -81)
    cr.line_to(-7, -87)
    cr.curve_to(-7, -93, 7, -93, 7, -87)
    cr.line_to(7, -81)
    cr.close_path()
    cr.set_source_rgb(.95, .50, .55)
    cr.fill()


def icon_pencil(cr, x, y, ink, alpha):
    """Значок «править», 14 x 14."""
    cr.save()
    cr.translate(x, y)
    cr.set_source_rgba(*ink, alpha)
    cr.set_line_width(1.3)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(1.5, 12.5)
    cr.line_to(2.4, 9)
    cr.line_to(9.8, 1.6)
    cr.line_to(12.4, 4.2)
    cr.line_to(5, 11.6)
    cr.close_path()
    cr.move_to(8, 3.4)
    cr.line_to(10.6, 6)
    cr.stroke()
    cr.restore()


def icon_trash(cr, x, y, ink, alpha):
    """Значок «в корзину», 14 x 14."""
    cr.save()
    cr.translate(x, y)
    cr.set_source_rgba(*ink, alpha)
    cr.set_line_width(1.3)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for line in (((1, 3.2), (13, 3.2)), ((5, 3), (5.4, 1.2), (8.6, 1.2), (9, 3)),
                 ((2.6, 3.4), (3.4, 13), (10.6, 13), (11.4, 3.4)), ((5.6, 5.8), (5.9, 10.6)), ((8.4, 5.8), (8.1, 10.6))):
        cr.move_to(*line[0])
        for p in line[1:]:
            cr.line_to(*p)
    cr.stroke()
    cr.restore()
