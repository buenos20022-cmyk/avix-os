#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 AVIX OS contributors.
"""AVIX Punto — автопереключение раскладки (английская ⇄ русская), способ ввода IBus.

Как работает. Слово, пока его печатают, держится в предварительном вводе IBus без подчёркивания —
на экране это обычный текст. Когда слово кончилось (пробел, Enter, Tab, знак, цифра), оно проверяется:
  1. словари LibreOffice (hunspell ru_RU, en_US): набранное — не слово, а то же в другой раскладке — слово;
  2. если слова нет ни в одном словаре: насколько сочетания букв похожи на каждый из языков (тройки букв
     из тех же словарей). Вариант должен быть заметно правдоподобнее набранного;
  3. иначе ничего не трогаем.
Исправленное слово отдаётся программе целиком, без стирания Backspace-ами, и переключается раскладка.
Одна буква («z ghbdtn») ждёт следующего слова: если оно исправлено, исправляется и она.
Backspace сразу после исправления возвращает как было. В исключения слово попадает, только если его вернули
дважды за сеанс и оставили: Backspace часто жмут, чтобы просто стереть пробел или всё слово.

Настройки: ~/.config/avix/punto.json — {"enabled": true, "never": [...]}; переключатель в «Раскладка клавиатуры».
По умолчанию выключен: вместе с Punto Switcher на компьютере, с которого подключаются по RDP, они мешают друг другу.
Запуск: IBus сам по /usr/share/ibus/component/avix-punto.xml (--ibus); для проверки без перезапуска IBus —
без аргументов: регистрирует себя в уже работающем ibus-daemon.
Набранный текст никуда не пишется.
"""
import ctypes
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter

import gi
gi.require_version("IBus", "1.0")
from gi.repository import Gio, GLib, GObject, IBus

import avix_layout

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
# знак сразу после исправленного слова набран той же чужой раскладкой: «ghbdtn/» — это «привет.»
SIGN = {"ru": {"/": ".", "?": ",", "&": "?", "^": ":", "$": ";", "#": "№"},
        "en": {".": "/", ",": "?", "?": "&", ":": "^", ";": "$", "№": "#"}}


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


class Model:
    """Правдоподобие слова: средний логарифм вероятности буквы после двух предыдущих, по словам из словаря языка."""
    VERSION = 1

    def __init__(self):
        self.n = {}
        path = os.path.join(CACHE, "trigrams.json")
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("version") == self.VERSION and set(d["n"]) == set(DICTS):
                self.n = d["n"]
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            pass
        if not self.n:
            for lang, base in DICTS.items():
                self._build(lang, base)
            try:
                os.makedirs(CACHE, exist_ok=True)
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump({"version": self.VERSION, "n": self.n}, f, ensure_ascii=False)
                os.replace(path + ".tmp", path)
            except OSError:
                pass

    def _build(self, lang, base):
        letters = is_cyr if lang == "ru" else is_lat
        three = Counter()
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
                    w = line.split("/", 1)[0].strip().lower()
                    if len(w) > 1 and all(letters(c) for c in w):
                        w = "^^" + w
                        three.update(w[i - 2:i + 1] for i in range(2, len(w)))
        except (OSError, LookupError):
            return
        two = Counter()
        for k, v in three.items():
            two[k[:2]] += v
        self.n[lang] = {**three, **two}

    def score(self, lang, word):
        n = self.n.get(lang)
        if not n:
            return None
        w = "^^" + word.lower()
        return sum(math.log((n.get(w[i - 2:i + 1], 0) + 0.05) / (n.get(w[i - 2:i], 0) + 1.65))
                   for i in range(2, len(w))) / (len(w) - 2)


