#!/bin/bash
# Сборка модуля на Ubuntu 24.04: нужен только gcc. Результат лежит в overlay, система ставит готовый файл.
set -e
cd "$(dirname "$0")"
mkdir -p overlay/usr/lib/avix
gcc -O2 -Wall -Wextra -shared -fPIC -s -Wl,-z,nodelete -o overlay/usr/lib/avix/thunar-avix.so thunar-avix.c
