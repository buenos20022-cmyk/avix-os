#!/bin/bash
# Звук RDP в Ubuntu 22.04. pipewire-module-xrdp требует PipeWire ≥ 0.3.58, в jammy 0.3.48,
# а звуковой сервер jammy по умолчанию — PulseAudio: собираем pulseaudio-module-xrdp.
set -e
export DEBIAN_FRONTEND=noninteractive
grep -q '^deb-src' /etc/apt/sources.list
apt-get update -qq
apt-get install -y -qq git ca-certificates build-essential autoconf automake libtool pkg-config dpkg-dev lsb-release sudo libpulse-dev >/dev/null
cd /src
[ -d pulseaudio-module-xrdp ] || git clone -q https://github.com/neutrinolabs/pulseaudio-module-xrdp.git
cd pulseaudio-module-xrdp; git log -1 --format='commit %H %cd'
scripts/install_pulseaudio_sources_apt.sh -d /src/pa-src >/tmp/pa-src.log 2>&1 || { tail -30 /tmp/pa-src.log; exit 1; }
./bootstrap >/tmp/bs.log 2>&1 || { tail -20 /tmp/bs.log; exit 1; }
./configure PULSE_DIR=/src/pa-src >/tmp/cfg.log 2>&1 || { tail -30 /tmp/cfg.log; exit 1; }
make -j"$(nproc)" >/tmp/make.log 2>&1 || { tail -40 /tmp/make.log; exit 1; }
mkdir -p /out/inst; make install DESTDIR=/out/inst >/dev/null
find /out/inst -type f