class Brain:
    # короткие слова: в словарях слишком много случайных двухбуквенных, поэтому — только эти
    SHORT = {"ru": set("да не он мы вы ты на по за из от до то же ли бы во со ко уж их её ее но ну я им ей ум юг ок эй ах ох".split()),
             "en": set("is it in on at to of we he me my no so do go up an as be by if or us am oh ok hi js ai pc tv".split())}
    LETTER = {"ru": set("явискуоа"), "en": set("ai")}
    # самые частые слова: побеждают, если набранное случайно тоже есть в словаре («ult» — где, «vs» — мы, «еру» — the)
    TOP = {"ru": set("где мы ну им их её ее это эта эти эту всё все ещё еще как что кто так там тут вот был была было были быть "
                     "если или для без под над при про раз уже меня тебя тебе мне его ему нам вам нас вас они она оно "
                     "надо нет есть чем тем том той тот их".split()),
           "en": set("the and for you are not but all can was has had his her how who why new now one two get set put run use "
                     "yes out our its in is it on to of".split())}
    # слова, которых нет в словарях, а пишут их каждый день
    EXTRA = {"ru": set("скриншот скрин инет прога сервак ютуб бот боты спс пжл щас ща норм гит комп докер телега чат авикс пунто "
                       "оракл убунту линукс клод виджет док".split()),
             "en": set("github gitlab git npm sudo api http https url css html js json xml ssh wget curl punto avix xrdp rdp picom "
                       "plank oracle ubuntu linux docker claude xfce bash chmod chown mkdir grep kubectl nginx systemctl "
                       "cd ls rm mv cp apt pip usr etc tmp dev lib src bin png jpg svg pdf zip tar ip vpn dns gtk sql cpu gpu ram ssd".split())}
    MARGIN, FLOOR = 1.1, -3.2        # насколько вариант правдоподобнее и насколько он сам похож на слово

    def __init__(self):
        self.spell = Speller()
        self.model = Model()

    def known(self, lang, word):
        """Слово есть в словаре. Имена и названия там с большой буквы, а пишут их и строчными: «linux», «москва»."""
        if word.lower() in self.EXTRA[lang] or word.lower() in self.TOP[lang]:
            return True
        return self.spell.ok(lang, word) or (len(word) >= 4 and word.islower()
                                             and self.spell.ok(lang, word.capitalize()))

    @staticmethod
    def side(word):
        """(язык набранного, язык варианта, таблица) или None — смесь букв, цифры, другие знаки."""
        if not any(ch.isalpha() for ch in word):
            return ("en", "ru", TO_RU) if word and all(ch in WORD_PUNCT for ch in word) else None
        if all(is_lat(ch) or ch in WORD_PUNCT for ch in word):
            return "en", "ru", TO_RU
        if all(is_cyr(ch) for ch in word):
            return "ru", "en", TO_EN
        return None

    @staticmethod
    def natural(word, c):
        """Знаки вокруг слова стоят, как в обычном тексте. «to`», «[kt,», «;er» — не так: это «ещё», «хлеб», «жук»."""
        i = word.find(c)
        return len(c) > 1 and word[:i] in ("", '"', "'") and not word[i + len(c):].strip(",.;:'\"")

    def mixed(self, word, never):
        """«cтало», «lобавляет»: раскладка сменилась посреди слова. Исправляем, только если целиком в одной
        раскладке это слово из словаря: «USBшный» остаётся как есть."""
        for table, lang in ((TO_RU, "ru"), (TO_EN, "en")):
            for end in (len(word.rstrip(",.")), len(word)):
                w = "".join(table.get(ch, ch) for ch in word[:end])
                if len(w) > 2 and w.isalpha() and w.lower() not in never and self.known(lang, w):
                    return w + word[end:]
        return None

    def decide(self, word, never):
        """Вернуть исправленное слово или None."""
        if any(is_cyr(ch) for ch in word) and any(is_lat(ch) for ch in word):
            return self.mixed(word, never)
        s = self.side(word)
        c = core(word)
        if not s or len(word) < 2 or word.lower() in never or c.lower() in never:
            return None
        src, dst, table = s
        if self.natural(word, c) and self.known(src, c) and c.lower() in self.TOP[src] | self.SHORT[src]:
            return None
        full = "".join(table.get(ch, ch) for ch in word)
        if c and c.isupper() and len(full) <= 4 and full.isupper():
            return None                                  # сокращения капсом не трогаем
        return self.to_ru(word, c, full) if dst == "ru" else self.to_en(word, full)

    def to_ru(self, word, c, full):
        """Знаки [ ] ; ' , . ` в английской раскладке — русские буквы, и по краям слова тоже: «'nj» — это, «[kt,» — хлеб.
        Точка и запятая в конце могут быть и знаком («ntcn.» — «тест.», а не «тестю»): сначала пробуем слово без них,
        кроме «-аю», «-ью» и подобных («hf,jnf.» — «работаю»). Прочие знаки по краям отбрасываем в последнюю очередь."""
        i = len(word) - len(word.lstrip("".join(WORD_PUNCT)))
        j = len(word.rstrip("".join(WORD_PUNCT)))
        k = len(word.rstrip(",."))
        verb = full.lower() in self.EXTRA["ru"] | self.TOP["ru"] or len(full) > 3 and full[-1] in "юЮ" and full[-2].lower() in "аеиоуюяь"
        cuts = [(0, len(word)), (0, k)] if verb else [(0, k), (0, len(word))]
        cuts += [(0, n) for n in range(len(word) - 1, j - 1, -1)] + [(i, k), (i, len(word)), (i, j)]
        cuts = [(a, b) for a, b in dict.fromkeys(cuts) if b - a >= 2]
        latin = self.natural(word, c) and self.known("en", c)       # настоящее английское слово
        for a, b in cuts:
            w = full[a:b]
            if not w.isalpha():
                continue
            low = w.lower()
            if low in self.TOP["ru"] or (not latin and (low in self.SHORT["ru"] if len(w) == 2 else self.known("ru", w))):
                return word[:a] + w + word[b:]
        if latin or len(c) < 4:
            return None
        for a, b in ((0, k), (0, len(word))):            # слова нет в словарях — по сочетаниям букв
            w = full[a:b]
            if w.isalpha() and self.likely("en", c, "ru", w):
                return word[:a] + w + word[b:]
        return None

    def to_en(self, word, full):
        ca = core(full)
        head = full.startswith(ca) if ca else False      # английское слово со знака не начинают: «ютуб» — не «.ne,»
        if len(ca) < 2 or not head:
            return None
        low = ca.lower()
        if low in self.TOP["en"]:
            return full
        if self.known("ru", word):
            return None
        if low in self.SHORT["en"] if len(ca) == 2 else self.known("en", ca):
            return full
        return full if len(ca) >= 4 and ca == full and self.likely("ru", word, "en", ca) else None

    def likely(self, src, word, dst, alt):
        a, b = self.model.score(src, word), self.model.score(dst, alt)
        return a is not None and b is not None and b > self.FLOOR and b - a > self.MARGIN

    def letter(self, ch):
        """Одиночная буква, которая словом бывает только в другой раскладке: «z» — я, «ш» — i."""
        s = self.side(ch)
        if not s or len(ch) != 1:
            return None
        alt = s[2].get(ch, ch)
        return alt if alt.lower() in self.LETTER[s[1]] and ch.lower() not in self.LETTER[s[0]] else None


