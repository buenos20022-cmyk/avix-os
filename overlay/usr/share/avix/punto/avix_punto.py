#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 AVIX OS contributors.
"""AVIX Punto — автопереключение раскладки (английская ⇄ русская), способ ввода IBus.

Как работает. Слово, пока его печатают, держится в предварительном вводе IBus без подчёркивания —
на экране это обычный текст. Когда слово кончилось (пробел, Enter, Tab, знак, цифра), оно проверяется:
  1. словари LibreOffice (hunspell ru_RU, en_US): набранное — не слово, а то же в другой раскладке — слово;
  2. если слова нет ни в одном словаре: в набранном есть пара букв, которой в его языке не бывает,
     а в варианте такой пары нет (пары собраны из тех же словарей; так делал X Neural Switcher, «proto»);
  3. иначе ничего не трогаем.
Исправленное слово отдаётся программе целиком, без стирания Backspace-ами, и переключается раскладка.
Backspace сразу после исправления возвращает как было. В исключения слово попадает, только если его вернули
дважды за сеанс: один раз Backspace часто жмут, чтобы просто стереть пробел.

Настройки: ~/.config/avix/punto.json — {"enabled": true, "never": [...]}; переключатель в «Раскладка клавиатуры».
По умолчанию выключен: вместе с Punto Switcher на компьютере, с которого подключаются по RDP, они мешают друг другу.
Запуск: IBus сам по /usr/share/ibus/component/avix-punto.xml (--ibus); для проверки без перезапуска IBus —
без аргументов: регистрирует себя в уже работающем ibus-daemon.
Набранный текст никуда не пишется.
"""
import ctypes
import json
import os
import subprocess
import sys

import gi
gi.require_version("IBus", "1.0")
from gi.repository import Gio, GLib, GObject, IBus

NAME = "avix-punto"
CONF = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "avix", "punto.json")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "avix-punto")
DICTS = {"ru": "/usr/share/hunspell/ru_RU", "en": "/usr/share/hunspell/en_US"}

# одна и та же клавиша в английской (us) и русской (ru) раскладке
EN = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./" + '~QWERTYUIOP{}ASDFGHJKL:"ZXCVBNM<>?'
RU = "ёйцукенгшщзхъфывапролджэячсмитьбю." + "ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
TO_RU = dict(zip(EN, RU))
TO_EN = dict(zip(RU, EN))
WORD_PUNCT = set("[];',.`{}:\"<>~")      # в английской раскладке это русские буквы х ъ ж э б ю ё


def is_cyr(c):
    return "а" <= c.lower() <= "я" or c in "ёЁ"


def is_lat(c):
    return "a" <= c.lower() <= "z"


def core(word):
    """Слово без знаков по краям."""
    i, j = 0, len(word)
    while i < j and not word[i].isalpha():
        i += 1
    while j > i and not word[j - 1].isalpha():
        j -= 1
    return word[i:j]


class Speller:
    def __init__(self):
        self.h = {}
        self.enc = {}
        try:
            lib = ctypes.CDLL("libhunspell-1.7.so.0")
            lib.Hunspell_create.restype = ctypes.c_void_p
            lib.Hunspell_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
            lib.Hunspell_spell.restype = ctypes.c_int
            lib.Hunspell_spell.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.Hunspell_get_dic_encoding.restype = ctypes.c_char_p
            lib.Hunspell_get_dic_encoding.argtypes = [ctypes.c_void_p]
            self.lib = lib
        except OSError:
            self.lib = None
            return
        for lang, base in DICTS.items():
            if os.path.exists(base + ".dic") and os.path.exists(base + ".aff"):
                h = lib.Hunspell_create((base + ".aff").encode(), (base + ".dic").encode())
                if h:
                    self.h[lang] = h
                    self.enc[lang] = (lib.Hunspell_get_dic_encoding(h) or b"UTF-8").decode()

    def ok(self, lang, word):
        h = self.h.get(lang)
        if not h or not word:
            return False
        try:
            return bool(self.lib.Hunspell_spell(h, word.encode(self.enc[lang])))
        except (UnicodeEncodeError, LookupError):
            return False


