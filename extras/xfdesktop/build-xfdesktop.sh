#!/bin/bash
# Сборка в чистой Ubuntu 24.04 (контейнер или chroot): правки лежат в /src, готовые пакеты — в /out.
set -e
export DEBIAN_FRONTEND=noninteractive
f=/etc/apt/sources.list.d/ubuntu.sources
if [ -f $f ]; then sed -i 's/^Types: deb$/Types: deb deb-src/' $f
else grep -q '^deb-src' /etc/apt/sources.list || sed -n 's/^deb /deb-src /p' /etc/apt/sources.list >> /etc/apt/sources.list; fi
apt-get update -qq
apt-get install -y -qq dpkg-dev devscripts equivs python3 >/dev/null
mkdir -p /build && cd /build
apt-get source -qq xfdesktop4=4.18.1-1build3 >/dev/null
cd xfdesktop4-*/
apt-get build-dep -y -qq . >/dev/null
python3 /src/avix-widget-areas.py
DEBFULLNAME="AVIX OS" DEBEMAIL="avix@localhost" dch -v 4.18.1-1build3+avix2 "Новые значки и вставленные файлы не встают под виджеты AVIX." >/dev/null
EDITOR=true dpkg-source --commit . avix-widget-areas >/dev/null 2>&1 || true
DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -b -uc -us >/build/log.txt 2>&1 || { grep -E 'error' /build/log.txt | head; tail -30 /build/log.txt; exit 1; }
grep -E 'xfdesktop-icon-view.*warning' /build/log.txt || true
cp /build/xfdesktop4_*.deb /build/xfdesktop4-data_*.deb /out/
ls -la /out
