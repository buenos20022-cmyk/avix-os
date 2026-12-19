#!/bin/bash
# Сборка наших пакетов AVIX под ARM (arm64, Ubuntu 24.04) в Docker — на сервере с процессором ARM (Oracle).
# Те же скрипты, что для x86 (extras/*/build-*.sh), с заменой путей x86_64-linux-gnu → aarch64-linux-gnu.
# Результат — arm64/out/<часть>. Запуск: bash arm64/build-arm64.sh [xrdp picom plank xfdesktop thunar camera]
set -euo pipefail
A="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(uname -m)" = aarch64 ] || { echo "нужен процессор ARM (aarch64)"; exit 1; }
IMG=ubuntu:24.04
D="sudo -n docker"
log() { printf '\n==> %s  %s\n' "$(date -u +%T)" "$*"; }
run() {  # $1 часть, $2 команда; /src — копия extras/<часть>, /out — arm64/out/<часть>
    local c=$1 S; S=$(mktemp -d); cp -a "$A/extras/$c/." "$S/"
    find "$S" -maxdepth 1 \( -name '*.deb' -o -name 'xrdp-*-avix.tar.xz' \) -delete
    sed -i 's/x86_64-linux-gnu/aarch64-linux-gnu/g' "$S"/*.sh
    rm -rf "$A/arm64/out/$c"; mkdir -p "$A/arm64/out/$c"
    $D run --rm --cpus 2 --memory 4g --network host -v "$S:/src" -v "$A/arm64/out/$c:/out" $IMG bash -c "$2"
    $D run --rm -v "$S:/src" -v "$A/arm64/out:/o" $IMG chown -R "$(id -u):$(id -g)" /o /src
    rm -rf "$S"
}
PARTS="${*:-xrdp picom plank xfdesktop thunar camera}"
for c in $PARTS; do
    log "$c"
    case $c in
    xrdp)   # xrdp + xorgxrdp одним архивом, как extras/xrdp/xrdp-0.10.7-avix.tar.xz (без заголовков, .a/.la и ключей:
            # make install создаёт их при сборке, а свои ключи сервер делает сам)
        run xrdp 'bash /src/build-xrdp.sh && cd /out && rm -rf xrdp/usr/include xorgxrdp/usr/include \
            && find . \( -name "*.la" -o -name "*.a" -o -path "*/pkgconfig/*" \) -delete \
            && mkdir -p all && cp -a xrdp/. all/ && cp -a xorgxrdp/. all/ \
            && rm -f all/etc/xrdp/rsakeys.ini all/etc/xrdp/key.pem all/etc/xrdp/cert.pem \
            && tar -C all -cJf xrdp-0.10.7-avix-arm64.tar.xz . && rm -rf xrdp xorgxrdp all && ls -la' ;;
    picom)  run picom 'bash /src/build-picom.sh && rm -rf /src/picom' ;;
    plank)  run plank 'bash /src/build-plank.sh' ;;
    xfdesktop) run xfdesktop 'bash /src/build-xfdesktop.sh' ;;
    thunar) run thunar 'apt-get update -qq && apt-get install -y -qq gcc libc6-dev >/dev/null && bash /src/build-thunar.sh \
            && cp /src/overlay/usr/lib/avix/thunar-avix.so /out/ && bash /src/build-thunar-deb.sh' ;;
    camera) run camera 'apt-get update -qq && bash /src/build-camera.sh >/dev/null && cp /src/avix-camera /out/ && ls -la /out' ;;
    *) echo "неизвестная часть $c"; exit 1 ;;
    esac
done
log "ГОТОВО-ARM64"; du -sh "$A"/arm64/out/*
