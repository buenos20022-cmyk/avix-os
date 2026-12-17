#!/bin/bash
# Компактное окно замены файлов в Thunar. Что делает модуль, написано в thunar-avix.c.
set -e
M=/usr/lib/avix/thunar-avix.so C=/etc/gtk-3.0/settings.ini
chown root: /usr/lib/avix $M; chmod 755 /usr/lib/avix; chmod 644 $M
sed -i '/^gtk-modules *=/d' $C
sed -i "/^\[Settings\]/a gtk-modules = $M" $C
grep -q "^gtk-modules = $M" $C
