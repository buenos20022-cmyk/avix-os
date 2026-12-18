#!/bin/bash
# Корень системы для контейнера AVIX (systemd-nspawn) на сервере ARM: Ubuntu 24.04 arm64 с systemd.
# Берётся официальный образ Docker ubuntu:24.04 (debootstrap на сервер ставить не нужно), выгружается в /var/lib/machines/avix.
set -euo pipefail
M=/var/lib/machines/avix
D="sudo -n docker"
[ ! -e "$M" ] || { echo "$M уже есть"; exit 1; }
$D build -q -t avix-rootfs - <<'EOF'
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends systemd systemd-sysv dbus dbus-user-session \
      libpam-systemd iproute2 sudo locales ca-certificates curl less nano python3 >/dev/null \
    && rm -rf /var/lib/apt/lists/* \
    && echo avix > /etc/hostname
EOF
ID=$($D create avix-rootfs)
sudo -n mkdir -p "$M"
$D export "$ID" | sudo -n tar -x -C "$M"
$D rm "$ID" >/dev/null; $D rmi avix-rootfs >/dev/null
# пустые файлы-заглушки Docker заменить: имя и DNS контейнера
echo avix | sudo -n tee "$M/etc/hostname" >/dev/null
sudo -n rm -f "$M/.dockerenv"
sudo -n du -sh "$M"
