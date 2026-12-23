#!/usr/bin/env python3
"""Виджеты рабочего стола AVIX OS, набор по темам как в Windows 7.

Цифровые часы с календарём, стрелочные часы, календарь, погода, процессор и память, валюта,
новости, показ слайдов, головоломка, «Дней до…», заметка с напоминанием. Виджет — прозрачное окно поверх обоев, под всеми окнами.
Перетаскивается мышью, правая кнопка — меню. Приложение «Виджеты» (avix-widgets --settings)
включает их, кнопкой «+» добавляет ещё один такой же (со своими настройками) и меняет размер,
прозрачность и стеклянную подложку (0 % — рамки нет совсем).

Настройки: ~/.config/avix/widgets.json. Прежние clock.json и no-clock подхватываются один раз.
Картинка рисуется через cairo, поэтому остаётся чёткой при любом размере.
Сеть нужна только погоде (open-meteo.com), валюте (open.er-api.com) и новостям (лента RSS),
запросы идут, только когда эти виджеты включены.
"""
import calendar
import datetime
import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zoneinfo

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
              "сентября", "октября", "ноября", "декабря"]
MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август",
          "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sticker  # noqa: E402
from desktop_place import Placer  # noqa: E402
from dock_progress import DockProgress  # noqa: E402
from paste_progress import PasteProgress  # noqa: E402

CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "avix")
CONF = os.path.join(CONF_DIR, "widgets.json")
HERE = os.path.dirname(os.path.abspath(__file__))
WALLPAPERS = "/usr/share/backgrounds/avix"   # слайды: обои AVIX, если есть; иначе — папка «Изображения»
# темы картинок: папка <вид>/<имя темы> с PNG; свои у пользователя, общие в системе
THEMES = (os.path.join(GLib.get_user_data_dir(), "avix", "widget-themes"), "/usr/share/avix/widget-themes")
IMAGES = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

WHITE = (1, 1, 1)
SOFT = (0.66, 0.77, 1)
CYAN = (0.36, 0.88, 1)
NAVY = (0.04, 0.08, 0.25)
INK = (0.10, 0.12, 0.28)      # чернила на бумаге заметки

# общее для всех виджетов: место (доли свободного места экрана), размер, %, непрозрачность, %,
# стеклянная подложка, % (0 — рамки нет), закреплён ли на месте
COMMON = {"on": False, "fx": None, "fy": None, "size": 100, "alpha": 100, "glass": 45, "locked": False}
# шрифт отдельно для заголовков с крупными цифрами (head) и мелких надписей (small);
# пусто и 0 — как задумано в виджете
FONT = {"font": "", "color": "", "weight": 0, "letters": 100}
ROLES = (("head", "Заголовки"), ("small", "Мелкие надписи"))
COMMON.update({f"{role}_{k}": v for role, _n in ROLES for k, v in FONT.items()})
LOOK = ("size", "alpha", "glass") + tuple(f"{role}_{k}" for role, _n in ROLES for k in FONT)
WEIGHTS = ((0, "Как в оформлении"), (300, "Тонкий"), (400, "Обычный"), (600, "Полужирный"), (800, "Жирный"))


# ---------------------------------------------------------------- настройки
def clamp(v, lo, hi, default):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return default
    return min(max(v, lo), hi)


def kind_of(key):
    return key.split("-")[0]


def title_of(key):
    kind, _, number = key.partition("-")
    return WIDGETS[kind].title + (f" {number}" if number else "")


class Conf:
    def __init__(self):
        self.data = {}
        raw = self.read(CONF)
        fresh = not raw
        for kind in WIDGETS:
            self.data[kind] = self.checked(kind, raw.get(kind))
        for key, saved in raw.items():
            if re.fullmatch(r"[a-z]+-[1-9]\d?", key) and kind_of(key) in WIDGETS:
                self.data[key] = self.checked(kind_of(key), saved)
        if fresh:
            self.migrate()

    @staticmethod
    def checked(kind, saved):
        c = {**COMMON, **WIDGETS[kind].defaults}
        if isinstance(saved, dict):
            for k, old in c.items():
                v = saved.get(k, old)
                if k in ("fx", "fy"):
                    c[k] = clamp(v, 0.0, 1.0, None)
                elif isinstance(old, bool):
                    c[k] = v if isinstance(v, bool) else old
                elif isinstance(old, (int, float)):
                    c[k] = clamp(v, -100000, 100000, old)
                elif isinstance(v, type(old)):
                    c[k] = v
        c["size"] = clamp(c["size"], 50, 250, 100)
        c["alpha"] = clamp(c["alpha"], 20, 100, 100)
        c["glass"] = clamp(c["glass"], 0, 100, 45)
        for role, _n in ROLES:
            c[role + "_letters"] = clamp(c[role + "_letters"], 70, 200, 100)
            c[role + "_weight"] = int(clamp(c[role + "_weight"], 0, 900, 0))
            if not re.fullmatch(r"#[0-9a-f]{6}", c[role + "_color"]):
                c[role + "_color"] = ""
        return c

    def keys(self):
        """Все виджеты по порядку списка, добавленные — сразу за своим."""
        order = list(WIDGETS)
        return sorted(self.data, key=lambda k: (order.index(kind_of(k)), int(k.partition("-")[2] or 1)))

    @staticmethod
    def read(path):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def migrate(self):
        """Первый запуск: прежние часы остаются на своём месте и без подложки, как были."""
        old = self.read(os.path.join(CONF_DIR, "clock.json"))
        c = self.data["clock"]
        c["on"] = not os.path.exists(os.path.join(CONF_DIR, "no-clock"))
        c["fx"] = clamp(old.get("fx"), 0.0, 1.0, None)
        c["fy"] = clamp(old.get("fy"), 0.0, 1.0, None)
        c["locked"] = old.get("locked") is True
        c["month"] = old.get("calendar") is not False
        self.save()

    def save(self):
        try:
            os.makedirs(CONF_DIR, exist_ok=True)
            tmp = CONF + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, CONF)
        except OSError as e:
            print("avix-widgets: настройки не сохранились:", e, file=sys.stderr)


# ---------------------------------------------------------------- сеть
def fetch(url, done):
    """Скачать в фоне (не больше 3 МБ) и вернуть в главный поток: done(байты или None)."""
    def work():
        data = None
        try:
            if urllib.parse.urlsplit(url).scheme in ("http", "https"):
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = r.read(3_000_001)
                if len(data) > 3_000_000:
                    data = None
        except Exception:      # нет сети, неверный адрес, обрыв: виджет попробует позже
            data = None
        GLib.idle_add(lambda: done(data) and False)
    threading.Thread(target=work, daemon=True).start()


def fetch_json(url, done):
    def parse(data):
        try:
            done(json.loads(data) if data else None)
        except ValueError:
            done(None)
    fetch(url, parse)


# ---------------------------------------------------------------- рисование
def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, math.pi * 1.5)
    cr.close_path()


STYLE = {}      # настройки шрифта виджета, который сейчас рисуется


def rgb(s):
    return tuple(int(s[i:i + 2], 16) / 255 for i in (1, 3, 5))


def text(cr, s, x, y, size, color=WHITE, align="left", weight=400, width=None, lines=1, shadow=True, role=None,
         room=None, tall=None, middle=False):
    """Надпись: x — левый край, середина или правый край (align), y — верх (middle — середина). Возвращает высоту.

    room, tall — предел ширины и высоты: не помещается — буквы мельче, а не виджет больше.

    role: head — заголовок, small — мелкая надпись (само решается по размеру), icon — смайлик,
    его настройки шрифта не касаются."""
    role = role or ("head" if size >= 18 or weight >= 700 else "small")
    get = (lambda k: STYLE.get(f"{role}_{k}") or FONT[k]) if role != "icon" else FONT.get
    family, own, alpha = get("font") or "Noto Sans", get("color"), 1
    weight = get("weight") or weight
    size *= get("letters") / 100
    dark = False
    if own and color in (WHITE, SOFT, INK):
        alpha = 0.8 if color == SOFT else 1
        color = rgb(own)
        dark = 0.3 * color[0] + 0.59 * color[1] + 0.11 * color[2] < 0.4
    lay = PangoCairo.create_layout(cr)
    font = Pango.FontDescription()
    font.set_family(family)
    font.set_absolute_size(size * Pango.SCALE)
    font.set_weight(weight)
    lay.set_font_description(font)
    lay.set_text(s, -1)
    if width:
        lay.set_width(int(width * Pango.SCALE))
        lay.set_ellipsize(Pango.EllipsizeMode.END)
        lay.set_wrap(Pango.WrapMode.WORD_CHAR)
        lay.set_height(-lines)
        lay.set_alignment({"left": Pango.Alignment.LEFT, "center": Pango.Alignment.CENTER,
                           "right": Pango.Alignment.RIGHT}[align])
    w, h = lay.get_pixel_size()
    while size > 6 and (room and w > room or tall and h > tall):
        size = max(6, min(size * 0.97, size * room / w if room and w > room else size))
        font.set_absolute_size(size * Pango.SCALE)
        lay.set_font_description(font)
        w, h = lay.get_pixel_size()
    if middle:
        y -= h / 2
    box = width or w
    left = x - {"left": 0, "center": box / 2, "right": box}[align]
    if shadow:
        for dx, dy, a in ((0, 1, 0.55), (0, 2, 0.25), (1, 1, 0.25), (-1, 1, 0.25)):
            cr.set_source_rgba(*(WHITE if dark else NAVY), a)     # тёмным буквам — светлый ореол
            cr.move_to(left + dx, y + dy)
            PangoCairo.show_layout(cr, lay)
    cr.set_source_rgba(*color, alpha)
    cr.move_to(left, y)
    PangoCairo.show_layout(cr, lay)
    return h


def even(cr, words, size, room, role="small", weight=400):
    """Размер, при котором в room помещается самое длинное из слов: в одном ряду буквы одинаковые."""
    lay = PangoCairo.create_layout(cr)
    font = Pango.FontDescription()
    font.set_family(STYLE.get(role + "_font") or "Noto Sans")
    font.set_weight(STYLE.get(role + "_weight") or weight)
    font.set_absolute_size(size * STYLE.get(role + "_letters", 100) / 100 * Pango.SCALE)
    lay.set_font_description(font)
    widest = 1
    for s in words:
        lay.set_text(s, -1)
        widest = max(widest, lay.get_pixel_size()[0])
    return size * min(1, room / widest)


def draw_month(cr, x, w, rows, year, month, today):
    """Сетка месяца: дни недели, выходные, кружок на сегодня. rows — середины семи строк."""
    step, pitch = w / 7, rows[1] - rows[0]
    names, numbers = even(cr, SHORT, 12, step - 7), even(cr, ["28"], 13, step - 9, weight=700)
    for i, name in enumerate(SHORT):
        text(cr, name, x + step * (i + 0.5), rows[0], names, SOFT, "center", middle=True, role="small")
    for r, week in enumerate(calendar.Calendar(0).monthdayscalendar(year, month)):
        for i, d in enumerate(week):
            if not d:
                continue
            cx, cy = x + step * (i + 0.5), rows[r + 1]
            if (year, month, d) == (today.year, today.month, today.day):
                high = min(max(24, 18 * STYLE.get("small_letters", 100) / 100 + 4), max(pitch, 16))
                wide = min(step, high * 1.25)
                rounded(cr, cx - wide / 2, cy - high / 2, wide, high, high / 2)
                cr.set_source_rgba(*CYAN, 1)
                cr.fill()
                text(cr, str(d), cx, cy, numbers, NAVY, "center", 700, shadow=False, role="small", middle=True)
            else:
                text(cr, str(d), cx, cy, numbers, SOFT if i >= 5 else WHITE, "center", middle=True, role="small")


def load_picture(path, w, h):
    """Картинка, заполняющая w x h без искажений (лишнее обрезано), или None."""
    try:
        _f, iw, ih = GdkPixbuf.Pixbuf.get_file_info(path)
        if not iw or not ih or iw * ih > 120_000_000:
            return None
        k = max(w / iw, h / ih)
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, max(w, math.ceil(iw * k)),
                                                     max(h, math.ceil(ih * k)), False)
        return pb.new_subpixbuf((pb.get_width() - w) // 2, (pb.get_height() - h) // 2, w, h)
    except GLib.Error:
        return None


def pictures(folder):
    try:
        with os.scandir(folder) as it:
            return sorted(e.path for e in it if e.name.lower().endswith(IMAGES) and e.is_file())
    except OSError:
        return []


# ---------------------------------------------------------------- темы картинок
def themes(kind):
    """Темы вида weather или digits: {имя: папка}. Своя тема важнее общей с тем же именем."""
    found = {}
    for root in reversed(THEMES):
        try:
            with os.scandir(os.path.join(root, kind)) as it:
                found.update({e.name: e.path for e in it if e.is_dir() and not e.name.startswith(".")})
        except OSError:
            pass
    return dict(sorted(found.items()))


def theme_file(kind, theme, names):
    """Первая картинка темы из списка имён или None: тогда рисуется обычный вид."""
    if not theme or "/" in theme or theme.startswith("."):
        return None
    for root in THEMES:
        folder = os.path.join(root, kind, theme)
        if os.path.isdir(folder):
            return next((p for p in (os.path.join(folder, n + ".png") for n in names) if os.path.isfile(p)), None)
    return None


PICTURES = {}       # (файл, время правки, высота в точках экрана): готовая картинка


def picture(path, high):
    """Картинка высотой high точек экрана или None, если файл не читается."""
    try:
        key = (path, os.stat(path).st_mtime_ns, high)
        if key not in PICTURES:
            _f, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
            if not w or not h or w * h > 40_000_000:
                return None
            if len(PICTURES) > 120:
                PICTURES.clear()
            PICTURES[key] = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, -1, high, True)
        return PICTURES[key]
    except (OSError, GLib.Error):
        return None


