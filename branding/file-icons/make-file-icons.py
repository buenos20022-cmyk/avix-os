#!/usr/bin/env python3
"""Значки типов файлов AVIX (листы сделаны в ChatGPT по заказу владельца, 21.12.2026; фон прозрачный).

Дополняет набор ../gemini-icons: режет листы этой папки его же функциями, пишет PNG 16…256 в тему AVIX и правит
gemini-aliases.list: имена, которым достался новый значок, убирает из прежних строк. Запускать после make-gemini-icons.py.
Запуск: python3 branding/file-icons/make-file-icons.py [--preview FILE.png]
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("gemini", os.path.join(HERE, "..", "gemini-icons", "make-gemini-icons.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

SHEETS = [
    ("1-документы.png", 2, 2, [
        "application-pdf application-x-pdf application-x-gzpdf application-x-bzpdf application-x-xzpdf application-x-lzpdf",
        "application-epub+zip application-x-mobipocket-ebook application-vnd.amazon.mobi8-ebook application-x-fictionbook+xml "
        "application-x-zip-compressed-fb2 image-vnd.djvu image-vnd.djvu+multipage",
        "text-markdown text-x-markdown",
        "text-csv text-tab-separated-values",
    ]),
    ("2-картинки.png", 2, 2, [
        "image-jpeg image-heif image-heic image-avif image-bmp image-tiff image-webp",
        "image-png image-apng",
        "image-svg+xml image-svg+xml-compressed application-postscript image-x-eps",
        "image-gif",
    ]),
    ("3-медиа.png", 2, 2, [
        "image-vnd.adobe.photoshop image-x-xcf image-x-compressed-xcf application-x-krita image-openraster",
        "image-x-dcraw image-x-adobe-dng image-x-canon-cr2 image-x-canon-cr3 image-x-canon-crw image-x-nikon-nef image-x-nikon-nrw "
        "image-x-sony-arw image-x-sony-sr2 image-x-sony-srf image-x-panasonic-rw image-x-panasonic-rw2 image-x-fuji-raf image-x-olympus-orf",
        "video-mp4 video-x-matroska video-quicktime video-webm video-x-msvideo video-vnd.avi video-mpeg video-ogg video-x-flv video-3gpp video-mp2t",
        "application-x-subrip text-x-ssa text-vtt",
    ]),
    ("4-музыка-архив.png", 2, 2, [
        "audio-mpeg audio-mp4 audio-aac audio-ogg audio-x-vorbis+ogg audio-x-opus+ogg audio-webm audio-x-ms-wma",
        "audio-flac audio-x-flac+ogg audio-vnd.wave audio-x-wav audio-x-aiff audio-x-wavpack",
        "audio-x-mpegurl audio-x-scpls application-xspf+xml application-vnd.apple.mpegurl",
        "application-zip application-gzip application-x-bzip application-x-bzip2 application-x-xz application-zstd",
    ]),
    ("5-программы.png", 2, 2, [
        "application-vnd.rar application-x-rar application-x-7z-compressed application-x-tar application-x-compressed-tar "
        "application-x-bzip-compressed-tar application-x-bzip2-compressed-tar application-x-xz-compressed-tar application-x-zstd-compressed-tar",
        "application-x-deb application-vnd.debian.binary-package application-x-rpm application-vnd.flatpak "
        "application-vnd.flatpak.ref application-vnd.appimage application-x-iso9660-appimage",
        "application-vnd.android.package-archive",
        "application-vnd.microsoft.portable-executable application-x-dosexec application-x-ms-dos-executable "
        "application-x-msdownload application-x-msi",
    ]),
    ("6-код.png", 2, 2, [
        "text-x-python text-x-python3 application-x-python-bytecode",
        "text-javascript text-x-javascript application-javascript application-typescript text-x-typescript",
        "text-css text-x-scss text-x-sass text-x-less",
        "application-json application-schema+json application-xml text-xml",
    ]),
    ("7-система.png", 2, 2, [
        "text-x-script application-x-shellscript text-x-sh",
        "application-yaml application-x-yaml application-toml",
        "application-vnd.sqlite3 application-x-sqlite2 application-x-sqlite3 application-sql application-vnd.ms-access",
        "text-x-log",
    ]),
    ("8-разное.png", 4, 2, [
        None, None, None, None,                      # те же, что на листе 7
        "application-pkix-cert application-x-x509-ca-cert application-pgp-keys application-x-pem-file application-x-pem-key "
        "application-pkix-cert+pem application-x-pkcs12",
        "application-x-bittorrent",
        "message-rfc822 application-vnd.ms-outlook",
        "model-stl model-obj model-3mf model-gltf+json model-gltf-binary model-iges application-x-blender",
    ]),
]


def main():
    preview = sys.argv[sys.argv.index("--preview") + 1] if "--preview" in sys.argv else None
    g.HERE = HERE
    seen, lines, shots = set(), [], []
    for path, cols, rows, names in SHEETS:
        assert len(names) == cols * rows, path
        for k, cell in g.cells(path, cols, rows):
            if not names[k]:
                continue
            group = names[k].split()
            dup = seen.intersection(group)
            assert not dup and len(set(group)) == len(group), f"имя дважды: {dup or group}"
            seen.update(group)
            sq = g.square(cell)
            for s in g.SIZES:
                sq.resize((s, s), g.Image.LANCZOS).save(
                    os.path.join(g.THEME, f"{s}x{s}", "gemini", group[0] + ".png"), optimize=True)
            lines.append(" ".join(group))
            shots.append((group[0], sq.resize((96, 96), g.Image.LANCZOS)))
    p = os.path.join(g.THEME, "gemini-aliases.list")
    with open(p, encoding="utf-8") as f:
        old = f.read().splitlines()
    kept = [old[0]]
    for line in old[1:]:
        main_name, *rest = line.split()
        if main_name not in seen:                    # прежний значок остаётся, но без имён, у которых теперь свой
            kept.append(" ".join([main_name] + [n for n in rest if n not in seen]))
        else:
            lost = [n for n in rest if n not in seen]
            assert not lost, f"без значка остались: {lost}"
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(kept + lines) + "\n")
    print(f"значков: {len(lines)}, имён: {len(seen)}")
    if preview:
        g.make_preview(shots, preview)


if __name__ == "__main__":
    main()
