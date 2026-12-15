#!/bin/bash
# Сборка пакетов .deb лёгких приложений AVIX OS на Tauri: Codex Mint и IMEX.
# Запуск: ./apps/build-debs.sh [папка-для-пакетов]      (по умолчанию apps/dist)
# Нужно: Ubuntu 24.04, Rust (rustup), Node.js (npx) или cargo-tauri, а также пакеты
#   libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev librsvg2-bin
#   libssl-dev build-essential pkg-config file python3
# Сборщик ISO (build.sh) берёт готовые пакеты из apps/dist.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
SRC="$HERE/avix-webapp"
OUT="${1:-$HERE/dist}"
B="${APPS_BUILD_DIR:-$ROOT/work/apps}"
TAURI_CLI_VERSION="${TAURI_CLI_VERSION:-2}"
APPS=(codex-mint imex)

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

for t in cargo rsvg-convert python3 pkg-config; do
    command -v "$t" >/dev/null || die "нет программы $t"
done
pkg-config --exists webkit2gtk-4.1 || die "нет libwebkit2gtk-4.1-dev"

tauri() {
    if cargo tauri --version >/dev/null 2>&1; then
        cargo tauri "$@"
    else
        command -v npx >/dev/null || die "нужен Node.js (npx) или cargo install tauri-cli"
        npx --yes "@tauri-apps/cli@$TAURI_CLI_VERSION" "$@"
    fi
}

# исходники копируются в рабочую папку: Cargo.toml там дополняется под версию Tauri
log "Подготовка исходников в $B"
rm -rf "$B"
mkdir -p "$B" "$OUT"
cp -a "$SRC/." "$B/"
cd "$B"

log "Версии webkit2gtk и glib, которые использует Tauri"
cargo generate-lockfile
read -r WK GL < <(cargo metadata --format-version 1 | python3 -c '
import json, sys
m = json.load(sys.stdin)
pk = {p["id"]: p for p in m["packages"]}
wk = [p for p in m["packages"] if p["name"] == "webkit2gtk"]
if not wk:
    sys.exit("webkit2gtk не найден среди зависимостей Tauri")
node = next(n for n in m["resolve"]["nodes"] if n["id"] == wk[0]["id"])
gl = [pk[d]["version"] for d in node["dependencies"] if pk[d]["name"] == "glib"]
if not gl:
    sys.exit("glib не найден среди зависимостей webkit2gtk")
print(wk[0]["version"], gl[0])
')
echo "webkit2gtk $WK, glib $GL"
cat >> Cargo.toml <<EOF

[target.'cfg(target_os = "linux")'.dependencies]
webkit2gtk = "=$WK"
glib = "=$GL"
EOF

for app in "${APPS[@]}"; do
    log "Значки $app"
    svg="$ROOT/overlay/usr/share/icons/AVIX/scalable/apps/$app.svg"
    [ -f "$svg" ] || die "нет значка $svg (запустите branding/make-icons.py)"
    rsvg-convert -w 1024 -h 1024 "$svg" -o "$B/$app-1024.png"
    tauri icon "$B/$app-1024.png" -o "icons/$app"

    log "Сборка $app"
    CARGO_TARGET_DIR="$B/target-$app" tauri build --bundles deb --config "conf/$app.json"
    shopt -s nullglob
    debs=("$B/target-$app"/release/bundle/deb/*.deb)
    shopt -u nullglob
    [ ${#debs[@]} -eq 1 ] || die "ожидался один .deb для $app, найдено ${#debs[@]}"
    cp "${debs[0]}" "$OUT/"
    dpkg-deb -I "${debs[0]}" | sed -n '/Package:/p;/Depends:/p;/Installed-Size:/p'
    dpkg-deb -c "${debs[0]}" | awk '{print $NF}' | grep -E 'bin/|\.desktop$' || true
done

log "Готово: $(ls "$OUT"/*.deb | tr '\n' ' ')"
