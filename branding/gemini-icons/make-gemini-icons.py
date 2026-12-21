#!/usr/bin/env python3
"""Значки AVIX в стиле Gemini (решение владельца 16.12.2026: «Перейти на Gemini»).

Источник — листы в этой папке: 00-base.png (общий лист 9×7, ChatGPT), 01..06 — листы 4×4 от Gemini
(01 — PNG с прозрачным фоном, остальные — на чёрном). Скрипт режет листы по сетке, снимает чёрный фон
(яркие части и всё, что ими окружено, — непрозрачны; свечение вокруг — прозрачное по яркости),
вписывает значок в квадрат и пишет PNG 16…256 в overlay/usr/share/icons/AVIX/NxN/gemini/.
Список «главное имя + синонимы» — AVIX/gemini-aliases.list; ссылки на синонимы и удаление прежних
плиток с теми же именами делает /usr/lib/avix/avix-icon-aliases (при сборке и при установке в сеанс).

Порядок: сначала branding/make-icons.py (он стирает тему целиком), потом этот скрипт.
Запуск: python3 branding/gemini-icons/make-gemini-icons.py [--preview FILE.png]   (нужны Pillow и numpy)
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
THEME = os.path.join(HERE, "..", "..", "overlay", "usr", "share", "icons", "AVIX")
SIZES = (16, 24, 32, 48, 64, 128, 256)
FILL = 0.92          # доля квадрата, которую занимает значок (со свечением)

# Лист: (файл, колонки, строки, [имена по порядку слева направо, сверху вниз]); None — значок не берём.
# Первое имя — главное (файл PNG), остальные — синонимы (ссылки).
SHEETS = [
    ("00-base.png", 9, 7, [
        "user-home folder-home gnome-fs-home folder-blue-home go-home avix-home user-home-app",
        "folder inode-directory folder-blue gnome-fs-directory stock_folder org.xfce.thunar thunar system-file-manager file-manager nemo org.gnome.Nautilus pcmanfm",
        None,                                    # документ — есть в листе типов файлов
        "image-x-generic image-viewer org.xfce.ristretto ristretto eog org.gnome.eog multimedia-photo-viewer shotwell",
        "audio-x-generic audio-player multimedia-audio-player rhythmbox org.gnome.Rhythmbox3 lollypop applications-multimedia multimedia",
        "video-x-generic multimedia-video-player org.xfce.parole parole totem org.gnome.Totem vlc",
        None, None, None,                        # скачать, отправить, корзина (корзина — в листе папок)

        "computer",
        "computer-laptop",
        "web-browser internet-web-browser applications-internet-app applications-internet internet applications-network",
        "network-workgroup",
        "printer printer-network preferences-desktop-printer system-config-printer org.xfce.PrinterSettings",
        "scanner simple-scan org.gnome.SimpleScan",
        "preferences-system org.xfce.settings.manager xfce4-settings-manager systemsettings gnome-control-center "
        "org.gnome.Settings preferences-other-app applications-system system settings applications-administration preferences-system-hardware",
        "preferences-other org.xfce.settings.editor xfce4-settings-editor applications-utilities utilities accessories applications-accessories applications-utilities-app",
        "system-shutdown gnome-session-halt xfsm-shutdown",

        None,                                    # синяя кнопка питания
        None,                                    # замок
        "security-high firewall-config gufw",
        "system-search edit-find-app",
        "starred-app emblem-favorite-app applications-favorites",
        None,                                    # сердце
        "dialog-information-app dialog-information",
        "help-browser help-contents system-help yelp org.gnome.Yelp",
        "dialog-warning",

        "utilities-terminal terminal org.xfce.terminal xfce4-terminal org.xfce.terminalemulator org.gnome.Console "
        "org.gnome.Terminal kitty applications-development development applications-development-app",
        None,                                    # второй терминал
        "package-x-generic system-software-install synaptic softwarecenter software-store applications-store "
        "gnome-software org.gnome.Software",
        None,                                    # архив — есть в листе типов файлов
        None,                                    # база данных
        "drive-harddisk-system",
        "media-optical drive-optical",
        "drive-removable-media-usb media-removable usb-creator-gtk mintstick",
        "media-flash-sd drive-removable-media-sd media-flash",

        "bluetooth bluetooth-active blueman preferences-system-bluetooth blueman-device",
        "network-wireless nm-device-wireless preferences-system-wireless network-wireless-signal-excellent "
        "network-wireless-signal-good network-wireless-signal-ok network-wireless-connected",
        "network-wired nm-device-wired",
        "audio-speakers audio-volume-high-app",
        "audio-input-microphone gnome-sound-recorder org.gnome.SoundRecorder",
        "camera-web camera-video",
        "audio-headphones audio-headset",
        "input-gaming applications-games-app gnome-games steam-generic applications-games games",
        None,                                    # джойстик

        "office-calendar x-office-calendar org.gnome.Calendar evolution-calendar",
        "preferences-desktop-clock org.gnome.clocks org.xfce.panel.clock avix-clock",
        "weather-overcast-app org.gnome.Weather",
        "display-brightness",
        "system-suspend xfsm-suspend",
        "battery-full battery-full-app battery-good",
        "battery-full-charging battery-good-charging",
        None, None,                              # рамка снимка экрана, полный экран

        "preferences-desktop-wallpaper",
        "applications-graphics-app preferences-desktop-color",
        "applications-graphics graphics",
        "preferences-desktop-font",
        "internet-mail mail-client evolution mail-message thunderbird",
        "internet-chat empathy pidgin",
        "accessories-notes basket xpad gnote",
        "system-users users config-users x-office-address-book org.gnome.Contacts",
        "avatar-default user-info",
    ]),
    ("01-folders.png", 4, 4, [
        "folder-desktop folder-blue-desktop user-desktop desktop",
        "folder-documents folder-blue-documents",
        "folder-download folder-downloads folder-blue-download",
        "folder-music folder-blue-music folder-sound",
        "folder-pictures folder-images folder-blue-pictures",
        "folder-videos folder-video folder-blue-videos",
        "folder-templates folder-blue-templates",
        "folder-publicshare folder-public folder-blue-public",
        "folder-open folder-drag-accept folder-visiting",
        "folder-new",
        "folder-network folder-remote gnome-fs-network",
        "folder-cloud folder-cloud-app",
        "folder-recent document-open-recent",
        "folder-favorites folder-bookmark user-bookmarks",
        "user-trash trashcan_empty emptytrash gnome-stock-trash avix-trash user-trash-app",
        "user-trash-full trashcan_full",
    ]),
    ("02-apps.jpg", 4, 4, [
        "avix-apps view-app-grid applications-all view-grid xfce4-appfinder org.xfce.appfinder xfce4-whiskermenu "
        "org.xfce.panel.whiskermenu",
        "accessories-text-editor text-editor org.xfce.mousepad mousepad gedit org.gnome.TextEditor",
        "accessories-calculator galculator gnome-calculator org.gnome.Calculator kcalc",
        "utilities-system-monitor gnome-system-monitor org.gnome.SystemMonitor org.xfce.taskmanager "
        "xfce4-taskmanager stacer hardinfo",
        "accessories-screenshot applets-screenshooter org.xfce.screenshooter screenshot gnome-screenshot "
        "org.gnome.Screenshot",
        "camera-photo cheese org.gnome.Cheese guvcview",
        "accessories-dictionary goldendict",
        "avix-widgets weather-widget",
        "system-software-update update-manager software-properties",
        "deja-dup org.gnome.DejaDup",
        "gnome-disks org.gnome.DiskUtility baobab org.gnome.baobab gparted",
        "preferences-desktop-remote-desktop rustdesk remmina",
        "network-vpn",
        "seahorse org.gnome.seahorse.Application passwords-app dialog-password",
        "xfce4-clipman org.xfce.clipman clipit",
        "utilities-log-viewer gnome-logs org.gnome.Logs logviewer",
    ]),
    ("03-filetypes.jpg", 4, 4, [
        None,                                    # PDF с логотипом Adobe — не берём
        "x-office-spreadsheet application-vnd.oasis.opendocument.spreadsheet "
        "application-vnd.openxmlformats-officedocument.spreadsheetml.sheet application-vnd.ms-excel text-csv",
        "x-office-presentation application-vnd.oasis.opendocument.presentation "
        "application-vnd.openxmlformats-officedocument.presentationml.presentation application-vnd.ms-powerpoint",
        "text-x-generic text-plain",
        "x-office-document application-vnd.oasis.opendocument.text "
        "application-vnd.openxmlformats-officedocument.wordprocessingml.document application-msword application-rtf applications-office office",
        "text-x-csrc text-x-chdr text-x-c++src text-x-python text-x-java text-x-javascript application-javascript "
        "application-json application-xml text-xml text-x-makefile text-x-go text-x-rust",
        "text-x-script application-x-shellscript text-x-sh",
        "text-html application-xhtml+xml",
        "application-x-executable application-x-elf",
        "unknown application-octet-stream",
        "font-x-generic application-x-font-ttf font-ttf application-x-font-otf",
        "application-epub+zip application-x-mobipocket-ebook",
        "application-x-cd-image application-x-iso9660-image application-vnd.efi.iso application-x-raw-disk-image",
        "application-x-deb application-vnd.debian.binary-package application-x-rpm application-vnd.flatpak",
        "application-pkix-cert application-x-x509-ca-cert application-pgp-keys application-x-pem-file application-x-pem-key",
        "application-x-archive application-zip application-x-tar application-x-compressed-tar "
        "application-x-7z-compressed application-x-rar application-gzip application-x-bzip application-x-xz "
        "utilities-file-archiver file-roller org.gnome.FileRoller xarchiver ark",
    ]),
    ("04-settings.jpg", 4, 4, [
        "preferences-desktop-display org.xfce.settings.display display video-display xfce-display-external",
        "preferences-desktop-sound multimedia-volume-control pavucontrol org.pulseaudio.pavucontrol org.xfce.volumed",
        "preferences-desktop-keyboard org.xfce.settings.keyboard input-keyboard",
        "preferences-desktop-peripherals org.xfce.settings.mouse input-mouse",
        "preferences-system-network network-manager nm-connection-editor preferences-system-network-proxy",
        "preferences-desktop-locale config-language",
        "preferences-system-time time-admin",
        "preferences-desktop-user",
        "preferences-desktop-theme org.xfce.settings.appearance preferences-desktop preferences-desktop-effects",
        "preferences-desktop-notification org.xfce.notification xfce4-notifyd",
        "preferences-system-power org.xfce.powermanager xfce4-power-manager-settings gnome-power-statistics",
        "preferences-desktop-accessibility org.xfce.settings.accessibility",
        "preferences-desktop-default-applications xfce4-mime-settings org.xfce.settings.default-applications",
        "session-properties org.xfce.session xfce4-session-settings",
        "preferences-system-privacy",
        "help-about org.gnome.Settings-about",
    ]),
    ("05-status.jpg", 4, 4, [
        "audio-volume-muted",
        "audio-volume-low",
        "audio-volume-high audio-volume-medium",
        "network-wireless-offline network-wireless-disconnected",
        "network-wireless-signal-weak network-wireless-signal-none",
        "network-wired-disconnected network-wired-offline",
        "bluetooth-disabled",
        "battery-low battery-caution battery-empty",
        "microphone-sensitivity-muted audio-input-microphone-muted",
        "camera-disabled",
        "notifications notification-active",
        "notifications-disabled notification-disabled",
        "airplane-mode",
        "software-update-available software-update-urgent",
        "emblem-synchronizing view-refresh-app",
        "emblem-ok emblem-default",
    ]),
    ("06-session-devices.jpg", 4, 4, [
        "system-lock-screen org.xfce.lightlocker",
        "system-log-out application-exit-app xfsm-logout",
        "system-reboot xfsm-reboot system-restart",
        "system-switch-user xfsm-switch-user",
        "system-hibernate xfsm-hibernate",
        "phone smartphone kdeconnect",
        "tablet",
        "drive-harddisk drive-harddisk-usb drive-removable-media",
        "network-server",
        "network-router modem",
        "video-television",
        "smartwatch",
        "input-touchpad",
        "video-projector",
        "input-tablet",
        "cloud goa-panel org.gnome.OnlineAccounts",
    ]),
]


def holes_filled(core):
    """core — bool-маска ярких частей; возвращает маску «яркое + всё, что им окружено» (тёмные экраны, визоры)."""
    h, w = core.shape
    pad = np.zeros((h + 2, w + 2), np.uint8)
    pad[1:-1, 1:-1] = core * 255
    im = Image.fromarray(pad, "L").copy()       # без copy() картинка смотрит в массив только на чтение и не заливается
    ImageDraw.floodfill(im, (0, 0), 128)        # всё снаружи, до чего можно дойти по тёмному
    outside = np.asarray(im)[1:-1, 1:-1] == 128
    return ~outside


def parts(mask):
    """Связные части bool-маски (без scipy): список bool-массивов."""
    lab = Image.fromarray(mask.astype(np.int32), "I").copy()
    out, n = [], 2
    while True:
        a = np.asarray(lab)
        left = np.argwhere(a == 1)
        if not len(left):
            return out
        y, x = left[0]
        ImageDraw.floodfill(lab, (int(x), int(y)), n)
        out.append(np.asarray(lab) == n)
        n += 1


def cut_black(cell):
    """RGB-клетка на чёрном → RGBA: предмет непрозрачен, свечение — прозрачное по яркости."""
    rgb = np.asarray(cell.convert("RGB")).astype(np.float32)
    v = rgb.max(axis=2)
    core = v > 110
    solid = holes_filled(core)
    for hole in parts(solid & ~core):
        if v[hole].mean() < 24:                # окружённый, но чёрный, как фон (треугольник, кольцо) — сквозной
            solid &= ~hole
    a = np.where(solid, 1.0, v / 255.0)
    a[(~solid) & (v < 14)] = 0                  # шум JPEG на чёрном
    col = np.where(solid[..., None], rgb, rgb * (255.0 / np.maximum(v, 1))[..., None])
    out = np.dstack([np.clip(col, 0, 255), a * 255]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def drop_neighbours(icon):
    """Убрать куски соседних значков, залезшие в клетку: мелкие части, касающиеся края клетки."""
    a = np.asarray(icon).copy()
    vis = a[..., 3] > 40
    ps = parts(vis)
    if not ps:
        return icon
    main = max(ps, key=lambda p: p.sum())
    big = main.sum()

    def box(p):
        ys, xs = np.nonzero(p)
        return xs.min(), ys.min(), xs.max(), ys.max()

    ml, mt, mr, mb = box(main)
    for p in ps:
        l, t, r, b = box(p)
        gap = max(ml - r, l - mr, mt - b, t - mb, 0)
        side = max(mr - ml, mb - mt)
        far = (p.sum() < big * 0.15 and gap > 0.08 * side) or (p.sum() < big * 0.5 and gap > 0.2 * side)   # мелочь в стороне — обрывок соседа
        if far or (p.sum() < big * 0.25 and (p[:6].any() or p[-6:].any() or p[:, :6].any() or p[:, -6:].any())):
            grow = np.asarray(Image.fromarray(p.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(9))) > 0
            a[grow, 3] = 0                      # вместе с ближним свечением
    a[:3, :, 3] = a[-3:, :, 3] = 0
    a[:, :3, 3] = a[:, -3:, 3] = 0
    return Image.fromarray(a, "RGBA")


def square(icon):
    """Вписать значок (по видимой части) в квадрат с полями."""
    icon = drop_neighbours(icon)
    alpha = np.asarray(icon.getchannel("A"))
    ys, xs = np.nonzero(alpha > 40)
    if not len(xs):
        raise SystemExit("пустая клетка")
    l, t, r, b = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    side = int(max(r - l, b - t) / FILL)
    cx, cy = (l + r) // 2, (t + b) // 2
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.alpha_composite(icon, (side // 2 - cx, side // 2 - cy))
    return sq


def cells_by_parts(sheet, cols, rows):
    """Лист с неровной сеткой (00-base): яркие части относим к клетке по их центру, каждую клетку
    вырезаем по её частям, а части соседей в вырезе гасим."""
    rgb = np.asarray(sheet.convert("RGB"))
    H, W = rgb.shape[:2]
    small = Image.fromarray(rgb).resize((W // 2, H // 2))       # вдвое меньше — вдвое быстрее разметка
    core = np.asarray(small).max(axis=2) > 110
    owner = np.full(core.shape, -1, np.int16)
    for p in parts(core):
        if p.sum() < 8:
            continue
        ys, xs = np.nonzero(p)
        k = int(xs.mean() * 2 * cols // W) + cols * int(ys.mean() * 2 * rows // H)
        owner[p] = k
    big = np.asarray(Image.fromarray(owner.astype(np.int32) + 1, "I").resize((W, H), Image.NEAREST)) - 1
    for k in range(cols * rows):
        mine = big == k
        if not mine.any():
            continue
        ys, xs = np.nonzero(mine)
        m = 14
        l, t, r, b = max(xs.min() - m, 0), max(ys.min() - m, 0), min(xs.max() + m, W), min(ys.max() + m, H)
        others = (big >= 0) & ~mine
        grow = np.asarray(Image.fromarray(others.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(15))) > 0
        part = rgb.copy()
        part[grow & ~np.asarray(Image.fromarray(mine.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5)))
             .astype(bool)] = 0
        yield k, cut_black(Image.fromarray(part[t:b, l:r]))


def cells(path, cols, rows):
    sheet = Image.open(os.path.join(HERE, path))
    W, H = sheet.size
    transparent = sheet.mode == "RGBA" and np.asarray(sheet.getchannel("A")).min() < 10
    if cols * rows > 16:
        yield from cells_by_parts(sheet, cols, rows)
        return
    for k in range(cols * rows):
        x, y = k % cols, k // cols
        box = (round(x * W / cols), round(y * H / rows), round((x + 1) * W / cols), round((y + 1) * H / rows))
        c = sheet.crop(box)
        if transparent:
            c = c.convert("RGBA")
            a = np.asarray(c).copy()
            # свечение соседа, залезшее в клетку, у краёв отрезаем
            a[:2, :, 3] = a[-2:, :, 3] = 0
            a[:, :2, 3] = a[:, -2:, 3] = 0
            c = Image.fromarray(a, "RGBA")
        else:
            c = cut_black(c)
        yield k, c


def main():
    preview = sys.argv[sys.argv.index("--preview") + 1] if "--preview" in sys.argv else None
    seen, lines, shots = set(), [], []
    for d in (os.path.join(THEME, f"{s}x{s}", "gemini") for s in SIZES):
        if os.path.isdir(d):
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
        os.makedirs(d, exist_ok=True)
    for path, cols, rows, names in SHEETS:
        assert len(names) == cols * rows, path
        for k, cell in cells(path, cols, rows):
            if not names[k]:
                continue
            group = names[k].split()
            dup = seen.intersection(group)
            assert not dup, f"имя дважды: {dup}"
            seen.update(group)
            sq = square(cell)
            for s in SIZES:
                sq.resize((s, s), Image.LANCZOS).save(
                    os.path.join(THEME, f"{s}x{s}", "gemini", group[0] + ".png"), optimize=True)
            lines.append(" ".join(group))
            shots.append((group[0], sq.resize((96, 96), Image.LANCZOS)))
    with open(os.path.join(THEME, "gemini-aliases.list"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# главное имя (PNG в NxN/gemini) и синонимы; ставит /usr/lib/avix/avix-icon-aliases\n")
        f.write("\n".join(lines) + "\n")
    patch_index()
    print(f"значков: {len(lines)}, имён всего: {len(seen)}")
    if preview:
        make_preview(shots, preview)


def patch_index():
    p = os.path.join(THEME, "index.theme")
    s = open(p, encoding="utf-8").read()
    if "x/gemini" in s.split("Directories=", 1)[1].split("\n", 1)[0]:
        return
    head, rest = s.split("Directories=", 1)
    dirs, tail = rest.split("\n", 1)
    new = [f"{n}x{n}/gemini" for n in SIZES]
    s = head + "Directories=" + ",".join(new) + "," + dirs + "\n" + tail.rstrip("\n") + "\n"
    for n in SIZES:
        s += f"\n[{n}x{n}/gemini]\nSize={n}\nContext=Applications\nType=Fixed\n"
    open(p, "w", encoding="utf-8", newline="\n").write(s)


def make_preview(shots, out):
    per = 14
    rows = (len(shots) + per - 1) // per
    img = Image.new("RGBA", (per * 104 * 2 + 20, rows * 104 + 8), (0, 0, 0, 255))
    for half, bg in ((0, (22, 30, 58, 255)), (1, (236, 236, 236, 255))):
        x0 = half * (per * 104 + 20)
        img.paste(Image.new("RGBA", (per * 104, img.height), bg), (x0, 0))
        for i, (_n, ic) in enumerate(shots):
            img.alpha_composite(ic, (x0 + 4 + (i % per) * 104, 4 + (i // per) * 104))
    img.save(out)


if __name__ == "__main__":
    main()