def put_picture(cr, path, x, y, high):
    """Нарисовать картинку серединой в точке x, y. Точки ложатся в точки экрана, поэтому она чёткая."""
    k = cr.get_matrix().xx
    pb = picture(path, max(1, round(high * k)))
    if not pb:
        return False
    cr.save()
    dx, dy = cr.user_to_device(x, y)
    cr.identity_matrix()
    Gdk.cairo_set_source_pixbuf(cr, pb, round(dx - pb.get_width() / 2), round(dy - pb.get_height() / 2))
    cr.paint()
    cr.restore()
    return True


def tint(path, part):
    """Средний цвет верхней (0) или нижней (1) половины картинки, чтобы двоеточие было того же металла."""
    pb = picture(path, 64)
    data, n, line, w, h = pb.get_pixels(), pb.get_n_channels(), pb.get_rowstride(), pb.get_width(), pb.get_height()
    if n < 4:
        return WHITE
    total = [0, 0, 0, 0]
    for y in range(h // 2 * part, h // 2 * (part + 1)):
        for x in range(w):
            p = data[y * line + x * 4:y * line + x * 4 + 4]
            if p[3] > 200 and sum(p[:3]) > 240:         # тень вокруг цифры не в счёт
                total = [a + b for a, b in zip(total, (*p[:3], 1))]
    return tuple(c / total[3] / 255 for c in total[:3]) if total[3] else WHITE


def draw_digits(cr, theme, s, x, y, high, room):
    """Время картинками темы, серединой в x, y. False — темы нет или она неполная."""
    files = {c: theme_file("digits", theme, ("colon",) if c == ":" else (c,)) for c in "0123456789:"}
    if not all(files[c] for c in "0123456789"):
        return False
    first = picture(files["0"], 200)
    if not first:
        return False
    ratio = first.get_width() / 200
    count = len(s.replace(":", ""))
    colon = files[":"] and picture(files[":"], 200)
    gap = max(0.22, colon.get_width() / 200 if colon else 0)       # ширина двоеточия в долях высоты
    high = min(high, room / (count * ratio + gap))
    cell, left = high * ratio, x - high * (count * ratio + gap) / 2
    for c in s:
        wide = high * gap if c == ":" else cell
        if files[c]:
            put_picture(cr, files[c], left + wide / 2, y, high)
        else:
            for part, dy in ((0, -0.13), (1, 0.13)):
                for color, down, alpha in ((NAVY, 0.012, 0.5), (tint(files["1"], part), 0, 1)):
                    cr.arc(left + wide / 2, y + high * (dy + down), high * 0.032, 0, math.tau)
                    cr.set_source_rgba(*color, alpha)
                    cr.fill()
        left += wide
    return True


# ---------------------------------------------------------------- основа виджета
class Widget(Gtk.Window):
    title = note = ""
    W, H = 200, 200
    place0 = (0.5, 0.1)     # место по умолчанию
    defaults = {}
    period = 5              # как часто вызывать update(), секунд
    letters = True          # есть надписи: показывать настройки шрифта
    own = {}                # что у добавленного «+» виджета начинается с чистого листа

    def __init__(self, app, key):
        super().__init__(title=f"avix-{key}")
        self.app = app
        self.key = key
        self.conf = app.conf.data[key]
        self.hits = []
        self.alive = True
        self.press = None
        self.grip = None        # тянут за угол: мышь, размеры в начале, сдвинули ли
        self.hover = self.at_corner = False
        self.user_moved = False
        self.save_id = self.place_id = 0
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_below(True)
        self.set_accept_focus(False)
        # не UTILITY: такие окна xfwm4 поднимает над окном «Виджеты» той же программы
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        self.stick()
        screen = self.get_screen()
        self.composited = bool(screen.get_rgba_visual()) and screen.is_composited()
        if screen.get_rgba_visual():
            self.set_visual(screen.get_rgba_visual())
        self.set_app_paintable(True)
        self.area = Gtk.DrawingArea()
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK
                             | Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.area.connect("enter-notify-event", self.on_hover, True)
        self.area.connect("leave-notify-event", self.on_hover, False)
        self.area.connect("draw", self.on_draw)
        self.area.connect("button-press-event", self.on_press)
        self.area.connect("button-release-event", self.on_release)
        self.area.connect("motion-notify-event", self.on_motion)
        self.add(self.area)
        self.connect("destroy", self.on_destroy)
        self.handlers = [screen.connect(s, self.on_screen) for s in
                         ("size-changed", "monitors-changed", "composited-changed")]
        self.start()
        self.apply()
        self.show_all()
        self.place()
        GLib.timeout_add(1000, self.place)      # панель и док могли занять место позже
        self.timer = 0
        self.tick()

    # переопределяют виджеты
    def start(self):
        pass

    def update(self):
        """Обновить данные. True — перерисовать."""
        return False

    def draw(self, cr):
        raise NotImplementedError

    def options(self, _win):
        """Свои настройки для окна «Виджеты»: список (подпись, элемент)."""
        return []

    def menu_items(self):
        return []

    def changed(self):
        """Своя настройка изменилась."""
        self.app.conf.save()
        self.apply()
        self.place()

    # --- жизнь окна
    def tick(self):
        if not self.alive:
            return False
        if self.update():
            self.area.queue_draw()
        self.timer = GLib.timeout_add(int(self.period * 1000), self.tick)
        return False

    def on_destroy(self, *_a):
        self.alive = False
        for attr in ("timer", "save_id", "place_id"):
            if getattr(self, attr, 0):
                GLib.source_remove(getattr(self, attr))
                setattr(self, attr, 0)
        for h in self.handlers:
            self.get_screen().disconnect(h)
        self.handlers = []

    @property
    def k(self):
        return self.conf["size"] / 100

    @property
    def ss(self):
        """Размер букв мелких надписей, 1 — обычный."""
        return STYLE.get("small_letters", 100) / 100

    def use_fonts(self, part=1):
        """Настройки шрифта. part — какая доля заказанного увеличения букв помещается в виджет."""
        STYLE.clear()
        if self.letters:
            STYLE.update(self.conf)
            for role, _n in ROLES:
                v = self.conf[role + "_letters"]
                STYLE[role + "_letters"] = 100 + (v - 100) * part if v > 100 else v

    def rows(self, spec, bottom=None):
        """Середины строк. spec — (верх строки при обычных буквах, размер, head/small или None, высота в долях).

        Виджет от размера букв не меняется: крупным буквам отдаются промежутки между строками, все
        поровну, а когда их не осталось, буквы дальше не растут."""
        bottom = bottom or self.H
        usual = [size * tight for _y, size, _r, tight in spec]
        mid = [y + size * 0.68 for y, size, _r, _t in spec]
        gaps = [mid[0] - usual[0] / 2] + [
            mid[i + 1] - mid[i] - (usual[i] + usual[i + 1]) / 2 for i in range(len(spec) - 1)]
        gaps = [max(g, 0) for g in gaps]
        last = max(bottom - mid[-1] - usual[-1] / 2, 0)
        for part in range(20, -1, -1):
            self.use_fonts(part / 20)
            high = [u * (STYLE.get(r + "_letters", 100) / 100 if r else 1) for u, (_y, _s, r, _t) in zip(usual, spec)]
            if sum(high) <= bottom - 4:
                break
        left = max(bottom - sum(high), 0) / max(sum(gaps) + last, 1)
        res, y = [], 0
        for g, h in zip(gaps, high):
            y += g * left
            res.append(y + h / 2)
            y += h
        return res

    def fit(self):
        """Размер, зависящий от настроек виджета."""

    def apply(self):
        if not self.alive:
            return
        self.use_fonts()
        self.fit()
        self.area.set_size_request(round(self.W * self.k), round(self.H * self.k))
        self.resize(1, 1)
        self.area.queue_draw()

    def redraw(self):
        if self.alive:
            self.area.queue_draw()

    def on_draw(self, _w, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        # без композитора (облегчённый режим) прозрачности нет: вместо чёрного — тёмно-синий
        cr.set_source_rgba(*NAVY, 0 if self.composited else 1)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.scale(self.k, self.k)
        self.hits = []
        self.use_fonts()
        cr.push_group()
        self.glass(cr)
        cr.save()
        self.draw(cr)
        cr.restore()
        cr.pop_group_to_source()
        cr.paint_with_alpha(self.conf["alpha"] / 100)
        if self.grip or self.hover and not self.conf["locked"]:
            self.draw_grip(cr)
        return True

    def draw_grip(self, cr):
        """Под мышью видно границы виджета и угол, за который его растягивают."""
        u = 1 / self.k
        for color, width in ((NAVY, 3 * u), (WHITE, 1.2 * u)):
            cr.set_source_rgba(*color, 0.35 if color == NAVY else 0.75)
            cr.set_line_width(width)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            rounded(cr, 2 * u, 2 * u, self.W - 4 * u, self.H - 4 * u, 14 * u)
            cr.stroke()
            for n in (7, 12, 17):
                cr.move_to(self.W - n * u, self.H - 5 * u)
                cr.line_to(self.W - 5 * u, self.H - n * u)
            cr.stroke()

    def glass(self, cr):
        g = self.conf["glass"] / 100
        if g <= 0:
            return
        rounded(cr, 1, 1, self.W - 2, self.H - 2, 18)
        cr.set_source_rgba(0.05, 0.08, 0.22, 0.85 * g)
        cr.fill_preserve()
        shine = cairo.LinearGradient(0, 0, 0, self.H)
        shine.add_color_stop_rgba(0, 1, 1, 1, 0.26 * g)
        shine.add_color_stop_rgba(0.45, 1, 1, 1, 0.05 * g)
        shine.add_color_stop_rgba(1, 1, 1, 1, 0.10 * g)
        cr.set_source(shine)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.45 * g)
        cr.set_line_width(1.2)
        cr.stroke()

    def hit(self, x, y, w, h, action):
        self.hits.append((x, y, w, h, action))

    # --- место на экране
    def workarea(self):
        d = Gdk.Display.get_default()
        return (d.get_primary_monitor() or d.get_monitor(0)).get_workarea()

    def stage(self):
        """Поле для виджетов: под верхней панелью и до низа экрана. Док не вычитается: при подключении
        по RDP он то занимает место, то нет, и виджеты съезжали бы вверх вместе с рабочей областью."""
        d = Gdk.Display.get_default()
        full = (d.get_primary_monitor() or d.get_monitor(0)).get_geometry()
        a = self.workarea()
        a.height = full.y + full.height - a.y
        return a

    def free_space(self):
        a = self.stage()
        return a, max(1, a.width - round(self.W * self.k)), max(1, a.height - round(self.H * self.k))

    def place(self):
        self.place_id = 0
        if self.alive and not self.user_moved:
            a, fw, fh = self.free_space()
            fx, fy = self.conf["fx"], self.conf["fy"]
            if fx is None or fy is None:
                fx, fy = self.conf["fx"], self.conf["fy"] = self.free_spot(a, fw, fh)
                self.app.conf.save()
            self.move(a.x + round(fx * fw), a.y + round(fy * fh))
        return False

    def rect(self, spot=None):
        a, fw, fh = self.free_space()
        fx, fy = spot or (self.conf["fx"] or 0, self.conf["fy"] or 0)
        return a.x + fx * fw, a.y + fy * fh, self.W * self.k, self.H * self.k

    def free_spot(self, _a, fw, fh):
        """Место по умолчанию, а если там уже стоит другой виджет — ближайшее свободное справа налево."""
        others = [w.rect() for w in self.app.shown.values() if w is not self and w.conf["fx"] is not None]

        def free(spot):
            x, y, w, h = self.rect(spot)
            return all(x + w <= ox or ox + ow <= x or y + h <= oy or oy + oh <= y for ox, oy, ow, oh in others)
        if free(self.place0):
            return self.place0
        for x in range(fw - 8, 0, -20):
            for y in range(8, fh, 20):
                spot = (round(x / fw, 4), round(y / fh, 4))
                if free(spot):
                    return spot
        # свободного места нет: сдвинуть, чтобы виджет не лёг точно поверх такого же
        shift = 0.04 * (len(others) % 8)
        return tuple(round(p + shift if p < 0.5 else p - shift, 4) for p in self.place0)

    def on_screen(self, screen, *_a):
        self.composited = bool(screen.get_rgba_visual()) and screen.is_composited()
        if self.place_id:
            GLib.source_remove(self.place_id)
        self.place_id = GLib.timeout_add(700, self.place)
        self.area.queue_draw()

    def dropped(self):
        """Место запоминается, когда человек отпустил виджет, а не когда окно сдвинула смена разрешения."""
        root = self.get_screen().get_root_window()
        pointer = self.get_display().get_default_seat().get_pointer()
        if root.get_device_position(pointer)[3] & Gdk.ModifierType.BUTTON1_MASK:
            return True
        self.remember()
        return False

    def remember(self):
        self.save_id = 0
        self.user_moved = False
        a, fw, fh = self.free_space()
        x, y = self.get_position()
        self.conf["fx"] = round(min(max((x - a.x) / fw, 0.0), 1.0), 4)
        self.conf["fy"] = round(min(max((y - a.y) / fh, 0.0), 1.0), 4)
        self.app.conf.save()
        return False

    # --- мышь
    corner = 26         # угол, за который растягивают, точек экрана

    def in_corner(self, e):
        return not self.conf["locked"] and e.x > self.W * self.k - self.corner and e.y > self.H * self.k - self.corner

    def on_hover(self, _w, _e, inside):
        self.hover = inside
        self.redraw()
        return False

    def stretch(self, dx, dy, start):
        """Потянули за угол на dx, dy точек экрана: весь виджет крупнее или мельче."""
        w, h = start["W"] * start["size"] / 100, start["H"] * start["size"] / 100
        grow = max((w + dx) / w, (h + dy) / h) if dx + dy > 0 else (2 + dx / w + dy / h) / 2
        self.conf["size"] = round(clamp(start["size"] * grow, 50, 250, 100))

    def on_press(self, _w, e):
        if e.type != Gdk.EventType.BUTTON_PRESS:
            return True
        if e.button == 1:
            self.press = (e.x, e.y)
            if self.in_corner(e):
                self.grip = [e.x_root, e.y_root, {**self.conf, "W": self.W, "H": self.H}, False]
        elif e.button == 3:
            self.menu = self.build_menu()       # ссылка нужна, иначе меню исчезнет
            self.menu.popup_at_pointer(e)
        return True

    def on_motion(self, area, e):
        if self.grip:
            x, y, start, moved = self.grip
            dx, dy = e.x_root - x, e.y_root - y
            if moved or math.hypot(dx, dy) > 4:
                self.grip[3], self.press = True, None
                self.stretch(dx, dy, start)
                self.apply()
            return True
        near = self.in_corner(e)
        if near != self.at_corner:
            self.at_corner = near
            area.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "nwse-resize") if near else None)
        if self.press and not self.conf["locked"] and \
                math.hypot(e.x - self.press[0], e.y - self.press[1]) > 6:
            self.press = None
            self.user_moved = True
            self.begin_move_drag(1, int(e.x_root), int(e.y_root), e.time)
            if self.save_id:
                GLib.source_remove(self.save_id)
            self.save_id = GLib.timeout_add(300, self.dropped)
        return True

    def on_release(self, _w, e):
        if e.button == 1 and self.grip:
            moved, self.grip = self.grip[3], None
            if moved:
                self.stretched()
                return True
        if e.button == 1 and self.press:
            self.press = None
            x, y = e.x / self.k, e.y / self.k
            for hx, hy, hw, hh, action in reversed(self.hits):
                if hx <= x <= hx + hw and hy <= y <= hy + hh:
                    action()
                    break
        return True

    def stretched(self):
        """Отпустили: левый верхний угол остался на месте, а доли экрана теперь другие."""
        self.remember()
        self.redraw()
        if self.app.settings:
            self.app.settings.refresh()

    def build_menu(self):
        m = Gtk.Menu()

        def item(name, action):
            i = Gtk.MenuItem(label=name)
            i.connect("activate", lambda _i: action())
            m.append(i)
        for name, action in self.menu_items():
            item(name, action)
        if self.menu_items():
            m.append(Gtk.SeparatorMenuItem())
        lock = Gtk.CheckMenuItem(label="Закрепить на месте")
        lock.set_active(self.conf["locked"])
        lock.connect("toggled", self.on_lock)
        m.append(lock)
        item("Вернуть на место по умолчанию", self.reset_place)
        m.append(Gtk.SeparatorMenuItem())
        item("Размер, прозрачность, рамка…", lambda: self.app.open_settings(self.key))
        item("Добавить ещё такой же", lambda: self.app.add(self.kind))
        item("Все виджеты…", lambda: self.app.open_settings())
        item("Убрать с рабочего стола", lambda: self.app.switch(self.key, False))
        m.show_all()
        return m

    def on_lock(self, i):
        self.conf["locked"] = i.get_active()
        self.app.conf.save()

    def reset_place(self):
        self.conf["fx"] = self.conf["fy"] = None
        self.app.conf.save()
        self.place()