class Pairs:
    """Пары букв, которые встречаются в словах языка. Чего нет — «невозможное сочетание» (proto у xneur)."""

    def __init__(self):
        self.seen = {}
        path = os.path.join(CACHE, "pairs.json")
        try:
            with open(path, encoding="utf-8") as f:
                self.seen = {k: set(v) for k, v in json.load(f).items()}
            return
        except (OSError, ValueError):
            pass
        for lang, base in DICTS.items():
            letters = is_cyr if lang == "ru" else is_lat
            seen = set()
            try:
                enc = "UTF-8"
                with open(base + ".aff", "rb") as f:
                    for line in f:
                        if line.startswith(b"SET "):
                            enc = line.split()[1].decode()
                            break
                with open(base + ".dic", encoding=enc, errors="ignore") as f:
                    next(f, None)
                    for line in f:
                        w = line.split("/", 1)[0].split()[0].lower() if line.strip() else ""
                        if len(w) < 2 or not all(letters(c) for c in w):
                            continue
                        for a, b in zip(w, w[1:]):
                            seen.add(a + b)
            except OSError:
                continue
            if seen:
                self.seen[lang] = seen
        try:
            os.makedirs(CACHE, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({k: sorted(v) for k, v in self.seen.items()}, f)
        except OSError:
            pass

    def bad(self, lang, word):
        seen = self.seen.get(lang)
        if not seen:
            return False
        w = word.lower()
        return any((a + b) not in seen for a, b in zip(w, w[1:]))


class Brain:
    def __init__(self):
        self.spell = Speller()
        self.pairs = Pairs()

    def decide(self, word, never):
        """Вернуть исправленное слово или None.
        Точка или запятая в конце, набранные на «ю»/«б»: сначала пробуем слово без них, знак оставляем как есть
        («ntcn.» → «тест.», а не «тестю»)."""
        tail = len(word)
        while tail > 0 and word[tail - 1] in ".,;:":
            tail -= 1
        if 0 < tail < len(word):
            head = self._decide(word[:tail], never)
            if head:
                return head + word[tail:]
        return self._decide(word, never)

    SHORT = {"ru": set("да не он мы вы ты на по за из от до то же ли бы во со ко уж их её ее но ну я".split()),
             "en": set("is it in on at to of we he me my no so do go up an as be by if or us am oh ok hi".split())}

    def known(self, lang, word):
        """Слово есть в словаре. Имена и названия там с большой буквы, а пишут их и строчными: «linux», «москва»."""
        return self.spell.ok(lang, word) or (len(word) >= 4 and word.islower()
                                             and self.spell.ok(lang, word.capitalize()))

    def _decide(self, word, never):
        c = core(word)
        if len(c) < 2 or any(ch.isdigit() for ch in word) or word.lower() in never or c.lower() in never:
            return None
        if all(is_lat(ch) or ch in WORD_PUNCT for ch in word):
            src, dst, table = "en", "ru", TO_RU
        elif all(is_cyr(ch) or not ch.isalpha() for ch in word):
            src, dst, table = "ru", "en", TO_EN
        else:
            return None                                  # смесь букв — не трогаем
        alt = "".join(table.get(ch, ch) for ch in word)
        ca = core(alt)
        if len(ca) < 2 or ca.upper() == ca and len(ca) <= 4 and c.upper() == c:
            return None                                  # сокращения капсом не трогаем
        if self.known(src, c):
            return None
        if len(c) == 2:                                  # двухбуквенные — только частые слова (в коде и командах много таких)
            return alt if ca.lower() in self.SHORT[dst] and c.lower() not in self.SHORT[src] else None
        if self.known(dst, ca):
            return alt
        if len(c) >= 4 and self.pairs.bad(src, c) and not self.pairs.bad(dst, ca):
            return alt
        return None


class Xkb:
    """Переключить раскладку X11 (группу xkb) на ту, где нужные буквы."""

    def __init__(self):
        self.dpy = None
        try:
            self.x = ctypes.CDLL("libX11.so.6")
            self.x.XOpenDisplay.restype = ctypes.c_void_p
            self.x.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x.XkbLockGroup.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
            self.x.XFlush.argtypes = [ctypes.c_void_p]
            self.dpy = self.x.XOpenDisplay(None)
        except OSError:
            pass

    def layouts(self):
        try:
            out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=2).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
        for line in out.splitlines():
            if line.startswith("layout:"):
                return [x.strip() for x in line.split(":", 1)[1].split(",")]
        return []

    def switch(self, lang):
        if not self.dpy:
            return
        names = self.layouts()
        want = "ru" if lang == "ru" else "us"
        for i, n in enumerate(names):
            if n.split("(")[0] == want or (want == "us" and n.split("(")[0] in ("us", "gb", "en")):
                self.x.XkbLockGroup(self.dpy, 0x100, i)
                self.x.XFlush(self.dpy)
                return


