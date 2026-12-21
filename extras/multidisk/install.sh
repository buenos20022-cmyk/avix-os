#!/bin/bash
# «Мультидиск»: Яндекс Диск, Google Диск и OneDrive в одном окне, «Отправить на диск» в Thunar.
# От root: bash extras/multidisk/install.sh. Повторный запуск безопасен. Настройки и вход пользователей не меняет.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
HERE="$(cd "$(dirname "$0")" && pwd)"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; chmod 755 "$T"
cp -r "$HERE"/*.py "$HERE/icons" "$T/"
python3 "$T/build_deb.py"
DEB=$(ls "$T"/multidisk_*_all.deb)
# прежнее имя пакета — yandex-disk-downloader, новый его заменяет; других удалений быть не должно
R=$(apt-get install -s --no-install-recommends "$DEB" | grep '^Remv' | grep -v '^Remv yandex-disk-downloader ' || true)
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
apt-get install -y -q --no-install-recommends --reinstall "$DEB"
