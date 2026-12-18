#!/bin/sh
# Проверка входа по RDP (PAM xrdp-sesman → pam_exec expose_authtok): пароль = ПАРОЛЬ + 6 цифр Google Authenticator.
# Сначала пароль проверяется здесь, и только верный пароль доходит до службы ключа avix-key: иначе перебор
# паролей извне закрывал бы службу ключа (5 неверных кодов — блокировка на 5 минут для всех).
# pam_exec зовёт скрипт и на шаге setcred (после проверки, без пароля) — там проверять нечего
[ "$PAM_TYPE" = auth ] || exit 0
T=$(cat | tr -d '\000')
[ "$PAM_USER" = kolibri ] || exit 1
[ ${#T} -gt 6 ] || exit 1
CODE=${T#"${T%??????}"}
PASS=${T%??????}
case "$CODE" in *[!0-9]*) exit 1 ;; esac
[ "$PASS" = "$(cat /run/secrets/login-pass)" ] || { sleep 2; exit 1; }
# pam_exec запускает без окружения контейнера: адрес службы ключа — из файла, его пишет run.sh
URL=$(cat /run/kolibri-key-url 2>/dev/null); URL=${URL:-http://127.0.0.1:13690/v1/verify}
curl -s -m 5 -H "Authorization: Bearer $(cat /run/secrets/key-token)" -d "{\"code\": \"$CODE\"}" "$URL" | grep -q '"ok": true'
