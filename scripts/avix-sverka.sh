#!/bin/sh
# Сверка экземпляра AVIX с журналом эталона, запись 21.12.2026.
# Только читает, ничего не меняет. Запускать от root: sudo sh avix-sverka-21-12.sh
echo "== Машина"
. /etc/os-release; echo "$PRETTY_NAME, $(uname -m)"

echo "== Суммы (первые 16 знаков sha256)"
for f in \
  /opt/multidisk/app.py /opt/multidisk/core.py /opt/multidisk/icon.png /opt/multidisk/pdf.py \
  /opt/multidisk/player.py /opt/multidisk/sendto.py /opt/multidisk/views.py \
  /usr/share/avix/gallery/ai.py /usr/share/avix/gallery/app.py /usr/share/avix/gallery/core.py \
  /usr/share/avix/gallery/heif.py /usr/share/avix/gallery/player.py /usr/share/avix/gallery/widgets.py \
  /usr/share/avix/next/app.py /usr/share/avix/next/render.py /usr/share/avix/next/timeline.py \
  /usr/local/bin/avix-dock /usr/local/bin/avix-apps-menu /usr/share/avix/punto/avix_punto.py
do
  if [ -f "$f" ]; then printf '%s  %s  %s\n' "$(sha256sum "$f" | cut -c1-16)" "$(stat -c '%U %a' "$f")" "$f"
  else echo "нет файла        $f"; fi
done

echo "== Пакеты"
for p in multidisk yandex-disk-downloader libxcb-cursor0 python3-gi gir1.2-gtk-3.0 python3-xlib \
         heif-gdk-pixbuf libheif-plugin-libde265 rclone xfce4-whiskermenu-plugin; do
  v=$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>/dev/null | sed 's/^install ok installed //')
  echo "$p: ${v:-не установлен}"
done

echo "== Меню и док"
[ -f /usr/share/applications/avix-apps.desktop ] && echo "avix-apps.desktop: есть" || echo "avix-apps.desktop: нет"
for d in /home/*/.config/plank/dock1/launchers; do
  [ -d "$d" ] || continue
  u=$(echo "$d" | cut -d/ -f3)
  echo "$u: $(ls "$d" | grep -E 'whiskermenu|apps\.dockitem|multidisk|yandex' | tr '\n' ' ')"
done

echo "== Запущено сейчас"
pgrep -a -f 'avix-dock|avix_punto.py|avix-apps-menu|plank' | sed 's/^[0-9]* //' | sort | uniq -c
