# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 AVIX OS contributors.
"""Текущая раскладка X11: какая сейчас, уведомление о смене, переключить на следующую.
Общий модуль для значка AVIX Punto в панели и окна «Раскладка клавиатуры».
Сервер X сам присылает события XKB, поэтому видна любая смена: клавишами, щелчком, самим Punto."""
import ctypes
import os
import subprocess

from gi.repository import GLib

ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
NAMES = {"ru": "русская", "en": "английская"}
CORE_KBD = 0x100
NEW_KEYBOARD, STATE = 0, 2        # XkbNewKeyboardNotify, XkbStateNotify
GROUP = 1 << 4                    # XkbGroupStateMask


def icon(lang, on, light=False):
    """Имя значка: сплошная клавиша — Punto включён, пунктир — выключен (light — для светлого фона)."""
    return "avix-punto-%s-%s" % (lang if lang in NAMES else "other", "on" if on else "off-light" if light else "off")


class Layout:
    def __init__(self, changed):
        self.changed, self.names, self.group, self.timer = changed, [], 0, 0
        self.dpy = None
        try:
            x = self.x = ctypes.CDLL("libX11.so.6")
        except OSError:
            return
        p, u, ul, i = ctypes.c_void_p, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int
        x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = p, [ctypes.c_char_p]
        x.XConnectionNumber.argtypes = x.XPending.argtypes = x.XFlush.argtypes = [p]
        x.XNextEvent.argtypes = [p, p]
        x.XkbQueryExtension.argtypes = [p] * 6
        x.XkbSelectEvents.argtypes = [p, u, u, u]
        x.XkbSelectEventDetails.argtypes = [p, u, u, ul, ul]
        x.XkbGetState.argtypes = [p, u, p]
        x.XkbLockGroup.argtypes = [p, u, u]
        dpy = x.XOpenDisplay(None)
        if not dpy:
            return
        n = [i() for _ in range(5)]
        n[3].value = 1                                   # версия XKB 1.0
        if not x.XkbQueryExtension(dpy, *[ctypes.byref(v) for v in n]):
            return
        self.dpy = dpy
        x.XkbSelectEvents(dpy, CORE_KBD, 1 << NEW_KEYBOARD, 1 << NEW_KEYBOARD)
        x.XkbSelectEventDetails(dpy, CORE_KBD, STATE, GROUP, GROUP)
        self.read_names()
        self.read_group()
        x.XFlush(dpy)
        GLib.io_add_watch(x.XConnectionNumber(dpy), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self.event)

    @property
    def name(self):
        return self.names[self.group] if self.group < len(self.names) else ""

    @property
    def lang(self):
        return {"ru": "ru", "us": "en", "gb": "en", "en": "en"}.get(self.name.split("(")[0], "")

    @property
    def title(self):
        return NAMES.get(self.lang) or self.name or "неизвестна"

    def read_names(self):
        try:
            out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=2).stdout
        except (OSError, subprocess.TimeoutExpired):
            return
        for line in out.splitlines():
            if line.startswith("layout:"):
                self.names = [n.strip() for n in line.split(":", 1)[1].split(",")]

    def read_group(self):
        state = (ctypes.c_ubyte * 64)()                  # XkbStateRec, первый байт — действующая группа
        self.x.XkbGetState(self.dpy, CORE_KBD, state)
        self.group = state[0]

    def event(self, *_a):
        buf = (ctypes.c_long * 24)()                     # XEvent
        remap = False
        while self.x.XPending(self.dpy):
            self.x.XNextEvent(self.dpy, buf)
            # XkbAnyEvent: type, serial, send_event, display, time, xkb_type
            remap = remap or ctypes.cast(ctypes.byref(buf, 5 * ctypes.sizeof(ctypes.c_long)),
                                         ctypes.POINTER(ctypes.c_int))[0] != STATE
        if remap and not self.timer:                     # список раскладок setxkbmap записывает чуть позже события
            self.timer = GLib.timeout_add(200, self.remapped)
        self.update(self.name)
        return True

    def remapped(self):
        self.timer, was = 0, self.name
        self.read_names()
        self.update(was)
        return False

    def update(self, was):
        self.read_group()
        if self.name != was:
            self.changed()

    def next(self):
        if self.dpy and len(self.names) > 1:
            self.x.XkbLockGroup(self.dpy, CORE_KBD, (self.group + 1) % len(self.names))
            self.x.XFlush(self.dpy)
