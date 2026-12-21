import os, sys, subprocess, tempfile, threading, unittest
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "overlay/usr/share/avix/gallery"))
import core
from core import Edit
from PIL import Image


def corners(im):
    """Цвета четырёх углов: видно любой поворот и отражение."""
    w, h = im.size
    im = im.convert("RGB")
    near = lambda c: "".join("1" if v > 127 else "0" for v in c)
    return [near(im.getpixel(p)) for p in ((3, 3), (w - 4, 3), (w - 4, h - 4), (3, h - 4))]


def sample(w=80, h=40):
    im = Image.new("RGB", (w, h))
    for box, c in (((0, 0), "red"), ((w // 2, 0), "lime"), ((w // 2, h // 2), "blue"), ((0, h // 2), "white")):
        im.paste(c, (*box, box[0] + w // 2, box[1] + h // 2))
    return im


R, G, B, W = "100", "010", "001", "111"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.lib = core.Library(self.home, Path(self.tmp.name) / "data", Path(self.tmp.name) / "cache")
        self.lib.set_setting("folders", [str(self.home)])

    def tearDown(self):
        self.lib.db.close()
        self.tmp.cleanup()

    def photo(self, name="a.jpg", **kw):
        p = self.home / name
        p.parent.mkdir(parents=True, exist_ok=True)
        sample().save(p, **kw)
        return str(p)

    def video(self, name="v.mp4", extra=()):
        p = str(self.home / name)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=4", "-f", "lavfi",
                        "-i", "sine=d=4", "-pix_fmt", "yuv420p", *extra, p], check=True)
        self.lib.add(p)
        return next(i for i in self.lib.items() if i.path == p)

    def test_scan_skips_hidden_git_links(self):
        self.photo("ok.jpg"); self.photo(".hid/x.jpg"); self.photo("proj/src/x.png"); self.photo("node_modules/x.png")
        (self.home / "proj/.git").mkdir(); (self.home / "t.txt").write_text("x"); (self.home / "empty.jpg").touch()
        os.symlink(self.home / "ok.jpg", self.home / "link.jpg"); os.symlink(self.home, self.home / "loop")
        names = lambda **k: sorted(os.path.basename(p) for p, _, _ in core.scan(self.home, **k))
        self.assertEqual(names(), ["ok.jpg"])
        self.assertEqual(names(projects=True), ["ok.jpg", "x.png"])

    def test_hidden_folder_leaves_index_and_thumbs(self):
        self.photo("a.jpg"); p = self.photo("secret/in/b.jpg")
        self.lib.refresh(); self.lib.thumb(p, os.stat(p).st_mtime)
        self.lib.set_setting("hidden", [str(self.home / "secret")])
        self.assertTrue(self.lib.refresh())
        self.assertEqual([i.name for i in self.lib.items()], ["a.jpg"])
        self.assertEqual(os.listdir(self.lib.thumbs), [])
        self.assertTrue(os.path.exists(p))

    def test_default_folders(self):
        for n in ("Картинки/a.jpg", "Видео/b.jpg", "Documents/in/c.jpg", "Загрузки/d.jpg", "e.jpg", "work/f.jpg"):
            self.photo(n)
        (self.home / ".config").mkdir()
        (self.home / ".config/user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Картинки"\nXDG_VIDEOS_DIR="$HOME/"\n')
        self.lib.set_setting("folders", None)
        self.lib.refresh()
        self.assertEqual(sorted(i.name for i in self.lib.items()), ["a.jpg", "b.jpg", "c.jpg"])
        before = self.lib.scope()
        self.lib.set_setting("folders", self.lib.folders() + [str(self.home / "work")])
        self.assertNotEqual(self.lib.scope(), before)
        self.lib.refresh()
        self.assertIn("f.jpg", [i.name for i in self.lib.items()])

    def test_dates(self):
        f = lambda n: (lambda s: s and datetime.fromtimestamp(s).strftime("%Y%m%d %H%M%S"))(core.date_from_name(n))
        self.assertEqual(f("IMG_20180523_155305_1CS.jpg"), "20180523 155305")
        self.assertEqual(f("2020-07-04 09-33-37.MP4"), "20200704 093337")
        self.assertEqual(f("simplescreenrecorder-2026-12-19_15.24.03.mkv"), "20261219 152403")
        for n in ("f87272353.jpg", "20189999.jpg", "20180231.jpg", "u301973.jpg"):
            self.assertIsNone(f(n), n)

    def test_exif_date_wins_and_broken_file_survives(self):
        e = Image.Exif(); e[306] = "2011:02:03 04:05:06"; e[274] = 6
        p = self.photo("IMG_20180523_155305.jpg", exif=e)
        (self.home / "bad.jpg").write_bytes(b"not an image")
        self.assertTrue(self.lib.refresh())
        self.assertFalse(self.lib.refresh())
        items = {i.name: i for i in self.lib.items()}
        self.assertEqual(datetime.fromtimestamp(items[os.path.basename(p)].taken).year, 2011)
        self.assertEqual((items[os.path.basename(p)].width, items[os.path.basename(p)].height), (40, 80))
        self.assertIn("bad.jpg", items)
        with self.assertRaises(core.GalleryError):
            self.lib.thumb(str(self.home / "bad.jpg"), 1)

    def test_transform_composition(self):
        """Любая последовательность кнопок даёт то же, что честные повороты картинки."""
        T = Image.Transpose
        ops = {"rotate_right": T.ROTATE_270, "rotate_left": T.ROTATE_90, "mirror": T.FLIP_LEFT_RIGHT,
               "mirror_vertical": T.FLIP_TOP_BOTTOM}
        import itertools
        for seq in itertools.product(ops, repeat=3):
            e, im = Edit(crop=(0.5, 0, 1, 0.5)), sample()
            for s in seq:
                e, im = getattr(e, s)(), im.transpose(ops[s])
            self.assertEqual(corners(core.apply_edit(sample(), e, crop=False)), corners(im), seq)
            self.assertEqual(set(corners(core.apply_edit(sample(), e))), {G}, seq)  # рамка осталась на своём углу

    def test_straighten_has_no_empty_corners(self):
        im = Image.new("RGB", (300, 100), "white")
        for a in (-45, -10, 3, 45):
            out = core.straighten(im, a)
            self.assertEqual(out.size, im.size)
            self.assertGreater(min(out.crop((1, 1, 299, 99)).convert("L").getdata()), 250)

    def test_save_replace_and_revert(self):
        e = Image.Exif(); e[306] = "2011:02:03 04:05:06"; e[274] = 6; e[271] = "Cam"
        p = self.photo(exif=e, quality=95)
        self.lib.add(p); before = Path(p).read_bytes()
        shown = corners(core.load_image(p))
        self.assertEqual(self.lib.save_photo(p, Edit().rotate_right(), False), p)
        self.assertEqual(corners(core.load_image(p)), shown[-1:] + shown[:-1])
        with Image.open(p) as im:
            self.assertEqual((im.getexif()[274], im.getexif()[271]), (1, "Cam"))
        self.lib.save_photo(p, Edit(crop=(0, 0, .5, .5)), False)
        self.assertTrue(self.lib.has_original(p))
        self.lib.revert(p)
        self.assertEqual(Path(p).read_bytes(), before)
        self.assertFalse(self.lib.has_original(p))
        self.assertEqual([x for x in os.listdir(self.home)], ["a.jpg"])

    def test_copies_never_overwrite(self):
        p = self.photo(); self.lib.add(p)
        a = self.lib.save_photo(p, Edit().mirror(), True); b = self.lib.save_photo(p, Edit(), True)
        c = self.lib.save_photo(a, Edit(), True)
        self.assertEqual([os.path.basename(x) for x in (a, b, c)], ["a (правка).jpg", "a (правка 2).jpg", "a (правка 3).jpg"])
        t = {i.name: i.taken for i in self.lib.items()}
        self.assertEqual(len(set(t.values())), 1)

    def test_wallpaper_file(self):
        self.assertEqual(self.lib.wallpaper(self.photo("a.jpg")), str(self.home / "a.jpg"))
        e = Image.Exif(); e[274] = 6
        first = self.lib.wallpaper(self.photo("r.jpg", exif=e))
        self.assertEqual(Image.open(first).size, (40, 80))
        second = self.lib.wallpaper(self.photo("w.webp"))
        self.assertEqual(Image.open(second).format, "PNG")
        self.assertFalse(os.path.exists(first))

    def test_formats(self):
        for ext in ("png", "webp", "bmp", "tiff"):
            p = self.photo("f." + ext); self.lib.add(p)
            self.lib.save_photo(p, Edit(angle=5, brightness=1.2, contrast=.9, color=0), False)
            self.assertEqual(core.load_image(p).size, (80, 40))
        rgba = str(self.home / "t.png"); Image.new("RGBA", (50, 50), (255, 0, 0, 0)).save(rgba); self.lib.add(rgba)
        self.lib.save_photo(rgba, Edit(brightness=1.3), False)
        self.assertEqual(core.load_image(rgba).getpixel((5, 5))[3], 0)
        gif = str(self.home / "g.gif")
        sample().save(gif, save_all=True, append_images=[Image.new("RGB", (80, 40))]); self.lib.add(gif)
        with self.assertRaises(core.GalleryError):
            self.lib.save_photo(gif, Edit(), False)
        self.assertTrue(self.lib.save_photo(gif, Edit(), True).endswith(".jpg"))

    def test_video_edit(self):
        v = self.video()
        self.assertEqual((v.width, v.height, round(v.duration)), (320, 180, 4))
        self.assertTrue(os.path.exists(self.lib.thumb(v.path, v.mtime, v.duration)))
        seen = []
        out = self.lib.save_video(v, Edit(crop=(0, 0, .5, 1)).rotate_right(), 1, 2.5, True, seen.append)
        got = core.video_meta(out)
        self.assertEqual((got["width"], got["height"]), (180, 160)); self.assertAlmostEqual(got["duration"], 1.5, delta=.1)
        self.assertTrue(seen)
        src = core.video_frame(v.path, 1).transpose(Image.Transpose.ROTATE_270).crop((0, 0, 180, 160))
        new = core.video_frame(out, 0)
        from PIL import ImageChops, ImageStat
        self.assertLess(max(ImageStat.Stat(ImageChops.difference(src, new)).mean), 12)

    def test_video_cancel_leaves_nothing(self):
        v = self.video(); stop = threading.Event(); stop.set()
        before, names = Path(v.path).read_bytes(), os.listdir(self.home)
        with self.assertRaisesRegex(core.GalleryError, "отменено"):
            self.lib.save_video(v, Edit().mirror(), 0, 4, False, cancel=stop)
        self.assertEqual((Path(v.path).read_bytes(), os.listdir(self.home)), (before, names))

    def test_arrange(self):
        I = lambda n, d, k="photo", s=1: core.Item("/x/" + n, k, s, 0, datetime(*d).timestamp())
        items = [I("2.jpg", (2025, 1, 5)), I("10.jpg", (2025, 1, 9), s=5), I("v.mp4", (2024, 3, 1), "video")]
        self.assertEqual([t for t, _ in core.arrange(items)], ["Январь 2025", "Март 2024"])
        self.assertEqual([t for t, _ in core.arrange(items, newest=False, scale="year")], ["2024", "2025"])
        self.assertEqual([t for t, _ in core.arrange(items, "type")], ["Фото · JPEG", "Видео · MP4"])
        self.assertEqual([i.name for i in core.arrange(items, "name", newest=True)[0][1]], ["2.jpg", "10.jpg", "v.mp4"])
        self.assertEqual(core.arrange(items, "size")[0][1][0].name, "10.jpg")


class Duplicates(unittest.TestCase):
    setUp = Case.setUp
    tearDown = Case.tearDown

    def put(self, rel, data):
        f = self.home / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return str(f)

    def test_same_bytes_grouped_copy_goes_last(self):
        a = self.put("Фото/IMG_1.jpg", b"x" * 5000)
        b = self.put("Фото/IMG_1 (1).jpg", b"x" * 5000)
        c = self.put("Архив/Старое/IMG_1.jpg", b"x" * 5000)
        self.put("Фото/другой.jpg", b"y" * 5000)  # тот же размер, другое содержимое
        self.put("Фото/один.jpg", b"z" * 10)
        self.lib.refresh()
        groups = self.lib.duplicates(self.lib.items())
        self.assertEqual([[i.path for i in g] for g in groups], [[a, c, b]])

    def test_favourite_kept_and_marks_move(self):
        a = self.put("a.jpg", b"q" * 300)
        b = self.put("Папка/b.jpg", b"q" * 300)
        self.lib.refresh()
        self.lib.set_fav(b, True)
        self.lib.set_content(a, os.stat(a).st_mtime, "собака")
        keep, copy = self.lib.duplicates(self.lib.items())[0]
        self.assertEqual(keep.path, b)
        self.lib.merge_into(keep, [copy])
        got = {i.path: i for i in self.lib.items()}[b]
        self.assertTrue(got.fav)
        self.assertEqual(got.content, "собака")

    def test_folder_order_decides(self):
        pics, docs = self.home / "Изображения", self.home / "Документы"
        self.lib.set_setting("folders", [str(pics), str(docs)])
        d = self.put("Документы/f.jpg", b"w" * 100)
        p = self.put("Изображения/Корзина/IPhone/f.jpg", b"w" * 100)
        self.lib.refresh()
        self.assertEqual(self.lib.duplicates(self.lib.items())[0][0].path, p)

    def test_copy_files(self):
        a, b = self.put("a.jpg", b"a" * 3000), self.put("x/a.jpg", b"b" * 50)
        os.utime(a, (1000, 1000))
        out = self.home / "Куда"
        out.mkdir()
        (out / "a.jpg").write_bytes(b"old")
        copies, problems = core.copy_files([a, b, str(self.home / "нет.jpg")], str(out))
        self.assertEqual([os.path.basename(c) for c in copies], ["a (1).jpg", "a (2).jpg"])
        self.assertEqual([os.path.basename(p) for p, _ in problems], ["нет.jpg"])
        self.assertEqual((out / "a.jpg").read_bytes(), b"old")
        self.assertEqual((out / "a (1).jpg").read_bytes(), b"a" * 3000)
        self.assertEqual(os.stat(copies[0]).st_mtime, 1000)
        self.assertEqual(Path(a).read_bytes(), b"a" * 3000)
        self.assertEqual(len(os.listdir(out)), 3)

    def test_copy_stop_leaves_nothing(self):
        a = self.put("a.jpg", b"a" * (3 << 20))
        out = self.home / "Куда"
        out.mkdir()
        calls = iter([False, False, True, True, True])
        self.assertEqual(core.copy_files([a], str(out), stop=lambda: next(calls)), ([], []))
        self.assertEqual(os.listdir(out), [])

    def test_copy_no_access(self):
        a = self.put("a.jpg", b"a")
        copies, problems = core.copy_files([a], str(self.home / "нет такой"))
        self.assertEqual((copies, len(problems)), ([], 1))

    def test_files_text(self):
        self.assertEqual([core.files_text(n) for n in (1, 3, 5, 11, 21, 112)],
                         ["1 файл", "3 файла", "5 файлов", "11 файлов", "21 файл", "112 файлов"])

    def test_digest_cached_and_stop(self):
        self.put("a.jpg", b"k" * 100)
        b = self.put("b.jpg", b"k" * 100)
        self.lib.refresh()
        self.assertIsNone(self.lib.duplicates(self.lib.items(), stop=lambda: True))
        self.assertEqual(len(self.lib.duplicates(self.lib.items())), 1)
        with open(b, "ab") as f:
            f.write(b"!")
        os.utime(b, (1, 1))
        self.lib.refresh()
        self.assertEqual(self.lib.duplicates(self.lib.items()), [])


if __name__ == "__main__":
    unittest.main()