def option_switch(w, key):
    s = Gtk.Switch(active=w.conf[key], halign=Gtk.Align.START)

    def flip(sw, _p):
        w.conf[key] = sw.get_active()
        w.changed()
    s.connect("notify::active", flip)
    return s


def option_combo(w, key, choices):
    c = Gtk.ComboBoxText()
    for value, name in choices:
        c.append(str(value), name)
    c.set_active_id(str(w.conf[key]))

    def pick(box):
        for value, _n in choices:
            if str(value) == box.get_active_id():
                w.conf[key] = value
                w.changed()
    c.connect("changed", pick)
    return c


def option_theme(w, kind, usual):
    """Выбор темы картинок и кнопка, открывающая папку, куда кладут новые."""
    names = list(themes(kind))
    if w.conf["theme"] and w.conf["theme"] not in names:
        names.append(w.conf["theme"])
    box = Gtk.Box(spacing=6)
    box.pack_start(option_combo(w, "theme", [("", usual)] + [(n, n) for n in names]), True, True, 0)
    folder = Gtk.Button.new_from_icon_name("folder-open", Gtk.IconSize.BUTTON)
    folder.set_tooltip_text("Папка с темами: каждая тема — своя папка с картинками PNG")

    def show(_b):
        path = os.path.join(THEMES[0], kind)
        try:
            os.makedirs(path, exist_ok=True)
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path), None)
        except (OSError, GLib.Error) as e:
            print("avix-widgets: папка с темами не открылась:", e, file=sys.stderr)
    folder.connect("clicked", show)
    box.pack_start(folder, False, False, 0)
    return box


def zone_now(tz):
    """Время в часовом поясе tz (например America/Argentina/Buenos_Aires); пусто — время этого компьютера."""
    if tz:
        try:
            return datetime.datetime.now(zoneinfo.ZoneInfo(tz))
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.datetime.now()


def place_name(p):
    return ", ".join(x for x in (p["name"], p.get("admin1"), p.get("country")) if x)


def place_search(win, current, note, choose, need=()):
    """Поиск города (Open-Meteo, по-русски): строка, кнопка, список найденного и подсказка.
    choose(p) получает выбранное место; need — какие ещё поля нужны в ответе (например timezone)."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    entry = Gtk.SearchEntry(text=current, placeholder_text="Начните вводить город")
    button = Gtk.Button(label="Найти")
    row = Gtk.Box(spacing=6)
    row.pack_start(entry, True, True, 0)
    row.pack_start(button, False, False, 0)
    found = Gtk.ListBox(activate_on_single_click=True, no_show_all=True)
    found.set_selection_mode(Gtk.SelectionMode.NONE)
    info = Gtk.Label(xalign=0, label=note)
    info.get_style_context().add_class("dim-label")
    info.set_ellipsize(Pango.EllipsizeMode.END)     # длинные названия не растягивают окно
    info.set_max_width_chars(24)
    asked = [0]
    shown = [current]       # название в строке; его повторно не ищем
    keys = {"name", "latitude", "longitude", *need}

    def picked(_l, r):
        choose(r.place)
        shown[0] = r.place["name"]
        entry.set_text(r.place["name"])
        info.set_text("Выбрано: " + place_name(r.place))
        found.hide()

    def got(d, number):
        if win.gone or number != asked[0]:      # окно закрыли или уже ищут другое
            return
        for r in found.get_children():
            r.destroy()
        places = [p for p in (d or {}).get("results", []) if keys <= p.keys()]
        for p in places:
            name = Gtk.Label(label=place_name(p), xalign=0, margin=6, tooltip_text=place_name(p))
            name.set_ellipsize(Pango.EllipsizeMode.END)
            name.set_max_width_chars(24)
            r = Gtk.ListBoxRow()
            r.place = p
            r.add(name)
            r.show_all()
            found.add(r)
        found.set_visible(bool(places))
        info.set_text("Выберите город из списка" if places else
                      "Город не найден" if d is not None else "Нет связи с интернетом")

    def search(*_a):
        name = entry.get_text().strip()
        asked[0] += 1
        if len(name) < 2 or name == shown[0]:
            found.hide()
            return
        number = asked[0]
        info.set_text("Ищу…")
        fetch_json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": name, "count": 6, "language": "ru"}), lambda d: got(d, number))
    entry.connect("search-changed", search)     # с небольшой паузой после последней буквы
    entry.connect("activate", search)
    button.connect("clicked", search)
    found.connect("row-activated", picked)
    for x in (row, found, info):
        box.pack_start(x, False, False, 0)
    return box


def option_zone(w, win):
    """Часовой пояс часов: город из поиска или время этого компьютера."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

    def choose(p):
        w.conf.update(tz=p["timezone"], place=p["name"])
        w.changed()
        local.set_sensitive(True)
    note = "Сейчас: " + (w.conf["place"] or w.conf["tz"]) if w.conf["tz"] else "Сейчас время этого компьютера"
    search = place_search(win, w.conf["place"], note, choose, need=("timezone",))
    local = Gtk.Button(label="Время этого компьютера", halign=Gtk.Align.START, sensitive=bool(w.conf["tz"]))

    def reset(_b):
        w.conf.update(tz="", place="")
        w.changed()
        local.set_sensitive(False)
        search.get_children()[2].set_text("Время этого компьютера")
    local.connect("clicked", reset)
    box.pack_start(search, False, False, 0)
    box.pack_start(local, False, False, 0)
    return box


def zone_menu(w):
    """Пункты контекстного меню часов: выбрать город и, если он выбран, вернуть время этого компьютера."""
    def local():
        w.conf.update(tz="", place="")
        w.changed()
    return [("Выбрать город…", lambda: w.app.open_settings(w.key))] + \
        ([("Время этого компьютера", local)] if w.conf["tz"] else [])


# ---------------------------------------------------------------- виджеты
class Clock(Widget):
    kind, title, note = "clock", "Часы и календарь", "Крупное время, дата и месяц"
    W, H = 290, 336
    place0 = (0.16, 0.07)
    defaults = {"on": True, "glass": 0, "month": True, "tz": "", "place": "", "theme": ""}

    def start(self):
        self.seen = None

    def fit(self):
        self.H = (336 if self.conf["month"] else 144) + (24 if self.conf["tz"] else 0)

    def update(self):
        key = zone_now(self.conf["tz"]).strftime("%Y%m%d%H%M")
        was, self.seen = self.seen, key
        return was != key

    def changed(self):
        self.seen = None
        super().changed()

    def draw(self, cr):
        now = zone_now(self.conf["tz"])
        mid, room = self.W / 2, self.W - 12
        top = 24 if self.conf["tz"] else 0
        spec = [(4, 14, "small", 1.08)] if top else []        # город над временем
        spec += [(-2 + top, 72, "head", 0.8), (98 + top, 19, "head", 1.08)]
        if self.conf["month"]:
            spec += [(134 + top, 15, "head", 1.08), (160 + top, 12, "small", 1.08)] + \
                [(182 + top + 26 * r, 13, "small", 1.08) for r in range(6)]
        y = self.rows(spec)
        if top:
            text(cr, self.conf["place"] or self.conf["tz"], mid, y[0], 14, SOFT, "center", room=room, middle=True)
            y = y[1:]
        clock, high = now.strftime("%H:%M"), 76 * STYLE.get("head_letters", 100) / 100
        if not draw_digits(cr, self.conf["theme"], clock, mid, y[0], high, room):
            text(cr, clock, mid, y[0], 72, align="center", weight=300, room=room, middle=True)
        text(cr, f"{DAYS[now.weekday()]}, {now.day} {MONTHS_GEN[now.month - 1]}", mid, y[1], 19, align="center",
             room=room, middle=True)
        if self.conf["month"]:
            text(cr, f"{MONTHS[now.month - 1]} {now.year}", mid, y[2], 15, align="center", weight=700, room=room, middle=True)
            draw_month(cr, 28, self.W - 56, y[3:], now.year, now.month, now)

    def menu_items(self):
        return zone_menu(self)

    def options(self, win):
        return [("Город", option_zone(self, win)), ("Цифры", option_theme(self, "digits", "Обычные")),
                ("Показывать календарь", option_switch(self, "month"))]


class Analog(Widget):
    kind, title, note = "analog", "Стрелочные часы", "Круглый циферблат"
    W = H = 180
    place0 = (0.5, 0.02)
    letters = False
    defaults = {"seconds": True, "glass": 0, "tz": "", "place": ""}

    def start(self):
        self.seen = None

    def changed(self):
        self.seen = None
        super().changed()

    def update(self):
        self.period = 1 if self.conf["seconds"] else 5
        key = zone_now(self.conf["tz"]).strftime("%H%M%S" if self.conf["seconds"] else "%H%M")
        was, self.seen = self.seen, key
        return was != key

    def draw(self, cr):
        now = zone_now(self.conf["tz"])
        cr.translate(90, 90)
        face = cairo.RadialGradient(-20, -30, 8, 0, 0, 80)
        face.add_color_stop_rgba(0, 1, 1, 1, 0.97)
        face.add_color_stop_rgba(1, 0.80, 0.87, 1, 0.95)
        cr.arc(0, 0, 78, 0, 2 * math.pi)
        cr.set_source(face)
        cr.fill_preserve()
        cr.set_source_rgb(0.16, 0.25, 0.60)
        cr.set_line_width(4)
        cr.stroke()
        for i in range(60):
            a = i * math.pi / 30
            big = i % 5 == 0
            cr.set_line_width(2 if big else 0.8)
            cr.move_to(math.sin(a) * (67 if big else 71), -math.cos(a) * (67 if big else 71))
            cr.line_to(math.sin(a) * 74, -math.cos(a) * 74)
            cr.stroke()
        for h in range(1, 13):
            a = h * math.pi / 6
            text(cr, str(h), math.sin(a) * 56, -math.cos(a) * 56 - 10, 14, NAVY, "center", 600, shadow=False)
        if self.conf["tz"]:                  # чей это час: город на циферблате под центром
            text(cr, self.conf["place"] or self.conf["tz"], 0, 15, 11, NAVY, "center", 600, width=76, shadow=False)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        def hand(a, length, width, color):
            cr.set_source_rgb(*color)
            cr.set_line_width(width)
            cr.move_to(-math.sin(a) * 10, math.cos(a) * 10)
            cr.line_to(math.sin(a) * length, -math.cos(a) * length)
            cr.stroke()
        hand((now.hour % 12 + now.minute / 60) * math.pi / 6, 38, 5, NAVY)
        hand(now.minute * math.pi / 30, 58, 3.5, NAVY)
        if self.conf["seconds"]:
            hand(now.second * math.pi / 30, 64, 1.5, (0.90, 0.20, 0.45))
        cr.arc(0, 0, 4.5, 0, 2 * math.pi)
        cr.set_source_rgb(0.90, 0.20, 0.45)
        cr.fill()

    def menu_items(self):
        return zone_menu(self)

    def options(self, win):
        return [("Город", option_zone(self, win)), ("Секундная стрелка", option_switch(self, "seconds"))]