BRAIN = None
XKB = None


class Conf:
    def __init__(self):
        self.mtime = None
        self.enabled = False            # пока пользователь не включит сам
        self.never = set()
        self.load()

    def load(self):
        try:
            m = os.stat(CONF).st_mtime
        except OSError:
            self.mtime, self.enabled, self.never = None, False, set()
            return
        if m == self.mtime:
            return
        self.mtime = m
        try:
            with open(CONF, encoding="utf-8") as f:
                d = json.load(f)
            self.enabled = bool(d.get("enabled", False))
            self.never = {str(w).lower() for w in d.get("never", [])}
        except (OSError, ValueError, AttributeError):
            pass

    def add_never(self, word):
        self.save(word=word)

    def save(self, enabled=None, word=None):
        try:
            with open(CONF, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        lst = d.get("never") or []
        if word and word.lower() not in [str(x).lower() for x in lst]:
            lst.append(word.lower())
        d["never"] = lst
        d.setdefault("enabled", self.enabled)
        if enabled is not None:
            d["enabled"] = enabled
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        tmp = CONF + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CONF)
        self.load()


CONFIG = None
M = IBus.ModifierType
BOUNDARY_UNDO = {IBus.KEY_space}


class Engine(IBus.Engine):
    __gtype_name__ = "AvixPuntoEngine"
    undone = set()            # слова, которые уже возвращали в этом сеансе; общий для всех окон, на диск не пишется

    def __init__(self):
        super().__init__()
        self.buf = ""
        self.caps = 0
        self.last = None          # (исходное, исправленное, граница, язык исходного) — для отмены Backspace-ом

    # ---------- предварительный ввод
    def _show(self):
        if not self.buf:
            self.hide_preedit_text()
            return
        t = IBus.Text.new_from_string(self.buf)
        attrs = IBus.AttrList()
        attrs.append(IBus.Attribute.new(IBus.AttrType.UNDERLINE, IBus.AttrUnderline.NONE, 0, len(self.buf)))
        t.set_attributes(attrs)
        self.update_preedit_text_with_mode(t, len(self.buf), True, IBus.PreeditFocusMode.COMMIT)

    def _flush(self, fix=False):
        """Отдать слово программе. fix=True — сначала проверить раскладку."""
        word, self.buf = self.buf, ""
        if not word:
            return None
        out = None
        if fix:
            CONFIG.load()
            if CONFIG.enabled:
                out = BRAIN.decide(word, CONFIG.never)
        self.hide_preedit_text()
        self.commit_text(IBus.Text.new_from_string(out or word))
        if out:
            XKB.switch("ru" if any(is_cyr(c) for c in out) else "en")
        return (word, out) if out else None

    # ---------- клавиши
    def do_process_key_event(self, keyval, keycode, state):
        if state & M.RELEASE_MASK:
            return False
        CONFIG.load()
        if not CONFIG.enabled or not (self.caps & IBus.Capabilite.PREEDIT_TEXT):
            if self.buf:
                self._flush()
            return False
        last, self.last = self.last, None
        if state & (M.CONTROL_MASK | M.MOD1_MASK | M.SUPER_MASK | M.MOD4_MASK | M.HYPER_MASK | M.META_MASK):
            self._flush()
            return False
        if keyval == IBus.KEY_BackSpace:
            if self.buf:
                self.buf = self.buf[:-1]
                self._show()
                return True
            if last:
                self._undo(last)
                return True
            return False
        ch = IBus.keyval_to_unicode(keyval)
        if ch and (ch.isalpha() or (ch in WORD_PUNCT and self.buf)) and not ch.isdigit():
            self.buf += ch
            self._show()
            return True
        if ch and ch in WORD_PUNCT and not self.buf:
            self.buf = ch                     # «,» в начале слова — тоже может быть «б»
            self._show()
            return True
        # граница слова: пробел, Enter, Tab, знаки, цифры, стрелки и прочее
        done = self._flush(fix=bool(ch) or keyval in (IBus.KEY_Return, IBus.KEY_KP_Enter, IBus.KEY_Tab))
        if done and keyval in BOUNDARY_UNDO:
            self.last = (done[0], done[1], ch, None)
        return False

    def _undo(self, last):
        orig, fixed, boundary, _ = last
        n = len(fixed) + len(boundary or "")
        if self.caps & IBus.Capabilite.SURROUNDING_TEXT:
            self.delete_surrounding_text(-n, n)
            self.commit_text(IBus.Text.new_from_string(orig + (boundary or "")))
        else:
            for _ in range(n):
                self.forward_key_event(IBus.KEY_BackSpace, 14, 0)
                self.forward_key_event(IBus.KEY_BackSpace, 14, M.RELEASE_MASK)
            GLib.timeout_add(80, lambda: (self.commit_text(IBus.Text.new_from_string(orig + (boundary or ""))), False)[1])
        XKB.switch("ru" if any(is_cyr(c) for c in orig) else "en")
        word = (core(orig) or orig).lower()
        if word not in self.undone:
            self.undone.add(word)
            return
        try:
            CONFIG.add_never(word)
        except OSError:
            pass

    def do_set_capabilities(self, caps):
        self.caps = caps

    def do_focus_out(self):
        self.buf = ""            # предварительный ввод программа сама оставит (режим COMMIT)
        self.last = None

    def do_reset(self):
        if self.buf:
            self._flush()
        self.last = None

    def do_disable(self):
        if self.buf:
            self._flush()


