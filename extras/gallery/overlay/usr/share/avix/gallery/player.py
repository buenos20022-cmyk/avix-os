"""Видео внутри окна: GStreamer через ctypes (пакет с привязками для Python не нужен).

Кадры приходят готовыми поверхностями cairo, звук и синхронизацию ведёт сам GStreamer.
"""
import ctypes as C
import re
import time
from pathlib import Path

import cairo

NULL, PAUSED, PLAYING = 1, 3, 4
SECOND = 1_000_000_000
EOS, ERROR = 1, 2
PTS_OFFSET, NONE = 72, 2**64 - 1  # GstBuffer: pts, dts, duration
TYPE_OFFSET = 64  # GstMessage.type идёт сразу после GstMiniObject

P, S, I, U64, I64 = C.c_void_p, C.c_char_p, C.c_int, C.c_uint64, C.c_int64
PROBE = C.CFUNCTYPE(I, P, P, P)          # (pad, info, данные) → 0 выбросить, 1 пропустить
ADDED = C.CFUNCTYPE(None, P, P, P, P)    # (playbin, внутренний bin, элемент, данные)
_gst = None


class GError(C.Structure):
    _fields_ = [("domain", C.c_uint32), ("code", I), ("message", S)]


def _load():
    global _gst
    if _gst:
        return _gst
    gst, app, obj, glib = (C.CDLL(n) for n in ("libgstreamer-1.0.so.0", "libgstapp-1.0.so.0", "libgobject-2.0.so.0",
                                              "libglib-2.0.so.0"))
    table = {
        gst: {"gst_init": (None, P, P), "gst_element_factory_make": (P, S, S), "gst_object_unref": (None, P),
              "gst_object_ref_sink": (P, P), "gst_parse_bin_from_description": (P, S, I, P),
              "gst_bin_get_by_name": (P, P, S), "gst_element_get_static_pad": (P, P, S),
              "gst_pad_get_current_caps": (P, P), "gst_util_set_object_arg": (None, P, S, S),
              "gst_element_set_state": (I, P, I), "gst_element_get_state": (I, P, P, P, U64),
              "gst_element_seek": (I, P, C.c_double, I, I, I, I64, I, I64), "gst_element_query_position": (I, P, I, P),
              "gst_element_query_duration": (I, P, I, P), "gst_element_get_bus": (P, P),
              "gst_bus_pop_filtered": (P, P, I), "gst_message_parse_error": (None, P, P, P),
              "gst_mini_object_unref": (None, P), "gst_sample_get_buffer": (P, P), "gst_sample_get_caps": (P, P),
              "gst_caps_get_structure": (P, P, C.c_uint), "gst_structure_get_int": (I, P, S, P),
              "gst_object_get_name": (P, P), "gst_pad_add_probe": (C.c_ulong, P, I, PROBE, P, P),
              "gst_buffer_extract": (C.c_size_t, P, C.c_size_t, P, C.c_size_t)},
        app: {"gst_app_sink_try_pull_sample": (P, P, U64), "gst_app_sink_try_pull_preroll": (P, P, U64)},
        obj: {"g_object_set": (None, P, S, P, P), "g_signal_connect_data": (C.c_ulong, P, S, ADDED, P, P, I)},
        glib: {"g_free": (None, P)},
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


class Thinner:
    """При ускорении и у видео 60 кадров в секунду выбрасывает сжатые кадры до декодера: иначе HEVC с телефона встаёт.

    Выбрасываем только то, от чего не зависят остальные кадры:
    H.264 — кадры с nal_ref_idc = 0; HEVC с пометками (x265) — помеченные; HEVC без пометок (iPhone) — хвост группы
    кадров, идущих не по порядку показа: на них ссылаются только соседи по той же группе, стоящие дальше."""

    # Запас, с которым кадр приходит к декодеру, секунд. Обычно 0,3; сам декодер держит кадр около 0,1
    LOW, EMPTY = 0.2, 0.08
    PATIENCE = 0.4  # столько секунд ждём, что запас вернётся сам
    WHOLE_FPS = 45

    def __init__(self, g, hevc, player):
        self.g, self.hevc, self.player = g, hevc, player
        self.top, self.seen, self.credit = -1, 0, 1.0
        self.dry = None  # с какого времени запаса нет
        self.marked = self.cutting = self.skipping = self.orphans = False

    def _slice(self, buf):
        """Первые два байта первого куска изображения или None."""
        head = C.create_string_buffer(512)
        n = self.g.gst_buffer_extract(buf, 0, head, 512)
        if head.raw[:3] == b"\0\0\1" or head.raw[:4] == b"\0\0\0\1":
            starts = (m.end() for m in re.finditer(b"\0\0\1", head.raw[:n]))
        else:
            starts = self._sized(buf)
        for at in starts:
            if self.g.gst_buffer_extract(buf, at, head, 2) < 2:
                return None
            a, b = head.raw[:2]
            if (a >> 1 & 63) < 32 if self.hevc else 1 <= a & 31 <= 5:
                return a, b
        return None

    def _sized(self, buf):
        at, size = 0, C.create_string_buffer(4)
        for _ in range(16):
            if self.g.gst_buffer_extract(buf, at, size, 4) < 4:
                return
            yield at + 4
            at += 4 + int.from_bytes(size.raw, "big")

    def keep(self, buf):
        pts, _, length = (C.c_uint64 * 3).from_address(buf + PTS_OFFSET)
        first = self._slice(buf)
        if not first or pts == NONE:
            return True
        if self.hevc:
            kind = first[0] >> 1 & 63
            key = 16 <= kind < 24
            if key:  # после перемотки время могло уйти назад
                self.top = -1
            self.marked |= kind == 0
            late = pts < self.top
            spare = kind < 16 and kind % 2 == 0 if self.marked else late
        else:
            kind = first[0] & 31
            key, late, spare = kind == 5, False, not first[0] & 0x60
        self.top = max(self.top, pts)
        self.seen += 1
        if not late:
            self.cutting = False
        rate = self.player.rate
        length = length if 0 < length < SECOND else SECOND // 30
        # Обычное видео до 45 кадров в секунду идёт целиком, а 60 на слабом сервере раскодировать не успеть
        whole = rate <= 1 and length >= SECOND * rate / self.WHOLE_FPS
        if whole:
            self.credit, self.cutting = 1.0, False
            if not self.skipping:
                return True
        # Запас кончился: дальше все кадры опаздывали бы и на экран не попал бы ни один.
        # Сразу переходим к опорному кадру, который ещё успевает
        lead = self.player.lead(pts)
        if key and (whole or lead > self.EMPTY):
            self.orphans, self.skipping, self.dry = self.skipping, False, None
        elif lead >= self.EMPTY:
            self.dry = None
        elif not self.dry:
            self.dry = time.monotonic()
        elif time.monotonic() - self.dry > self.PATIENCE:  # сразу после перемотки запас мал всегда
            self.skipping = True
        if self.skipping:
            return False
        if self.orphans and self.hevc and kind in (8, 9):  # RASL: ссылаются на пропущенное до опорного
            return False
        self.credit = min(self.credit + min(1, Player.FAST_FPS * length / SECOND / rate), 2.0)
        if pts < self.player.start or lead < self.LOW:  # разгон до места перемотки или запас тает
            self.credit = min(self.credit, 0)
        # Сначала смотрим несколько кадров: есть ли в этом файле пометки
        if spare and self.seen > 8 and (self.cutting or self.credit < 1):
            self.cutting = self.hevc and not self.marked
            return False
        self.credit = max(self.credit - 1, -1.0)
        return True


class Player:
    FAST_FPS = 30  # кадров в секунду при ускорении: столько раскодируем и показываем

    def __init__(self, path, max_width=1280, max_height=1280):
        self.g = g = _load()
        self.playing = False
        self.ended = False
        self.error = None
        self.pending = self.target = self.clock = None
        self.start = 0  # куда перемотали, нс
        self.rate = 1.0
        # Не playbin3: в GStreamer 1.24.2 он роняет программу, если закрыть видео до первого кадра
        self.bin = g.gst_element_factory_make(b"playbin", None)
        if not self.bin:
            raise RuntimeError("Не установлен GStreamer (gstreamer1.0-plugins-base)")
        g.gst_object_ref_sink(self.bin)
        sink = g.gst_parse_bin_from_description(
            # Сначала уменьшить, потом поворачивать и переводить в цвета экрана: так точек в разы меньше
            ("videorate name=thin drop-only=true ! videoscale ! capsfilter name=first ! videoflip method=automatic "
             # Точно под окно: иначе каждый кадр растягивает X-сервер, а это втрое дороже
             "! videoscale add-borders=false ! capsfilter name=fit ! videoconvert ! video/x-raw,format=BGRx ! appsink name=frames max-buffers=2 drop=true qos=true").encode(), 1, None)
        if not sink:
            g.gst_object_unref(self.bin)
            raise RuntimeError("Не установлен GStreamer (gstreamer1.0-plugins-good)")
        self.sink = g.gst_bin_get_by_name(sink, b"frames")
        self.fit = g.gst_bin_get_by_name(sink, b"fit")
        self.first = g.gst_bin_get_by_name(sink, b"first")
        self.thin = g.gst_bin_get_by_name(sink, b"thin")
        self._limit()
        g.gst_util_set_object_arg(self.first, b"caps", f"video/x-raw,width=[1,{max_width}],height=[1,{max_height}],"
                                  "pixel-aspect-ratio=1/1".encode())
        self.size = self.frame = None
        self._hooks = [ADDED(self._added)]  # ссылки держим сами, иначе Python уничтожит функции
        g.g_signal_connect_data(self.bin, b"deep-element-added", self._hooks[0], None, None, 0)
        g.g_object_set(self.bin, b"video-sink", sink, None)
        tempo = g.gst_element_factory_make(b"scaletempo", None)  # при смене скорости голос не пищит и не басит
        if tempo:
            g.g_object_set(self.bin, b"audio-filter", tempo, None)
        g.gst_util_set_object_arg(self.bin, b"uri", Path(path).absolute().as_uri().encode())
        self.bus = g.gst_element_get_bus(self.bin)
        g.gst_element_set_state(self.bin, PAUSED)

    def _added(self, _bin, _sub, element, _data):
        g = self.g
        name = g.gst_object_get_name(element)
        kind = C.string_at(name)
        g.g_free(name)
        if not kind.startswith((b"avdec_h264", b"avdec_h265")):
            return
        thinner = Thinner(g, kind.startswith(b"avdec_h265"), self)

        def probe(_pad, info, _data):
            try:
                return int(thinner.keep(P.from_address(info + 16).value))  # GstPadProbeInfo.data
            except Exception:
                return 1  # не разобрали — пусть решает декодер
        self._hooks.append(PROBE(probe))
        pad = g.gst_element_get_static_pad(element, b"sink")
        g.gst_pad_add_probe(pad, 1 << 4, self._hooks[-1], None, None)  # GST_PAD_PROBE_TYPE_BUFFER
        g.gst_object_unref(pad)

    def play(self, on=True):
        if not self.bin:
            return
        if on and self.ended:
            self.seek(0)
        self.playing = on
        self.g.gst_element_set_state(self.bin, PLAYING if on else PAUSED)

    def resize(self, width, height):
        """Кадры сразу такого размера."""
        if self.bin and self.frame and self.size != (width, height):
            if not self.size:
                self._keep_first()
            self.size = width, height
            self.g.gst_util_set_object_arg(self.fit, b"caps", f"video/x-raw,width={width},height={height}".encode())
            if not self.playing and not self.ended and self.pending is None:  # на паузе новый кадр сам не придёт
                self.seek(self.position() or 0)

    def lead(self, pts):
        """За сколько секунд до показа пришёл кадр. Вызывается из потока декодера, поэтому GStreamer не спрашиваем."""
        clock = self.clock
        if not clock or not self.playing:
            return 1
        at, when = clock
        return (pts / SECOND - at) / self.rate - (time.monotonic() - when)

    def _keep_first(self):
        """Видео с телефона лежит на боку. Без этого первое уменьшение, до поворота, тоже подстроилось бы
        под окно, не зная о повороте, и сжало бы картинку втрое."""
        g = self.g
        pad = g.gst_element_get_static_pad(self.first, b"src")
        caps = g.gst_pad_get_current_caps(pad)
        g.gst_object_unref(pad)
        if caps:
            w, h = self._dims(caps)
            g.gst_mini_object_unref(caps)
            if (w, h) != self.frame:
                g.gst_util_set_object_arg(self.first, b"caps",
                                          f"video/x-raw,width={w},height={h},pixel-aspect-ratio=1/1".encode())

    def _dims(self, caps):
        s, w, h = self.g.gst_caps_get_structure(caps, 0), I(0), I(0)
        self.g.gst_structure_get_int(s, b"width", C.byref(w))
        self.g.gst_structure_get_int(s, b"height", C.byref(h))
        return w.value, h.value

    def volume(self, value):
        if self.bin:
            self.g.gst_util_set_object_arg(self.bin, b"volume", f"{value:.3f}".encode())

    def _limit(self):
        """При ускорении на экран до 30 кадров в секунду: лишние отбрасываем до уменьшения и поворота."""
        fps = round(self.FAST_FPS / self.rate) if self.rate > 1 else 2**31 - 1
        self.g.gst_util_set_object_arg(self.thin, b"max-rate", str(fps).encode())

    def speed(self, rate):
        """Скорость применяется перемоткой на то же место. Досмотренное видео не трогаем: пуск начнёт его заново."""
        if rate != self.rate:
            self.rate = rate
            self._limit()
            if not self.ended:
                self.seek(self.position() or 0)

    def _query(self, f):
        value = I64(0)
        return value.value / SECOND if self.bin and f(self.bin, 3, C.byref(value)) else None

    def position(self):
        """Пока перемотка не закончилась, GStreamer отвечает нулём или молчит: тогда место — куда перематываем."""
        if self.bin and self.target is not None:
            if self.pending is not None or self.g.gst_element_get_state(self.bin, None, None, 0) == 2:
                return self.target
            self.target = None
        return self._query(self.g.gst_element_query_position)

    def duration(self):
        return self._query(self.g.gst_element_query_duration)

    def seek(self, second):
        """Перемотка. Пока идёт предыдущая, запоминается только последнее место."""
        self.ended = False
        self.pending = self.target = max(0, second)
        self.clock = None
        self._seek_now()

    def _seek_now(self):
        if self.pending is None or not self.bin:
            return
        if self.g.gst_element_get_state(self.bin, None, None, 0) != 2:  # 2 — ещё занят
            target, self.pending = self.pending, None
            self.start = int(target * SECOND)
            self.g.gst_element_seek(self.bin, self.rate, 3, 1 | 2, 1, int(target * SECOND), 0, -1)

    def poll(self):
        """Вызывать часто. Возвращает новый кадр или None."""
        if not self.bin:
            return None
        g = self.g
        while msg := g.gst_bus_pop_filtered(self.bus, EOS | ERROR):
            if C.c_uint32.from_address(msg + TYPE_OFFSET).value == EOS:
                self.ended, self.playing = True, False
                g.gst_element_set_state(self.bin, PAUSED)
            elif not self.error:
                err = C.POINTER(GError)()
                g.gst_message_parse_error(msg, C.byref(err), None)
                self.error = err.contents.message.decode("utf-8", "replace") if err else "Ошибка видео"
                self.playing = False
            g.gst_mini_object_unref(msg)
        self._seek_now()
        if self.playing and (not self.clock or time.monotonic() - self.clock[1] > 0.1):
            at = self.position()
            self.clock = (at, time.monotonic()) if at is not None and self.target is None else None
        # Порядок важен: запрос обычного кадра сбрасывает кадр, подготовленный на паузе
        sample = g.gst_app_sink_try_pull_preroll(self.sink, 0) or g.gst_app_sink_try_pull_sample(self.sink, 0)
        if not sample:
            return None
        try:
            w, h = self.frame = self._dims(g.gst_sample_get_caps(sample))
            data = bytearray(w * h * 4)
            raw = (C.c_char * len(data)).from_buffer(data)
            g.gst_buffer_extract(g.gst_sample_get_buffer(sample), 0, raw, len(data))
        finally:
            g.gst_mini_object_unref(sample)
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, w, h, w * 4)

    def close(self):
        if self.bin:
            g = self.g
            g.gst_element_set_state(self.bin, NULL)
            for o in (self.bus, self.sink, self.fit, self.first, self.thin, self.bin):
                g.gst_object_unref(o)
            self.bin = None
