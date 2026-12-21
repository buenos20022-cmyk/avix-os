"""Видео внутри окна: GStreamer через ctypes (пакет с привязками для Python не нужен).
Тот же проигрыватель, что в «Галерее» AVIX, но открывает адрес: файл играет прямо с Диска, по мере загрузки.

Кадры приходят готовыми поверхностями cairo, звук и синхронизацию ведёт сам GStreamer.
"""
import ctypes as C

import cairo

NULL, PAUSED, PLAYING = 1, 3, 4
SECOND = 1_000_000_000
EOS, ERROR, BUFFERING = 1, 2, 32
TYPE_OFFSET = 64  # GstMessage.type идёт сразу после GstMiniObject

P, S, I, U64, I64 = C.c_void_p, C.c_char_p, C.c_int, C.c_uint64, C.c_int64
_gst = None


class GError(C.Structure):
    _fields_ = [("domain", C.c_uint32), ("code", I), ("message", S)]


def _load():
    global _gst
    if _gst:
        return _gst
    gst, app, obj = (C.CDLL(n) for n in ("libgstreamer-1.0.so.0", "libgstapp-1.0.so.0", "libgobject-2.0.so.0"))
    table = {
        gst: {"gst_init": (None, P, P), "gst_element_factory_make": (P, S, S), "gst_object_unref": (None, P),
              "gst_object_ref_sink": (P, P), "gst_parse_bin_from_description": (P, S, I, P),
              "gst_bin_get_by_name": (P, P, S), "gst_util_set_object_arg": (None, P, S, S),
              "gst_element_set_state": (I, P, I), "gst_element_get_state": (I, P, P, P, U64),
              "gst_element_seek_simple": (I, P, I, I, I64), "gst_element_query_position": (I, P, I, P),
              "gst_element_query_duration": (I, P, I, P), "gst_element_get_bus": (P, P),
              "gst_bus_pop_filtered": (P, P, I), "gst_message_parse_error": (None, P, P, P),
              "gst_message_parse_buffering": (None, P, P), "gst_mini_object_unref": (None, P), "gst_sample_get_buffer": (P, P), "gst_sample_get_caps": (P, P),
              "gst_caps_get_structure": (P, P, C.c_uint), "gst_structure_get_int": (I, P, S, P),
              "gst_buffer_extract": (C.c_size_t, P, C.c_size_t, P, C.c_size_t)},
        app: {"gst_app_sink_try_pull_sample": (P, P, U64), "gst_app_sink_try_pull_preroll": (P, P, U64)},
        obj: {"g_object_set": (None, P, S, P, P)},
    }

    class Lib:
        pass
    lib = Lib()
    for dll, functions in table.items():
        for name, (result, *args) in functions.items():
            f = getattr(dll, name)
            f.restype, f.argtypes = result, args
            setattr(lib, name, f)
    lib.gst_init(None, None)
    _gst = lib
    return lib


class Player:
    def __init__(self, uri, max_width=1920, max_height=1080):
        self.g = g = _load()
        self.playing = False
        self.ended = False
        self.waiting = False  # сеть не успевает, ждём запаса
        self.error = None
        self.pending = None
        self.bin = g.gst_element_factory_make(b"playbin", None)
        if not self.bin:
            raise RuntimeError("Не установлен GStreamer (gstreamer1.0-plugins-base)")
        g.gst_object_ref_sink(self.bin)
        sink = g.gst_parse_bin_from_description(
            (f"videoflip method=automatic ! videoconvert ! videoscale ! video/x-raw,format=BGRx,"
             f"width=[1,{max_width}],height=[1,{max_height}],pixel-aspect-ratio=1/1 "
             f"! appsink name=frames max-buffers=2 drop=true").encode(), 1, None)
        if not sink:
            g.gst_object_unref(self.bin)
            raise RuntimeError("Не установлен GStreamer (gstreamer1.0-plugins-good)")
        self.sink = g.gst_bin_get_by_name(sink, b"frames")
        g.g_object_set(self.bin, b"video-sink", sink, None)
        g.gst_util_set_object_arg(self.bin, b"uri", uri.encode())
        self.bus = g.gst_element_get_bus(self.bin)
        g.gst_element_set_state(self.bin, PAUSED)

    def play(self, on=True):
        if not self.bin:
            return
        if on and self.ended:
            self.seek(0)
        self.playing = on
        self.g.gst_element_set_state(self.bin, PLAYING if on and not self.waiting else PAUSED)

    def volume(self, value):
        if self.bin:
            self.g.gst_util_set_object_arg(self.bin, b"volume", f"{value:.3f}".encode())

    def _query(self, f):
        value = I64(0)
        return value.value / SECOND if self.bin and f(self.bin, 3, C.byref(value)) else None

    def position(self):
        return self._query(self.g.gst_element_query_position)

    def duration(self):
        return self._query(self.g.gst_element_query_duration)

    def seek(self, second):
        """Перемотка. Пока идёт предыдущая, запоминается только последнее место."""
        self.ended = False
        self.pending = max(0, second)
        self._seek_now()

    def _seek_now(self):
        if self.pending is None or not self.bin:
            return
        if self.g.gst_element_get_state(self.bin, None, None, 0) != 2:  # 2 — ещё занят
            target, self.pending = self.pending, None
            self.g.gst_element_seek_simple(self.bin, 3, 1 | 2, int(target * SECOND))

    def poll(self):
        """Вызывать часто. Возвращает новый кадр или None."""
        if not self.bin:
            return None
        g = self.g
        while msg := g.gst_bus_pop_filtered(self.bus, EOS | ERROR | BUFFERING):
            kind = C.c_uint32.from_address(msg + TYPE_OFFSET).value
            if kind == BUFFERING:
                percent = I(0)
                g.gst_message_parse_buffering(msg, C.byref(percent))
                self.waiting = percent.value < 100
                if self.playing:
                    g.gst_element_set_state(self.bin, PAUSED if self.waiting else PLAYING)
            elif kind == EOS:
                self.ended, self.playing = True, False
                g.gst_element_set_state(self.bin, PAUSED)
            elif not self.error:
                err = C.POINTER(GError)()
                g.gst_message_parse_error(msg, C.byref(err), None)
                self.error = err.contents.message.decode("utf-8", "replace") if err else "Ошибка видео"
                self.playing = False
            g.gst_mini_object_unref(msg)
        self._seek_now()
        # Порядок важен: запрос обычного кадра сбрасывает кадр, подготовленный на паузе
        sample = g.gst_app_sink_try_pull_preroll(self.sink, 0) or g.gst_app_sink_try_pull_sample(self.sink, 0)
        if not sample:
            return None
        try:
            s = g.gst_caps_get_structure(g.gst_sample_get_caps(sample), 0)
            w, h = I(0), I(0)
            g.gst_structure_get_int(s, b"width", C.byref(w))
            g.gst_structure_get_int(s, b"height", C.byref(h))
            data = bytearray(w.value * h.value * 4)
            raw = (C.c_char * len(data)).from_buffer(data)
            g.gst_buffer_extract(g.gst_sample_get_buffer(sample), 0, raw, len(data))
        finally:
            g.gst_mini_object_unref(sample)
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, w.value, h.value, w.value * 4)

    def close(self):
        if self.bin:
            g = self.g
            g.gst_element_set_state(self.bin, NULL)
            for o in (self.bus, self.sink, self.bin):
                g.gst_object_unref(o)
            self.bin = None