class Month(Widget):
    kind, title, note = "month", "Календарь", "Любой месяц, листается стрелками"
    W, H = 250, 232
    place0 = (0.99, 0.44)

    def start(self):
        self.shift = 0
        self.day = None

    def update(self):
        was, self.day = self.day, datetime.date.today()
        return was != self.day

    def turn(self, n):
        self.shift = 0 if n == 0 else max(-1200, min(1200, self.shift + n))
        self.redraw()

    def draw(self, cr):
        today = datetime.date.today()
        n = today.year * 12 + today.month - 1 + self.shift
        year, month = n // 12, n % 12 + 1
        y = self.rows([(11, 15, "head", 1.08), (44, 12, "small", 1.08)] + [(66 + 26 * r, 13, "small", 1.08) for r in range(6)])
        for s, x, step in (("‹", 24, -1), ("›", self.W - 24, 1)):
            text(cr, s, x, y[0] - 2, 24, align="center", role="icon", middle=True)
            self.hit(x - 18, 2, 36, 36, lambda d=step: self.turn(d))
        text(cr, f"{MONTHS[month - 1]} {year}", self.W / 2, y[0], 15, align="center", weight=700, room=self.W - 76, middle=True)
        self.hit(60, 6, self.W - 120, 28, lambda: self.turn(0))
        draw_month(cr, 14, self.W - 28, y[1:], year, month, today)


WEATHER = ((0, "☀️", "Ясно"), (2, "⛅", "Переменная облачность"), (3, "☁️", "Пасмурно"), (48, "🌫️", "Туман"),
           (57, "🌦️", "Морось"), (67, "🌧️", "Дождь"), (77, "🌨️", "Снег"), (82, "🌧️", "Ливень"),
           (86, "🌨️", "Снегопад"), (99, "⛈️", "Гроза"))


def weather_look(code, day=True):
    for top, icon, name in WEATHER:
        if code <= top:
            return ("🌙" if code == 0 and not day else icon), name
    return "☁️", ""


# картинки тем: код погоды не больше — имя файла, есть ли ночная, номера в наборах с нумерацией AccuWeather (день, ночь)
SKY = ((0, "clear", True, 1, 33), (1, "mostly-clear", True, 2, 34), (2, "partly-cloudy", True, 3, 35),
       (3, "cloudy", False, 7, 7), (48, "fog", True, 11, 37), (55, "drizzle", False, 12, 12),
       (57, "freezing-rain", False, 26, 26), (65, "rain", False, 18, 18), (67, "freezing-rain", False, 26, 26),
       (77, "snow", False, 22, 22), (82, "showers", True, 13, 39), (86, "snow-showers", True, 23, 43),
       (99, "thunder", False, 15, 15))


def weather_names(code, day=True):
    """Имена картинки для погоды, по порядку: ночная, обычная, номер."""
    for top, name, night, sun, moon in SKY:
        if code <= top:
            if day or not night:
                return name, str(sun)
            return name + "-night", str(moon), name
    return ()


def degrees(v):
    v = round(v)
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v)}°"


class Weather(Widget):
    kind, title, note = "weather", "Погода", "Сегодня, на 3 дня или на неделю"
    W, H = 250, 190
    place0 = (0.99, 0.02)
    defaults = {"city": "", "lat": 0.0, "lon": 0.0, "days": 3, "theme": ""}

    def start(self):
        self.data = None
        self.next = 0
        self.loading = False
        self.failed = False
        self.where = None
        self.anim = 0           # идёт смена размера (1 / 3 / 7 дней)

    def changed(self):
        where = (self.conf["lat"], self.conf["lon"])
        if where != self.where:         # сменили город, а не вид
            self.where, self.data, self.next = where, None, 0
        super().changed()
        self.update()

    @staticmethod
    def size_for(days):
        return (380, 207) if days == 7 else (250, 190)

    def fit(self):
        if not self.anim:
            self.W, self.H = self.size_for(self.conf["days"])

    # --- 1 / 3 / 7 дней из меню виджета: размер меняется плавно
    DAYS = ((0, "Сегодня"), (3, "На 3 дня"), (7, "На неделю"))
    GROW_MS = 260

    def set_days(self, days):
        if days == self.conf["days"]:
            return
        start, end = (self.W, self.H), self.size_for(days)
        self.conf["days"] = days
        self.app.conf.save()
        if self.app.settings:
            self.app.settings.refresh()
        if self.anim:
            GLib.source_remove(self.anim)
            self.anim = 0
        if start == end or not self.get_window():
            self.apply()
            self.place()
            return
        t0 = GLib.get_monotonic_time()

        def frame():
            t = min((GLib.get_monotonic_time() - t0) / 1000 / self.GROW_MS, 1.0)
            e = 1 - (1 - t) ** 3                       # плавное замедление к концу
            self.W = start[0] + (end[0] - start[0]) * e
            self.H = start[1] + (end[1] - start[1]) * e
            w, h = round(self.W * self.k), round(self.H * self.k)
            self.area.set_size_request(w, h)
            a, fw, fh = self.free_space()
            fx, fy = self.conf["fx"] or 0, self.conf["fy"] or 0
            # окно двигается и меняет размер одним шагом — у правого края виджет растёт влево, без рывка
            self.get_window().move_resize(a.x + round(fx * fw), a.y + round(fy * fh), w, h)
            self.area.queue_draw()
            if t < 1:
                return True
            self.anim = 0
            self.apply()
            self.place()
            return False
        self.anim = GLib.timeout_add(16, frame)

    def build_menu(self):
        m = super().build_menu()
        group, pos = None, 0
        for days, name in self.DAYS:
            i = Gtk.RadioMenuItem.new_with_label_from_widget(group, name)
            group = group or i
            i.set_active(self.conf["days"] == days)
            i.connect("toggled", lambda it, d=days: it.get_active() and self.set_days(d))
            m.insert(i, pos)
            pos += 1
        m.insert(Gtk.SeparatorMenuItem(), pos)
        m.show_all()
        return m

    def on_destroy(self, *a):
        if self.anim:
            GLib.source_remove(self.anim)
            self.anim = 0
        super().on_destroy(*a)

    def update(self):
        if self.conf["city"] and not self.loading and time.time() >= self.next:
            self.loading = True
            where = (self.conf["lat"], self.conf["lon"])
            q = urllib.parse.urlencode({
                "latitude": where[0], "longitude": where[1], "timezone": "auto",
                "forecast_days": 8, "wind_speed_unit": "ms",
                "current": "temperature_2m,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
                "hourly": "temperature_2m,weather_code,is_day",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min"})
            fetch_json("https://api.open-meteo.com/v1/forecast?" + q, lambda d: self.got(d, where))
        return False

    def got(self, d, where):
        self.loading = False
        if not self.alive:
            return
        if where != (self.conf["lat"], self.conf["lon"]):      # город сменили, пока шёл ответ
            self.next = 0
            self.update()
            return
        try:
            c, dd, hh = d["current"], d["daily"], d["hourly"]
            first = hh["time"].index(c["time"][:13] + ":00")
            self.data = {"t": float(c["temperature_2m"]), "code": int(c["weather_code"]), "day": bool(c["is_day"]),
                         "wind": float(c["wind_speed_10m"]), "hum": int(c["relative_humidity_2m"]),
                         "days": [(datetime.date.fromisoformat(dd["time"][i]), int(dd["weather_code"][i]),
                                   float(dd["temperature_2m_max"][i]), float(dd["temperature_2m_min"][i]))
                                  for i in range(1, 8)],
                         "hours": [(hh["time"][i][11:16], int(hh["weather_code"][i]), bool(hh["is_day"][i]),
                                    float(hh["temperature_2m"][i])) for i in range(first + 3, first + 13, 3)],
                         "range": (float(dd["temperature_2m_max"][0]), float(dd["temperature_2m_min"][0]))}
            self.failed = False
            self.next = time.time() + 1800
        except (TypeError, KeyError, ValueError, IndexError):
            self.failed = True
            self.next = time.time() + 120
        self.redraw()

    def look(self, cr, code, day, x, y, size, high, left=None):
        """Значок погоды серединой в x, y: картинка темы высотой high, а без темы — смайлик (left — его левый край)."""
        path = theme_file("weather", self.conf["theme"], weather_names(code, day))
        if not (path and put_picture(cr, path, x, y, high)):
            text(cr, weather_look(code, day)[0], x if left is None else left, y, size,
                 align="center" if left is None else "left", shadow=False, role="icon", middle=True)

    def draw(self, cr):
        if not self.conf["city"]:
            text(cr, "🌤️", self.W / 2, 34, 48, align="center", shadow=False, role="icon")
            text(cr, "Нажмите, чтобы выбрать город", self.W / 2, 112, 14, align="center", width=self.W - 40, lines=2)
            self.hit(0, 0, self.W, self.H, lambda: self.app.open_settings(self.key))
            return
        low = [(179, 12, "small", 1.08)] if self.conf["days"] == 7 else []
        y = self.rows([(10, 15, "head", 1.08), (30, 42, "head", 0.8), (91, 12, "small", 1.08), (114, 12, "small", 1.08),
                       (125, 32, None, 1) if self.conf["theme"] else (130, 22, None, 1.1), (162, 12, "small", 1.08)] + low)
        text(cr, self.conf["city"], 16, y[0], 15, weight=700, width=self.W - 32, middle=True)
        if not self.data:
            text(cr, "Нет связи, попробую ещё раз" if self.failed else "Загружаю…", self.W / 2, 84, 13, SOFT, "center",
                 room=self.W - 20)
            return
        d, right = self.data, self.W - 16
        name = weather_look(d["code"], d["day"])[1]
        side = 44 * min(self.ss, 1.6)
        self.look(cr, d["code"], d["day"], 45, y[1] + 5, 46, 60, left=14)
        text(cr, degrees(d["t"]), 86, y[1], 42, weight=300, room=right - side - 92, middle=True)
        for n, s in ((-1, f"{d['wind']:.0f} м/с"), (1, f"{d['hum']} %")):
            text(cr, s, right, y[1] + 3 + n * max(9, 7.5 * self.ss), 12, SOFT, "right", room=side, middle=True)
        room = right - 16
        if self.conf["days"] == 0:
            hi, lo = d["range"]
            text(cr, f"{degrees(lo)}…{degrees(hi)}", right, y[2], 12, align="right", room=room * 0.4, middle=True)
            room *= 0.57
            cells = [(at, (code, day), [degrees(v)]) for at, code, day, v in d["hours"]]
        else:
            cells = [(SHORT[day.weekday()], (code, True),
                      [degrees(hi), degrees(lo)] if low else [f"{degrees(hi)} {degrees(lo)}"])
                     for day, code, hi, lo in d["days"][:self.conf["days"]]]
        text(cr, name, 16, y[2], 12, SOFT, room=room, middle=True)
        step = (self.W - 20) / len(cells)
        days = even(cr, [c[0] for c in cells], 12, step - 6)
        temps = even(cr, [v for c in cells for v in c[2]], 12, step - 8)
        for i, (head, look, values) in enumerate(cells):
            x = 10 + step * (i + 0.5)
            text(cr, head, x, y[3], days, SOFT, "center", middle=True, role="small")
            self.look(cr, *look, x, y[4], 22, 34)
            for n, v in enumerate(values):
                text(cr, v, x, y[5 + n], temps, SOFT if n else WHITE, "center", middle=True, role="small")

    def menu_items(self):
        def again():
            self.next = 0
            self.update()
        return [("Обновить", again), ("Выбрать город…", lambda: self.app.open_settings(self.key))]

    def options(self, win):
        def choose(p):
            self.conf.update(city=p["name"], lat=float(p["latitude"]), lon=float(p["longitude"]))
            self.changed()
        box = place_search(win, self.conf["city"], "Прогноз: Open-Meteo.com", choose)
        return [("Город", box), ("Прогноз", option_combo(self, "days", [
            (0, "На сегодня"), (3, "На 3 дня"), (7, "На неделю")])), ("Значки", option_theme(self, "weather", "Обычные"))]


class Cpu(Widget):
    kind, title, note = "cpu", "Процессор и память", "Загрузка компьютера, две шкалы"
    W, H = 230, 136
    place0 = (0.99, 0.8)
    period = 2

    def start(self):
        self.last = self.times()
        self.cpu = self.mem = self.total = 0.0
        self.shown = None

    @staticmethod
    def times():
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:9]]
            return sum(v), v[3] + v[4]
        except (OSError, ValueError, IndexError):
            return 0, 0

    def update(self):
        now = self.times()
        total, idle = now[0] - self.last[0], now[1] - self.last[1]
        if total > 0:
            self.cpu = min(max(1 - idle / total, 0), 1)
        self.last = now
        try:
            with open("/proc/meminfo") as f:
                m = {k: int(v.split()[0]) for k, v in (s.split(":", 1) for s in f)}
            self.total = m["MemTotal"] / 1048576
            self.mem = 1 - m["MemAvailable"] / m["MemTotal"]
        except (OSError, ValueError, KeyError):
            pass
        was, self.shown = self.shown, (round(self.cpu * 100), round(self.mem * 100))
        return was != self.shown

    def draw(self, cr):
        percent = even(cr, ["88%"], 21, 58, "head", 600)
        names = even(cr, ["Процессор"], 12, 96)
        for cx, part, name in ((62, self.cpu, "Процессор"), (168, self.mem, "Память")):
            a0, a1 = math.radians(135), math.radians(405)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_width(9)
            cr.set_source_rgba(*NAVY, 0.45)
            cr.new_path()              # после надписи остаётся точка: без сброса дуга тянет к ней линию
            cr.arc(cx, 58, 40, a0, a1)
            cr.stroke()
            cr.set_source_rgb(*((1, 0.36, 0.42) if part > 0.85 else (1, 0.78, 0.30) if part > 0.6 else CYAN))
            cr.arc(cx, 58, 40, a0, a0 + (a1 - a0) * max(part, 0.01))
            cr.stroke()
            text(cr, f"{part * 100:.0f}%", cx, 57, percent, align="center", weight=600, room=62, middle=True, role="head")
            # под шкалой две строки: от конца дуги до края
            text(cr, name, cx, 110 - 8 * (self.ss - 1), names, SOFT, "center", middle=True, role="small")
        text(cr, f"{self.mem * self.total:.1f} из {self.total:.1f} ГБ", 168, 123 + 2 * (self.ss - 1), 10, SOFT, "center",
             room=112, middle=True)


