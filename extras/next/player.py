"""Просмотр: звук идёт в PulseAudio, картинка подстраивается под звук."""
import ctypes as C
import subprocess
import threading
import time
from collections import deque

import media
from render import Composer, sound_graph

RATE, FRAME = 48000, 4
AHEAD = 12  # кадров наперёд


class _Spec(C.Structure):
    _fields_ = [("format", C.c_int), ("rate", C.c_uint32), ("channels", C.c_uint8)]


class _Buffer(C.Structure):
    _fields_ = [(n, C.c_uint32) for n in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class Speaker:
    """Вывод звука. Без звуковой службы просто отсчитывает время."""

    def __init__(self):
        self.pa = self.lib = None
        self.began, self.written, self.latency, self.stamp = None, 0, 0.0, 0.0
        try:
            lib = C.CDLL("libpulse-simple.so.0")
        except OSError:
            return
        lib.pa_simple_new.restype = C.c_void_p
        lib.pa_simple_new.argtypes = [C.c_char_p, C.c_char_p, C.c_int, C.c_char_p, C.c_char_p, C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]
        lib.pa_simple_write.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t, C.c_void_p]
        lib.pa_simple_get_latency.restype = C.c_uint64
        lib.pa_simple_get_latency.argtypes = [C.c_void_p, C.c_void_p]
        lib.pa_simple_flush.argtypes = [C.c_void_p, C.c_void_p]
        lib.pa_simple_free.argtypes = [C.c_void_p]
        size, whole = RATE * FRAME // 8, 0xFFFFFFFF
        self.pa = lib.pa_simple_new(None, b"AVIX NEXT", 1, None, "Просмотр".encode(), C.byref(_Spec(3, RATE, 2)), None,
                                    C.byref(_Buffer(whole, size, whole, whole, whole)), None)
        self.lib = lib

    def write(self, data):
        if self.began is None:
            self.began = time.monotonic()
        if self.pa:
            if self.lib.pa_simple_write(self.pa, data, len(data), None) < 0:
                self.began, self.written = time.monotonic() - self.written / RATE, self.written
                self._free()
            else:
                self.written += len(data) // FRAME
                self.latency, self.stamp = self.lib.pa_simple_get_latency(self.pa, None) / 1e6, time.monotonic()
        if not self.pa:
            self.written += len(data) // FRAME
            time.sleep(max(0, self.began + self.written / RATE - 0.1 - time.monotonic()))

    def time(self):
        """Сколько секунд уже прозвучало."""
        if self.began is None:
            return 0.0
        if not self.pa:
            return min(self.written / RATE, time.monotonic() - self.began)
        played = self.written / RATE - self.latency + (time.monotonic() - self.stamp)
        return max(0.0, min(played, self.written / RATE))

    def _free(self):
        if self.pa:
            self.lib.pa_simple_free(self.pa)
            self.pa = None

    def close(self):
        if self.pa:
            self.lib.pa_simple_flush(self.pa, None)
        self._free()


class Playback:
    """Одно воспроизведение от кадра start. Правка или перемотка — новое воспроизведение."""

    def __init__(self, project, start, w, h, volume=1.0):
        self.fps, self.start, self.total, self.volume = project.fps, start, project.total(), volume
        self.queue, self.room, self.ready = deque(), threading.Condition(), threading.Event()
        self.stopped, self.clock, self.done = False, 0.0, False
        self.project, self.size = project, (w, h)
        self.speaker = None
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._video, self._audio)]
        for t in self.threads:
            t.start()

    def _video(self):
        composer = Composer(self.project, *self.size, self.start, draft=True)
        try:
            for n in range(self.start, self.total):
                with self.room:
                    while len(self.queue) >= AHEAD and not self.stopped:
                        self.room.wait()
                if self.stopped:
                    return
                late = self.ready.is_set() and n < self.now() - 1 and n % 5  # не успеваем: кадр пропустить, звук не держать
                frame = composer.next(skip=bool(late))
                if frame:
                    with self.room:
                        self.queue.append((n, frame))
                    if len(self.queue) >= min(4, self.total - self.start):
                        self.ready.set()
        finally:
            self.ready.set()
            composer.close()

    def _audio(self):
        inputs, graph = sound_graph(self.project, self.start / self.fps)
        proc = subprocess.Popen([*media.FFMPEG, *inputs, "-filter_complex", graph, "-map", "[sound]", "-f", "s16le", "-ar", str(RATE),
                                 "-ac", "2", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        speaker = Speaker()
        try:
            left = round((self.total - self.start) / self.fps * RATE) * FRAME
            step = RATE // 50 * FRAME
            data = proc.stdout.read(step)
            self.ready.wait(10)
            self.speaker = speaker
            while left > 0 and not self.stopped:
                data = data[:left].ljust(min(step, left), b"\0")
                if self.volume < 0.99:
                    data = quieter(data, self.volume)
                speaker.write(data)
                left -= len(data)
                data = proc.stdout.read(step) or b""
            while not self.stopped and speaker.pa and speaker.time() < speaker.written / RATE - 0.02:
                time.sleep(0.02)
            self.done = not self.stopped
        finally:
            speaker.close()
            proc.kill()
            proc.stdout.close()
            proc.wait()

    def now(self):
        """Текущий кадр по звуку, дробный."""
        s = self.speaker
        return self.start + (s.time() * self.fps if s else 0)

    def poll(self):
        """Новый кадр к этому моменту: (номер, картинка) или None."""
        now, frame = self.now(), None
        with self.room:
            while self.queue and (self.queue[0][0] <= now or self.queue[0][0] == self.start):
                frame = self.queue.popleft()
            if frame:
                self.room.notify_all()
        return frame

    def stop(self):
        self.stopped = True
        self.ready.set()
        with self.room:
            self.queue.clear()
            self.room.notify_all()


def quieter(data, volume):
    import array
    a = array.array("h", data)
    k = int(volume * 256)
    return array.array("h", [v * k >> 8 for v in a]).tobytes()
