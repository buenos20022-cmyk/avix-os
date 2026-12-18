#!/bin/bash
# Установка службы ключа AVIX на сервер ключа (Oracle glun-sp). Запуск: bash install-oracle.sh (от ubuntu, sudo -n).
# Ничего не ставит из пакетов и не трогает другие службы: системный пользователь avix-key, файл программы,
# юнит systemd, daemon-reload. Секрет создаётся самой службой при первом запуске и сервер не покидает;
# QR-код и запасные коды — один раз в ~/avix-key-enroll (только ubuntu), после выдачи владельцу удаляются.
set -euo pipefail
H="$(cd "$(dirname "$0")" && pwd)"
id avix-key >/dev/null 2>&1 || sudo -n useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin avix-key
sudo -n install -m 755 -o root -g root "$H/avix-key.py" /usr/local/sbin/avix-key
sudo -n install -m 644 -o root -g root "$H/avix-key.service" /etc/systemd/system/avix-key.service
sudo -n systemctl daemon-reload
sudo -n systemctl enable --now avix-key
for i in $(seq 20); do curl -s -m 2 http://127.0.0.1:13690/v1/health | grep -q '"enrolled": true' && break; sleep 0.5; done
curl -s -m 2 http://127.0.0.1:13690/v1/health; echo
E=/var/lib/avix-key/enroll.txt
if sudo -n test -f $E; then
    umask 077; O=~/avix-key-enroll; mkdir -p $O
    # QR — библиотекой qrcode из окружения codex-web (только чтение, без .pyc: -B), в SVG без картинок
    sudo -n head -1 $E | /opt/codex-web/venv/bin/python -B -I -c '
import sys, qrcode, qrcode.image.svg
img = qrcode.make(sys.stdin.read().strip(), image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=3)
img.save(sys.argv[1])' $O/avix-key-qr.svg
    { echo "AVIX — запасные коды ключа доступа. Каждый действует ОДИН раз, вместо кода из Google Authenticator."
      echo "Сохраните в надёжном месте (не на телефоне с приложением)."; echo
      sudo -n tail -n +2 $E; } > $O/avix-key-recovery.txt
    sudo -n rm -f $E
    ls -la $O | awk 'NR>3{print $1, $5, $NF}'
fi
systemctl is-active avix-key; sudo -n ss -tlnp | grep 13690
