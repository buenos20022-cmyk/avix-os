#!/bin/bash
# Белый значок Claude в верхней панели. Панель AVIX тёмная, а claude-desktop ставит чёрный значок.
# Его чёрный файл отводится (dpkg-divert: обновления пакета пойдут туда же), на его место — ссылка на его же белый.
# Запуск от root, повторный ничего не портит. Вернуть: claude-tray-icon.sh undo. Виден после перезапуска Claude.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
I=/usr/lib/claude-desktop/resources/TrayIconLinux.png
if [ "${1:-}" = undo ]; then
    [ -L "$I" ] || { echo "значок не менялся"; exit 0; }
    rm -f "$I"; dpkg-divert --quiet --local --rename --divert "$I.black" --remove "$I"
    echo "возвращён чёрный значок"; exit 0
fi
[ -e "${I%.png}-Dark.png" ] || { echo "Claude для рабочего стола не найден"; exit 0; }
[ ! -L "$I" ] || { echo "уже белый"; exit 0; }
dpkg-divert --quiet --local --rename --divert "$I.black" --add "$I"
ln -s TrayIconLinux-Dark.png "$I"
echo "значок белый"
