#!/bin/bash
# Собрать отдельные открытые проекты (GPL-3.0-or-later) из кода AVIX OS:
#   ~/AVIX/opensource/avix-widgets и ~/AVIX/opensource/avix-manager.
# Код один: правки делаются в overlay AVIX, потом make.sh — и копии обновляются.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
R=$(cd "$HERE/../.." && pwd)
O=$R/overlay
OUT=${1:-$HOME/AVIX/opensource}
OWNER=buenos20022-cmyk
SPDX="# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 AVIX OS contributors. Part of AVIX OS: https://github.com/$OWNER/avix-os"

license_py() {   # строка лицензии после первой строки (#!), до описания
    for f in "$@"; do
        python3 - "$f" "$SPDX" <<'E'
import sys
p, spdx = sys.argv[1], sys.argv[2]
s = open(p, encoding="utf-8").read()
if "SPDX-License-Identifier" not in s:
    lines = s.split("\n")
    at = 1 if lines[0].startswith("#!") else 0
    lines[at:at] = spdx.split("\n")
    s = "\n".join(lines)
open(p, "w", encoding="utf-8").write(s)
E
    done
}

common() {   # $1 — папка проекта, $2 — шаблоны
    rm -rf "$1"; mkdir -p "$1/src" "$1/data" "$1/icons"
    cp /usr/share/common-licenses/GPL-3 "$1/LICENSE"
    sed "s/@OWNER@/$OWNER/g" "$2/README.md" > "$1/README.md"
    cp "$2/install.sh" "$1/install.sh"; chmod 755 "$1/install.sh"
    printf '__pycache__/\n*.pyc\n' > "$1/.gitignore"
    cp "$2/screenshot.png" "$1/screenshot.png"
}

# ---------- виджеты
W=$OUT/avix-widgets
common "$W" "$HERE/widgets"
cp "$O"/usr/share/avix/widgets/*.py "$W/src/"
cp -r "$O/usr/share/avix/smiles" "$W/smiles"
for f in "$O"/usr/share/icons/AVIX/*/gemini/avix-widgets.png; do
    s=$(basename "$(dirname "$(dirname "$f")")"); mkdir -p "$W/icons/$s"; cp "$f" "$W/icons/$s/"
done
sed -e 's|^Exec=.*|Exec=@BIN@ --settings|' -e 's|X-XFCE-SettingsDialog;X-XFCE-PersonalSettings;||' \
    "$O/usr/share/applications/avix-widgets.desktop" > "$W/data/avix-widgets.desktop"
cat > "$W/data/avix-widgets-autostart.desktop" <<'E'
[Desktop Entry]
Type=Application
Name=AVIX Widgets
Name[ru]=Виджеты рабочего стола
Exec=@BIN@ --login
Icon=avix-widgets
NoDisplay=true
X-GNOME-Autostart-enabled=true
E
license_py "$W"/src/*.py

# ---------- Менеджер приложений
M=$OUT/avix-manager
common "$M" "$HERE/manager"
cp "$O/usr/share/avix/manager/avix_manager.py" "$M/src/"
cp -r "$O/usr/share/avix/manager/robot" "$M/robot"
for f in "$O"/usr/share/icons/hicolor/*/apps/avix-manager.png; do
    s=$(basename "$(dirname "$(dirname "$f")")"); mkdir -p "$M/icons/$s"; cp "$f" "$M/icons/$s/"
done
sed -e 's|^Exec=.*|Exec=@BIN@|' "$O/usr/share/applications/avix-manager.desktop" > "$M/data/avix-manager.desktop"
license_py "$M"/src/*.py

for d in "$W" "$M"; do
    find "$d" -name __pycache__ -prune -exec rm -rf {} +
    python3 -c 'import ast,sys,glob; [ast.parse(open(f).read()) for f in glob.glob(sys.argv[1]+"/src/*.py")]' "$d"
    echo "$(basename "$d"): $(find "$d" -type f | wc -l) файлов, $(du -sh "$d" | cut -f1)"
done
