#!/usr/bin/env python3
"""Системные звуки AVIX: всё синтезируется здесь, чужих записей нет.
Запуск: python3 branding/make-sounds.py (нужен ffmpeg с libvorbis). Результат — overlay/usr/share/avix/sounds/*.oga.
Список для окна «Звуки» (имена по-русски) — в overlay/usr/local/bin/avix-sounds."""
import array
import math
import os
import random
import subprocess

R = 44100
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "overlay", "usr", "share", "avix", "sounds")
TAU = 2 * math.pi


def blank(sec):
    n = int(sec * R)
    return [0.0] * n, [0.0] * n


def add(buf, at, mono, gain=1.0, pan=0.0):
    """pan: -1 слева, 1 справа."""
    l, r = gain * math.cos((pan + 1) * math.pi / 4) * 1.414, gain * math.sin((pan + 1) * math.pi / 4) * 1.414
    o = int(at * R)
    for i, v in enumerate(mono):
        if o + i >= len(buf[0]):
            break
        buf[0][o + i] += v * l
        buf[1][o + i] += v * r


def modal(f, sec, parts, attack=0.002):
    """Удар по звучащему телу: (кратность, сила, затухание в секундах)."""
    out = [0.0] * int(sec * R)
    for ratio, amp, decay in parts:
        w, k = TAU * f * ratio / R, math.exp(-1 / (decay * R))
        e = amp
        for i in range(len(out)):
            out[i] += math.sin(w * i) * e
            e *= k
    a = max(1, int(attack * R))
    for i in range(min(a, len(out))):
        out[i] *= i / a
    return out


GLASS = ((1, 1, .30), (2.76, .45, .16), (5.40, .22, .08), (8.93, .08, .04))
BELL = ((1, 1, .55), (2, .5, .38), (3.01, .28, .22), (4.17, .16, .13), (5.43, .09, .08))
WOOD = ((1, 1, .055), (2.57, .45, .025), (4.9, .25, .012))
MARIMBA = ((1, 1, .22), (3.93, .28, .05), (9.2, .08, .02))
SOFT = ((1, 1, .5), (2, .22, .3), (3, .07, .15))


def sweep(f0, f1, sec, decay, curve=1.0):
    out, ph, n = [], 0.0, int(sec * R)
    for i in range(n):
        x = i / n
        ph += TAU * (f0 + (f1 - f0) * x ** curve) / R
        out.append(math.sin(ph) * math.exp(-i / (decay * R)) * min(1, i / 90) * min(1, (n - i) / 200))
    return out


def pluck(f, sec, seed, bright=.5):
    """Струна (Карплус — Стронг)."""
    rnd, n = random.Random(seed), int(R / f)
    line = [rnd.uniform(-1, 1) for _ in range(n)]
    for _ in range(2):
        line = [(line[i] + line[i - 1]) / 2 for i in range(n)]
    out = []
    for i in range(int(sec * R)):
        j = i % n
        v = line[j]
        line[j] = .997 * (bright * v + (1 - bright) * line[(j + 1) % n])
        out.append(v)
    return out


def noise(sec, env, centre, q, seed):
    """Шум через полосовой фильтр; centre(x) и env(x) — от 0 до 1 по длине."""
    rnd, n, lo, band, out = random.Random(seed), int(sec * R), 0.0, 0.0, []
    for i in range(n):
        x = i / n
        f = 2 * math.sin(math.pi * min(centre(x), 7000) / R)
        hi = rnd.uniform(-1, 1) - lo - q * band
        band += f * hi
        lo += f * band
        out.append(band * env(x))
    return out


def room(buf, wet=.18, sec=.5):
    """Немного комнаты, чтобы звук не был сухим."""
    n = len(buf[0])
    for ch, taps in ((0, (1423, 2203, 3571)), (1, (1559, 2351, 3307))):
        src, acc = buf[ch][:], [0.0] * n
        for d in taps:
            g, line = 10 ** (-3 * d / (sec * R)), [0.0] * n
            for i in range(d, n):
                line[i] = src[i - d] + g * line[i - d] * .9
                acc[i] += line[i]
        for i in range(n):
            buf[ch][i] = src[i] + acc[i] * wet
    return buf


def glass():
    b = blank(1.1); add(b, 0, modal(1318.5, 1.0, GLASS)); add(b, .07, modal(1975.5, 1.0, GLASS), .55, .3); return room(b)


def bubble():
    b = blank(.45); add(b, 0, sweep(380, 1150, .13, .06, 1.6)); add(b, .09, sweep(620, 1700, .10, .04, 1.6), .5, .3); return room(b, .1)


def drop():
    b = blank(.7); add(b, 0, sweep(1500, 700, .05, .03)); add(b, .035, sweep(650, 1480, .16, .06, .7), .9); return room(b, .28)


def bell():
    b = blank(1.8); add(b, 0, modal(1046.5, 1.7, BELL)); return room(b)


def wood():
    b = blank(.4); add(b, 0, modal(520, .3, WOOD)); add(b, .085, modal(390, .3, WOOD), .9); return room(b, .12)


def harp():
    b = blank(1.7)
    for i, f in enumerate((523.3, 659.3, 784, 987.8)):
        add(b, i * .06, pluck(f, 1.5, i), .8, -.4 + i * .27)
    return room(b)


