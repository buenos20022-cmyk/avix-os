#!/bin/bash
# Video Compressor (программа владельца video_tool, просьба 19.12.2026): сжатие видео и раскадровка в ZIP.
# От root: bash extras/video-compressor/install.sh. Повторный запуск безопасен. Нужна Ubuntu 24.04 (ffmpeg 6).
set -euo pipefail
[ "$(id -u)" = 0 ]
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
HERE="$(cd "$(dirname "$0")" && pwd)"
R=$(apt-get install -s --no-install-recommends ffmpeg python3-tk python3-pil | grep '^Remv' || true)
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
apt-get install -y -q --no-install-recommends ffmpeg python3-tk python3-pil
tar -C "$HERE/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
chmod 755 /usr/local/bin/video-compressor
gtk-update-icon-cache -q -f /usr/share/icons/hicolor 2>/dev/null || true
update-desktop-database -q 2>/dev/null || true
# видео по двойному щелчку по-прежнему открывает проигрыватель; здесь — «Открыть с помощью»
