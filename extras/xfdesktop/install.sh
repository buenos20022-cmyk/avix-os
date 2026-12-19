#!/bin/bash
# xfdesktop из исходников Ubuntu 24.04 (4.18.1-1build3) с одной правкой, avix-widget-areas.py: новые файлы и ярлыки
# встают слева сверху на место, не занятое виджетами (владелец, 19.12.2026). Сборка: build-xfdesktop.sh.
# Пакеты из этой папки ставятся до этого скрипта. Обновление Ubuntu не должно вернуть старый xfdesktop.
set -e
dpkg -l xfdesktop4 | grep -q '+avix' || { echo "AVIX xfdesktop не установлен"; exit 1; }
apt-mark hold xfdesktop4 xfdesktop4-data
printf '%s\n' '# AVIX: свои собранные пакеты — не обновлять и не переставлять из источников Ubuntu' \
    'Package: xfdesktop4 xfdesktop4-data' 'Pin: release *' 'Pin-Priority: -1' > /etc/apt/preferences.d/avix-own-xfdesktop
# Замена xfdesktop4-data убирает ссылку на месте обоев по умолчанию (chroot-configure.sh) — вернуть
W=/usr/share/backgrounds/avix/avix-01.jpg
if [ -f $W ]; then mkdir -p /usr/share/backgrounds/xfce; ln -sfn $W /usr/share/backgrounds/xfce/xfce-shapes.svg; fi