def marimba():
    b = blank(.9); add(b, 0, modal(587.3, .8, MARIMBA)); add(b, .11, modal(880, .7, MARIMBA), .9, .2); return room(b)


def paper():
    """Смятая бумага: россыпь коротких шорохов, под конец глуше."""
    rnd, b = random.Random(7), blank(1.0)
    for k in range(46):
        t = .78 * rnd.random() ** 1.25
        s, f = rnd.uniform(.008, .045), rnd.uniform(1400, 6200) * (1.1 - .6 * t)
        add(b, t, noise(s, lambda x: (1 - x) ** 2 * min(1, x * 12), lambda x, f=f: f, .7, 100 + k),
            rnd.uniform(.25, 1) * (1 - .55 * t), rnd.uniform(-.6, .6))
    add(b, .80, modal(150, .18, ((1, 1, .04), (2.1, .4, .02))), .7)
    return room(b, .08)


def toss():
    """Бросок и мягкий стук."""
    b = blank(.5)
    add(b, 0, noise(.20, lambda x: math.sin(math.pi * x) ** 2, lambda x: 900 + 3000 * math.sin(math.pi * x), .45, 3), .75)
    add(b, .19, modal(210, .22, ((1, 1, .045), (2.3, .45, .02), (4.4, .2, .01))), 1.0)
    return room(b, .1)


def wave():
    b = blank(1.5)
    add(b, 0, noise(1.35, lambda x: math.sin(math.pi * x ** .6) ** 2, lambda x: 500 + 1500 * math.sin(math.pi * x), .6, 11), .8, -.3)
    add(b, .05, noise(1.3, lambda x: math.sin(math.pi * x ** .7) ** 2, lambda x: 450 + 1300 * math.sin(math.pi * x), .6, 12), .8, .3)
    return b


def bird():
    b = blank(.8)
    for t, a, z, s in ((0, 2300, 3300, .07), (.10, 3200, 2500, .06), (.21, 2500, 3700, .09), (.33, 3500, 2900, .07)):
        add(b, t, sweep(a, z, s, .08), .8, .2)
    return room(b, .3)


def sonar():
    b = blank(1.7); add(b, 0, modal(740, 1.6, ((1, 1, .45), (2, .08, .2)), .006)); return room(b, .4, 1.0)


def knock():
    b = blank(.5)
    for t in (0, .13):
        add(b, t, modal(190, .2, ((1, 1, .04), (1.9, .6, .025), (3.7, .35, .012))))
    return room(b, .15)


def mail():
    """Письмо: лёгкий взмах и две восходящие ноты."""
    b = blank(1.5)
    add(b, 0, noise(.22, lambda x: math.sin(math.pi * x) ** 2, lambda x: 1500 + 2600 * x, .5, 21), .22, -.3)
    add(b, .10, modal(784, 1.2, SOFT, .004), .8, -.15)
    add(b, .24, modal(1174.7, 1.2, SOFT, .004), .9, .2)
    return room(b)


def pair(a, z):
    b = blank(.8); add(b, 0, modal(a, .5, MARIMBA), .9, -.2); add(b, .12, modal(z, .6, MARIMBA), 1, .2); return room(b)


def tick():
    b = blank(.12); add(b, 0, modal(1250, .1, ((1, 1, .010), (2.7, .4, .005)))); return b


def alarm():
    b = blank(2.6)
    for k in range(3):
        for j, f in enumerate((1046.5, 1318.5, 1568)):
            add(b, k * .72 + j * .13, modal(f, .9, BELL), .8, -.3 + j * .3)
    return room(b)


def dawn():
    """Вход: мягкий аккорд, ноты вступают снизу вверх."""
    b = blank(3.2)
    for i, f in enumerate((261.6, 392, 523.3, 659.3, 987.8)):
        m = modal(f, 2.8, ((1, 1, .95), (2, .3, .6), (3, .1, .35)), .05)
        add(b, i * .13, m, .75 - i * .07, -.5 + i * .25)
    return room(b, .25, .9)


ALL = dict(dawn=(dawn, 1), glass=(glass, 1), bell=(bell, 1), drop=(drop, 1), bubble=(bubble, 1), wood=(wood, 1), knock=(knock, 1),
           marimba=(marimba, 1), harp=(harp, 1), sonar=(sonar, 1), bird=(bird, .7), wave=(wave, .9), paper=(paper, 1), toss=(toss, 1),
           mail=(mail, 1), plug=(lambda: pair(523.3, 784), 1), unplug=(lambda: pair(784, 523.3), 1), tick=(tick, .6), alarm=(alarm, 1))


def save(name, make, level):
    l, r = make()
    n = len(l)
    peak = max(max(map(abs, l)), max(map(abs, r)))
    g, fade = .62 * level / peak, int(.04 * R) if n > .3 * R else int(.02 * R)
    pcm = array.array("h")
    for i in range(n):
        k = g * min(1, (n - i) / fade) * 32767
        pcm.append(int(l[i] * k)); pcm.append(int(r[i] * k))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(R), "-ac", "2", "-i", "-", "-map_metadata", "-1",
                    "-fflags", "+bitexact", "-flags:a", "+bitexact", "-c:a", "libvorbis", "-q:a", "5",
                    "-f", "ogg", os.path.join(OUT, name + ".oga")],
                   input=pcm.tobytes(), check=True)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for name, (make, level) in ALL.items():
        save(name, make, level)
        print(name)
