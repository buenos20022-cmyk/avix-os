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
  plank) cmd="bash /src/build-plank.sh" ;;
  paxrdp) cmd="bash /src/build-paxrdp.sh" ;;
  picom) cmd="bash /src/build-picom.sh && cp -a /src/install.sh /src/overlay /out/" ;;   # без исходников picom
  *)     cmd="apt-get update -qq && bash /src/build-$c.sh && cp -a /src/. /out/" ;;
esac
sudo systemd-nspawn -q --resolv-conf=replace-uplink -D "$R" --bind="$S:/src" --bind="$O:/out" --pipe bash -c "$cmd"
sudo chown -R "$(id -u):$(id -g)" "$O"; sudo rm -rf "$S"
echo "ГОТОВО: $O"
