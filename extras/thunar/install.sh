#!/bin/bash
# Компактное окно замены файлов в Thunar. Что делает модуль, написано в thunar-avix.c.
set -e
M=/usr/lib/avix/thunar-avix.so C=/etc/gtk-3.0/settings.ini
chown root: /usr/lib/avix $M; chmod 755 /usr/lib/avix; chmod 644 $M
sed -i '/^gtk-modules *=/d' $C
sed -i "/^\[Settings\]/a gtk-modules = $M" $C
grep -q "^gtk-modules = $M" $C

# Свой пакет Thunar (avix-copy.patch, build-thunar-deb.sh), если он поставлен: обновление Ubuntu не должно его вернуть
if dpkg-query -W -f '${Version}' thunar 2>/dev/null | grep -q '+avix'; then
    apt-mark hold thunar
    printf '%s\n' '# AVIX: свой собранный пакет — не обновлять и не переставлять из источников Ubuntu' \
        'Package: thunar' 'Pin: release *' 'Pin-Priority: -1' > /etc/apt/preferences.d/avix-own-thunar
fi
