#!/bin/bash
# Plank из исходников Ubuntu 24.04 (0.11.89-4ubuntu5) с двумя правками.
# 1. avix-damped-bounce.py: значок при запуске программы
# отскакивает как мяч — три затухающих отскока по параболе вместо двух одинаковых по синусоиде.
# 2. avix-zoom-wave.py: увеличение под мышью идёт волной на три значка в каждую сторону, как в macOS,
# и по долям пикселя. Сборка: build-plank.sh.
# Пакеты из этой папки ставятся до этого скрипта. Обновление Ubuntu не должно вернуть старый Plank.
set -e
dpkg -l plank | grep -q 'avix3' || { echo "AVIX Plank не установлен"; exit 1; }
apt-mark hold plank libplank1 libplank-common