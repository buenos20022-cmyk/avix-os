#!/usr/bin/python3
"""AVIX Punto: возврат слова Backspace-ом. Окна и IBus не нужны: программа здесь — поддельное поле ввода.
Поле «умеет» — удаляет текст по просьбе Punto; «обещает» — говорит, что умеет, но не удаляет (Chromium, окно Claude)."""
import os
import sys
import types
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../overlay/usr/share/avix/punto"))
import avix_punto as punto  # noqa: E402
from gi.repository import IBus  # noqa: E402

CAPS = IBus.Capabilite.PREEDIT_TEXT | IBus.Capabilite.SURROUNDING_TEXT
E = punto.Engine


class Field:
    """То, что движок делает через IBus, — над обычной строкой."""
    def __init__(self, honest):
        self.text, self.honest, self.keys = "", honest, 0
        self.buf = self.held = ""
        self.last = self.back = self.wait = None
        self.caps, self.undone = CAPS, set()
        for name in ("_flush", "_undo", "_before", "_restore", "_while_waiting", "_learn", "do_process_key_event", "do_focus_out"):
            setattr(self, name, types.MethodType(E.__dict__[name], self))

    def _show(self):
        pass

    def hide_preedit_text(self):
        pass

    def commit_text(self, t):
        self.text += t.get_text()

    def get_surrounding_text(self):
        return (IBus.Text.new_from_string(self.text), len(self.text), len(self.text)) if self.honest else (
            IBus.Text.new_from_string(""), 0, 0)

    def delete_surrounding_text(self, offset, n):
        if self.honest:
            self.text = self.text[:offset]

    def forward_key_event(self, key, code, state):
        if key == IBus.KEY_BackSpace and not state:
            self.keys += 1                                  # программа обработает их позже

    def settle(self):
        """Прошло 80 мс: программа стёрла, что просили, сработал таймер."""
        if self.keys:
            self.text, self.keys = self.text[:-self.keys], 0
        if self.wait is not None:
            self._restore()

    def type(self, s, settle=True):
        for ch in s:
            key = IBus.KEY_BackSpace if ch == "\b" else IBus.unicode_to_keyval(ch)
            if not self.do_process_key_event(key, 0, 0):
                self.text = self.text[:-1] if ch == "\b" else self.text + ch
            if settle:
                self.settle()
        self.settle()
        return self.text + self.held + self.buf


class Undo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        punto.BRAIN = punto.Brain()
        punto.XKB = types.SimpleNamespace(switch=lambda lang: None)
        punto.CONFIG = types.SimpleNamespace(load=lambda: None, enabled=True, never=set(), add_never=lambda w: None)
        punto.GLib = types.SimpleNamespace(timeout_add=lambda ms, f: None)     # таймер вызывает settle()

    def both(self, keys, want, **kw):
        for honest in (True, False):
            self.assertEqual(Field(honest).type(keys, **kw), want, "умеет" if honest else "только обещает")

    def test_fix(self):
        self.both("Ye;yj ", "Нужно ")
        self.both("акутвдн ", "frendly ")

    def test_undo_replaces(self):
        self.both("Ye;yj \b", "Ye;yj ")
        self.both("акутвдн \b", "акутвдн ")

    def test_more_backspaces(self):
        self.both("Ye;yj \b\b\b", "Ye;y")

    def test_text_before_stays(self):
        self.both("мы Ye;yj \b", "мы Ye;yj ")

    def test_held_letter(self):
        self.both("z ghbdtn \b", "z ghbdtn ")

    def test_typing_while_waiting(self):
        self.both("Ye;yj \bvbh", "Ye;yj vbh", settle=False)
        self.assertEqual(Field(False).type("Ye;yj \b\b", settle=False), "Ye;yj")

    def test_other_window(self):
        f = Field(False)
        f.type("Ye;yj ")
        f.do_process_key_event(IBus.KEY_BackSpace, 0, 0)
        f.do_focus_out()
        self.assertIsNone(f.wait)


if __name__ == "__main__":
    unittest.main()