class Xkb:
    """Переключить раскладку X11 (группу xkb) на ту, где нужные буквы."""

    def __init__(self):
        self.dpy = self.watch = None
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
        if self.watch and self.watch.names:       # уже известны: каждая миллисекунда — буквы в старой раскладке
            return self.watch.names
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
        self.old = False
        self.load()
        if self.old:
            self.clean()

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
            self.never = {str(w).lower() for w in d.get("never") or []}
            self.old = not d.get("never_clean")
        except (OSError, ValueError, AttributeError):
            pass

    def clean(self):
        """Один раз: прежние версии заносили слово в исключения от случайного Backspace («yt» — не, «lkz» — для).
        Убираем те, что уверенно исправляются; убранное остаётся в «never_old», вернуть можно руками."""
        bad = {w for w in self.never if BRAIN.decide(w, set())}
        try:
            self.save(drop=bad)
        except OSError:
            pass

    def add_never(self, word):
        self.save(word=word)

    def save(self, enabled=None, word=None, drop=None):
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
        if drop is not None:
            d["never_old"] = [x for x in lst if str(x).lower() in drop]
            lst = [x for x in lst if str(x).lower() not in drop]
            d["never_clean"] = True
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
MODIFIERS = {IBus.KEY_Shift_L, IBus.KEY_Shift_R, IBus.KEY_Caps_Lock, IBus.KEY_ISO_Level3_Shift, IBus.KEY_ISO_Next_Group,
             IBus.KEY_ISO_Prev_Group, IBus.KEY_Num_Lock}
