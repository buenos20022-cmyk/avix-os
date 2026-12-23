#!/bin/bash
# AVIX NEXT (просьба владельца 23.12.2026): лёгкий видеоредактор, для всех пользователей.
# От root: bash extras/next/install.sh. Повторный запуск безопасен. Нужна Ubuntu 24.04 (ffmpeg 6).
# Только себе и без пароля — install-user.sh
set -euo pipefail
[ "$(id -u)" = 0 ]
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
HERE="$(cd "$(dirname "$0")" && pwd)"
PK=(python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 python3-pil ffmpeg libpulse0 fonts-noto-core
    heif-gdk-pixbuf libheif-plugin-libde265)  # последние два — фото HEIC с iPhone
R=$(apt-get install -s --no-install-recommends "${PK[@]}" | grep '^Remv' || true)
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
apt-get install -y -q --no-install-recommends "${PK[@]}"
tar -C "$HERE/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
chmod 755 /usr/local/bin/avix-next
python3 -I -c 'import sys; sys.path.insert(0, "/usr/share/avix/next"); sys.dont_write_bytecode = True; import media, model, player, render'
gtk-update-icon-cache -q -f /usr/share/icons/hicolor 2>/dev/null || true
update-desktop-database -q 2>/dev/null || true
