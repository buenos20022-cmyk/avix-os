#!/bin/bash
# Plank из исходников Ubuntu 24.04 (0.11.89-4ubuntu5) с двумя правками.
# 1. avix-damped-bounce.py: значок при запуске программы
# отскакивает как мяч — три затухающих отскока по параболе вместо двух одинаковых по синусоиде.
# 2. avix-zoom-wave.py: увеличение под мышью идёт волной на три значка в каждую сторону, как в macOS,
# и по долям пикселя. 3. Док не чаще такта часов (60 к/с). 4. Подпись значка через 1 с.
# 5. avix-zoom-speed.py: рост увеличения 100 мс, как у macOS (avix5, 18.12.2026).
# 6. avix-desktop-shortcut.py: «Добавить ярлык на рабочий стол» в меню значка (avix6, 19.12.2026). Сборка: build-plank.sh.
# 7. avix-progress.py: ход операции на значке толще и зелёный, нажатие показывает её окно (avix7, 24.12.2026).
# Пакеты из этой папки ставятся до этого скрипта. Обновление Ubuntu не должно вернуть старый Plank.
set -e
dpkg -l plank | grep -q '+avix' || { echo "AVIX Plank не установлен"; exit 1; }
apt-mark hold plank libplank1 libplank-common
# hold не спасает от «apt install --reinstall»: у своих пакетов не должно быть кандидата из источников вовсе
printf '%s\n' '# AVIX: свои собранные пакеты — не обновлять и не переставлять из источников Ubuntu' \
    'Package: plank libplank1 libplank-common' 'Pin: release *' 'Pin-Priority: -1' > /etc/apt/preferences.d/avix-own-plank