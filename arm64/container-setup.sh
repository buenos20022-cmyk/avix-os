#!/bin/bash
# Контейнер AVIX на сервере ARM (systemd-nspawn): настройки и пределы. Запуск от пользователя с sudo.
# Сеть общая с сервером (свой адрес не нужен): xrdp внутри слушает 3391, служба ключа доступна на 127.0.0.1:13690.
# Права root внутри — без прав на сеть и устройства сервера; пользователи контейнера сдвинуты (PrivateUsers=pick).
set -euo pipefail
S="sudo -n"
$S install -d /etc/systemd/nspawn /etc/systemd/system/systemd-nspawn@avix.service.d
$S tee /etc/systemd/nspawn/avix.nspawn >/dev/null <<'EOF'
# AVIX OS в контейнере (systemd-nspawn). Сеть — общая с сервером; RDP 3391 (iptables + Security List открыты).
[Exec]
Boot=yes
PrivateUsers=pick
ResolvConf=copy-host
Timezone=off

[Network]
Private=no
VirtualEthernet=no

[Files]
PrivateUsersOwnership=auto
# FUSE: xrdp-chansrv монтирует ~/thinclient_drives (вставка файлов из буфера, диски клиента)
Bind=/dev/fuse
EOF
$S tee /etc/systemd/system/systemd-nspawn@avix.service.d/50-avix-limits.conf >/dev/null <<'EOF'
# Пределы AVIX, решение владельца 18.12.2026: 12 ГБ памяти, до 3,5 ядра из 4; machine.slice CPUWeight=50 — сайты и боты Oracle первыми.
[Service]
MemoryMax=12G
MemoryHigh=11G
MemorySwapMax=0
CPUQuota=350%
TasksMax=4096
# /dev/fuse для xrdp-chansrv (вставка файлов из буфера); 18.12.2026
DeviceAllow=/dev/fuse rwm
EOF
$S systemctl daemon-reload
$S systemctl set-property machine.slice CPUWeight=50   # контейнеры уступают процессор службам хоста
