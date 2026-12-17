#!/bin/bash
# Сборка avix-camera в чистой Ubuntu 24.04
set -e
cd "$(dirname "$0")"
apt-get install -y --no-install-recommends gcc libc6-dev linux-libc-dev libavcodec-dev libswscale-dev libavutil-dev
gcc -O2 -Wall -Wextra -s -o avix-camera avix-camera.c -lavcodec -lswscale -lavutil
