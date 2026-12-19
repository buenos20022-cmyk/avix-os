#!/bin/bash
# Проверка правки копирования Thunar. Внутри chroot с поставленным пакетом: bash test-copy.sh
# Папка и файл видны под своим именем только готовыми; слияние, копия рядом, отмена и занятое имя не портят данные.
set -euo pipefail
export LANG=C.UTF-8 HOME=$(mktemp -d) GIO_USE_VFS=local XDG_RUNTIME_DIR=$(mktemp -d); H="$(cd "$(dirname "$0")" && pwd)"
exec timeout 110 xvfb-run -a dbus-run-session -- python3 -I "$H/test-copy.py"
