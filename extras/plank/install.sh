#!/bin/bash
# Plank из исходников Ubuntu 24.04 (0.11.89-4ubuntu5) с одной правкой: значок при запуске программы
# отскакивает как мяч — три затухающих отскока по параболе вместо двух одинаковых по синусоиде.
# Правка: avix-damped-bounce.py (функция easing_bounce в lib/DockRenderer.vala), сборка: build-plank.sh.
# Пакеты из этой папки ставятся до этого скрипта. Обновление Ubuntu не должно вернуть старый Plank.
set -e
dpkg -l plank | grep -q 'avix1' || { echo "AVIX Plank не установлен"; exit 1; }
apt-mark hold plank libplank1 libplank-common