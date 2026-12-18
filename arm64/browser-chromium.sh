#!/bin/bash
# Браузер AVIX в контейнере ARM: Chromium обычным пакетом (deb) из PPA xtradeb — Chrome под ARM нет, в Ubuntu Chromium
# только через snap (в AVIX отключён), а Chromium из Flathub в контейнере не стартует: песочнице bwrap нужны свои
# пространства имён, их на сервере запрещает AppArmor (kernel.apparmor_restrict_unprivileged_userns=1).
# По той же причине Chromium работает без своей песочницы (--no-sandbox) — решение владельца 18.12.2026:
# «Вообще уберем песочницу. Нам нужны реальные приложения». Запрет на сервере не снимается.
# Запуск от root внутри контейнера (вызывается из avix-in-container.sh).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -q --no-install-recommends software-properties-common gpg-agent >/dev/null
add-apt-repository -y ppa:xtradeb/apps >/dev/null
# из PPA — только Chromium: остальные пакеты xtradeb не должны подменять пакеты Ubuntu
O=$(apt-cache policy | sed -n 's/.*release .*o=\(LP-PPA-xtradeb-apps\).*/\1/p' | head -1)
[ -n "$O" ]
printf '%s\n' '# AVIX: из PPA xtradeb берём только Chromium' \
    'Package: *' "Pin: release o=$O" 'Pin-Priority: -1' '' \
    'Package: chromium chromium-common chromium-sandbox chromium-l10n chromium-driver' "Pin: release o=$O" 'Pin-Priority: 500' \
    > /etc/apt/preferences.d/avix-xtradeb-chromium
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends chromium chromium-l10n
printf '%s\n' '# AVIX: без песочницы Chromium (в контейнере её не создать, см. arm64/browser-chromium.sh)' \
    'export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox --test-type --disable-dev-shm-usage"' > /etc/chromium.d/avix
# как у Chrome в AVIX: без GPU (на сервере его нет; иначе рывки видео)
install -D -m 644 /dev/stdin /etc/chromium/policies/recommended/avix-no-gpu.json <<'EOF'
{
  "HardwareAccelerationModeEnabled": false
}
EOF
# Вход в профиль Chromium (аккаунт Google в самом браузере, синхронизация) у сборок не от Google не работает:
# Google закрыл синхронизацию для Chromium в 2021. У владельца этот вход зависал (18.12.2026) — кнопки входа нет,
# на сайты Google (Gmail, YouTube) входить во вкладке можно как обычно.
install -D -m 644 /dev/stdin /etc/chromium/policies/managed/avix-no-browser-signin.json <<'EOF'
{
  "BrowserSignin": 0,
  "SyncDisabled": true
}
EOF
# браузер по умолчанию, меню и док — Chromium вместо Chrome
sed -i 's/^WebBrowser=.*/WebBrowser=chromium/' /etc/xdg/xfce4/helpers.rc
rm -f /usr/share/xfce4/helpers/avix-chrome.desktop
sed -i 's/=google-chrome\.desktop;avix-chrome\.desktop;/=chromium.desktop;/' /etc/xdg/mimeapps.list
sed -i 's/google-chrome\.desktop,avix-install-chrome\.desktop,/chromium.desktop,/' /etc/xdg/xfce4/panel/whiskermenu-1.rc
grep -q '^    add chrome .*chromium\.desktop' /usr/local/bin/avix-dock || sed -i 's/^\(    add chrome .*\)$/\1 chromium.desktop/' /usr/local/bin/avix-dock
grep -q '^    add chrome .*chromium\.desktop' /usr/local/bin/avix-dock
chromium --version