CURRENCIES = {"RUB": "₽", "USD": "$", "EUR": "€", "UAH": "₴", "KZT": "₸", "BYN": "Br", "CNY": "¥",
              "GBP": "£", "TRY": "₺", "GEL": "₾", "AED": "AED", "BOB": "Bs", "ARS": "ARS", "AMD": "֏", "UZS": "сўм",
              "KGS": "сом", "TJS": "SM", "AZN": "₼", "MDL": "L", "PLN": "zł", "CHF": "CHF", "JPY": "JP¥", "INR": "₹",
              "BRL": "R$", "MXN": "MX$", "CLP": "CLP", "THB": "฿", "VND": "₫", "ILS": "₪", "KRW": "₩", "CAD": "CA$"}


def flag(code):
    """Эмодзи-флаг страны валюты: две буквы → два «региональных символа» (рисует Noto Color Emoji)."""
    cc = code[:2].upper()
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc) if cc.isalpha() and cc.isascii() else ""


class Currency(Widget):
    kind, title, note = "currency", "Валюта", "Курсы на сегодня"
    W, H = 220, 150
    place0 = (0.76, 0.02)
    # mode "in": сколько стоит каждая валюта в основной (USD 90 ₽); "for": сколько каждой дают за 1 основную (за 1 $: RUB 90)
    defaults = {"base": "RUB", "codes": "USD EUR CNY", "mode": "in", "flags": True}

    def start(self):
        self.rates = {}
        self.date = ""
        self.next = 0
        self.loading = False

    def codes(self):
        return re.findall(r"[A-Z]{3}", self.conf["codes"].upper())[:8]

    def fit(self):
        self.H = 62 + 28 * max(1, len(self.codes()))

    def update(self):
        if not self.loading and time.time() >= self.next:
            self.loading = True
            fetch_json("https://open.er-api.com/v6/latest/USD", self.got)
        return False

    def got(self, d):
        self.loading = False
        rates = d.get("rates") if isinstance(d, dict) else None
        if isinstance(rates, dict) and rates:
            self.rates = {k: v for k, v in rates.items() if isinstance(v, (int, float)) and v > 0}
            stamp = d.get("time_last_update_unix")
            self.date = time.strftime("%d.%m", time.localtime(stamp)) if isinstance(stamp, int) else ""
            self.next = time.time() + 6 * 3600
        else:
            self.next = time.time() + 120
        self.redraw()

    def draw(self, cr):
        base = self.conf["base"]
        rows = self.rows([(10, 14, "head", 1.08)] + [(40 + 28 * i, 15, "small", 1.08) for i in range(max(1, len(self.codes())))])
        per = self.conf["mode"] == "for"
        # оба режима — курсы валют; в режиме «за 1 основную» справа мелко видно, за что именно
        note = (f"за 1 {CURRENCIES.get(base, base)} · " if per else "") + self.date
        text(cr, "Курсы валют", 16, rows[0], 14, weight=700, room=self.W - 32 - (96 if per else 56), middle=True)
        text(cr, note, self.W - 16, rows[0], 12, SOFT, "right", room=94 if per else 50, middle=True)
        flags = self.conf.get("flags", True)
        for code, y in zip(self.codes(), rows[1:]):
            if flags:
                # у валют первые две буквы — код страны (RUB → RU, EUR → EU): из них эмодзи-флаг
                text(cr, flag(code), 16, y, 15, role="icon", shadow=False, room=24, middle=True)
            text(cr, code, 44 if flags else 16, y, 15, SOFT, room=58, middle=True)
            if code in self.rates and base in self.rates:
                v = self.rates[code] / self.rates[base] if per else self.rates[base] / self.rates[code]
                s = f"{v:,.0f}" if v >= 10000 else f"{v:,.2f}" if v >= 1 else f"{v:.4f}"
                sign = CURRENCIES.get(code, code) if per else CURRENCIES.get(base, base)
                value = s.replace(",", " ").replace(".", ",") + ("" if sign == code else " " + sign)
            else:
                value = "нет данных" if self.rates else "…"
            text(cr, value, self.W - 16, y, 15, align="right", room=self.W - 32 - (92 if flags else 64), middle=True)

    def options(self, _win):
        e = Gtk.Entry(text=" ".join(self.codes()), placeholder_text="коды через пробел: USD EUR CNY, Enter")

        def keep(*_a):
            self.conf["codes"] = " ".join(re.findall(r"[A-Z]{3}", e.get_text().upper())[:8])
            self.changed()
            return False
        e.connect("activate", keep)
        e.connect("focus-out-event", keep)
        src = Gtk.LinkButton(uri="https://www.exchangerate-api.com", label="Rates By Exchange Rate API",
                             halign=Gtk.Align.START)
        return [("Основная валюта", option_combo(self, "base", [(c, f"{c}  {s}") for c, s in CURRENCIES.items()])),
                ("Как считать", option_combo(self, "mode", [
                    ("in", "Цена валюты в основной: 1 USD = 90 ₽"),
                    ("for", "Сколько валюты за 1 основную: 1 $ = 1 628 ARS")])),
                ("Валюты в списке", e), ("Флаги стран", option_switch(self, "flags")), ("Источник", src)]


class News(Widget):
    kind, title, note = "news", "Новости", "Заголовки, щелчок открывает статью"
    W, H = 300, 252
    place0 = (0.74, 0.36)
    defaults = {"feed": "https://news.google.com/rss?hl=ru&gl=RU&ceid=RU:ru"}

    def start(self):
        self.items = []
        self.page = 0
        self.next = 0
        self.loading = self.failed = False

    def changed(self):
        self.items, self.page, self.next = [], 0, 0
        super().changed()
        self.update()

    def update(self):
        if not self.loading and time.time() >= self.next:
            self.loading = True
            url = self.conf["feed"]
            fetch(url, lambda d: self.got(d, url))
        return False

    def got(self, data, url):
        self.loading = False
        if not self.alive:
            return
        if url != self.conf["feed"]:
            self.next = 0
            self.update()
            return
        items = []
        try:
            atom = "{http://www.w3.org/2005/Atom}"
            root = ET.fromstring(data or b"")
            for it in list(root.iter("item")) + list(root.iter(atom + "entry")):
                name = it.findtext("title") or it.findtext(atom + "title") or ""
                link = it.findtext("link") or ""
                for ln in it.findall(atom + "link"):
                    link = link or ln.get("href", "")
                name = " ".join(name.split())
                if name and link.strip().startswith(("http://", "https://")):
                    items.append((name, link.strip()))
        except ET.ParseError:
            pass
        self.failed = not items
        if items:
            self.items, self.page = items[:20], 0
        self.next = time.time() + (900 if items else 120)
        self.redraw()

    def turn(self, n):
        pages = max(1, math.ceil(len(self.items) / 4))
        self.page = (self.page + n) % pages
        self.redraw()

    def open(self, link):
        try:
            Gtk.show_uri_on_window(None, link, Gdk.CURRENT_TIME)
        except GLib.Error as e:
            print("avix-widgets:", e.message, file=sys.stderr)

    def draw(self, cr):
        text(cr, "Новости", 16, 19, 14, weight=700, tall=34, room=self.W - 90, middle=True)
        if not self.items:
            text(cr, "Лента не загрузилась, попробую ещё раз" if self.failed else "Загружаю…",
                 self.W / 2, 110, 13, SOFT, "center", width=self.W - 60, lines=2)
            return
        for s, x, step in (("‹", self.W - 48, -1), ("›", self.W - 20, 1)):
            text(cr, s, x, 1, 22, align="center", role="icon")
            self.hit(x - 13, 0, 26, 34, lambda d=step: self.turn(d))
        for i, (name, link) in enumerate(self.items[self.page * 4:self.page * 4 + 4]):
            y = 42 + i * 51
            if i:
                cr.set_source_rgba(1, 1, 1, 0.18)
                cr.rectangle(16, y - 5, self.W - 32, 1)
                cr.fill()
            text(cr, name, 16, y - 3 + 24, 13, width=self.W - 32, lines=2, tall=48, middle=True)
            self.hit(10, y - 3, self.W - 20, 47, lambda u=link: self.open(u))

    def menu_items(self):
        def again():
            self.next = 0
            self.update()
        return [("Обновить", again)]

    def options(self, _win):
        e = Gtk.Entry(text=self.conf["feed"], placeholder_text="Адрес ленты RSS, Enter")

        def keep(*_a):
            url = e.get_text().strip()
            if url.startswith(("http://", "https://")) and url != self.conf["feed"]:
                self.conf["feed"] = url
                self.changed()
            return False
        e.connect("activate", keep)
        e.connect("focus-out-event", keep)
        return [("Лента RSS", e)]


class Slides(Widget):
    kind, title, note = "slides", "Показ слайдов", "Фотографии из папки по очереди"
    W, H = 260, 180
    place0 = (0.75, 0.82)
    letters = False
    period = 1
    defaults = {"folder": "", "every": 15, "glass": 45}

    def start(self):
        self.pic = None
        self.index = -1
        self.next = 0
        self.busy = False

    def folder(self):
        f = self.conf["folder"] or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or ""
        return f if pictures(f) else WALLPAPERS

    def changed(self):
        self.index, self.next = -1, 0
        super().changed()

    def update(self):
        if not self.busy and time.time() >= self.next:
            self.show_next(1)
        return False

    def show_next(self, step):
        self.next = time.time() + self.conf["every"]
        files = pictures(self.folder())
        if self.busy or not files:
            return
        self.busy = True
        self.index = (self.index + step) % len(files)
        path = files[self.index]
        # с запасом под увеличенный размер виджета, чтобы фото не мылилось
        z = max(1, math.ceil(self.k))

        def work():
            pic = load_picture(path, (self.W - 16) * z, (self.H - 16) * z)
            GLib.idle_add(self.got, pic, z)
        threading.Thread(target=work, daemon=True).start()

    def got(self, pic, z):
        self.busy = False
        if pic and self.alive:
            self.pic = (pic, z)
            self.area.queue_draw()
        return False

    def draw(self, cr):
        if not self.pic:
            return
        pic, z = self.pic
        cr.save()
        rounded(cr, 8, 8, self.W - 16, self.H - 16, 12)
        cr.clip()
        cr.translate(8, 8)
        cr.scale(1 / z, 1 / z)
        Gdk.cairo_set_source_pixbuf(cr, pic, 0, 0)
        cr.paint()
        cr.restore()
        self.hit(0, 0, self.W / 3, self.H, lambda: self.show_next(-1))
        self.hit(self.W / 3, 0, self.W, self.H, lambda: self.show_next(1))

    def options(self, _win):
        b = Gtk.FileChooserButton(title="Папка с фотографиями", action=Gtk.FileChooserAction.SELECT_FOLDER)
        b.set_filename(self.folder())

        def pick(x):
            if x.get_filename():
                self.conf["folder"] = x.get_filename()
                self.changed()
        b.connect("file-set", pick)
        return [("Папка", b), ("Менять каждые", option_combo(self, "every", [
            (5, "5 секунд"), (15, "15 секунд"), (30, "30 секунд"), (60, "1 минуту"), (300, "5 минут")]))]


