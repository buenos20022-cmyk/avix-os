#!/bin/sh
# Сеть хоста (--network host): служба ключа avix-key слушает только 127.0.0.1 сервера.
# QEMU: экран Kolibri по VNC на 127.0.0.1:5901, пароль — /run/secrets/login-pass (8 символов).
# xrdp: RDP на 127.0.0.1:3391; xrdp-sesman (127.0.0.1:3350): вход через PAM (gate.sh), сеанс Xvnc со startwm.sh.
set -e
cp -n /kolibri/kolibri.img /tmp/kolibri.img
LP="$(cat /run/secrets/login-pass)"
(
  for i in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/mon ] && break; sleep 0.5; done
  printf 'set_password vnc %s\n' "$LP" | socat - UNIX-CONNECT:/tmp/mon >/dev/null 2>&1 || true
) &
printf '%s\n' "$LP" | vncpasswd -f > /home/kolibri/.vncpass
chown kolibri:kolibri /home/kolibri/.vncpass; chmod 600 /home/kolibri/.vncpass
printf '%s\n' "${KEY_URL:-http://127.0.0.1:13690/v1/verify}" > /run/kolibri-key-url
mkdir -p /run/xrdp /var/run/xrdp
xrdp-sesman --nodaemon &
xrdp --nodaemon &
exec qemu-system-i386 -m 256 -drive file=/tmp/kolibri.img,format=raw,if=floppy -boot a -vga std -rtc base=localtime \
  -display none -vnc 127.0.0.1:1,password=on -monitor unix:/tmp/mon,server,nowait \
  -usb -device usb-tablet -nic user,model=rtl8139
