#!/usr/bin/env python3
"""AVIX Punto — автоматическое переключение раскладки RU ⇄ EN для AVIX OS (X11).

Как работает:
  * Слушает нажатия клавиш (расширение X RECORD) и помнит набранное слово как
    физические клавиши, а не буквы.
  * Если по ходу набора видно, что раскладка не та («ghbd» → «прив»), или слово
    закончено пробелом и в другой раскладке это явно настоящее слово, — стирает
    набранное, переключает раскладку и повторяет те же клавиши (расширение XTEST).
  * Короткое слово перед исправленным тоже исправляется: «d vfufpby» → «в магазин».
  * Pause/Break или Ctrl+Alt+Пробел: отменить последнее исправление (слово попадёт в
    исключения) или, если исправления не было, перевести последнее слово вручную.
  * Всё сбрасывается при щелчке мышью, стрелках, Home/End, сочетаниях с Ctrl/Alt/Win,
    смене окна — чтобы никогда не стереть чужой текст.
Настройки: ~/.config/avix/punto.json, журнал исправлений: ~/.cache/avix/punto.log.
"""
import ctypes
import ctypes.util
import json
import os
import queue
import subprocess
import sys
import threading
import time

from Xlib import X, XK, display
from Xlib.ext import record, xtest
from Xlib.protocol import rq

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import punto_core as pc  # noqa: E402

CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "avix")
CONF = os.path.join(CONF_DIR, "punto.json")
LOG = os.path.join(os.path.expanduser("~"), ".cache", "avix", "punto.log")
DEFAULTS = {
    "enabled": True,
    "early": True,  # исправлять по ходу набора, не дожидаясь пробела
    "never": [],    # слова, которые не трогать (пополняется отменой)
    "excluded_apps": ["xfce4-terminal", "Xfce4-terminal", "gnome-terminal-server", "xterm",
                      "UXTerm", "konsole", "tilix", "keepassxc", "KeePassXC", "Bitwarden",
                      "1Password", "rustdesk"],
}

SHIFT, LOCK, CTRL, ALT, SUPER = X.ShiftMask, X.LockMask, X.ControlMask, X.Mod1Mask, X.Mod4Mask


def load_conf():
    conf = json.loads(json.dumps(DEFAULTS))
    try:
        with open(CONF, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            conf.update({k: data[k] for k in DEFAULTS if k in data})
    except (OSError, ValueError):
        pass
    return conf


def save_conf(conf):
    try:
        os.makedirs(CONF_DIR, exist_ok=True)
        tmp = CONF + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CONF)
    except OSError:
        pass


def log(text):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


# --- XKB через libX11: какая раскладка сейчас и переключение --------------------
class XkbState(ctypes.Structure):
    _fields_ = [("group", ctypes.c_ubyte), ("locked_group", ctypes.c_ubyte),
                ("base_group", ctypes.c_ushort), ("latched_group", ctypes.c_short),
                ("mods", ctypes.c_ubyte), ("base_mods", ctypes.c_ubyte),
                ("latched_mods", ctypes.c_ubyte), ("locked_mods", ctypes.c_ubyte),
                ("compat_state", ctypes.c_ubyte), ("grab_mods", ctypes.c_ubyte),
                ("compat_grab_mods", ctypes.c_ubyte), ("lookup_mods", ctypes.c_ubyte),
                ("compat_lookup_mods", ctypes.c_ubyte), ("ptr_buttons", ctypes.c_ushort)]


class Xkb:
    USE_CORE_KBD = 0x0100

    def __init__(self):
        self.lib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
        self.lib.XOpenDisplay.restype = ctypes.c_void_p
        self.lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.lib.XkbGetState.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(XkbState)]
        self.lib.XkbLockGroup.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        self.lib.XFlush.argtypes = [ctypes.c_void_p]
        self.lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.dpy = self.lib.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("нет доступа к экрану X")

    def group(self):
        st = XkbState()
        self.lib.XkbGetState(self.dpy, self.USE_CORE_KBD, ctypes.byref(st))
        return st.group

    def lock_group(self, g):
        self.lib.XkbLockGroup(self.dpy, self.USE_CORE_KBD, g)
        self.lib.XSync(self.dpy, 0)


def layout_groups():
    """{номер группы XKB: 'en'|'ru'} по `setxkbmap -query` (us,ru → {0: en, 1: ru})."""
    try:
        out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    groups = {}
    for line in out.splitlines():
        if line.startswith("layout:"):
            for i, name in enumerate(line.split(":", 1)[1].strip().split(",")):
                name = name.strip()
                if name in ("us", "gb", "en"):
                    groups.setdefault("en", i)
                elif name == "ru":
                    groups.setdefault("ru", i)
    return {v: k for k, v in groups.items()} if len(groups) == 2 else {}


