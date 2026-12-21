from __future__ import annotations

import io
import os
import stat
import tarfile
from pathlib import Path

PACKAGE = "multidisk"
VERSION = "1.9.2"
OLD = "yandex-disk-downloader"  # прежнее имя: новый пакет его заменяет
ARCH = "all"
MAINTAINER = "Codex Mint"
DESCRIPTION = "Yandex Disk, Google Drive and OneDrive in one window, with Send to disk in Thunar"

DEPENDS = ("python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, python3-requests, rclone, xdg-utils, "
           "libpoppler-glib8t64 | libpoppler-glib8, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, "
           "gstreamer1.0-libav, glib-networking")
ICON_SIZES = (48, 64, 128, 256, 512)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / f"{PACKAGE}_{VERSION}_{ARCH}.deb"


def tar_bytes(files: list[tuple[str, bytes, int, bool]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content, mode, is_dir in files:
            info = tarfile.TarInfo(name)
            info.mode = mode
            info.mtime = 0
            if is_dir:
                info.type = tarfile.DIRTYPE
                info.size = 0
                tar.addfile(info)
            else:
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def ar_member(name: str, data: bytes) -> bytes:
    if not name.endswith("/"):
        name = name + "/"
    header = (
        f"{name:<16}"
        f"{0:<12}"
        f"{0:<6}"
        f"{0:<6}"
        f"{oct(0o100644)[2:]:<8}"
        f"{len(data):<10}"
        "`\n"
    )
    if len(header) != 60:
        raise ValueError("Bad ar header size")
    payload = data + (b"\n" if len(data) % 2 == 1 else b"")
    return header.encode("ascii") + payload


def main():
    control = f"""Package: {PACKAGE}
Version: {VERSION}
Section: utils
Priority: optional
Architecture: {ARCH}
Depends: {DEPENDS}
Maintainer: {MAINTAINER}
Replaces: {OLD}
Conflicts: {OLD}
Provides: {OLD}
Description: {DESCRIPTION}
""".encode("utf-8")

    postinst = (b"#!/bin/sh\nset -e\nupdate-desktop-database >/dev/null 2>&1 || true\n"
                b"gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true\nexit 0\n")
    control_tar = tar_bytes([
        ("control", control, 0o644, False),
        ("postinst", postinst, 0o755, False),
    ])

    app_py = (ROOT / "app.py").read_bytes()
    modules = {name: (ROOT / name).read_bytes() for name in ("core.py", "views.py", "player.py", "pdf.py", "sendto.py")}
    icons = {s: (ROOT / "icons" / f"{s}.png").read_bytes() for s in ICON_SIZES}
    hicolor = "usr/share/icons/hicolor"
    icon_entries = [("usr/share/icons", b"", 0o755, True), (hicolor, b"", 0o755, True)]
    for size, content in icons.items():
        base = f"{hicolor}/{size}x{size}"
        icon_entries += [
            (base, b"", 0o755, True),
            (f"{base}/apps", b"", 0o755, True),
            (f"{base}/apps/{PACKAGE}.png", content, 0o644, False),
        ]
    desktop = f"""[Desktop Entry]
Type=Application
Name=Мультидиск
Name[en]=Multidisk
Comment=Яндекс Диск, Google Диск и OneDrive в одном окне
Comment[en]=Yandex Disk, Google Drive and OneDrive in one window
Exec=/usr/bin/multidisk
Icon=multidisk
StartupWMClass=Multidisk
Terminal=false
Categories=Utility;Network;
""".encode("utf-8")

    launcher = b"#!/bin/sh\nexec python3 /opt/multidisk/app.py \"$@\"\n"
    send = b"#!/bin/sh\n# Send to disk from Thunar\nexec python3 /opt/multidisk/sendto.py \"$@\"\n"

    data_tar = tar_bytes([
        ("opt", b"", 0o755, True),
        ("opt/multidisk", b"", 0o755, True),
        ("opt/multidisk/app.py", app_py, 0o755, False),
        *((f"opt/multidisk/{name}", content, 0o644, False) for name, content in modules.items()),
        ("opt/multidisk/icon.png", icons[256], 0o644, False),
        ("usr", b"", 0o755, True),
        ("usr/bin", b"", 0o755, True),
        ("usr/bin/multidisk", launcher, 0o755, False),
        ("usr/bin/multidisk-send", send, 0o755, False),
        ("usr/share", b"", 0o755, True),
        ("usr/share/applications", b"", 0o755, True),
        ("usr/share/applications/multidisk.desktop", desktop, 0o644, False),
        *icon_entries,
    ])

    with OUT.open("wb") as f:
        f.write(b"!<arch>\n")
        f.write(ar_member("debian-binary", b"2.0\n"))
        f.write(ar_member("control.tar.gz", control_tar))
        f.write(ar_member("data.tar.gz", data_tar))

    print(OUT)


if __name__ == "__main__":
    main()
