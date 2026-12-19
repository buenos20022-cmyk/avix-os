#!/bin/bash
# Thunar с правкой avix-copy.patch. Запускать в чистой Ubuntu 24.04 (контейнер или chroot): правки — /src, пакет — /out.
# Правка: новая папка видна только после окончания копирования; ход копирования с подключённого компьютера
# (FUSE) идёт шагами по 64 КБ, а не по 1 МБ; оставшееся время показывается через 1 с и по-русски.
# В пакете Ubuntu меняется один файл, /usr/bin/thunar: остальные пакеты Thunar остаются из Ubuntu.
set -e
export DEBIAN_FRONTEND=noninteractive
V=4.18.8-1build3
f=/etc/apt/sources.list.d/ubuntu.sources
if [ -f $f ]; then sed -i 's/^Types: deb$/Types: deb deb-src/' $f
else grep -q '^deb-src' /etc/apt/sources.list || sed -n 's/^deb /deb-src /p' /etc/apt/sources.list >> /etc/apt/sources.list; fi
apt-get update -qq
apt-get install -y -qq dpkg-dev patch >/dev/null
mkdir -p /build && cd /build
apt-get source -qq thunar=$V >/dev/null
cd thunar-*/
apt-get build-dep -y -qq . >/dev/null
patch -p1 < /src/avix-copy.patch
DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -b -uc -us >/build/log.txt 2>&1 || { tail -30 /build/log.txt; exit 1; }
cd /build && mkdir -p get && (cd get && apt-get download thunar=$V)
dpkg-deb -R get/thunar_*.deb pkg
dpkg-deb -x thunar_${V}_*.deb new
install -m 755 new/usr/bin/thunar pkg/usr/bin/thunar
sed -i "s/^Version: .*/Version: $V+avix2/" pkg/DEBIAN/control
(cd pkg && sed -i "s#^[0-9a-f]* *usr/bin/thunar\$#$(md5sum usr/bin/thunar | cut -d' ' -f1)  usr/bin/thunar#" DEBIAN/md5sums && md5sum -c --quiet DEBIAN/md5sums)
dpkg-deb --root-owner-group -b pkg /out
ls -la /out
