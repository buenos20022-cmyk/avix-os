#!/bin/bash
# «Ключи AVIX»: расширение Chromium с ключами доступа (passkey) под паролем. Просьба владельца 27.12.2026: встроить
# в Chromium и закрепить на панели. Исходники и сборка для Mac/Windows: https://github.com/buenos20022-cmyk/avix-keys
# Пакет chromium сам загружает всё из /usr/share/chromium/extensions (/etc/chromium.d/extensions). Порядок с установкой
# Chromium не важен. В Google Chrome так нельзя, там расширение ставят вручную.
# От root: bash extras/avix-keys/install.sh. Повторный запуск безопасен, ключи пользователей не трогает.
set -euo pipefail
[ "$(id -u)" = 0 ]
HERE="$(cd "$(dirname "$0")" && pwd)"
D=/usr/share/chromium/extensions/avix-keys
# "key" в manifest.json задаёт ID расширения, а к ID привязаны сохранённые ключи: не менять
ID=mcdplmgdagfljdpbnfnjnojonopagkje
rm -rf "$D"; install -d -m 755 "$D"
install -m 644 "$HERE"/extension/* "$D/"
install -D -m 644 /dev/stdin /etc/chromium/policies/managed/avix-keys.json <<J
{
  "ExtensionSettings": {
    "$ID": {
      "toolbar_pin": "force_pinned"
    }
  }
}
J
