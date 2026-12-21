"""PDF внутри окна: poppler через ctypes (пакет с привязками для Python не нужен)."""
import ctypes as C
import threading

import cairo

P, S, I, D = C.c_void_p, C.c_char_p, C.c_int, C.c_double
ENCRYPTED = 1
MAX_SIDE = 16000  # cairo не рисует поверхности длиннее 32767 точек
_lib = None


class GError(C.Structure):
    _fields_ = [("domain", C.c_uint32), ("code", I), ("message", S)]


def _load():
    global _lib
    if _lib:
        return _lib
    try:
        poppler = C.CDLL("libpoppler-glib.so.8")
    except OSError:
        raise RuntimeError("для PDF нужен пакет libpoppler-glib8t64") from None
    glib, obj, cr = (C.CDLL(n) for n in ("libglib-2.0.so.0", "libgobject-2.0.so.0", "libcairo.so.2"))
    table = {
        glib: {"g_bytes_new": (P, S, C.c_size_t), "g_bytes_unref": (None, P), "g_error_free": (None, P)},
        obj: {"g_object_unref": (None, P)},
        poppler: {"poppler_document_new_from_bytes": (P, P, S, P), "poppler_document_get_n_pages": (I, P),
                  "poppler_document_get_page": (P, P, I), "poppler_page_get_size": (None, P, P, P),
                  "poppler_page_render": (None, P, P)},
        cr: {"cairo_image_surface_create_for_data": (P, P, I, I, I, I), "cairo_create": (P, P),
             "cairo_scale": (None, P, D, D), "cairo_set_source_rgb": (None, P, D, D, D), "cairo_paint": (None, P),
             "cairo_destroy": (None, P), "cairo_surface_flush": (None, P), "cairo_surface_destroy": (None, P)},
    }

    class Lib:
        pass
    lib = Lib()
    for dll, functions in table.items():
        for name, (result, *args) in functions.items():
            f = getattr(dll, name)
            f.restype, f.argtypes = result, args
            setattr(lib, name, f)
    _lib = lib
    return lib


class Document:
    """sizes — размеры страниц в пунктах. Рисовать можно из любого потока, но по одной странице."""

    def __init__(self, data: bytes):
        self.g = g = _load()
        self.lock = threading.Lock()
        error = C.POINTER(GError)()
        raw = g.g_bytes_new(data, len(data))
        self.doc = g.poppler_document_new_from_bytes(raw, None, C.byref(error))
        g.g_bytes_unref(raw)
        if not self.doc:
            locked = error and error.contents.code == ENCRYPTED
            if error:
                g.g_error_free(error)
            raise RuntimeError("PDF защищён паролем, скачайте его" if locked else "PDF повреждён или пустой")
        self.sizes = []
        for n in range(g.poppler_document_get_n_pages(self.doc)):
            w, h = D(0), D(0)
            page = g.poppler_document_get_page(self.doc, n)
            if page:
                g.poppler_page_get_size(page, C.byref(w), C.byref(h))
                g.g_object_unref(page)
            self.sizes.append((w.value or 595, h.value or 842))
        if not self.sizes:
            raise RuntimeError("В PDF нет страниц")

    def render(self, number: int, width: int):
        """Страница на белом листе нужной ширины."""
        g = self.g
        w, h = self.sizes[number]
        scale = min(width / w, MAX_SIDE / h, MAX_SIDE / w)
        pw, ph = max(1, round(w * scale)), max(1, round(h * scale))
        data = bytearray(pw * ph * 4)
        with self.lock:
            if not self.doc:
                return None
            surface = g.cairo_image_surface_create_for_data((C.c_char * len(data)).from_buffer(data), 1, pw, ph, pw * 4)
            cr = g.cairo_create(surface)
            g.cairo_set_source_rgb(cr, 1, 1, 1)
            g.cairo_paint(cr)
            g.cairo_scale(cr, scale, scale)
            page = g.poppler_document_get_page(self.doc, number)
            if page:
                g.poppler_page_render(page, cr)
                g.g_object_unref(page)
            g.cairo_destroy(cr)
            g.cairo_surface_flush(surface)
            g.cairo_surface_destroy(surface)
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, pw, ph, pw * 4)

    def close(self):
        with self.lock:
            if self.doc:
                self.g.g_object_unref(self.doc)
                self.doc = None

    def __del__(self):
        if getattr(self, "doc", None):  # файл пролистнули раньше, чем он открылся
            self.close()
