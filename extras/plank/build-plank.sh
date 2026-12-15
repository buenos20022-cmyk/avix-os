set -e
export DEBIAN_FRONTEND=noninteractive
sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources
apt-get update -qq
apt-get install -y -qq dpkg-dev devscripts equivs python3 >/dev/null
mkdir -p /build && cd /build
apt-get source -qq plank >/dev/null
cd plank-*/
apt-get build-dep -y -qq . >/dev/null
python3 /src/bounce.py
DEBFULLNAME="AVIX OS" DEBEMAIL="avix@localhost" dch -l +avix "Затухающий отскок значков (как у мяча) вместо одинаковых прыжков по синусоиде." >/dev/null
dpkg-source --commit . avix-damped-bounce >/dev/null 2>&1 || true
DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -b -uc -us >/build/log.txt 2>&1 || { tail -30 /build/log.txt; exit 1; }
cp /build/*.deb /out/
ls -la /out