class Key:
    """Физическая клавиша набранного слова."""
    __slots__ = ("code", "shift", "en", "ru")

    def __init__(self, code, shift, en, ru):
        self.code, self.shift, self.en, self.ru = code, shift, en, ru

    def char(self, lang):
        return self.en if lang == "en" else self.ru


class Punto:
    def __init__(self, model):
        self.model = model
        self.conf = load_conf()
        self.never = set(w.lower() for w in self.conf["never"])
        self.rec = display.Display()   # соединение для X RECORD
        self.ctl = display.Display()   # соединение для XTEST и окон
        if not self.ctl.has_extension("XTEST") or not self.rec.has_extension("RECORD"):
            raise RuntimeError("нет расширений XTEST/RECORD")
        self.xkb = Xkb()
        self.groups = layout_groups()
        self.lang_group = {v: k for k, v in self.groups.items()}
        self.keymap = self.build_keymap()
        kc = self.ctl.keysym_to_keycode
        self.code_shift = kc(XK.XK_Shift_L)
        self.code_bs = kc(XK.XK_BackSpace)
        self.code_space = kc(XK.XK_space)
        self.reset_codes = {kc(getattr(XK, "XK_" + n)) for n in (
            "Left", "Right", "Up", "Down", "Home", "End", "Page_Up", "Page_Down", "Delete",
            "Escape", "Return", "KP_Enter", "Tab", "Insert", "F1", "F2", "F3", "F4", "F5",
            "F6", "F7", "F8", "F9", "F10", "F11", "F12")}
        self.hotkey_codes = {kc(XK.XK_Pause), kc(XK.XK_Break)} - {0}
        self.ignore = 0          # сколько наших собственных нажатий пропустить
        self.word = []           # клавиши текущего слова
        self.word_group = None
        self.prev = None         # (клавиши, группа) предыдущего слова, если между ними один пробел
        self.last_fix = None     # последнее исправление — для отмены
        self.last_word = None    # последнее законченное слово — для ручного перевода
        self.window = None
        self.requests = queue.Queue()

    # --- клавиатура --------------------------------------------------------
    def build_keymap(self):
        """keycode → (en, ru): по латинскому символу клавиши в первой группе."""
        mapping = {}
        first = self.ctl.display.info.min_keycode
        count = self.ctl.display.info.max_keycode - first + 1
        syms = self.ctl.get_keyboard_mapping(first, count)
        en_lower = pc.EN_KEYS[:34]
        for i, row in enumerate(syms):
            if not row or not row[0]:
                continue
            s = XK.keysym_to_string(row[0])
            if s and len(s) == 1 and s in en_lower:
                j = en_lower.index(s)
                mapping[first + i] = j
        return mapping

    def key_of(self, code, state):
        j = self.keymap.get(code)
        if j is None:
            return None
        shift = bool(state & SHIFT)
        upper = shift != bool(state & LOCK)  # Caps Lock меняет регистр букв
        en = pc.EN_KEYS[j + 34] if shift else pc.EN_KEYS[j]
        ru = pc.RU_KEYS[j]
        if en.isalpha():
            en = en.upper() if upper else en.lower()
        if ru.isalpha():
            ru = ru.upper() if upper else ru.lower()
        elif shift:
            ru = pc.RU_KEYS[j + 34]
        return Key(code, shift, en, ru)

    # --- состояние ---------------------------------------------------------
    def reset(self, keep_fix=False):
        self.word = []
        self.word_group = None
        self.prev = None
        if not keep_fix:
            self.last_fix = None
            self.last_word = None

    def active_window_class(self):
        try:
            root = self.ctl.screen().root
            atom = self.ctl.intern_atom("_NET_ACTIVE_WINDOW")
            prop = root.get_full_property(atom, X.AnyPropertyType)
            if not prop or not prop.value:
                return None, ""
            wid = prop.value[0]
            win = self.ctl.create_resource_object("window", wid)
            cls = win.get_wm_class() or ("", "")
            return wid, " ".join(cls)
        except Exception:  # noqa: BLE001 — окно могло закрыться
            return None, ""

    def excluded(self, cls):
        return any(app and app in cls.split() for app in self.conf["excluded_apps"])

    # --- вывод -------------------------------------------------------------
    def tap(self, code, shift=False):
        if shift:
            xtest.fake_input(self.ctl, X.KeyPress, self.code_shift)
            self.ignore += 1
        xtest.fake_input(self.ctl, X.KeyPress, code)
        xtest.fake_input(self.ctl, X.KeyRelease, code)
        self.ignore += 1
        if shift:
            xtest.fake_input(self.ctl, X.KeyRelease, self.code_shift)

    def retype(self, erase, keys_then_lang):
        """Стереть erase символов, затем для каждой пары (клавиши, язык) переключить
        раскладку и набрать клавиши. Клавиша None — пробел."""
        for _ in range(erase):
            self.tap(self.code_bs)
        cur = None
        for keys, lang in keys_then_lang:
            if lang != cur:
                self.ctl.sync()
                self.xkb.lock_group(self.lang_group[lang])
                cur = lang
            for k in keys:
                if k is None:
                    self.tap(self.code_space)
                else:
                    self.tap(k.code, k.shift)
        self.ctl.sync()

    @staticmethod
    def text(keys, lang):
        return "".join(" " if k is None else k.char(lang) for k in keys)

    # --- решения -----------------------------------------------------------
    def fix(self, keys, lang, with_space, reason):
        """Исправить слово keys, набранное в раскладке lang, на другую раскладку."""
        other = pc.OTHER[lang]
        typed = self.text(keys, lang)
        if typed.lower() in self.never:
            return False
        plan = [(keys, other)]
        erase = len(keys) + (1 if with_space else 0)
        before = ""
        if self.prev is not None:
            pkeys, plang = self.prev
            if plang == lang:
                ptyped = self.text(pkeys, lang)
                if ptyped.lower() not in self.never and self.model.decide_short_before(ptyped, lang):
                    plan = [(pkeys + [None] + keys, other)]
                    erase += len(pkeys) + 1
                    before = ptyped + " "
        if with_space:
            plan[-1] = (plan[-1][0] + [None], other)
        self.retype(erase, plan)
        fixed = self.text(plan[-1][0], other)
        log(f"{reason}: {before}{typed} → {fixed.strip()}")
        self.last_fix = {"keys": plan[-1][0], "from": lang, "to": other}
        self.prev = None
        return True

    def on_word_end(self):
        """Пробел после слова (пробел уже напечатан)."""
        keys, g = self.word, self.word_group
        self.word, self.word_group = [], None
        if not keys or g not in self.groups:
            self.prev = None
            return
        lang = self.groups[g]
        typed = self.text(keys, lang)
        self.last_word = (keys, lang)
        live = self.last_fix if self.last_fix and self.last_fix.get("live") else None
        if live:
            # слово исправили по ходу набора и дописали: отмена (Pause) вернёт всё слово
            # в исходную раскладку и запомнит его как исключение
            self.last_fix = {"keys": keys + [None], "from": live["from"], "to": lang}
            self.last_word = None
            self.prev = (keys, lang)
            return
        if self.conf["enabled"] and typed.lower() not in self.never:
            if self.model.decide_word(typed, lang):
                self.last_word = None
                self.fix(keys, lang, True, "слово")
                return
        self.last_fix = None
        self.prev = (keys, lang)

    def on_letter(self):
        if not (self.conf["enabled"] and self.conf["early"]):
            return
        lang = self.groups.get(self.word_group)
        if lang is None:
            return
        typed = self.text(self.word, lang)
        low = typed.lower()
        if any(w.startswith(low) for w in self.never):
            return  # начало слова-исключения: ждём конца слова
        if self.model.decide_prefix(typed, lang):
            keys = self.word
            if self.fix(keys, lang, False, "по ходу"):
                self.word_group = self.lang_group[pc.OTHER[lang]]
                self.last_fix = {"keys": list(keys), "from": lang, "to": pc.OTHER[lang],
                                 "live": True}

    def hotkey(self):
        """Pause / Ctrl+Alt+Пробел: отменить исправление или перевести последнее слово."""
        fx = self.last_fix
        if fx and not self.word:
            keys = fx["keys"]
            real = [k for k in keys if k is not None]
            self.retype(len(keys), [(keys, fx["from"])])
            word = self.text([k for k in real], fx["from"]).strip()
            for part in word.split():
                self.never.add(part.lower())
            self.conf["never"] = sorted(self.never)
            save_conf(self.conf)
            log(f"отмена: {word} (больше не исправлять)")
            self.reset()
            return
        if self.word and self.word_group in self.groups:
            lang = self.groups[self.word_group]
            if fx and fx.get("live"):
                # отмена исправления, сделанного по ходу набора этого же слова
                word = self.text(self.word, fx["from"])
                self.never.add(word.lower())
                self.conf["never"] = sorted(self.never)
                save_conf(self.conf)
                self.retype(len(self.word), [(self.word, fx["from"])])
                log(f"отмена: {word} (больше не исправлять)")
                self.last_fix = None
                self.word_group = self.lang_group[fx["from"]]
                return
            self.fix(self.word, lang, False, "вручную")
            self.word_group = self.lang_group[pc.OTHER[lang]]
            return
        if self.last_word:
            keys, lang = self.last_word
            self.retype(len(keys) + 1, [(keys + [None], pc.OTHER[lang])])
            log(f"вручную: {self.text(keys, lang)} → {self.text(keys, pc.OTHER[lang])}")
            self.reset()

    # --- события X RECORD --------------------------------------------------
    def on_event(self, ev):
        if ev.type == X.ButtonPress:
            self.reset()
            return
        if ev.type != X.KeyPress:
            return
        if self.ignore > 0:
            self.ignore -= 1
            return
        code, state = ev.detail, ev.state
        mods = state & (CTRL | ALT | SUPER)
        if code in self.hotkey_codes or (code == self.code_space and mods == (CTRL | ALT)):
            self.hotkey()
            return
        wid, cls = self.active_window_class()
        if wid != self.window:
            self.window = wid
            self.reset()
        if self.excluded(cls):
            self.reset()
            return
        if mods:
            self.reset()
            return
        if code in self.reset_codes:
            self.reset()
            return
        if code == self.code_bs:
            if self.word:
                self.word.pop()
            else:
                self.reset()
            self.last_fix = None
            return
        if code == self.code_space:
            self.on_word_end()
            return
        key = self.key_of(code, state)
        if key is None:
            # цифры и прочие клавиши: слово закончилось, но не пробелом — ничего не делаем
            self.reset()
            return
        g = self.xkb.group()
        if self.word and g != self.word_group:
            self.reset()
        if not self.word:
            self.word_group = g
            if self.last_fix and not self.last_fix.get("live"):
                self.last_fix = None
        self.word.append(key)
        if len(self.word) > 40:
            self.reset()
            return
        self.on_letter()

    def run(self):
        ctx = self.rec.record_create_context(
            0, [record.AllClients],
            [{"core_requests": (0, 0), "core_replies": (0, 0), "ext_requests": (0, 0, 0, 0),
              "ext_replies": (0, 0, 0, 0), "delivered_events": (0, 0),
              "device_events": (X.KeyPress, X.ButtonPress), "errors": (0, 0),
              "client_started": False, "client_died": False}])

        def callback(reply):
            if reply.category != record.FromServer or reply.client_swapped or not reply.data:
                return
            data = reply.data
            while len(data):
                ev, data = rq.EventField(None).parse_binary_value(data, self.rec.display, None, None)
                try:
                    self.on_event(ev)
                except Exception as e:  # noqa: BLE001 — одна ошибка не должна ронять службу
                    log(f"ошибка: {e!r}")
                    self.reset()

        self.rec.record_enable_context(ctx, callback)


