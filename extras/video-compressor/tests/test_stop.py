#!/usr/bin/env python3
"""Остановка сжатия и раскадровки: python3 extras/video-compressor/tests/test_stop.py (нужны ffmpeg и DISPLAY)."""
import glob
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "../overlay/usr/share/avix/video-compressor/video_tool.py")
sys.argv.append("--selftest")
spec = importlib.util.spec_from_file_location("video_tool", TOOL)
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
sys.argv.remove("--selftest")


def ffmpegs(marker):
    """Живые ffmpeg, у которых в командной строке есть marker (чужие процессы не считаем)."""
    found = []
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(path, "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
        except OSError:
            continue
        if os.path.basename(args[0]) == "ffmpeg" and any(marker in a for a in args):
            found.append(int(path.split("/")[2]))
    return found


class StopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="vt_test_")
        cls.video = os.path.join(cls.tmp.name, "видео тест.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=120",
                        "-c:v", "libx264", "-preset", "ultrafast", cls.video], check=True)
        cls.out = os.path.join(cls.tmp.name, "out", "PR.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.errors = []
        for name in ("showinfo", "showerror"):
            p = mock.patch.object(vt.messagebox, name, side_effect=lambda *a, n=name: self.errors.append((n, a)))
            p.start()
            self.addCleanup(p.stop)
        self.frames_before = set(glob.glob(os.path.join(tempfile.gettempdir(), "vt_frames_*")))

    def pump(self, cond, timeout=20):
        """Ждёт условие внутри mainloop: без него рабочий поток не может обращаться к Tk."""
        end = time.time() + timeout
        ok = []

        def poll():
            if cond():
                ok.append(True)
            if ok or time.time() > end:
                vt.root.quit()
            else:
                vt.root.after(20, poll)
        vt.root.after(0, poll)
        vt.root.mainloop()
        self.assertTrue(ok, "не дождались")

    def window(self):
        return [w for w in vt.root.winfo_children() if isinstance(w, vt.tk.Toplevel)][0]

    def stop_button(self):
        return [w for w in self.window().winfo_children() if isinstance(w, vt.ttk.Button)][0]

    def status(self):
        return [w for w in self.window().winfo_children() if isinstance(w, vt.ttk.Label)][-1].cget("text")

    def fill(self, widget, text):
        widget.delete(0, "end")
        widget.insert(0, text)

    def assert_clean(self):
        self.assertEqual(ffmpegs(self.tmp.name), [])
        self.assertEqual(glob.glob(self.tmp.name + "/**/*.part*", recursive=True), [])
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), "vt_frames_*"))) - self.frames_before, set())
        self.assertEqual(self.errors, [])

    def stop_compress(self, action):
        os.makedirs(os.path.dirname(self.out), exist_ok=True)
        with open(self.out, "w") as f:
            f.write("прежний результат")
        self.fill(vt.ent_in, self.video)
        self.fill(vt.ent_out, self.out)
        vt.btn_compress.invoke()
        self.pump(lambda: ffmpegs(self.tmp.name) and "%" in self.status() and os.path.exists(self.out[:-4] + ".part.mp4"))
        action()
        self.pump(lambda: vt._stop_current is None, timeout=5)
        self.assert_clean()
        with open(self.out) as f:
            self.assertEqual(f.read(), "прежний результат")
        self.assertEqual(str(vt.btn_compress["state"]), "normal")

    def test_compress_button(self):
        self.stop_compress(lambda: self.stop_button().invoke())

    def test_compress_window_cross(self):
        self.stop_compress(lambda: vt.root.tk.call(self.window().protocol("WM_DELETE_WINDOW")))

    def start_extract(self, step):
        self.fill(vt.ent_vid, self.video)
        self.fill(vt.ent_step, str(step))
        vt.btn_extract.invoke()

    def stop_extract_at(self, step, text):
        self.start_extract(step)
        self.pump(lambda: self.status().startswith(text), timeout=90)
        self.stop_button().invoke()
        self.pump(lambda: vt._stop_current is None, timeout=5)
        self.assert_clean()
        self.assertFalse(os.path.exists(vt.frames_zip_path(self.video, step)))

    def test_extract_ffmpeg(self):
        self.stop_extract_at(20, "Извлекаю кадры… ")

    def test_extract_stamping(self):
        self.stop_extract_at(500, "Подписываю")

    def test_stop_before_start(self):
        job = vt.Job()
        job.stop()
        with self.assertRaises(vt.Stopped):
            vt.compress_video(self.video, self.out, "30%", job=job)
        self.assertEqual(ffmpegs(self.tmp.name), [])

    def test_full_run(self):
        short = os.path.join(self.tmp.name, "short.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", "2", "-i", self.video, short], check=True)
        out = os.path.join(self.tmp.name, "out2", "PRshort.mp4")
        vt.compress_video(short, out, "30%")
        self.assertAlmostEqual(vt.get_media_duration(out), 2, delta=0.2)
        r = vt.extract_frames_zip(short, 500)
        self.assertEqual(r["frames"], 4)
        self.assertTrue(os.path.exists(r["zip"]))
        self.assert_clean()

    def test_same_file_refused(self):
        size = os.path.getsize(self.video)
        with self.assertRaises(RuntimeError):
            vt.compress_video(self.video, self.video, "30%")
        self.assertEqual(os.path.getsize(self.video), size)

    def child(self, tail):
        code = (f"import sys, importlib.util as u\nsys.argv=['x','--selftest']\n"
                f"s=u.spec_from_file_location('v',{TOOL!r}); v=u.module_from_spec(s); s.loader.exec_module(v)\n"
                f"v.ent_in.insert(0,{self.video!r}); v.ent_out.insert(0,{self.out!r})\n"
                f"v.messagebox.askyesno=lambda *a,**k: True\nv.btn_compress.invoke()\n{tail}\nv.root.mainloop()\n")
        p = subprocess.Popen([sys.executable, "-c", code])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        end = time.time() + 15
        while not ffmpegs(self.tmp.name) and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(ffmpegs(self.tmp.name))
        return p

    def test_close_program(self):
        p = self.child("v.root.after(2500, v.close_app)")
        self.assertEqual(p.wait(15), 0)
        self.assert_clean()

    def test_program_killed(self):
        p = self.child("")
        p.send_signal(signal.SIGKILL)
        p.wait()
        time.sleep(0.5)
        self.assertEqual(ffmpegs(self.tmp.name), [])
        vt.remove_file(self.out[:-4] + ".part.mp4")      # убрать за убитой программой некому


if __name__ == "__main__":
    unittest.main(verbosity=2)
