"""Снимок HEIC через libheif: размеры, Exif и готовая миниатюра внутри файла.

Для размеров и Exif декодер не нужен, для миниатюры — пакет libheif-plugin-libde265.
"""
import ctypes as C
from contextlib import contextmanager

from PIL import Image

P, I, U = C.c_void_p, C.c_int, C.c_uint32
_lib = None


class Error(C.Structure):
    _fields_ = [("code", I), ("subcode", I), ("message", C.c_char_p)]


def _load():
    global _lib
    if not _lib:
        lib = C.CDLL("libheif.so.1")
        for name, result, *args in (
                ("heif_context_alloc", P), ("heif_context_free", None, P),
                ("heif_context_read_from_file", Error, P, C.c_char_p, P),
                ("heif_context_get_primary_image_handle", Error, P, P), ("heif_image_handle_release", None, P),
                ("heif_image_handle_get_width", I, P), ("heif_image_handle_get_height", I, P),
                ("heif_image_handle_get_list_of_metadata_block_IDs", I, P, C.c_char_p, P, I),
                ("heif_image_handle_get_metadata_size", C.c_size_t, P, U),
                ("heif_image_handle_get_metadata", Error, P, U, P),
                ("heif_image_handle_get_list_of_thumbnail_IDs", I, P, P, I),
                ("heif_image_handle_get_thumbnail", Error, P, U, P),
                ("heif_decode_image", Error, P, P, I, I, P), ("heif_image_release", None, P),
                ("heif_image_get_width", I, P, I), ("heif_image_get_height", I, P, I),
                ("heif_image_get_plane_readonly", P, P, I, P)):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
        _lib = lib
    return _lib


@contextmanager
def _opened(path):
    g = _load()
    context, handle = g.heif_context_alloc(), P()
    try:
        if g.heif_context_read_from_file(context, path.encode("utf-8", "surrogateescape"), None).code or \
                g.heif_context_get_primary_image_handle(context, C.byref(handle)).code:
            raise ValueError("не HEIC")
        yield g, handle
    finally:
        if handle:
            g.heif_image_handle_release(handle)
        g.heif_context_free(context)


def read(path):
    """(ширина, высота, Exif для Pillow). Размеры — уже с учётом поворота."""
    with _opened(path) as (g, handle):
        exif, block = b"", U()
        if g.heif_image_handle_get_list_of_metadata_block_IDs(handle, b"Exif", C.byref(block), 1):
            raw = C.create_string_buffer(g.heif_image_handle_get_metadata_size(handle, block))
            if len(raw) > 4 and not g.heif_image_handle_get_metadata(handle, block, raw).code:
                exif = b"Exif\0\0" + raw.raw[4 + int.from_bytes(raw.raw[:4], "big"):]
        return g.heif_image_handle_get_width(handle), g.heif_image_handle_get_height(handle), exif


def thumbnail(path):
    """Миниатюра, которую камера положила в файл (у iPhone 320×240). None, если её нет или нет декодера."""
    with _opened(path) as (g, handle):
        number, small, image, stride = U(), P(), P(), I()
        if not g.heif_image_handle_get_list_of_thumbnail_IDs(handle, C.byref(number), 1) or \
                g.heif_image_handle_get_thumbnail(handle, number, C.byref(small)).code:
            return None
        try:
            if g.heif_decode_image(small, C.byref(image), 1, 10, None).code:  # 1 — RGB, 10 — точки подряд по 3 байта
                return None
            w, h = g.heif_image_get_width(image, 10), g.heif_image_get_height(image, 10)
            plane = g.heif_image_get_plane_readonly(image, 10, C.byref(stride))
            return Image.frombytes("RGB", (w, h), C.string_at(plane, stride.value * h), "raw", "RGB", stride.value)
        finally:
            if image:
                g.heif_image_release(image)
            g.heif_image_handle_release(small)
