#!/bin/sh
# Сеанс RDP: только экран Kolibri на весь экран. Закрылся просмотр (сбой) — открываем снова.
while :; do
  vncviewer -FullScreen -RemoteResize=0 -MenuKey= -AlertOnFatalError=0 -PasswordFile="$HOME/.vncpass" 127.0.0.1:1
  sleep 1
done
