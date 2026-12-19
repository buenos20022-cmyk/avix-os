#!/bin/bash
# Сборка одного компонента AVIX под Ubuntu 22.04 в chroot /var/tmp/jammy-build (создаётся debootstrap, см. README).
set -euo pipefail
A="$(cd "$(dirname "$0")/.." && pwd)"
R=${JAMMY_ROOT:-/var/tmp/jammy-build}
c=$1
S=$(mktemp -d); O="$A/jammy/out/$c"; rm -rf "$O"; mkdir -p "$O"
if [ -d "$A/extras/$c" ]; then cp -a "$A/extras/$c/." "$S/"; else cp -a "$A/jammy/$c/." "$S/"; fi
[ -x "$A/jammy/adapt-$c.sh" ] && "$A/jammy/adapt-$c.sh" "$S"
case $c in
  xrdp)  cmd="bash /src/build-xrdp.sh" ;;
  plank) cmd="rm -rf /build/*plank*; bash /src/build-plank.sh" ;;   # остатки прошлой сборки уже с правками
  paxrdp) cmd="bash /src/build-paxrdp.sh" ;;
  picom) cmd="bash /src/build-picom.sh && cp -a /src/install.sh /src/overlay /out/" ;;   # без исходников picom
  # модуль окна замены и пакет; прежнее дерево /build в chroot не мешает: исходники каждый раз новые
  thunar) cmd="apt-get update -qq && apt-get install -y -qq gcc libc6-dev >/dev/null && rm -rf /build/thunar-* /build/pkg /build/new /build/get && bash /src/build-thunar.sh && cp -a /src/overlay /out/ && bash /src/build-thunar-deb.sh" ;;
  *)     cmd="apt-get update -qq && bash /src/build-$c.sh && cp -a /src/. /out/" ;;
esac
sudo systemd-nspawn -q --resolv-conf=replace-uplink -D "$R" --bind="$S:/src" --bind="$O:/out" --pipe bash -c "$cmd"
sudo chown -R "$(id -u):$(id -g)" "$O"; sudo rm -rf "$S"
# Ключи RDP, которые make install создаёт в сборке, — не в проект: иначе у всех серверов один закрытый ключ.
# Свои ключи сервер создаёт сам (установщик jammy и avix-remote-access).
[ "$c" = xrdp ] && rm -f "$O/xrdp/etc/xrdp/rsakeys.ini" "$O/xrdp/etc/xrdp/key.pem" "$O/xrdp/etc/xrdp/cert.pem"
# и файлы для сборки других программ (заголовки, .a, .la, pkgconfig) — на сервере не нужны, раньше убирались руками
if [ "$c" = xrdp ]; then
    rm -rf "$O/xrdp/usr/include" "$O/xrdp/usr/lib/x86_64-linux-gnu/pkgconfig"
    find "$O" \( -name '*.a' -o -name '*.la' \) -type f -delete
fi
echo "ГОТОВО: $O"