class Puzzle(Widget):
    kind, title, note = "puzzle", "Головоломка", "Пятнашки с картинкой"
    W, H = 212, 240
    place0 = (0.49, 0.43)
    letters = False
    period = 3600
    defaults = {"numbers": True}
    CELL = 48

    def start(self):
        self.solved = list(range(1, 16)) + [0]
        self.pic = None
        self.new_game()

    def new_game(self):
        files = pictures(WALLPAPERS)
        self.pic = load_picture(random.choice(files), 384, 384) if files else None
        self.cells = self.solved[:]
        last = None
        for _ in range(300):        # мешаем настоящими ходами: сложить можно всегда
            e = self.cells.index(0)
            n = random.choice([i for i in self.near(e) if i != last])
            self.cells[e], self.cells[n] = self.cells[n], 0
            last = e
        self.moves = 0
        self.redraw()

    @staticmethod
    def near(i):
        r, c = divmod(i, 4)
        return [rr * 4 + cc for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1))
                if 0 <= rr < 4 and 0 <= cc < 4]

    def step(self, i):
        e = self.cells.index(0)
        if self.cells != self.solved and i in self.near(e):
            self.cells[e], self.cells[i] = self.cells[i], 0
            self.moves += 1
            self.redraw()

    def draw(self, cr):
        won = self.cells == self.solved
        for i, n in enumerate(self.cells):
            if not n and not won:
                continue
            src = n - 1 if n else 15
            x, y = 10 + i % 4 * self.CELL, 10 + i // 4 * self.CELL
            cr.save()
            rounded(cr, x + 1, y + 1, self.CELL - 2, self.CELL - 2, 5)
            cr.clip_preserve()
            if self.pic:
                cr.save()
                cr.translate(x - src % 4 * self.CELL, y - src // 4 * self.CELL)
                cr.scale(0.5, 0.5)
                Gdk.cairo_set_source_pixbuf(cr, self.pic, 0, 0)
                cr.paint()
                cr.restore()
            else:
                cr.set_source_rgb(0.2, 0.3, 0.7)
                cr.paint()
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.set_line_width(1.5)
            cr.stroke()
            cr.restore()
            if n and self.conf["numbers"] and not won:
                text(cr, str(n), x + self.CELL / 2, y + 10, 18, align="center", weight=700)
            self.hit(x, y, self.CELL, self.CELL, lambda k=i: self.step(k))
        text(cr, f"Готово! Ходов: {self.moves}" if won else f"Ходов: {self.moves}", 14, 210, 13)
        text(cr, "Заново", self.W - 14, 210, 13, CYAN, "right")
        self.hit(self.W - 74, 204, 72, 32, self.new_game)

    def menu_items(self):
        return [("Новая картинка", self.new_game)]

    def options(self, _win):
        return [("Номера на плитках", option_switch(self, "numbers"))]


def plural(n, one, few, many):
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def long_date(d):
    return f"{d.day} {MONTHS_GEN[d.month - 1]} {d.year}"


def to_date(s):
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def date_button(day, pick):
    """Кнопка с датой, по щелчку — календарь."""
    b = Gtk.MenuButton(label=long_date(day))
    cal = Gtk.Calendar()
    cal.select_month(day.month - 1, day.year)
    cal.select_day(day.day)
    pop = Gtk.Popover()
    pop.add(cal)
    cal.show()
    b.set_popover(pop)

    def chosen(c):
        y, m, d = c.get_date()
        try:
            new = datetime.date(y, m + 1, d)
        except ValueError:
            return
        b.set_label(long_date(new))
        pick(new)
    cal.connect("day-selected", chosen)
    return b


SMILE_DIR = next((d for d in (os.path.join(HERE, "smiles"), "/usr/share/avix/smiles") if os.path.isdir(d)),
                 os.path.join(HERE, "smiles"))  # картинки 001-имя.png: новые достаточно положить сюда
_smiles = {}


def smiles():
    """Нарисованные смайлики: {имя: файл} по порядку номеров."""
    if not _smiles:
        for p in pictures(SMILE_DIR):
            _smiles[os.path.basename(p).split("-", 1)[-1].rsplit(".", 1)[0]] = p
    return _smiles


def smile_picture(name, side):
    try:
        return GdkPixbuf.Pixbuf.new_from_file_at_size(smiles()[name], side, side)
    except (KeyError, GLib.Error):
        return None


def smile_face(name, side=32):
    """Смайлик для кнопки: картинка или знак шрифта."""
    pic = smile_picture(name, side)
    if pic:
        return Gtk.Image.new_from_pixbuf(pic)
    sign = Gtk.Label()
    sign.set_markup(f"<span size='{side * 620}'>{GLib.markup_escape_text(name if len(name) < 4 else '🎉')}</span>")
    return sign


EMOJI = "🎂 🥳 ✈️ 🚗 🏠 👶 💍 🎓 💼 ⚽ 🎸".split()


class Days(Widget):
    kind, title, note = "days", "Дней до…", "Сколько осталось до события, потом смайлик"
    W, H = 220, 190
    place0 = (0.5, 0.5)
    defaults = {"event": "Новый год", "date": "2027-01-01", "yearly": True, "smile": "party"}

    def start(self):
        self.seen = None
        self.face = (None, None)

    def update(self):
        was, self.seen = self.seen, datetime.date.today()
        if was != self.seen:
            self.apply()
        return was != self.seen

    def target(self):
        day, today = to_date(self.conf["date"]), datetime.date.today()
        if day and self.conf["yearly"] and day < today:
            for year in (today.year, today.year + 1):
                try:
                    d = day.replace(year=year)
                except ValueError:      # 29 февраля в обычный год
                    d = datetime.date(year, 2, 28)
                if d >= today:
                    return d
        return day

    def event_lines(self):
        probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8))
        high = text(probe, self.conf["event"].strip() or "Событие", 0, 0, 16, weight=700, width=self.W - 28, lines=2, role="head")
        return 2 if high > 30 * STYLE["head_letters"] / 100 else 1

    def fit(self):
        STYLE["head_letters"] = 100
        self.two = self.event_lines() - 1       # длинное название — вторая строка
        self.H = 172 + 22 * self.two

    def draw(self, cr):
        mid, day, more = self.W / 2, self.target(), 22 * self.two
        self.hit(0, 0, self.W, self.H, lambda: self.app.open_settings(self.key))
        event = self.conf["event"].strip() or "Событие"
        left = (day - datetime.date.today()).days if day else 0
        face = day and left <= 0
        y = self.rows([(12 + more / 2, 16, "head", 1.08 + 1.36 * self.two),
                       (44 + more, 62, None, 1.36) if face else (36 + more, 60, "head", 0.78),
                       (122 + more, 15, "head" if day and left == 0 else "small", 1.08), (145 + more, 12, "small", 1.08)])
        text(cr, event, mid, y[0], 16, align="center", weight=700, width=self.W - 28, lines=2,
             tall=(24 + 23 * self.two) * STYLE["head_letters"] / 100, role="head", middle=True)
        if not day:
            text(cr, "Нажмите, чтобы выбрать дату", mid, y[1], 13, SOFT, "center", width=self.W - 28, lines=2, middle=True)
            return
        if not face:
            text(cr, str(left), mid, y[1], 60, align="center", weight=300, room=self.W - 20, middle=True)
            word = plural(left, "день остался", "дня осталось", "дней осталось")
        else:
            name = self.conf["smile"]
            if self.face[0] != name:
                self.face = (name, smile_picture(name, 192))
            pic = self.face[1]
            if pic:
                cr.save()
                cr.translate(mid - 40, y[1] - 40)
                cr.scale(80 / pic.get_width(), 80 / pic.get_height())
                Gdk.cairo_set_source_pixbuf(cr, pic, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint()
                cr.restore()
            else:
                text(cr, name if len(name) < 4 else "🎉", mid, y[1], 62, align="center", shadow=False, role="icon", middle=True)
            word = "Сегодня!" if left == 0 else f"Прошло {-left} {plural(left, 'день', 'дня', 'дней')}"
        text(cr, word, mid, y[2], 15, align="center", weight=700 if left == 0 else 400, room=self.W - 20, middle=True,
             role="head" if left == 0 else "small")
        text(cr, long_date(day), mid, y[3], 12, SOFT, "center", room=self.W - 20, middle=True)

    def options(self, win):
        def keep(k, v):
            self.conf[k] = v
            self.apply()
            win.save_later()
        e = Gtk.Entry(text=self.conf["event"], placeholder_text="Например, отпуск", max_length=80)
        e.connect("changed", lambda x: keep("event", x.get_text()))
        date = date_button(to_date(self.conf["date"]) or datetime.date.today(), lambda d: keep("date", d.isoformat()))
        smile = Gtk.MenuButton(halign=Gtk.Align.START)
        smile.add(smile_face(self.conf["smile"]))
        pop, grid = Gtk.Popover(), Gtk.Grid(margin=6)

        def choose(_b, v):
            smile.remove(smile.get_child())
            smile.add(smile_face(v))
            smile.show_all()
            pop.popdown()
            keep("smile", v)

        def open_list(_b):      # картинки читаются, только когда список открыли
            if not grid.get_children():
                for i, x in enumerate([*smiles(), *EMOJI]):
                    b = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
                    b.add(smile_face(x))
                    b.connect("clicked", choose, x)
                    grid.attach(b, i % 6, i // 6, 1, 1)
                grid.show_all()
        smile.connect("toggled", open_list)
        roll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=300)
        roll.add(grid)
        roll.show_all()
        pop.add(roll)
        smile.set_popover(pop)
        return [("Событие", e), ("Дата", date), ("Каждый год", option_switch(self, "yearly")),
                ("Смайлик в этот день", smile)]


PAPERS = {"yellow": ("Жёлтая", (1, 0.93, 0.56)), "pink": ("Розовая", (1, 0.80, 0.86)), "blue": ("Голубая", (0.75, 0.90, 1)),
          "green": ("Зелёная", (0.79, 0.95, 0.74)), "white": ("Белая", (0.98, 0.98, 0.97)), "orange": ("Оранжевая", (1, 0.82, 0.32)),
          "lemon": ("Лимонная", (1, 0.90, 0.22)), "glass": ("Без бумаги", None)}
BELL = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"


def remind(body):
    """Уведомление поверх окон и звук: сам виджет может быть закрыт окнами."""
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None).call(
            "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications", "Notify",
            GLib.Variant("(susssasa{sv}i)", ("Виджеты", 0, "appointment-soon", "Напоминание", GLib.markup_escape_text(body),
                                             [], {"urgency": GLib.Variant("y", 2)}, 0)),
            None, Gio.DBusCallFlags.NONE, -1, None, None)
    except GLib.Error as e:
        print("avix-widgets:", e.message, file=sys.stderr)
    # звук выбирают в «Настройки → Звуки»; без этой программы — прежний
    for cmd in (["/usr/local/bin/avix-sounds", "play", "reminder"], ["paplay", BELL]):
        if os.path.exists(cmd[0]) or os.path.exists(cmd[-1]):
            try:
                Gio.Subprocess.new(cmd, Gio.SubprocessFlags.STDERR_SILENCE)
                break
            except GLib.Error:
                pass


