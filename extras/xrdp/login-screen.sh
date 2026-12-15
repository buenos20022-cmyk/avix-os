#!/bin/bash
# Окно входа RDP в оформлении AVIX: обои, логотип, светлая карточка, один вид сеанса вместо трёх.
# Окно появляется, когда клиент не передал имя и пароль или они неверные.
# Надписи Session, username, password зашиты в программу xrdp и остаются английскими.
set -euo pipefail
I=/etc/xrdp/xrdp.ini
put() { if grep -qE "^#?$1=" "$I"; then sed -i -E "0,/^#?$1=.*/s||$1=$2|" "$I"; else sed -i "/^\[Globals\]/a $1=$2" "$I"; fi; }
put ls_title "Вход в AVIX OS"
put ls_background_image /usr/share/backgrounds/avix/avix-01.jpg
put ls_background_transform zoom
put ls_logo_filename /usr/share/avix/rdp-login.png
put ls_logo_transform scale
put ls_logo_width 250
put ls_logo_height 110
put ls_logo_y_pos 38
put ls_bg_color ffffff
put ls_top_window_bg_color 0b1f5c
put blue 2b5fd9
put dark_blue 2b5fd9
put grey ffffff
# оставляем только обычный сеанс; Xvnc и пересылка на другой компьютер здесь не нужны
awk '/^\[/{s=($0=="[Xvnc]"||$0=="[neutrinordp-any]")} !s' "$I" > "$I.new"
cat "$I.new" > "$I"; rm -f "$I.new"
sed -i 's/^name=Xorg$/name=AVIX OS/' "$I"
grep -q '^\[Xorg\]$' "$I"