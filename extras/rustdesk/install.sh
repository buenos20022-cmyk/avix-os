#!/bin/bash
# AVIX Connect — удалённый доступ к рабочему столу. Это наша сборка открытого RustDesk
# (лицензия AGPL-3.0, исходники: https://github.com/buenos20022-cmyk/avix-connect):
# сервер AVIX и его ключ встроены, при подключении экран подстраивается под клиента.
# Внутри Linux пакет и программа называются rustdesk, в меню — «AVIX Connect».
# Выполняется внутри собираемой системы (stage_extras в build.sh).
# Пакет скачивается со стабильного релиза и проверяется по SHA-256: если сумма не совпала,
# сборка останавливается. Новая версия: поменять TAG и SHA256 (сумма есть на странице релиза).
set -euo pipefail
TAG=1.5.5-avix1
SHA256=a0f939f29f73af2cd006aa8080cd832a0d829632256d73c660b2893da418e471
DEB="/tmp/avix-connect-$TAG-x86_64.deb"

curl -fsSL --retry 3 -o "$DEB" \
    "https://github.com/buenos20022-cmyk/avix-connect/releases/download/$TAG/avix-connect-1.5.5-x86_64.deb"
echo "$SHA256  $DEB" | sha256sum -c -
apt-get install -y -o Dpkg::Options::=--force-confold "$DEB"
rm -f "$DEB"

# Сервер AVIX (Oracle) уже встроен в программу. Файл настроек оставляем на случай,
# если кто-то поставит поверх официальный RustDesk: он тоже будет ходить через наш сервер.
SERVER=163.176.127.67
KEY=kRd7xFw8mrHbRAZIGUUovSq6KVYlIfcNVv3otxH9DDA=
conf() {  # $1 — папка настроек
    mkdir -p "$1"
    cat > "$1/RustDesk2.toml" <<EOF
rendezvous_server = '$SERVER:21116'
nat_type = 1
serial = 0

[options]
custom-rendezvous-server = '$SERVER'
relay-server = '$SERVER'
key = '$KEY'
EOF
}
conf /root/.config/rustdesk          # служба (работает от root)
conf /etc/skel/.config/rustdesk      # каждый новый пользователь, в том числе живой режим

# Служба нужна, чтобы подключаться и к экрану входа, и после перезагрузки.
systemctl enable rustdesk.service 2>/dev/null || true
echo "AVIX Connect $TAG установлен"
