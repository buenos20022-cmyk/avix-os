# Сборка в чистой Ubuntu 24.04 (контейнер или chroot): правки лежат в /src, готовые пакеты — в /out.
set -e
export DEBIAN_FRONTEND=noninteractive
f=/etc/apt/sources.list.d/ubuntu.sources
if [ -f $f ]; then sed -i 's/^Types: deb$/Types: deb deb-src/' $f
else grep -q '^deb-src' /etc/apt/sources.list || sed -n 's/^deb /deb-src /p' /etc/apt/sources.list >> /etc/apt/sources.list; fi
apt-get update -qq
apt-get install -y -qq dpkg-dev devscripts equivs python3 >/dev/null
mkdir -p /build && cd /build
apt-get source -qq plank=0.11.89-4ubuntu5 >/dev/null
cd plank-*/
apt-get build-dep -y -qq . >/dev/null
python3 /src/avix-damped-bounce.py
python3 /src/avix-zoom-wave.py
python3 /src/avix-dock-30fps.py
python3 /src/avix-tooltip-delay.py
python3 /src/avix-zoom-speed.py
python3 /src/avix-desktop-shortcut.py
python3 /src/avix-progress.py
for text in "Затухающий отскок значков (как у мяча) вместо одинаковых прыжков по синусоиде." \
            "Увеличение значков волной на три соседа, движение по долям пикселя." \
            "Док перерисовывается не чаще такта часов (60 раз в секунду): через RDP каждая перерисовка — кадр видео." \
            "Подпись значка — после 1 секунды на нём." \
            "Рост увеличения за 100 мс, как у macOS (было 200)." \
            "В меню значка — «Добавить ярлык на рабочий стол»." \
            "Ход операции на значке толще и зелёный, нажатие показывает её окно."; do
    DEBFULLNAME="AVIX OS" DEBEMAIL="avix@localhost" dch -l +avix "$text" >/dev/null
done
EDITOR=true dpkg-source --commit . avix-dock >/dev/null 2>&1 || true
DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -b -uc -us >/build/log.txt 2>&1 || { grep -E 'error' /build/log.txt | head; tail -30 /build/log.txt; exit 1; }
cp /build/libplank1_*.deb /build/libplank-common_*.deb /build/plank_*.deb /out/
ls -la /out