#!/bin/bash
# Камера компьютера, с которого подключились по RDP: /dev/video10 «Камера RDP», её видят Chrome и другие программы.
# Модуль v4l2loopback из Ubuntu, видео принимает avix-camera (исходник avix-camera.c, сборка build-camera.sh).
# Нужен xrdp с правкой extras/xrdp/avix-camera.patch. Выполняется внутри собираемой системы или на сервере.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends v4l2loopback-dkms libavcodec60 libswscale7 libavutil58
install -o root -g root -m 755 "$HERE/avix-camera" /usr/local/bin/avix-camera
! ldd /usr/local/bin/avix-camera | grep 'not found'
modprobe v4l2loopback 2>/dev/null || true      # при сборке образа ядро чужое: модуль загрузится при старте