class Note(Widget):
    kind, title, note = "note", "Заметка", "Листок-стикер с текстом и напоминанием"
    W, H = 250, 220
    place0 = (0.3, 0.5)
    defaults = {"glass": 0, "text": "", "paper": "yellow", "sheet": "curl", "decor": "", "band": True,
                "width": 250, "height": 220, "when": "", "rang": False}
    own = {"text": "", "when": "", "rang": False}
    corner = 44
    part = 1            # какая доля увеличения букв помещается на лист
    view = None         # поле ввода, пока пишут прямо на листке
    saving = 0

    def start(self):
        self.remove(self.area)
        self.over = Gtk.Overlay()
        self.over.add(self.area)
        self.add(self.over)
        self.area.set_has_tooltip(True)
        self.area.connect("query-tooltip", self.on_tip)

    def icons(self):
        """Места значков: карандаш и корзина в правом верхнем углу листа."""
        _sheet, decor, _band = self.look()
        x, y, w, _h = sticker.frame(self.W, self.H, decor)
        return (x + w - 50, y + 8), (x + w - 26, y + 8)

    def on_tip(self, _w, px, py, _keys, tip):
        for (x, y), name in zip(self.icons(), ("Готово" if self.view else "Править текст", "В корзину")):
            if x - 5 <= px / self.k <= x + 19 and y - 7 <= py / self.k <= y + 21:
                tip.set_text(name)
                return True
        return False

    # --- правка прямо на листке
    def edit(self):
        if self.view:
            self.finish()
            return
        self.conf["rang"] = False
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        buf = self.view.get_buffer()
        buf.set_text(self.conf["text"])
        self.tags = buf.create_tag("head"), buf.create_tag("body")
        self.roll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, halign=Gtk.Align.START, valign=Gtk.Align.START)
        self.css = Gtk.CssProvider()
        for w in (self.view, self.roll):
            w.get_style_context().add_provider(self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.roll.add(self.view)
        self.over.add_overlay(self.roll)
        buf.connect("changed", self.on_typed)
        self.view.connect("focus-out-event", lambda *_a: GLib.timeout_add(150, self.left_alone) and False)
        self.view.connect("key-press-event", lambda _w, e: e.keyval == Gdk.KEY_Escape and (self.finish() or True))
        self.apply()
        self.roll.show_all()
        self.set_accept_focus(True)         # обычно виджет клавиатуру не забирает
        self.present_with_time(Gtk.get_current_event_time())
        self.view.grab_focus()
        buf.place_cursor(buf.get_end_iter())

    def left_alone(self):
        """Щёлкнули в другое место — правка закончена (своё меню поля ввода не в счёт)."""
        if self.view and not self.has_toplevel_focus() and not Gtk.grab_get_current():
            self.finish()
        return False

    def on_typed(self, buf):
        self.conf["text"] = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)[:3000]
        high = self.H
        self.apply()
        if self.H != high:
            self.place()        # лист стал длиннее: не уходить за край экрана
        if self.saving:
            GLib.source_remove(self.saving)

        def save():
            self.saving = 0
            self.app.conf.save()
            return False
        self.saving = GLib.timeout_add(500, save)

    def finish(self):
        if not self.view:
            return
        self.view = None
        self.roll.destroy()
        self.set_accept_focus(False)
        self.changed()
        if self.app.settings and self.app.settings.kind == self.key:
            self.app.settings.fill(self.key)

    def on_destroy(self, *a):
        self.view = None
        if self.saving:
            GLib.source_remove(self.saving)
            self.saving = 0
        super().on_destroy(*a)

    def apply(self):
        super().apply()
        if not self.view or not self.alive:
            return
        # поле ввода ложится точно на место текста и пишет теми же буквами
        k, (x, y, w, h) = self.k, sticker.frame(self.W, self.H, self.look()[1])
        top = self.top(y)
        self.use_fonts(self.part)
        ink = self.ink()
        self.css.load_from_data((
            "textview, textview text, scrolledwindow { background: transparent; border: none; } "
            "textview text { color: %s; caret-color: %s; }" % ((self.conf["small_color"] or "#%02x%02x%02x" % tuple(
                round(v * 255) for v in ink),) * 2)).encode())
        for tag, role, size, weight in zip(self.tags, ("head", "small"), (16, 14), (700, 400)):
            font = Pango.FontDescription()
            font.set_family(STYLE[role + "_font"] or "Noto Sans")
            font.set_weight(STYLE[role + "_weight"] or weight)
            font.set_absolute_size(size * STYLE[role + "_letters"] / 100 * k * Pango.SCALE)
            tag.set_property("font-desc", font)
            if STYLE[role + "_color"]:
                tag.set_property("foreground", STYLE[role + "_color"])
            if role == "small":
                self.view.override_font(font)
        buf = self.view.get_buffer()
        a, z = buf.get_bounds()
        line = buf.get_iter_at_line(1)
        line = line[1] if isinstance(line, tuple) else line
        if buf.get_line_count() < 2:
            line = z
        buf.remove_all_tags(a, z)
        buf.apply_tag(self.tags[0], a, line)
        buf.apply_tag(self.tags[1], line, z)
        self.roll.set_margin_start(round((x + 14) * k))
        self.roll.set_margin_top(round(top * k))
        self.roll.set_size_request(round((w - 28) * k), max(20, round((y + h - 12 - top) * k)))

    def trash(self):
        """Текст — файлом в корзину системы (оттуда его можно вернуть), листок — со стола."""
        body = self.conf["text"].strip()
        if body:
            folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or ""
            folder = folder if os.path.isdir(folder) else os.path.expanduser("~")
            name = " ".join(re.sub(r"[^\w ,.!?№%+-]+", " ", body.split("\n")[0]).split())[:50].strip(" .") or "без названия"
            path, n = os.path.join(folder, f"Заметка — {name}.txt"), 2
            while os.path.lexists(path):
                path, n = os.path.join(folder, f"Заметка — {name} {n}.txt"), n + 1
            try:
                with open(path, "x", encoding="utf-8") as f:
                    f.write(body + "\n")
                Gio.File.new_for_path(path).trash(None)
            except (OSError, GLib.Error) as e:      # корзины нет: заметку не терять
                print("avix-widgets: заметка не ушла в корзину:", e, file=sys.stderr)
                if os.path.exists(path):
                    os.remove(path)
                return
        self.view = None
        app, key = self.app, self.key
        if "-" in key:
            GLib.idle_add(app.remove, key)
        else:       # первый листок из списка не убирается, он выключается чистым
            self.conf.update(self.own)
            GLib.idle_add(app.switch, key, False)

    def ink(self):
        paper = self.paper()
        return INK if paper and 0.3 * paper[0] + 0.59 * paper[1] + 0.11 * paper[2] >= 0.45 else WHITE

    def top(self, y):
        """Верх текста: под полосой, значками и тем, чем листок прикреплён."""
        _sheet, decor, band = self.look()
        return y + max(sticker.BAND + 6 if band else 28, {"pin": 34, "clip": 46, "binder": 32}.get(decor, 0))

    def moment(self):
        try:
            return datetime.datetime.fromisoformat(self.conf["when"])
        except ValueError:
            return None

    def update(self):
        when = self.moment()
        if when and datetime.datetime.now() >= when:
            self.conf.update(when="", rang=True)
            remind(self.conf["text"].strip() or "Пустая заметка")
            self.changed()
            win = self.app.settings
            if win and win.kind == self.key:
                win.fill(self.key)
        return False

    def calm(self):
        self.conf["rang"] = False
        self.changed()

    def later(self, minutes):
        when = datetime.datetime.now() + datetime.timedelta(minutes=minutes)
        self.conf.update(when=when.isoformat(timespec="minutes"), rang=False)
        self.changed()
        if self.app.settings:
            self.app.settings.refresh()

    def paper(self):
        p = self.conf["paper"]
        return rgb(p) if re.fullmatch(r"#[0-9a-f]{6}", p) else PAPERS.get(p, PAPERS["yellow"])[1]

    def look(self):
        """Вид листа и украшение; без бумаги прикреплять нечего."""
        sheet, decor = self.conf["sheet"], self.conf["decor"]
        if not self.paper():
            return "plain", "", False
        sheet = sheet if sheet in dict(sticker.SHEETS) else "curl"
        return sheet, decor if decor in dict(sticker.DECOR) else "", self.conf["band"] and sheet != "lines"

    def fit(self):
        self.W, self.H = (int(clamp(self.conf[k], 150, 640, 250)) for k in ("width", "height"))
        probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8))
        # текста слишком много для листа — лист длиннее; крупные буквы лист не растягивают
        self.part = 0
        self.use_fonts(0)
        self.H = min(max(self.H, math.ceil(self.write(probe))), 640)
        for part in range(20, 0, -1):
            self.use_fonts(part / 20)
            if self.write(probe) <= self.H:
                self.part = part / 20
                break

    def draw(self, cr):
        self.use_fonts(self.part)
        sheet, decor, band = self.look()
        paper = self.paper()
        if paper:
            x, y, w, h = sticker.draw_sheet(cr, self.W, self.H, paper, sheet, decor, band)
        else:
            x, y, w, h = sticker.frame(self.W, self.H, decor)
        self.write(cr, sheet == "lines")
        if self.conf["rang"]:
            sticker.outline(cr, x, y, w, h, sheet)
            cr.set_source_rgb(0.92, 0.22, 0.30)
            cr.set_line_width(4)
            cr.stroke()
        sticker.draw_decor(cr, decor, x, y, w, h)
        self.hit(0, 0, self.W, self.H, self.calm if self.conf["rang"] else self.edit)
        alpha = 0.9 if self.hover or self.view else 0.45
        for (ix, iy), draw, action in zip(self.icons(), (sticker.icon_pencil, sticker.icon_trash), (self.edit, self.trash)):
            draw(cr, ix, iy, self.ink(), alpha)
            self.hit(ix - 5, iy - 7, 24, 28, action)

    def write(self, cr, rules=False):
        """Текст на листе. Возвращает высоту, которая нужна виджету."""
        s, paper = self.ss, self.paper()
        _sheet, decor, _band = self.look()
        x, y, w, h = sticker.frame(self.W, self.H, decor)
        ink, plain, width, left = self.ink(), not paper, w - 28, x + 14
        head, _, rest = self.conf["text"].strip().partition("\n")
        foot = ""
        if self.conf["rang"]:
            foot = "🔔 Пора! Щёлкните"
        elif self.moment():
            m = self.moment()
            foot = f"🔔 {m.day} {MONTHS_GEN[m.month - 1]}, {m:%H:%M}"
        tail = (20 * s if foot else 0) + 10
        top = self.top(y)
        real = cr.get_target().get_width() != 8 if isinstance(cr.get_target(), cairo.ImageSurface) else True
        if self.view and real:      # текст сейчас в поле ввода
            if foot:
                text(cr, foot, left, y + h - tail, 12, ink, room=width - 34, shadow=plain, role="small")
            return 0
        cr.save()
        cr.rectangle(0, 0, self.W, max(y + h - tail, top) if h > 0 else 640)
        if real:
            cr.clip()
        else:
            cr.new_path()
        at = top + text(cr, head or "Щёлкните и напишите заметку", left, top, 16, ink, weight=700, width=width, lines=4,
                        shadow=plain, role="head")
        if rules:
            step = text(cr, " ", left, at, 14, ink, shadow=False, role="small")
            n = 0
            while at + 1 + n * step < y + h - tail + 4:
                cr.rectangle(left, round(at + 1 + n * step), width, 1)
                n += 1
            cr.set_source_rgba(*INK, 0.16)
            cr.fill()
        if rest.strip():
            at += 2
            at += text(cr, rest.rstrip(), left, at, 14, ink, width=width, lines=40, shadow=plain, role="small")
        cr.restore()
        if foot:
            text(cr, foot, left, y + h - tail, 12, ink, room=width - (34 if _sheet == "curl" else 0), shadow=plain, role="small")
        return at + tail + sticker.BOTTOM

    def stretch(self, dx, dy, start):
        """У листка меняются ширина и высота, буквы остаются."""
        k = self.k
        self.conf["width"] = int(clamp(start["W"] + dx / k, 150, 640, 250))
        self.conf["height"] = int(clamp(start["H"] + dy / k, 150, 640, 220))

    def stretched(self):
        self.conf["height"] = int(self.H)
        super().stretched()

    def menu_items(self):
        return [("Править текст", self.edit), ("В корзину", self.trash),
                ("Вид листка и напоминание…", lambda: self.app.open_settings(self.key)), ("Напомнить через 10 минут", lambda: self.later(10)),
                ("Напомнить через час", lambda: self.later(60))]

    def options(self, win):
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=6, right_margin=6, top_margin=4)
        view.get_buffer().set_text(self.conf["text"])

        def typed(b):
            self.conf["text"] = b.get_text(b.get_start_iter(), b.get_end_iter(), False)[:3000]
            self.apply()
            win.save_later()
        view.get_buffer().connect("changed", typed)
        box = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, min_content_height=96)
        box.add(view)

        soon = datetime.datetime.now() + datetime.timedelta(hours=1)
        at = self.moment() or soon.replace(minute=soon.minute // 5 * 5)
        day = [at.date()]
        sw = Gtk.Switch(active=bool(self.moment()), halign=Gtk.Align.START)
        hour, minute = Gtk.SpinButton.new_with_range(0, 23, 1), Gtk.SpinButton.new_with_range(0, 59, 1)
        info = Gtk.Label(xalign=0)
        info.get_style_context().add_class("dim-label")
        info.set_line_wrap(True)
        info.set_max_width_chars(26)

        def keep(*_a):
            when = datetime.datetime.combine(day[0], datetime.time(hour.get_value_as_int(), minute.get_value_as_int()))
            ahead = when > datetime.datetime.now()
            self.conf["when"] = when.isoformat(timespec="minutes") if sw.get_active() and ahead else ""
            self.conf["rang"] = False
            info.set_text("" if not sw.get_active() else "Это время уже прошло" if not ahead else
                          "Напомню уведомлением со звуком")
            self.apply()
            win.save_later()

        def pick(d):
            day[0] = d
            keep()
        for spin, v in ((hour, at.hour), (minute, at.minute)):
            spin.set_orientation(Gtk.Orientation.HORIZONTAL)
            spin.set_width_chars(2)
            spin.set_numeric(True)
            spin.set_wrap(True)
            spin.connect("output", lambda x: x.set_text(f"{x.get_value_as_int():02d}") or True)
            spin.set_value(v)
            spin.connect("value-changed", keep)
        clock = Gtk.Box(spacing=4)
        for x in (hour, Gtk.Label(label=":"), minute):
            clock.pack_start(x, False, False, 0)
        sw.connect("notify::active", keep)

        def again():        # образцы нарисованы выбранным цветом
            if not win.gone and win.kind == self.key:
                win.fill(self.key)
            return False

        def put(k, v):
            self.conf[k] = v
            self.apply()
            self.place()
            win.save_later()
            GLib.idle_add(again)

        def samples(k, names, columns, side):
            grid = Gtk.Grid(column_spacing=4, row_spacing=4)
            for i, (v, name) in enumerate(names):
                b = Gtk.Button(tooltip_text=name)
                b.set_relief(Gtk.ReliefStyle.NORMAL if self.conf[k] == v else Gtk.ReliefStyle.NONE)
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, side, side)
                cr = cairo.Context(surface)
                if k == "paper":
                    color = PAPERS[v][1]
                    cr.arc(side / 2, side / 2, side / 2 - 2, 0, 7)
                    cr.set_source_rgb(*(color or (1, 1, 1)))
                    cr.fill_preserve()
                    cr.set_source_rgba(0, 0, 0, 0.35)
                    cr.set_line_width(1)
                    cr.stroke()
                    if not color:
                        cr.move_to(side * .25, side * .75)
                        cr.line_to(side * .75, side * .25)
                        cr.set_source_rgb(.8, .2, .2)
                        cr.set_line_width(2)
                        cr.stroke()
                else:
                    cr.scale(side / 130, side / 130)
                    sheet, decor = (v, "") if k == "sheet" else ("plain", v)
                    color = self.paper() or PAPERS["yellow"][1]
                    area = sticker.draw_sheet(cr, 130, 130, color, sheet, decor, sheet != "lines")
                    if sheet == "lines":
                        for n in range(5):
                            cr.rectangle(area[0] + 12, area[1] + 22 + n * 17, area[2] - 24, 2)
                        cr.set_source_rgba(*INK, 0.3)
                        cr.fill()
                    sticker.draw_decor(cr, decor, *area)
                b.add(Gtk.Image.new_from_pixbuf(Gdk.pixbuf_get_from_surface(surface, 0, 0, side, side)))
                b.connect("clicked", lambda _b, v=v: put(k, v))
                grid.attach(b, i % columns, i // columns, 1, 1)
            return grid

        colors = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        colors.pack_start(samples("paper", [(k, v[0]) for k, v in PAPERS.items()], 4, 24), False, False, 0)
        other = Gtk.ColorButton(title="Цвет бумаги", halign=Gtk.Align.START, tooltip_text="Любой другой цвет")
        other.set_rgba(Gdk.RGBA(*(self.paper() or (1, 1, 1)), 1))
        other.connect("color-set", lambda c: put("paper", "#%02x%02x%02x" % tuple(
            round(v * 255) for v in (c.get_rgba().red, c.get_rgba().green, c.get_rgba().blue))))
        colors.pack_start(other, False, False, 0)

        def length(k):
            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 150, 640, 10)
            sc.set_value(self.conf[k])
            sc.set_value_pos(Gtk.PositionType.RIGHT)
            sc.set_digits(0)
            calm_scroll(sc)

            def moved(x):
                self.conf[k] = int(x.get_value())
                self.apply()
                self.place()
                win.save_later()
            sc.connect("value-changed", moved)
            return sc
        return [("Текст", box), ("Листок", samples("sheet", sticker.SHEETS, 4, 44)),
                ("Сверху", samples("decor", sticker.DECOR, 3, 44)), ("Цвет", colors),
                ("Ширина", length("width")), ("Высота", length("height")),
                ("Полоса сверху", option_switch(self, "band")), ("Напомнить", sw), ("День", date_button(day[0], pick)), ("Время", clock), ("", info)]


WIDGETS = {c.kind: c for c in (Clock, Analog, Month, Weather, Cpu, Currency, News, Days, Note, Slides, Puzzle)}


_fonts = []


def font_names():
    """Шрифты с русскими буквами."""
    if not _fonts:
        try:
            out = subprocess.run(["fc-list", ":lang=ru", "family"], capture_output=True, text=True, timeout=10).stdout
            _fonts.extend(sorted({s.split(",")[0].strip() for s in out.splitlines() if s.strip()}, key=str.lower))
        except (OSError, subprocess.SubprocessError):
            _fonts.append("Noto Sans")
    return _fonts


def calm_scroll(item):
    """Колесо мыши листает окно, а не меняет ползунок под курсором."""
    item.connect("scroll-event", lambda w, _e: w.stop_emission_by_name("scroll-event"))


