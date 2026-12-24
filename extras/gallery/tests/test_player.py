#!/usr/bin/env python3
"""Какие сжатые кадры выбрасываются при ускорении. Без окон и звука."""
import ctypes as C
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "overlay/usr/share/avix/gallery"))
from player import PTS_OFFSET, SECOND, Thinner


class FakeGst:
    """Вместо GstBuffer — память с временем кадра и его данными."""

    def __init__(self):
        self.data = {}

    def buffer(self, n, step, data):
        memory = C.create_string_buffer(PTS_OFFSET + 24)
        (C.c_uint64 * 3).from_buffer(memory, PTS_OFFSET)[:] = n * step, 0, step
        self.data[C.addressof(memory)] = memory, data
        return C.addressof(memory)

    def gst_buffer_extract(self, buf, at, out, size):
        part = self.data[buf][1][at:at + size]
        C.memmove(out, part, len(part))
        return len(part)


def run(rate, frames, hevc=True, fps=30, sized=True):
    """frames — (место в показе, первый байт куска). Возвращает места оставленных кадров."""
    g = FakeGst()
    thinner = Thinner(g, hevc, type("P", (), {"rate": rate, "start": 0, "lead": lambda self, pts: 1})())
    sei = bytes([39 << 1, 1, 5]) if hevc else bytes([6, 1, 5])  # служебный кусок перед изображением
    pack = (lambda nal: len(nal).to_bytes(4, "big") + nal) if sized else (lambda nal: b"\0\0\0\1" + nal)
    return [n for n, byte in frames if thinner.keep(g.buffer(n, int(SECOND / fps), pack(sei) + pack(bytes([byte, 1, 0x80]))))]


def groups(count, plain, first, *rest):
    """Группы вида P B B B: опорный показывается последним. plain — байт опорного, first и rest — остальных."""
    frames = [(0, plain)]
    size = len(rest) + 2
    for k in range(count):
        frames += [((k + 1) * size, plain)] + [(k * size + 1 + j, b) for j, b in enumerate((first, *rest))]
    return frames


class Thin(unittest.TestCase):
    iphone = groups(60, 1 << 1, 1 << 1, 1 << 1, 1 << 1)

    def test_normal_speed_keeps_all(self):
        for rate in (0.5, 1):
            self.assertEqual(len(run(rate, self.iphone)), len(self.iphone))

    def test_60_fps(self):
        for rate, count in ((1, 120), (0.5, 241)):  # на 0,5× показывается 30 в секунду и так
            kept = run(rate, self.iphone, fps=60)
            self.assertAlmostEqual(len(kept), count, delta=12)
        for fps in (24, 25, 29.97, 30, 30.2):
            self.assertEqual(len(run(1, self.iphone, fps=fps)), 241)

    def test_iphone(self):
        for rate in (1.5, 2, 3):
            kept = set(run(rate, self.iphone))
            self.assertTrue(all(n in kept for n in range(0, 241, 4)), "опорные кадры нужны всем")
            self.assertAlmostEqual(len(kept), max(241 / rate, 61), delta=12)
            for start in range(8, 240, 4):  # выброшен только хвост группы
                got = [start + j in kept for j in (1, 2, 3)]
                self.assertEqual(got, sorted(got, reverse=True))

    def test_marked_hevc(self):
        frames = groups(60, 1 << 1, 1 << 1, 0, 0)
        kept = set(run(3, frames))
        self.assertTrue(all(n in kept for n, byte in frames if byte), "непомеченные кадры не трогаем")
        self.assertLess(len(kept), 140)

    def test_h264(self):
        for sized in (True, False):
            frames = groups(60, 0x61, 0x41, 0x01, 0x01)
            kept = set(run(3, frames, hevc=False, sized=sized))
            self.assertTrue(all(n in kept for n, byte in frames if byte != 1))
            self.assertLess(len(kept), 140)

    def test_no_spare_frames(self):
        frames = [(n, 1 << 1) for n in range(200)]
        self.assertEqual(len(run(3, frames)), 200)


if __name__ == "__main__":
    unittest.main()
