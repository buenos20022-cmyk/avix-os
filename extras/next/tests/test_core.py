#!/usr/bin/python3
"""Ядро на роликах, сделанных ffmpeg. Окна не открываются: python3 extras/next/tests/test_core.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"], os.environ["XDG_DATA_HOME"] = ROOT.name + "/cache", ROOT.name + "/data"
os.environ["AVIX_NEXT_HOME"] = ROOT.name + "/films"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "overlay/usr/share/avix/next"))
import media  # noqa: E402
import render  # noqa: E402
from model import CLIP, SOUND, TITLE, Project, aspect_of, make, projects, sides  # noqa: E402

DIR = Path(ROOT.name)


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def video(name, color, size="640x360", dur=2, tone=440, extra=()):
    ff("-f", "lavfi", "-i", f"color={color}:s={size}:r=30:d={dur}", "-f", "lavfi", "-i", f"sine={tone}:r=48000:d={dur}",
       "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", *extra, str(DIR / name))
    return str(DIR / name)


def clip(path, start=0.0, end=2.0, **kw):
    return make(CLIP, path=path, start=start, end=end, **kw)


def pixel(surface, x=0.5, y=0.5):
    w, h = surface.get_width(), surface.get_height()
    i = int(h * y) * surface.get_stride() + int(w * x) * 4
    b, g, r = surface.get_data()[i:i + 3]
    return r, g, b


def info(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)], capture_output=True)
    return {s["codec_type"]: s for s in json.loads(r.stdout)["streams"]}


def loud(path, at, dur=0.3):
    r = subprocess.run(["ffmpeg", "-ss", str(at), "-t", str(dur), "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    return float(r.split("max_volume:")[1].split()[0])


class Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.red, cls.blue = video("red.mp4", "red"), video("blue, 'x' [1].mp4", "blue")
        cls.tall = video("tall.mp4", "lime", "360x640")

    def near(self, got, want, by=12):
        self.assertTrue(all(abs(a - b) <= by for a, b in zip(got, want)), f"{got} != {want}")

    def project(self, *clips, **kw):
        return Project({"clips": list(clips), **kw})

    def test_layout_and_transition(self):
        p = self.project(clip(self.red, trans={"kind": "fade", "dur": 1.0}), clip(self.blue))
        a, b = p.layout()
        self.assertEqual((a.n, a.tout, b.at, b.tin, p.total()), (60, 30, 30, 30, 90))
        p.clips[0]["trans"]["dur"] = 50  # длиннее половины клипа не бывает
        self.assertEqual(p.layout()[1].at, 30)

    def test_split_undo_ripple(self):
        t = make(TITLE, start=2.5)
        music = make(SOUND, path=self.red, start=2.5, out=1.0)
        p = self.project(clip(self.red), clip(self.blue), titles=[t], sounds=[music])
        p.split(30)
        self.assertEqual([round(c["end"] - c["start"], 3) for c in p.clips], [1, 1, 2])
        self.assertEqual(p.total(), 135 + 60)  # титр длиннее клипов
        p.remove({p.clips[0]["id"]})
        self.assertAlmostEqual(p.titles[0]["start"], 1.5)  # титр уехал вместе со своим клипом
        self.assertEqual(p.sounds[0]["start"], 2.5)  # музыка осталась
        p.undo(), p.undo()
        self.assertEqual(len(p.clips), 2)
        p.redo()
        self.assertEqual(len(p.clips), 3)

    def test_drag_is_one_undo(self):
        p = self.project(clip(self.red))
        p.begin()
        for end in (1.9, 1.5, 1.0):
            p.begin()
            p.clips[0]["end"] = end
        p.commit()
        self.assertEqual(len(p.undos), 1)
        p.undo()
        self.assertEqual(p.clips[0]["end"], 2.0)

    def test_split_items(self):
        p = self.project(clip(self.red), titles=[make(TITLE, start=0, dur=2)], sounds=[make(SOUND, path=self.red, out=2.0)])
        p.split_item(p.titles[0]["id"], 30)
        p.split_item(p.sounds[0]["id"], 15)
        self.assertEqual([t["dur"] for t in p.titles], [1, 1])
        self.assertEqual([(s["start"], s["in"], s["out"]) for s in p.sounds], [(0, 0, 0.5), (0.5, 0.5, 2)])

    def test_frames(self):
        p = self.project(clip(self.red, trans={"kind": "fade", "dur": 1.0}), clip(self.blue))
        self.near(pixel(render.still(p, 5, 320, 180)), (254, 0, 0))
        r, g, b = pixel(render.still(p, 45, 320, 180))
        self.assertTrue(90 < r < 165 and 90 < b < 165, (r, g, b))
        self.near(pixel(render.still(p, 80, 320, 180)), (0, 0, 254))
        self.near(pixel(render.still(p, 89, 320, 180)), (0, 0, 254))
        for kind in render.TRANSITIONS:
            p.clips[0]["trans"]["kind"] = kind
            self.near(pixel(render.still(p, 75, 320, 180)), (0, 0, 254))
            render.still(p, 45, 320, 180)

    def test_same_frame_from_start_and_from_middle(self):
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=3", "-pix_fmt", "yuv420p", str(DIR / "n.mp4"))
        p = self.project(clip(str(DIR / "n.mp4"), 0.4, 2.8, speed=1.5))
        c = render.Composer(p, 320, 180)
        flow = [bytes(c.next().get_data()) for _ in range(p.total())]
        c.close()
        for n in (0, 7, 20, 41):
            other = bytes(render.still(p, n, 320, 180).get_data())
            self.assertLess(sum(abs(a - b) for a, b in zip(flow[n][::97], other[::97])) / len(other[::97]), 4, n)

    def test_fit(self):
        for fit, corner in (("fit", (0, 0, 0)), ("fill", (0, 254, 0))):
            f = render.still(self.project(clip(self.tall, fit=fit)), 3, 320, 180)
            self.near(pixel(f), (0, 254, 0))
            self.near(pixel(f, 0.05), corner)
        side = pixel(render.still(self.project(clip(self.tall, fit="blur")), 3, 320, 180), 0.05)
        self.assertGreater(side[1], 150)
        turned = render.still(self.project(clip(self.tall, rotate=90)), 3, 320, 180)
        self.near(pixel(turned, 0.03), (0, 254, 0))

    def test_looks_and_broken_file(self):
        for look in render.LOOKS:
            f = render.still(self.project(clip(self.red, look=look, brightness=0.05)), 3, 320, 180)
            self.assertNotEqual(pixel(f), (0, 0, 0), look)
        r, g, b = pixel(render.still(self.project(clip(self.red, look="bw")), 3, 320, 180))
        self.assertLess(max(r, g, b) - min(r, g, b), 8)
        self.near(pixel(render.still(self.project(clip("/нет.mp4")), 3, 320, 180)), (0, 0, 0))

    def test_photo_and_titles(self):
        from PIL import Image
        im = Image.new("RGB", (400, 300), "yellow")
        exif = im.getexif()
        exif[0x0112] = 6
        im.save(DIR / "p.jpg", exif=exif)
        self.assertEqual(media.probe(DIR / "p.jpg")["w"], 300)
        p = self.project(make(CLIP, kind="photo", path=str(DIR / "p.jpg"), fit="fill", burns=True), make(CLIP, kind="color", colors=["#00ff00"] * 2))
        for n in (0, 60, 119):
            self.near(pixel(render.still(p, n, 320, 180), 0.02, 0.02), (255, 255, 0), 6)
        for style in render.STYLES:
            p.data["titles"] = [make(TITLE, style=style, text="Привет, мир", start=4, dur=4)]
            clean = bytes(render.still(self.project(p.clips[1]), 60, 320, 180).get_data())
            self.assertNotEqual(bytes(render.still(p, 180, 320, 180).get_data()), clean, style)

    def test_title_motion(self):
        """Каждый вид в любой момент рисуется, посередине виден, а короткий и длинный текст ничего не ломает."""
        import cairo
        for style in render.STYLES:
            for text, dur in (("Привет, мир\nдва", 4.0), ("Ж", 0.3), ("Оченьдлинноесловобезпробелов " * 6 + "😀", 3.0)):
                t = make(TITLE, style=style, text=text, dur=dur)
                for part in (0, 0.03, 0.1, 0.2, 0.5, 0.8, 0.97, 1):
                    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 180)
                    render.draw_title(cairo.Context(s), t, 320, 180, dur * part)
                    if part == 0.5:
                        self.assertTrue(any(s.get_data()), style)

    def test_crop_and_move(self):
        """Левая половина красная, правая синяя: рамка берёт то, что под ней, движение приходит в конец."""
        f = str(DIR / "half.mp4")
        ff("-f", "lavfi", "-i", "color=red:s=640x360:r=30:d=2", "-vf", "drawbox=x=320:w=320:h=360:color=blue:t=fill", "-pix_fmt", "yuv420p", f)
        left, right = [0.0, 0.25, 0.4], [0.6, 0.25, 0.4]
        for rect, color in ((left, (254, 0, 0)), (right, (0, 0, 254))):
            self.near(pixel(render.still(self.project(clip(f, fit="fill", crop=rect)), 3, 320, 180), 0.9), color)
            self.near(pixel(render.still(self.project(clip(f, fit="fill", crop=rect)), 3, 320, 180), 0.1), color)
        p = self.project(clip(f, fit="move", crop=left, crop2=right))
        self.near(pixel(render.still(p, 0, 320, 180), 0.9), (254, 0, 0))
        self.near(pixel(render.still(p, 59, 320, 180), 0.1), (0, 0, 254))
        flip = self.project(clip(f, fit="fill", crop=left, flip=True))
        self.near(pixel(render.still(flip, 3, 320, 180)), (0, 0, 254))
        s = render.whole(p.clips[0], 0.5, 320, 180)
        self.near(pixel(s, 0.1), (254, 0, 0)), self.near(pixel(s, 0.9), (0, 0, 254))
        for sw, sh in ((1920, 1080), (1080, 1920), (500, 500)):
            for rect in (None, (0.9, 0.9, 0.9), (-1, -1, 0.001), (0.2, 0.2, 5)):
                x, y, w, h = render.frame_rect(rect, sw, sh, 16 / 9)
                self.assertTrue(0 <= x and 0 <= y and x + w <= 1.0001 and y + h <= 1.0001, (sw, sh, rect))
                self.assertAlmostEqual(w * sw / (h * sh), 16 / 9, places=3)
        self.near(pixel(render.still(self.project(clip(self.tall, fit="move", rotate=90)), 30, 320, 180)), (0, 254, 0))

    def test_enhance(self):
        """Тусклая картинка становится контрастнее, температура и резкость ничего не ломают."""
        f = str(DIR / "dull.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", "-vf", "eq=contrast=0.4:brightness=-0.15:saturation=0.3", "-pix_fmt", "yuv420p", f)
        auto = media.analyse(f, 0, 2)

        def spread(**kw):
            d = sorted(bytes(render.still(self.project(clip(f, **kw)), 30, 160, 90).get_data())[1::4])
            return d[int(len(d) * 0.95)] - d[int(len(d) * 0.05)]
        self.assertGreater(spread(auto=auto), spread() * 1.2)
        r, g, b = pixel(render.still(self.project(clip(f, temp=1.0, sharp=1.0)), 30, 320, 180), 0.02, 0.98)
        gray = str(DIR / "gray.mp4")
        ff("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=1", "-pix_fmt", "yuv420p", gray)
        warm, cold = (pixel(render.still(self.project(clip(gray, 0, 1, temp=t)), 3, 320, 180)) for t in (1.0, -1.0))
        self.assertGreater(warm[0], warm[2] + 20)
        self.assertGreater(cold[2], cold[0] + 20)
        sheet = render.look_sheet(render.still(self.project(clip(f)), 3, 72, 42))
        self.assertEqual(sheet.get_width(), 72 * len(render.LOOKS))

    def test_film(self):
        """Плёнка на ленте: каждый кадр с эффектом клипа, порядок и число кадров прежние."""
        import cairo
        strip = cairo.ImageSurface(cairo.FORMAT_RGB24, 128 * 3, 72)
        cr = cairo.Context(strip)
        for i, color in enumerate(((0.8, 0.2, 0.2), (0.2, 0.8, 0.2), (0.2, 0.2, 0.8))):
            cr.set_source_rgb(*color)
            cr.rectangle(i * 128, 0, 128, 72)
            cr.fill()
        self.assertFalse(render.film_look(clip(self.blue), 128, 72, 16 / 9)[0])
        same = render.film(strip, 3, ("null", 128))
        self.assertGreater(pixel(same, 0.5)[1], pixel(same, 0.5)[0] + 100)
        for look in list(render.LOOKS)[1:]:
            out = render.film(strip, 3, render.film_look(clip(self.blue, look=look), 128, 72, 16 / 9))
            self.assertEqual((out.get_width(), out.get_height()), (384, 72), look)
        noir = render.film(strip, 3, render.film_look(clip(self.blue, look="noir"), 128, 72, 16 / 9))
        for x in (1 / 6, 0.5, 5 / 6):
            rgb = pixel(noir, x)
            self.assertLess(max(rgb) - min(rgb), 8)
        self.assertGreater(pixel(noir, 0.5)[0], pixel(noir, 0.34)[0] + 10)  # затемнение по краям у каждого кадра своё
        side = render.film(strip, 3, render.film_look(clip(self.blue, rotate=90, brightness=0.2), 128, 72, 16 / 9))
        self.assertEqual((side.get_width(), side.get_height()), (40 * 3, 72))
        cr.set_source_rgb(1, 1, 1)
        for i in range(3):  # правая половина каждого кадра белая
            cr.rectangle(i * 128 + 64, 0, 64, 72)
            cr.fill()
        for aspect, wide in ((16 / 9, 128), (9 / 16, 40)):
            left, right = (render.film(strip, 3, render.film_look(clip(self.blue, fit="fill", crop=[x, 0.1, 0.2]), 128, 72, aspect)) for x in (0.05, 0.7))
            self.assertEqual((left.get_width(), left.get_height()), (wide * 3, 72))
            for x in (0.02, 0.32, 0.35, 0.64, 0.98):
                self.assertLess(min(pixel(left, x)), 80)
                self.assertGreater(min(pixel(right, x)), 240)

    def test_fonts(self):
        """Выбранный шрифт меняет титр любого вида, а пропавший из системы ничего не ломает."""
        import cairo

        def shot(style, font):
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 180)
            render.draw_title(cairo.Context(s), make(TITLE, style=style, text="Привет, мир", font=font), 320, 180, 2.0)
            return bytes(s.get_data())
        names = render.fonts()
        self.assertIn("Noto Serif", names)
        for style in render.STYLES:
            self.assertNotEqual(shot(style, ""), shot(style, "Noto Serif"), style)
            self.assertTrue(any(shot(style, "Нет такого шрифта")), style)

    def test_stable(self):
        f = str(DIR / "shaky.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=800x500:r=30:d=2", "-vf", "crop=640:360:80+40*random(1):70+30*random(2)", "-pix_fmt", "yuv420p", f)
        media.make_stable(f)
        copy = info(media.stable(f))["video"]
        self.assertEqual((copy["width"], copy["height"], copy["nb_read_frames"]), (640, 360, info(f)["video"]["nb_read_frames"]))
        render.still(self.project(clip(f, stab=True)), 20, 320, 180)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(render.Cancelled):
            render.export(self.project(clip(self.blue, stab=True)), DIR / "нет2.mp4", 360, stop=stop)
        self.assertFalse(list(media.cache(f, "").parent.glob("*.trf")))

    def test_sound_tools(self):
        quiet = str(DIR / "quiet.wav")
        ff("-f", "lavfi", "-i", "sine=440:r=48000:d=3", "-af", "volume=0.1", quiet)
        level = media.loudness(quiet, 0, 3)
        self.assertLess(level, -30)
        silence = str(DIR / "silence.wav")
        ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "2", silence)
        self.assertIsNone(media.loudness(silence, 0, 2))

        def out(**kw):
            inputs, graph = render.sound_graph(self.project(sounds=[make(SOUND, path=quiet, out=3.0, **kw)]))
            ff(*inputs, "-filter_complex", graph, "-map", "[sound]", str(DIR / "t.wav"))
            return loud(DIR / "t.wav", 1)
        plain = out()
        self.assertAlmostEqual(out(gain=4.0) - plain, 12, delta=0.5)
        for tone in render.TONES:
            self.assertGreater(out(eq=tone, denoise=0.5), -70, tone)

    def test_names(self):
        """Поле с именем метода затирает метод: так однажды перестали вставать клипы на ленту."""
        import ast
        for name in ("app", "timeline", "player", "render", "model"):
            for c in [n for n in ast.walk(ast.parse(Path(render.__file__).with_name(name + ".py").read_text())) if isinstance(n, ast.ClassDef)]:
                methods = {n.name for n in c.body if isinstance(n, ast.FunctionDef)}
                fields = {n.attr for n in ast.walk(c) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                          and isinstance(n.value, ast.Name) and n.value.id == "self"}
                self.assertFalse(methods & fields, f"{name}.{c.name}")

    def test_export(self):
        p = self.project(clip(self.red, 0, 2, speed=2.0), clip(self.blue, mute=True), clip(self.tall, fit="blur"),
                         sounds=[make(SOUND, path=self.red, start=4.5, out=2.0)], titles=[make(TITLE, dur=1.0)])
        out, seen = DIR / "фильм.mp4", []
        render.export(p, out, 360, "good", lambda a, b: seen.append(a / b))
        i = info(out)
        self.assertEqual((i["video"]["width"], i["video"]["height"], int(i["video"]["nb_read_frames"])), (640, 360, 150))
        self.assertAlmostEqual(float(i["audio"]["duration"]), 5.0, delta=0.05)
        self.assertEqual(seen[-1], 1)
        self.assertGreater(loud(out, 0.3), -25)
        self.assertLess(loud(out, 1.5), -60)  # клип без звука
        self.assertGreater(loud(out, 3.5), -25)
        self.near(pixel(render.still(self.project(clip(str(out), 0, 5)), 60, 320, 180)), (0, 0, 254))

    def test_cancel_leaves_nothing(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(render.Cancelled):
            render.export(self.project(clip(self.red)), DIR / "нет.mp4", 360, stop=stop)
        self.assertFalse(list(DIR.glob("*нет*")) + list(DIR.glob(".*нет*")))

    def test_sound_from_middle(self):
        p = self.project(clip(self.red, 0, 1), clip(self.blue, 0, 1, mute=True), clip(self.red, 0, 1))
        for start, quiet in ((0, 1.3), (0.5, 0.8), (1.2, 0.2)):
            inputs, graph = render.sound_graph(p, start)
            ff(*inputs, "-filter_complex", graph, "-map", "[sound]", str(DIR / "s.wav"))
            self.assertLess(loud(DIR / "s.wav", quiet), -60)
            self.assertGreater(loud(DIR / "s.wav", 2.4 - start), -25)

    def test_media(self):
        m = media.probe(self.red)
        self.assertEqual((m["kind"], m["w"], m["audio"]), ("video", 640, True))
        from PIL import Image
        n, w, _ = media.strip_plan(m)
        self.assertEqual(Image.open(media.strip(self.red)).size, (n * w, media.STRIP_H))
        self.assertAlmostEqual(len(media.peaks(self.red)), 100, delta=4)
        self.assertTrue(os.path.exists(media.thumb(self.red)))
        (DIR / "bad.mp4").write_bytes(b"x" * 100)
        with self.assertRaises(ValueError):
            media.probe(DIR / "bad.mp4")

    def test_light_copy_same_frames(self):
        big = str(DIR / "big.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=60:d=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", big)
        self.assertTrue(media.heavy(media.probe(big)))
        self.assertFalse(media.heavy(media.probe(self.red)))
        p = self.project(clip(big, 0.3, 1.9, fit="fit"))
        before = [bytes(render.still(p, n, 180, 320, draft=True).get_data()) for n in (0, 17, 40)]
        media.make_light(big)
        self.assertIsNotNone(media.light(big))
        for n, a in zip((0, 17, 40), before):
            b = bytes(render.still(p, n, 180, 320, draft=True).get_data())
            self.assertLess(sum(abs(x - y) for x, y in zip(a[::97], b[::97])) / len(a[::97]), 6, n)

    def test_hdr(self):
        f = str(DIR / "hdr.mp4")
        ff("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=1", "-vf", "format=yuv420p10le,setparams=color_trc=arib-std-b67:color_primaries=bt2020:colorspace=bt2020nc",
           "-c:v", "libx265", "-x265-params", "log-level=none:transfer=arib-std-b67:colorprim=bt2020:colormatrix=bt2020nc", f)
        self.assertTrue(media.probe(f)["hdr"])
        r, g, b = pixel(render.still(self.project(clip(f, 0, 1)), 3, 320, 180))
        self.assertTrue(40 < r < 230 and max(r, g, b) - min(r, g, b) < 12, (r, g, b))

    def test_save_load(self):
        p = self.project(clip(self.red))
        p.data["name"] = "Отпуск"
        p.save()
        self.assertEqual(projects()[0][1], "Отпуск")
        self.assertEqual(Project.load(p.file).snapshot(), p.snapshot())
        old = json.loads(p.snapshot())
        del old["clips"][0]["look"]  # проект из прежней версии
        self.assertEqual(Project(old).clips[0]["look"], "none")

    def test_project_folder(self):
        """Файлы копируются в проект, исходник можно удалить, отмена и перенос папки работают."""
        import shutil
        source = str(DIR / "стол" / 'мой "клип" [1].mp4')
        os.makedirs(os.path.dirname(source))
        shutil.copy2(self.red, source)
        p = self.project(clip(source), media=[source], name="Море: 2026")
        p.edit(lambda: p.clips.append(clip(source, 0.5, 1.0)))
        p.save()
        self.assertEqual((p.folder.name, p.strangers()), ("Море 2026", [source]))
        shares = []
        new = media.bring(source, p.folder / "Медиа", shares.append)
        self.assertEqual((shares[-1], media.bring(source, p.folder / "Медиа")), (1.0, new))  # второй раз не копируется
        self.assertEqual(media.cache(source, ""), media.cache(new, ""))  # готовое в кэше годится и копии
        p.swap(source, new)
        os.remove(source)
        self.assertEqual(p.strangers(), [])
        self.assertTrue(p.undo() and len(p.clips) == 1 and p.clips[0]["path"] == new and p.redo())
        p.save()
        self.assertNotIn(str(DIR), p.file.read_text(encoding="utf-8"))  # внутри папки путей снаружи нет
        p.data["name"] = "Горы"
        p.rename_folder()
        p.save()
        self.assertEqual(p.folder.name, "Горы")
        moved = p.folder.rename(DIR / "films" / "Перенесли")
        q = Project.load(moved / "Проект.json")
        self.assertTrue(all(os.path.exists(c["path"]) for c in q.clips) and q.clips[1]["start"] == 0.5)
        q.data["media"].clear(), q.clips.clear(), q.dropped.add(str(moved / "Медиа" / os.path.basename(new)))
        self.assertEqual(len(q.spare()), 1)

    def test_bring_stops(self):
        folder, stop = DIR / "стоп", threading.Event()
        stop.set()
        with self.assertRaises(media.Stopped):
            media.bring(self.red, folder, stop=stop)
        self.assertEqual(list(folder.iterdir()), [])
        (folder / ".abc.part").write_bytes(b"1")
        (folder / "red.mp4").write_bytes(b"other")  # чужой файл с тем же именем не затирается
        self.assertEqual(os.path.basename(media.bring(self.red, folder)), "red 2.mp4")
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["red 2.mp4", "red.mp4"])

    def test_old_project_moves(self):
        folder = DIR / "data/avix-next/projects"
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / "20260101-000000-abcd.json"
        f.write_text(json.dumps({"name": "Старый", "clips": [clip(self.red)], "media": [self.red]}), encoding="utf-8")
        self.assertIn(f, [x[0] for x in projects()])
        p = Project.load(f)
        p.save()
        self.assertEqual((p.folder.name, f.exists(), f.with_suffix(".json.old").exists()), ("Старый", False, True))
        self.assertEqual([x[0] for x in projects() if x[1] == "Старый"], [p.file])

    def test_free_crop(self):
        """Середина вертикального видео становится горизонтальным фильмом: верх и низ отброшены, круг остаётся кругом."""
        f = str(DIR / "tall3.mp4")
        ff("-f", "lavfi", "-i", "color=red:s=360x640:r=30:d=1", "-vf", "drawbox=y=240:w=360:h=160:color=lime:t=fill,drawbox=y=400:w=360:h=240:color=blue:t=fill,"
           "drawbox=x=130:y=270:w=100:h=100:color=white:t=fill", "-pix_fmt", "yuv420p", f)
        rect = [0.0, 240 / 640, 1.0, 160 / 640]
        p = self.project(clip(f, end=1.0, fit="fill", crop=rect))
        p.data["aspect"] = aspect_of(360, 160)
        self.assertEqual((p.data["aspect"], sides("9:16"), aspect_of(1920, 1080), aspect_of(1080, 1920)), ("360:160", (9, 16), "16:9", "9:16"))
        w, h = render.size_of(p, 480)
        self.assertAlmostEqual(w / h, 2.25, delta=0.02)
        for name, s, w, h in (("кадр", render.still(p, 3, w, h), w, h), ("лента", render.film_look(p.clips[0], 40, 72, 2.25), 0, 0)):
            if name == "лента":
                self.assertEqual(s[1], 160)
                continue
            for x, y in ((0.02, 0.04), (0.98, 0.04), (0.02, 0.96), (0.98, 0.96)):
                self.near(pixel(s, x, y), (0, 254, 0))
            wide = sum(min(pixel(s, x / w, 0.5)) > 200 for x in range(w))
            high = sum(min(pixel(s, 0.5, y / h)) > 200 for y in range(h))
            self.assertAlmostEqual(wide / high, 1, delta=0.04)
        s = render.still(self.project(clip(f, end=1.0, fit="fill", crop=[0, 0.375, 0.5, 0.25])), 3, 320, 180)  # фильм другой формы: поля, не растяжение
        self.near(pixel(s, 0.02), (0, 0, 0)), self.near(pixel(s, 0.3), (0, 254, 0))
        strip = self.project(clip(f))
        for aspect in ("1000:100", "100:1000"):
            strip.data["aspect"] = aspect
            self.assertLessEqual(max(render.size_of(strip, 1080)), 1920)
        out = DIR / "полоса.mp4"
        q = self.project(clip(f, end=1.0, fit="fill", crop=rect), clip(self.red))
        render.save_piece(q, "clips", q.clips[0], out)
        self.assertEqual([info(out)["video"][k] for k in ("width", "height")], [360, 160])

    def test_piece(self):
        """Клип с ленты отдельным файлом."""
        p = self.project(clip(self.blue, trans={"kind": "fade", "dur": 0.5}), clip(self.red, 0.5, 1.5, speed=2.0, look="bw"), titles=[make(TITLE)])
        self.assertEqual(render.piece("clips", p.clips[0]), (os.path.basename(self.blue), self.blue))
        whole, part, sound = DIR / "целый.mp4", DIR / "кусок.mp4", DIR / "звук.m4a"
        render.save_piece(p, "clips", p.clips[0], whole)
        self.assertEqual(whole.read_bytes(), Path(self.blue).read_bytes())
        self.assertEqual(render.piece("clips", p.clips[1]), ("red.mp4", None))
        render.save_piece(p, "clips", p.clips[1], part)
        v = info(part)["video"]
        self.assertEqual((int(v["nb_read_frames"]), v["width"], v["height"]), (15, 640, 360))
        r, g, b = pixel(render.still(self.project(clip(str(part), 0, 0.5)), 5, 320, 180))
        self.assertLess(max(r, g, b) - min(r, g, b), 12)
        self.assertGreater(loud(part, 0.1), -40)
        tall = self.project(clip(self.red), clip(self.tall, 0.5, 1.0, fit="blur"))
        render.save_piece(tall, "clips", tall.clips[1], part)  # вертикальный клип остаётся вертикальным
        self.assertEqual([info(part)["video"][k] for k in ("width", "height")], [360, 640])
        s = make(SOUND, path=self.red, **{"in": 0.5}, out=1.5)
        self.assertEqual(render.piece("sounds", s), ("red.m4a", None))
        render.save_piece(p, "sounds", s, sound)
        self.assertAlmostEqual(float(info(sound)["audio"]["duration"]), 1.0, delta=0.06)
        self.assertFalse([f for f in DIR.iterdir() if f.name.startswith(".")])


if __name__ == "__main__":
    unittest.main()
