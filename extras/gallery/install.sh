#!/bin/bash
# Галерея AVIX (просьба владельца 20.12.2026): фото и видео пользователя, просмотр и правка.
# От root: bash extras/gallery/install.sh. Повторный запуск безопасен. Нужна Ubuntu 24.04 (Pillow 10, ffmpeg 6).
set -euo pipefail
[ "$(id -u)" = 0 ]
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
HERE="$(cd "$(dirname "$0")" && pwd)"
PK=(python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-pil ffmpeg xfconf
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-libav
    heif-gdk-pixbuf libheif-plugin-libde265)  # последние два — фото HEIC с iPhone
R=$(apt-get install -s --no-install-recommends "${PK[@]}" | grep '^Remv' || true)
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
apt-get install -y -q --no-install-recommends "${PK[@]}"
tar -C "$HERE/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
chmod 755 /usr/local/bin/avix-gallery
python3 -I -c 'import sys; sys.path.insert(0, "/usr/share/avix/gallery"); sys.dont_write_bytecode = True; import ai, core, player, heif; heif._load(); player._load()'
gtk-update-icon-cache -q -f /usr/share/icons/hicolor 2>/dev/null || true
update-desktop-database -q 2>/dev/null || true
# фото по двойному щелчку по-прежнему открывает просмотрщик; здесь — «Открыть с помощью»
