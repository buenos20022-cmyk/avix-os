#!/usr/bin/python3
"""AVIX Punto: возврат слова и буквы, набранные во время смены раскладки. Программа здесь — поддельное поле ввода.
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
        self.text, self.honest = "", honest
        self.buf = self.held = ""
        self.last = self.back = self.redo = self.expect = None
        self.caps, self.undone = CAPS, set()
        for name in ("_flush", "_undo", "_before", "_late", "_learn", "do_process_key_event", "do_focus_out"):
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

    def type(self, s):
        for ch in s:
            key = IBus.KEY_BackSpace if ch == "\b" else IBus.KEY_Alt_L if ch == "^" else IBus.unicode_to_keyval(ch)
            if not self.do_process_key_event(key, CODE.get(ch, 0), 0) and ch != "^":
                self.text = self.text[:-1] if ch == "\b" else self.text + ch
        return self.text + self.held + self.buf


CODE = {"[": 26, "]": 27, ";": 39, "'": 40, "`": 41, ",": 51, ".": 52}      # клавиши английской раскладки


class Undo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        punto.BRAIN = punto.Brain()
        punto.XKB = types.SimpleNamespace(switch=lambda lang: None)
        punto.CONFIG = types.SimpleNamespace(load=lambda: None, enabled=True, never=set(), add_never=lambda w: None)

    def both(self, keys, want):
        for honest in (True, False):
            self.assertEqual(Field(honest).type(keys), want, "умеет" if honest else "только обещает")

    def test_fix(self):
        self.both("Ye;yj ", "Нужно ")
        self.both("акутвдн ", "frendly ")

    def test_undo_where_possible(self):
        self.assertEqual(Field(True).type("Ye;yj \b"), "Ye;yj ")
        self.assertEqual(Field(True).type("мы z ghbdtn \b"), "мы z ghbdtn ")

    def test_plain_backspace_elsewhere(self):
        self.assertEqual(Field(False).type("Ye;yj \b"), "Нужно")
        self.assertEqual(Field(False).type("Ye;yj \b\b\b"), "Нуж")

    def test_retyped_word_stays(self):
        self.assertEqual(Field(False).type("ghbdtn " + "\b" * 7 + "^ghbdtn "), "ghbdtn ")

    def test_late_letters(self):
        self.both("jyj cтало ", "оно стало ")                 # одна буква в старой раскладке
        self.both("jyj cnfkо ", "оно стало ")                 # почти всё слово
        self.both("jyj 'nо ", "оно это ")                     # первая — знак
        self.both("згтещ вock ", "punto dock ")
        self.both("Ye;yj \"да\". ", "Нужно \"да\". ")         # кавычка — не «Э»

    def test_erased_first_letter(self):
        self.both("D\b^dock ", "dock ")
        self.both("оно j\b^стало ", "оно стало ")
        f = Field(False)
        f.type("В")
        self.assertFalse(f.do_process_key_event(IBus.KEY_BackSpace, 0, 0))     # букву стирает сама программа
        self.assertEqual((f.text, f.buf), ("В", ""))

    def test_switched_inside_word(self):
        self.both("l^обавляет ", "добавляет ")
        self.both("USB^шный ", "USBшный ")


if __name__ == "__main__":
    unittest.main()