# --- значок в панели ---------------------------------------------------------------
def tray(p):
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    icon = Gtk.StatusIcon()

    def refresh():
        on = p.conf["enabled"]
        icon.set_from_file(os.path.join(HERE, "on.svg" if on else "off.svg"))
        icon.set_tooltip_text("AVIX Punto: " + ("включён" if on else "выключен") +
                              "\nPause или Ctrl+Alt+Пробел — отменить / перевести слово")

    def toggle(key):
        p.conf[key] = not p.conf[key]
        save_conf(p.conf)
        p.reset()
        refresh()

    def menu(_icon, button, time_):
        m = Gtk.Menu()
        on = Gtk.CheckMenuItem(label="Автопереключение раскладки")
        on.set_active(p.conf["enabled"])
        on.connect("toggled", lambda *_: toggle("enabled"))
        early = Gtk.CheckMenuItem(label="Исправлять по ходу набора")
        early.set_active(p.conf["early"])
        early.connect("toggled", lambda *_: toggle("early"))
        journal = Gtk.MenuItem(label="Журнал исправлений")
        journal.connect("activate", lambda *_: subprocess.Popen(["xdg-open", LOG]))
        quit_ = Gtk.MenuItem(label="Закрыть AVIX Punto")
        quit_.connect("activate", lambda *_: Gtk.main_quit())
        for item in (on, early, Gtk.SeparatorMenuItem(), journal, quit_):
            m.append(item)
        m.show_all()
        m.popup(None, None, None, None, button, time_)
        icon.keep_menu = m

    icon.connect("popup-menu", menu)
    icon.connect("activate", lambda *_: toggle("enabled"))
    refresh()
    GLib.timeout_add_seconds(3, lambda: True)  # чтобы Ctrl+C из терминала срабатывал
    Gtk.main()


def main():
    model = pc.Model(os.path.join(HERE, "model.json.gz"))
    p = Punto(model)
    if not p.groups:
        log("раскладки us и ru не найдены — AVIX Punto не нужен")
        return 0
    log(f"запуск, раскладки {p.groups}")
    threading.Thread(target=p.run, daemon=True).start()
    if "--no-tray" in sys.argv:
        threading.Event().wait()
    else:
        tray(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