# раскладку меняют и посреди слова («l» — Alt+Shift — «обавляет»): сами по себе эти клавиши слово тоже не кончают
SWITCHERS = {IBus.KEY_Alt_L, IBus.KEY_Alt_R, IBus.KEY_Super_L, IBus.KEY_Super_R, IBus.KEY_Meta_L, IBus.KEY_Meta_R,
             IBus.KEY_Control_L, IBus.KEY_Control_R, IBus.KEY_ISO_Next_Group, IBus.KEY_ISO_Prev_Group}
LETTER_KEYS = {26, 27, 39, 40, 41, 51, 52}      # [ ] ; ' ` , . — по-русски это буквы; кавычка на «2» и точка на «/» — нет
LATE = 1.5                        # секунд после исправления, когда ещё приходят буквы, нажатые в старой раскладке


class Engine(IBus.Engine):
    __gtype_name__ = "AvixPuntoEngine"
    undone = set()            # слова, которые уже возвращали в этом сеансе; общий для всех окон, на диск не пишется

    def __init__(self):
        super().__init__()
        self.buf = ""
        self.caps = 0
        self.held = ""            # «z » — одиночная буква с пробелом ждёт следующего слова
        self.last = None          # (исходное, исправленное, граница) — для отмены Backspace-ом
        self.back = None          # слово, только что возвращённое Backspace-ом
        self.redo = None          # исправленное слово начали стирать: набранное заново не трогать
        self.expect = None        # (язык, до какого времени): раскладку сменили мы, старые буквы ещё в пути

    # ---------- предварительный ввод
    def _show(self):
        s = self.held + self.buf
        if not s:
            self.hide_preedit_text()
            return
        t = IBus.Text.new_from_string(s)
        attrs = IBus.AttrList()
        attrs.append(IBus.Attribute.new(IBus.AttrType.UNDERLINE, IBus.AttrUnderline.NONE, 0, len(s)))
        t.set_attributes(attrs)
        self.update_preedit_text_with_mode(t, len(s), True, IBus.PreeditFocusMode.COMMIT)

    def _flush(self, fix=False, sign=""):
        """Отдать слово программе. fix=True — сначала проверить раскладку.
        Вернуть (исходное, исправленное, язык, знак) или None; знак уже отдан вместе со словом."""
        word, self.buf = self.buf, ""
        held, self.held = self.held, ""
        if not word and not held:
            return None
        out = lang = None
        if fix and word:
            CONFIG.load()
            if CONFIG.enabled:
                if word.lower() == self.redo:
                    self._learn(self.redo)
                else:
                    out = BRAIN.decide(word, CONFIG.never)
                self.redo = None
        self.hide_preedit_text()
        if not out:
            self.commit_text(IBus.Text.new_from_string(held + word))
            return None
        lang = "ru" if any(is_cyr(c) for c in out) else "en"
        fixed = out
        if held:
            one = BRAIN.letter(held[0])
            if one and is_cyr(one) == (lang == "ru"):
                fixed = one + held[1:] + out
            else:
                fixed = held + out
        mark = SIGN[lang].get(sign, "")
        self.commit_text(IBus.Text.new_from_string(fixed + mark))
        XKB.switch(lang)
        self.expect = (lang, time.monotonic() + LATE)
        return held + word, fixed, word, mark

    # ---------- клавиши
    def do_process_key_event(self, keyval, keycode, state):
        if state & M.RELEASE_MASK:
            return False
        CONFIG.load()
        if not CONFIG.enabled or not (self.caps & IBus.Capabilite.PREEDIT_TEXT):
            if self.buf or self.held:
                self._flush()
            return False
        if keyval in SWITCHERS:
            self.expect = None                # раскладку меняет сам человек
            return False
        if keyval in MODIFIERS:
            return False                      # Shift перед большой буквой или знаком слова не кончает
        last, self.last = self.last, None
        back, self.back = self.back, None
        if state & (M.CONTROL_MASK | M.MOD1_MASK | M.SUPER_MASK | M.MOD4_MASK | M.HYPER_MASK | M.META_MASK):
            self._flush()
            return False
        if keyval == IBus.KEY_BackSpace:
            if len(self.buf) == 1 and not self.held:
                # Последнюю букву отдаём текстом, а стирает её сама программа. Если просто убрать предварительный
                # ввод, редактор окна Claude букву оставляет: «В» стёрли, набрали dock — выходило «Вdock».
                self._flush()
                return False
            if self.buf:
                self.buf = self.buf[:-1]
                self._show()
                return True
            if self.held:
                self.buf, self.held = self.held[0], ""
                self._show()
                return True
            if last and self._undo(last):
                return True
            self.redo = last[3].lower() if last else self.redo
            return False
        if back:
            self._learn(back)                 # вернули и пишут дальше — исправление было не нужно
        ch = self._late(IBus.keyval_to_unicode(keyval), keycode)
        if ch and (ch.isalpha() or (ch in WORD_PUNCT and self.buf)) and not ch.isdigit():
            self.buf += ch
            self._show()
            return True
        if ch and ch in WORD_PUNCT and not self.buf:
            self.buf = ch                     # «,» в начале слова — тоже может быть «б»
            self._show()
            return True
        if keyval == IBus.KEY_space and not self.held and BRAIN.letter(self.buf):
            self.held, self.buf = self.buf + " ", ""
            self._show()
            return True
        # граница слова: пробел, Enter, Tab, знаки, цифры, стрелки и прочее. «@» — почта, имя перед ней не трогаем
        fix = (bool(ch) and ch != "@") or keyval in (IBus.KEY_Return, IBus.KEY_KP_Enter, IBus.KEY_Tab)
        done = self._flush(fix=fix, sign=ch or "")
        if done and keyval in BOUNDARY_UNDO:
            self.last = (done[0], done[1], ch, done[2])
        return bool(done and done[3])         # знак уже отдан исправленным

    def _before(self, text):
        """Программа показала, что перед курсором стоит именно этот текст, — тогда она умеет и удалять его сама.
        Одному обещанию (SURROUNDING_TEXT) верить нельзя: Chromium и окно Claude его дают, но ничего не удаляют,
        и рядом с исправленным словом появлялось исходное: «Нужно Ye;yj»."""
        if not self.caps & IBus.Capabilite.SURROUNDING_TEXT:
            return False
        got, cursor, anchor = self.get_surrounding_text()
        return bool(got) and cursor == anchor and got.get_text()[:cursor].endswith(text)

    def _undo(self, last):
        """Вернуть слово как было. Только там, где программа точно удалит исправленное; в окне Claude и Chromium
        Backspace просто стирает, а слово, набранное заново, второй раз не исправляется (redo)."""
        orig, fixed, boundary, word = last
        gone = fixed + (boundary or "")
        if not self._before(gone):
            return False
        self.delete_surrounding_text(-len(gone), len(gone))
        self.commit_text(IBus.Text.new_from_string(orig + (boundary or "")))
        XKB.switch("ru" if any(is_cyr(c) for c in orig) else "en")
        self.expect = None
        self.back = word.lower()
        return True

    def _late(self, ch, keycode):
        """Буква, нажатая до того, как сменилась раскладка: читаем её уже в новой («оно» + «cтало» — «стало»)."""
        if not self.expect or not ch:
            return ch
        lang, until = self.expect
        old, table = (is_lat, TO_RU) if lang == "ru" else (is_cyr, TO_EN)
        if time.monotonic() > until or ch.isalpha() and not old(ch):
            self.expect = None                # новая раскладка уже действует
            return ch
        return table.get(ch, ch) if old(ch) or lang == "ru" and keycode in LETTER_KEYS else ch

    def _learn(self, word):
        if word not in self.undone:
            self.undone.add(word)
            return
        try:
            CONFIG.add_never(word)
        except OSError:
            pass

    def do_set_capabilities(self, caps):
        self.caps = caps

    def do_enable(self):
        self.get_surrounding_text()    # просим программы сообщать текст у курсора: он нужен для возврата слова

    def do_focus_out(self):
        self.buf = self.held = ""      # предварительный ввод программа сама оставит (режим COMMIT)
        self.redo = self.expect = None
        self.last = self.back = None

    def do_reset(self):
        if self.buf or self.held:
            self._flush()
        self.last = self.back = None

    def do_disable(self):
        if self.buf or self.held:
            self._flush()