# ---------------------------------------------------------------- приложение «Виджеты»
class Settings(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Виджеты")
        self.app = app
        self.gone = False
        self.busy = False
        self.save_id = 0
        self.kind = None
        self.role = "head"
        # свой класс: у этого окна тень и анимации обычные, а значок в доке — от приложения
        self.set_wmclass("avix-widgets-settings", "Avix-widgets-settings")
        self.set_icon_name("avix-widgets")
        self.set_border_width(16)
        area = Widget.workarea(self)
        self.set_default_size(min(920, area.width - 40), min(640, area.height - 70))
        self.set_position(Gtk.WindowPosition.CENTER)
        row = Gtk.Box(spacing=18)
        self.list = Gtk.ListBox()
        self.switches = {}
        self.fill_list()
        self.list.connect("row-selected", lambda _l, r: r and self.select(r.kind))
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(self.list)
        self.right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.right.set_size_request(400, -1)      # одна ширина для всех: список не прыгает под курсором
        self.right.set_hexpand(False)       # иначе ползунки отбирают ширину у списка
        row.pack_start(scroll, True, True, 0)
        side = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False)
        side.add(self.right)
        row.pack_start(side, False, False, 0)
        self.add(row)
        self.connect("destroy", self.on_destroy)

    def on_destroy(self, _w):
        self.gone = True
        self.app.settings = None
        if self.save_id:
            GLib.source_remove(self.save_id)
        self.app.conf.save()

    def fill_list(self):
        self.busy = True
        for r in self.list.get_children():
            r.destroy()
        self.switches = {}
        for key in self.app.conf.keys():
            cls, conf, extra = WIDGETS[kind_of(key)], self.app.conf.data[key], "-" in key
            line = Gtk.Box(spacing=12, margin=8)
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            names.pack_start(Gtk.Label(label=title_of(key), xalign=0), False, False, 0)
            note = Gtk.Label(label=cls.note, xalign=0)
            note.set_ellipsize(Pango.EllipsizeMode.END)
            note.get_style_context().add_class("dim-label")
            names.pack_start(note, False, False, 0)
            sw = Gtk.Switch(active=conf["on"], valign=Gtk.Align.CENTER)
            sw.connect("notify::active", self.on_switch, key)
            self.switches[key] = sw
            b = Gtk.Button.new_from_icon_name("list-remove-symbolic" if extra else "list-add-symbolic", Gtk.IconSize.BUTTON)
            b.set_valign(Gtk.Align.CENTER)
            b.set_tooltip_text("Удалить этот виджет" if extra else "Добавить ещё один такой виджет")
            # после события: список при этом строится заново
            b.connect("clicked", lambda _b, k=key, act=self.app.remove if extra else self.app.add: GLib.idle_add(act, k))
            line.pack_start(names, True, True, 0)
            line.pack_end(sw, False, False, 0)
            line.pack_end(b, False, False, 0)
            r = Gtk.ListBoxRow()
            r.kind = key
            r.add(line)
            self.list.add(r)
        self.list.show_all()
        self.busy = False

    def select(self, kind):
        if self.busy or kind not in self.app.conf.data:
            return
        self.busy = True
        for r in self.list.get_children():
            if r.kind == kind:
                self.list.select_row(r)
        self.busy = False
        if kind != self.kind:
            self.kind = kind
            self.fill(kind)

    def on_switch(self, sw, _p, kind):
        if not self.busy:
            self.app.switch(kind, sw.get_active())
            self.select(kind)

    def refresh(self):
        if list(self.switches) != self.app.conf.keys():
            self.fill_list()
        self.busy = True
        for kind, sw in self.switches.items():
            sw.set_active(self.app.conf.data[kind]["on"])
        self.busy = False
        if self.kind not in self.app.conf.data:
            self.kind = kind_of(self.kind)
        self.select(self.kind)
        self.fill(self.kind)

    def save_later(self):
        if self.save_id:
            GLib.source_remove(self.save_id)

        def save():
            self.save_id = 0
            self.app.conf.save()
            return False
        self.save_id = GLib.timeout_add(400, save)

    def fonts(self, kind, conf):
        """Шрифт, цвет, толщина и размер букв: отдельно заголовки и мелкие надписи."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        pages = Gtk.Stack()
        tabs = Gtk.StackSwitcher(stack=pages)
        box.pack_start(tabs, False, False, 0)
        box.pack_start(pages, False, False, 0)

        def keep(k, v):
            conf[k] = v
            w = self.app.shown.get(kind)
            if w:
                w.apply()
                w.place()
            self.save_later()
        for role, name in ROLES:
            grid = Gtk.Grid(column_spacing=14, row_spacing=8)
            font = Gtk.ComboBoxText()
            font.append("", "Как в оформлении")
            for f in font_names():
                font.append(f, f)
            font.set_active_id(conf[role + "_font"])
            for cell in font.get_cells():
                cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            font.connect("changed", lambda c, k=role + "_font": keep(k, c.get_active_id() or ""))
            color = Gtk.ColorButton(title="Цвет букв", halign=Gtk.Align.START)
            rgba = Gdk.RGBA()
            rgba.parse(conf[role + "_color"] or "#ffffff")
            color.set_rgba(rgba)
            color.connect("color-set", lambda c, k=role + "_color": keep(k, "#%02x%02x%02x" % tuple(
                round(v * 255) for v in (c.get_rgba().red, c.get_rgba().green, c.get_rgba().blue))))
            weight = Gtk.ComboBoxText()
            for v, n in WEIGHTS:
                weight.append(str(v), n)
            weight.set_active_id(str(conf[role + "_weight"]))
            weight.connect("changed", lambda c, k=role + "_weight": keep(k, int(c.get_active_id() or 0)))
            size = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 70, 200, 5)
            size.set_value(conf[role + "_letters"])
            size.set_value_pos(Gtk.PositionType.RIGHT)
            size.set_digits(0)
            size.connect("value-changed", lambda c, k=role + "_letters": keep(k, int(c.get_value())))
            for n, (label, item) in enumerate((("Шрифт", font), ("Цвет", color), ("Толщина", weight), ("Размер букв, %", size))):
                grid.attach(Gtk.Label(label=label, xalign=0, width_chars=14), 0, n, 1, 1)
                item.set_hexpand(True)
                calm_scroll(item)
                grid.attach(item, 1, n, 1, 1)
            back = Gtk.Button(label="Вернуть исходный шрифт", halign=Gtk.Align.START)

            def reset(_b, r=role):
                for k, v in FONT.items():
                    keep(f"{r}_{k}", v)
                GLib.idle_add(lambda: self.fill(kind) if self.kind == kind and not self.gone else None)
            back.connect("clicked", reset)
            grid.attach(back, 0, 4, 2, 1)
            grid.show_all()
            pages.add_titled(grid, role, name)
        pages.set_visible_child_name(self.role)
        pages.connect("notify::visible-child-name", lambda p, _a: setattr(self, "role", p.get_visible_child_name() or self.role))
        return box

    def fill(self, kind):
        for c in self.right.get_children():
            c.destroy()
        conf, w = self.app.conf.data[kind], self.app.shown.get(kind)
        head = Gtk.Label(xalign=0)
        head.set_markup(f"<b>{GLib.markup_escape_text(title_of(kind))}</b>")
        self.right.pack_start(head, False, False, 0)
        grid = Gtk.Grid(column_spacing=14, row_spacing=12)

        def line(n, name, item):
            grid.attach(Gtk.Label(label=name, xalign=0, valign=Gtk.Align.CENTER), 0, n, 1, 1)
            item.set_hexpand(True)
            grid.attach(item, 1, n, 1, 1)
        sliders = {}
        for n, (key, name, lo, hi) in enumerate((("size", "Размер, %", 50, 250),
                                                 ("alpha", "Непрозрачность, %", 20, 100),
                                                 ("glass", "Стеклянная рамка, %", 0, 100))):
            s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 5)
            s.set_value(conf[key])
            s.set_value_pos(Gtk.PositionType.RIGHT)
            s.set_digits(0)
            calm_scroll(s)

            def move(sc, k=key):
                conf[k] = int(sc.get_value())
                shown = self.app.shown.get(kind)
                if shown:
                    shown.apply()
                    if k == "size":
                        shown.place()
                self.save_later()
            s.connect("value-changed", move)
            sliders[key] = s
            line(n, name, s)
        n = 3
        if w:
            for name, item in w.options(self):
                line(n, name, item)
                n += 1
        self.right.pack_start(grid, False, False, 0)
        if WIDGETS[kind_of(kind)].letters:
            self.right.pack_start(self.fonts(kind, conf), False, False, 0)
        buttons = Gtk.Box(spacing=8)
        none = Gtk.Button(label="Убрать рамку")
        none.connect("clicked", lambda _b: sliders["glass"].set_value(0))
        every = Gtk.Button(label="Такой же вид всем")

        def to_all(_b):
            for other, c in self.app.conf.data.items():
                for k in LOOK:
                    c[k] = conf[k]
                if other in self.app.shown:
                    self.app.shown[other].apply()
                    self.app.shown[other].place()
            self.app.conf.save()
        every.connect("clicked", to_all)
        buttons.pack_start(none, False, False, 0)
        buttons.pack_start(every, False, False, 0)
        self.right.pack_start(buttons, False, False, 0)
        tip = Gtk.Label(xalign=0, label="Виджет можно перетащить мышью, а за правый нижний угол растянуть. Буквы растут, "
                        "пока помещаются: если места мало, растяните виджет. Правая кнопка открывает меню."
                        if w else "Виджет выключен. Включите его слева, чтобы увидеть все настройки.")
        tip.set_line_wrap(True)
        tip.set_max_width_chars(36)
        tip.get_style_context().add_class("dim-label")
        self.right.pack_start(tip, False, False, 0)
        self.right.show_all()


# ---------------------------------------------------------------- программа
class App(Gtk.Application):
    def __init__(self):
        # у каждого экрана свои виджеты: сеанс RDP и обычный вход не мешают друг другу
        # «:10» и «:10.0» — один и тот же экран; без этого запустилась бы вторая копия программы
        screen = re.sub(r"\W", "_", re.sub(r"\.\d+$", "", os.environ.get("DISPLAY", "0")))
        super().__init__(application_id=f"uk.avix.Widgets.d{screen}",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.conf = None
        self.shown = {}
        self.settings = None
        self.stage = None

    def keep_places(self):
        """Панель или размер экрана изменились позже, чем виджеты встали на места: поставить их заново."""
        for w in self.shown.values():
            a = w.stage()
            now = (a.x, a.y, a.width, a.height)
            if now != self.stage:
                self.stage = now
                for each in self.shown.values():
                    each.place()
            break
        return True

    def do_command_line(self, cl):
        args = cl.get_arguments()
        if self.conf is None:
            self.conf = Conf()
            for kind, c in self.conf.data.items():
                if c["on"]:
                    self.open(kind)
            self.placer = Placer(lambda: [w.rect() for w in self.shown.values()],
                                 lambda: next(iter(self.shown.values())).get_scale_factor() if self.shown else 1)
            self.paste = PasteProgress()
            self.dock_progress = DockProgress()
            GLib.timeout_add(2000, self.keep_places)
        if "--settings" in args:
            self.open_settings()
        if "--menu" in args:
            self.quick_menu()
        return 0

    def quick_menu(self):
        """Список под мышью (пункт в меню рабочего стола): выбранный виджет сразу встаёт на это место."""
        seat = Gdk.Display.get_default().get_default_seat()
        root = Gdk.Screen.get_default().get_root_window()
        _w, x, y, _m = root.get_device_position(seat.get_pointer())
        self.menu = m = Gtk.Menu()
        for kind in sorted(WIDGETS, key=lambda k: k != "note"):     # заметку добавляют чаще всего
            i = Gtk.MenuItem(label=WIDGETS[kind].title)
            i.connect("activate", lambda _i, k=kind: self.add(k, (x, y)))
            m.append(i)
        m.append(Gtk.SeparatorMenuItem())
        i = Gtk.MenuItem(label="Настроить виджеты…")
        i.connect("activate", lambda _i: self.open_settings())
        m.append(i)
        m.show_all()
        self.hold()             # виджетов может не быть ни одного: не закрыться, пока выбирают
        tries = [10]

        def closed(*_a):
            GLib.timeout_add(1000, lambda: self.release() and False)

        def show():
            # меню рабочего стола ещё закрывается и держит мышь — попробовать чуть позже
            tries[0] -= 1
            spot = Gdk.Rectangle()
            spot.x, spot.y, spot.width, spot.height = x, y, 1, 1
            m.popup_at_rect(root, spot, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_WEST, None)
            if m.get_visible():
                m.connect("selection-done", closed)
                return False
            if tries[0] <= 0:
                closed()
                return False
            return True
        if show():
            GLib.timeout_add(100, show)

    def open(self, kind):
        if kind not in self.shown:
            w = WIDGETS[kind_of(kind)](self, kind)
            self.shown[kind] = w
            self.add_window(w)

    def switch(self, kind, on):
        self.conf.data[kind]["on"] = on
        self.conf.save()
        if on:
            self.open(kind)
        elif kind in self.shown:
            self.shown.pop(kind).destroy()
        if self.settings:
            self.settings.refresh()

    def add(self, kind, spot=None):
        """Кнопка «+»: ещё один такой виджет. Если самого виджета на столе нет — включить его.

        spot — точка экрана из меню рабочего стола: виджет встаёт туда, а в заметку можно сразу писать."""
        old = spot and kind == "note" and self.conf.data[kind]["text"].strip()     # убранная заметка с текстом
        if not self.conf.data[kind]["on"] and not old:
            key = kind
        else:
            key = next((f"{kind}-{n}" for n in range(2, 100) if f"{kind}-{n}" not in self.conf.data), None)
            if key is None:
                return
            self.conf.data[key] = {**self.conf.data[kind], "fx": None, "fy": None, "locked": False,
                                   **WIDGETS[kind].own}
        self.switch(key, True)
        if spot:
            w = self.shown[key]
            a, fw, fh = w.free_space()
            w.conf["fx"] = round(min(max((spot[0] - a.x) / fw, 0.0), 1.0), 4)
            w.conf["fy"] = round(min(max((spot[1] - a.y) / fh, 0.0), 1.0), 4)
            w.place()
            self.conf.save()
            if kind == "note":
                GLib.timeout_add(200, lambda: w.alive and not w.view and w.edit() and False)
        if self.settings:
            self.settings.select(key)

    def remove(self, key):
        if key in self.shown:
            self.shown.pop(key).destroy()
        self.conf.data.pop(key, None)
        self.conf.save()
        if self.settings:
            self.settings.refresh()

    def open_settings(self, kind=None):
        if not self.settings:
            self.settings = Settings(self)
            self.add_window(self.settings)
            self.settings.show_all()
            self.settings.select(kind or next(iter(WIDGETS)))
        elif kind:
            self.settings.select(kind)
        self.settings.present()


def main():
    # Класс окна: по нему picom не рисует вокруг прозрачных виджетов тень («рамку») и анимации.
    # Одного set_prgname мало: Gtk берёт класс из имени файла ещё при импорте.
    GLib.set_prgname("avix-widgets")
    Gdk.set_program_class("Avix-widgets")
    return App().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
