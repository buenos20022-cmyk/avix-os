#!/bin/bash
# AVIX OS в Docker: собирает систему тем же build.sh, что и ISO (шаги до настройки, без сжатия в ISO),
# делает из неё образ Docker и добавляет рабочий стол в браузере (noVNC).
# Запуск на сервере с Docker из папки проекта:  sudo bash docker/build-on-server.sh
# Сборка идёт во временном контейнере Ubuntu 24.04: на самом сервере ничего не ставится.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="${AVIX_WORK:-/var/lib/avix-build}"
TAG="${AVIX_TAG:-avix-os:latest}"
# Шаги build.sh. Если сборка оборвалась, можно продолжить: AVIX_STAGES="configure" sudo -E bash ...
# AVIX_STAGES=none — систему не собирать, только обновить образ поверх готового avix-os-base (минуты).
STAGES="${AVIX_STAGES:-bootstrap packages browser apps extras configure}"

[ "$(id -u)" -eq 0 ] || { echo "запустите через sudo" >&2; exit 1; }
mkdir -p "$WORK"
rm -rf "$WORK/src"
mkdir -p "$WORK/src"
# проект без готовых образов (out/) и служебных папок
tar -C "$HERE" --exclude=./out --exclude=./work --exclude=./.git -cf - . | tar -C "$WORK/src" -xf -

if [ "$STAGES" = "none" ]; then
    # только обновить верхний слой (свежие файлы overlay, RustDesk, start.sh) поверх готовой системы
    docker image inspect avix-os-base:latest >/dev/null || { echo "нет образа avix-os-base: нужна полная сборка" >&2; exit 1; }
    echo "==> Рабочий стол в браузере и RustDesk поверх готового avix-os-base"
    docker build -t "$TAG" -f "$WORK/src/docker/Dockerfile" "$WORK/src"
    echo "Готово: образ $TAG. Запуск: sudo bash docker/run.sh"
    exit 0
fi

echo "==> 1/3 Система AVIX OS (build.sh внутри временного контейнера Ubuntu 24.04)"
docker run --rm --privileged -v "$WORK:/work" -e WORK=/work/build -e OUT=/work/out -e STAGES="$STAGES" ubuntu:24.04 bash -euc '
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq debootstrap squashfs-tools xorriso grub-efi-amd64-bin grub-pc-bin mtools dosfstools \
        python3-pip curl ca-certificates >/dev/null
    cd /work/src
    bash build.sh $STAGES
'

echo "==> 2/3 Образ Docker из готовой системы"
CH="$WORK/build/chroot"
for d in run sys proc dev/pts dev; do mountpoint -q "$CH/$d" && umount -l "$CH/$d" || true; done
tar -C "$CH" --numeric-owner --exclude=./proc/* --exclude=./sys/* --exclude=./dev/* --exclude=./run/* \
    --exclude=./tmp/* --exclude=./boot/* -cf - . | docker import - avix-os-base:latest

echo "==> 3/3 Рабочий стол в браузере (noVNC)"
docker build -t "$TAG" -f "$WORK/src/docker/Dockerfile" "$WORK/src"
# система уже внутри образа: рабочая копия больше не нужна (около 8 ГБ)
rm -rf "$WORK/build"
echo "Готово: образ $TAG. Запуск: sudo bash docker/run.sh"