class Tray:
    """Значок в верхней панели (StatusNotifierItem): видно, включён ли Punto.
    Щелчок включает и выключает, правый щелчок — меню (com.canonical.dbusmenu) с настройками.
    Рисует его панель, отдельного процесса и GTK здесь не нужно."""
    XML = """<node><interface name="org.kde.StatusNotifierItem">
      <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
      <property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
      <property name="IconName" type="s" access="read"/><property name="IconThemePath" type="s" access="read"/>
      <property name="ToolTip" type="(sa(iiay)ss)" access="read"/><property name="ItemIsMenu" type="b" access="read"/>
      <property name="Menu" type="o" access="read"/>
      <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
      <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
      <signal name="NewIcon"/><signal name="NewToolTip"/>
    </interface><interface name="com.canonical.dbusmenu">
      <property name="Version" type="u" access="read"/><property name="Status" type="s" access="read"/>
      <property name="TextDirection" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
      <method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
        <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
      <method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
        <arg type="a(ia{sv})" direction="out"/></method>
      <method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/>
        <arg type="v" direction="out"/></method>
      <method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
        <arg type="u" direction="in"/></method>
      <method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
      <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
      <method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/>
        <arg type="ai" direction="out"/></method>
      <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
    </interface></node>"""
    MENU = "/StatusNotifierItem/Menu"
    WATCHER = "org.kde.StatusNotifierWatcher"

    def __init__(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            item, menu = Gio.DBusNodeInfo.new_for_xml(self.XML).interfaces
            self.bus.register_object("/StatusNotifierItem", item, self.call, self.prop, None)
            self.bus.register_object(self.MENU, menu, self.menu_call, self.menu_prop, None)
            self.revision = 1
        except GLib.Error as e:
            print("avix-punto: значка не будет:", e.message, file=sys.stderr)
            return
        # панель может появиться позже нас или перезапуститься — тогда значок ставится заново
        Gio.bus_watch_name_on_connection(self.bus, self.WATCHER, Gio.BusNameWatcherFlags.NONE, self.show, None)
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        self.watch = Gio.File.new_for_path(CONF).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.watch.connect("changed", lambda *_a: self.refresh())

    def show(self, *_a):
        self.bus.call(self.WATCHER, "/StatusNotifierWatcher", self.WATCHER, "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, 3000, None, None)

    def refresh(self):
        CONFIG.load()
        for name in ("NewIcon", "NewToolTip"):
            self.bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", name, None)
        self.revision += 1
        self.bus.emit_signal(None, self.MENU, "com.canonical.dbusmenu", "LayoutUpdated",
                             GLib.Variant("(ui)", (self.revision, 0)))

    def prop(self, _bus, _sender, _path, _iface, name):
        on = CONFIG.enabled
        tip = ("AVIX Punto включён", "Исправляет слова, набранные не в той раскладке") if on else \
              ("AVIX Punto выключен", "Раскладка сама не исправляется")
        return {"Category": GLib.Variant("s", "ApplicationStatus"), "Id": GLib.Variant("s", NAME),
                "Title": GLib.Variant("s", "AVIX Punto"), "Status": GLib.Variant("s", "Active"),
                "IconName": GLib.Variant("s", "avix-punto-on" if on else "avix-punto-off"),
                "IconThemePath": GLib.Variant("s", os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")),
                "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], tip[0], tip[1] + ".\nЩелчок — "
                                        + ("выключить" if on else "включить") + ", правый щелчок — настройки.")),
                "ItemIsMenu": GLib.Variant("b", False), "Menu": GLib.Variant("o", self.MENU)}[name]

    def toggle(self):
        CONFIG.load()
        try:
            CONFIG.save(enabled=not CONFIG.enabled)
        except OSError as e:
            print("avix-punto:", e, file=sys.stderr)
        self.refresh()

    @staticmethod
    def settings():
        try:
            subprocess.Popen(["avix-keyboard"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError as e:
            print("avix-punto:", e, file=sys.stderr)

    def call(self, _bus, _sender, _path, _iface, method, _args, reply):
        (self.toggle if method == "Activate" else self.settings)()
        reply.return_value(None)

    # ---------- меню по правому щелчку
    def items(self):
        return {0: {"children-display": GLib.Variant("s", "submenu")},
                1: {"label": GLib.Variant("s", "Исправлять раскладку"), "toggle-type": GLib.Variant("s", "checkmark"),
                    "toggle-state": GLib.Variant("i", int(CONFIG.enabled))},
                2: {"type": GLib.Variant("s", "separator")},
                3: {"label": GLib.Variant("s", "Раскладка клавиатуры…")}}

    def menu_prop(self, _bus, _sender, _path, _iface, name):
        return {"Version": GLib.Variant("u", 3), "Status": GLib.Variant("s", "normal"),
                "TextDirection": GLib.Variant("s", "ltr"), "IconThemePath": GLib.Variant("as", [])}[name]

    def menu_call(self, _bus, _sender, _path, _iface, method, args, reply):
        items, a = self.items(), args.unpack()
        if method == "GetLayout":
            kids = [GLib.Variant("(ia{sv}av)", (n, items[n], [])) for n in (1, 2, 3)] if a[0] == 0 and a[1] != 0 else []
            reply.return_value(GLib.Variant("(u(ia{sv}av))", (self.revision, (a[0], items.get(a[0], {}), kids))))
        elif method == "GetGroupProperties":
            reply.return_value(GLib.Variant("(a(ia{sv}))", ([(n, items[n]) for n in (a[0] or items) if n in items],)))
        elif method == "GetProperty":
            reply.return_value(GLib.Variant("(v)", (items.get(a[0], {}).get(a[1], GLib.Variant("s", "")),)))
        elif method == "AboutToShow":
            reply.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            reply.return_value(GLib.Variant("(aiai)", ([], [])))
        else:                       # Event — один щелчок, EventGroup — список (так шлёт панель XFCE)
            for e in (a[0] if method == "EventGroup" else [a]):
                if e[1] == "clicked":
                    {1: self.toggle, 3: self.settings}.get(e[0], lambda: None)()
            reply.return_value(GLib.Variant("(ai)", ([],)) if method == "EventGroup" else None)


def main():
    global BRAIN, XKB, CONFIG
    IBus.init()
    bus = IBus.Bus()
    if not bus.is_connected():
        print("avix-punto: нет связи с IBus", file=sys.stderr)
        sys.exit(1)
    BRAIN, XKB, CONFIG = Brain(), Xkb(), Conf()
    loop = GLib.MainLoop()
    bus.connect("disconnected", lambda *a: loop.quit())
    factory = IBus.Factory.new(bus.get_connection())
    factory.add_engine(NAME, GObject.type_from_name("AvixPuntoEngine"))
    if "--ibus" in sys.argv:
        bus.request_name("org.freedesktop.IBus.AvixPunto", 0)
    else:
        comp = IBus.Component(name="org.freedesktop.IBus.AvixPunto", description="AVIX Punto",
                              version="1.0", license="GPL-3.0-or-later", author="AVIX OS",
                              homepage="", command_line="", textdomain="")
        comp.add_engine(IBus.EngineDesc(name=NAME, longname="AVIX Punto", description="Автопереключение раскладки",
                                        language="ru", license="GPL-3.0-or-later", author="AVIX OS",
                                        icon="", layout="default"))
        bus.register_component(comp)
    tray = Tray()      # держать ссылку, пока работает цикл
    loop.run()
    del tray


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--check":
        # проверка без IBus: avix_punto.py --check ghbdtn руддщ ...
        b = Brain()
        for w in sys.argv[2:]:
            print(w, "->", b.decide(w, set()))
        sys.exit(0)
    main()