class Tray:
    """Значок в верхней панели (StatusNotifierItem): текущий язык, RU или EN. Клавиша — Punto включён, просто буквы — выключен.
    Щелчок переключает язык, правый щелчок — меню (com.canonical.dbusmenu): Punto и настройки.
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
        self.layout = avix_layout.Layout(self.redraw)
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            item, menu = Gio.DBusNodeInfo.new_for_xml(self.XML).interfaces
            self.bus.register_object("/StatusNotifierItem", item, self.call, self.prop, None)
            self.bus.register_object(self.MENU, menu, self.menu_call, self.menu_prop, None)
            self.revision = 1
        except GLib.Error as e:
            print("avix-punto: значка не будет:", e.message, file=sys.stderr)
            self.bus = None
            return
        # панель может появиться позже нас или перезапуститься — тогда значок ставится заново
        Gio.bus_watch_name_on_connection(self.bus, self.WATCHER, Gio.BusNameWatcherFlags.NONE, self.show, None)
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        self.watch = Gio.File.new_for_path(CONF).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.watch.connect("changed", lambda *_a: self.refresh())

    def show(self, *_a):
        self.bus.call(self.WATCHER, "/StatusNotifierWatcher", self.WATCHER, "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, 3000, None, None)

    def redraw(self):
        for name in ("NewIcon", "NewToolTip") if self.bus else ():
            self.bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", name, None)

    def refresh(self):
        CONFIG.load()
        self.redraw()
        self.revision += 1
        self.bus.emit_signal(None, self.MENU, "com.canonical.dbusmenu", "LayoutUpdated",
                             GLib.Variant("(ui)", (self.revision, 0)))

    def prop(self, _bus, _sender, _path, _iface, name):
        on = CONFIG.enabled
        tip = ("AVIX Punto включён: слова, набранные не в той раскладке, исправляются" if on else
               "AVIX Punto выключен: раскладка сама не исправляется")
        return {"Category": GLib.Variant("s", "ApplicationStatus"), "Id": GLib.Variant("s", NAME),
                "Title": GLib.Variant("s", "AVIX Punto"), "Status": GLib.Variant("s", "Active"),
                "IconName": GLib.Variant("s", avix_layout.icon(self.layout.lang, on)),
                "IconThemePath": GLib.Variant("s", avix_layout.ICONS),
                "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "Раскладка: " + self.layout.title, tip
                                        + ".\nЩелчок — сменить язык, правый щелчок — Punto и настройки.")),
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
        (self.layout.next if method == "Activate" else self.settings)()
        reply.return_value(None)

    # ---------- меню по правому щелчку
    def items(self):
        return {0: {"children-display": GLib.Variant("s", "submenu")},
                1: {"label": GLib.Variant("s", "AVIX Punto: исправлять раскладку"), "toggle-type": GLib.Variant("s", "checkmark"),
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
    BRAIN, XKB = Brain(), Xkb()
    CONFIG = Conf()                      # после BRAIN: чистка старых исключений спрашивает его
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
    XKB.watch = tray.layout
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
