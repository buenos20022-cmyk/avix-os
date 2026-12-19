#!/bin/bash
# Chromium обычным пакетом (deb) для Ubuntu 24.04 и 22.04, x86 (владелец 19.12.2026: Chromium — во все сборки).
# В Ubuntu он только через snap (в AVIX отключён), из Flathub тяжелее и в песочнице Flatpak. Источник тот же, что для arm64
# (arm64/browser-chromium.sh): PPA xtradeb, из него разрешён один Chromium. Обновляется вместе с системой.
# Песочница Chromium включена (пакет chromium-sandbox): в отличие от контейнера arm64 здесь она работает.
# От root: bash extras/chromium/install.sh. Chrome, если стоит, не трогает. Повторный запуск безопасен.
set -euo pipefail
[ "$(id -u)" = 0 ]; . /etc/os-release
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
HERE="$(cd "$(dirname "$0")" && pwd)"
# ключ лежит рядом (отпечаток 5301FA4FD93244FBC6F6149982BB6851C64F6880, сверен с Launchpad 19.12.2026)
K=/etc/apt/keyrings/avix-xtradeb.asc
install -D -m 644 "$HERE/avix-xtradeb.asc" "$K"
printf 'Types: deb\nURIs: https://ppa.launchpadcontent.net/xtradeb/apps/ubuntu\nSuites: %s\nComponents: main\nArchitectures: amd64\nSigned-By: %s\n' \
    "$VERSION_CODENAME" "$K" > /etc/apt/sources.list.d/avix-xtradeb.sources
P='chromium chromium-common chromium-sandbox chromium-l10n chromium-driver'
printf '%s\n' '# AVIX: из PPA xtradeb берём только Chromium' \
    'Package: *' 'Pin: release o=LP-PPA-xtradeb-apps' 'Pin-Priority: -1' '' \
    "Package: $P" 'Pin: release o=LP-PPA-xtradeb-apps' 'Pin-Priority: 500' > /etc/apt/preferences.d/avix-xtradeb-chromium
apt-get update -q >/dev/null
R=$(apt-get install -s --no-install-recommends chromium chromium-sandbox chromium-l10n | grep '^Remv' || true)
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
apt-get install -y -q --no-install-recommends chromium chromium-sandbox chromium-l10n
# как у Chrome в AVIX: без GPU (иначе рывки видео по RDP)
install -D -m 644 /dev/stdin /etc/chromium/policies/recommended/avix-no-gpu.json <<'J'
{
  "HardwareAccelerationModeEnabled": false
}
J
# поиск по умолчанию — Google вместо DuckDuckGo, который зашит в сборку Debian (владелец 19.12.2026);
# политика рекомендованная: в настройках браузера поиск можно сменить
install -D -m 644 /dev/stdin /etc/chromium/policies/recommended/avix-search-google.json <<'J'
{
  "DefaultSearchProviderEnabled": true,
  "DefaultSearchProviderName": "Google",
  "DefaultSearchProviderKeyword": "google.com",
  "DefaultSearchProviderSearchURL": "https://www.google.com/search?q={searchTerms}&ie=UTF-8",
  "DefaultSearchProviderSuggestURL": "https://www.google.com/complete/search?client=chrome&q={searchTerms}",
  "DefaultSearchProviderIconURL": "https://www.google.com/favicon.ico",
  "DefaultSearchProviderEncodings": ["UTF-8"]
}
J
# вход в профиль браузера у сборок не от Google не работает и зависал у владельца; на сайты Google входить можно
install -D -m 644 /dev/stdin /etc/chromium/policies/managed/avix-no-browser-signin.json <<'J'
{
  "BrowserSignin": 0,
  "SyncDisabled": true
}
J
# браузер системы: Chrome, если он есть, иначе Chromium (см. /usr/local/bin/avix-chrome); без AVIX — сам Chromium
[ -x /usr/local/bin/avix-chrome ] || update-alternatives --set x-www-browser /usr/bin/chromium
chromium --version
