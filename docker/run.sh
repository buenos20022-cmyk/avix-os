#!/bin/bash
# Запуск (или перезапуск) контейнера AVIX OS. Рабочий стол открывается в браузере на порту 6080,
# который слушается только на 127.0.0.1 сервера: снаружи — через SSH-туннель
#   ssh -L 6080:127.0.0.1:6080 <сервер>   затем   http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=remote
# Домашняя папка пользователя live хранится в томе avix-home и переживает перезапуск.
# Начать с чистой системы:  sudo docker rm -f avix-os && sudo docker volume rm avix-home
#
# Удалённый доступ через приложение — RustDesk: открывать порты не нужно, он сам выходит
# в интернет. Номер (ID) и одноразовый пароль:  sudo docker exec -u live avix-os rustdesk --get-id
# (или в окне RustDesk на рабочем столе).
#
# Удалённый рабочий стол (RDP, порт 3389) по умолчанию слушается только на 127.0.0.1 сервера.
# Открыть его в интернет:  sudo AVIX_RDP_BIND=0.0.0.0 bash run.sh  (RDP включается в самой
# системе: «Настройки → Удалённый доступ»; после пароля спрашивается облачный пароль).
set -euo pipefail
TAG="${AVIX_TAG:-avix-os:latest}"
docker rm -f avix-os >/dev/null 2>&1 || true
# --init: процесс 1 контейнера (websockify) не убирает завершившиеся процессы-сироты,
# и они копятся «зомби»; tini от Docker их подбирает.
# --sysctl: без сброса окна TCP после простоя (см. overlay/etc/sysctl.d/60-avix-remote.conf)
docker run -d --init --sysctl net.ipv4.tcp_slow_start_after_idle=0 --name avix-os --hostname avix \
    -p 127.0.0.1:6080:6080 \
    -p "${AVIX_RDP_BIND:-127.0.0.1}:3389:3389" \
    -v avix-home:/home/live \
    --shm-size=1g --memory=2500m --cpus=1.5 \
    --restart unless-stopped \
    -e GEOMETRY="${GEOMETRY:-1600x900}" \
    "$TAG"
echo "AVIX OS запущена. Адрес (через SSH-туннель): http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=remote"
