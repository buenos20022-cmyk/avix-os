#!/bin/sh
# AVIX App Manager — установка / install.
#   ./install.sh               — для себя, без пароля (~/.local)       / for the current user, no root
#   sudo ./install.sh --system — для всех пользователей (/usr/local)   / system-wide
#   ./install.sh --uninstall   (или sudo ./install.sh --system --uninstall)
set -e
APP=avix-manager
HERE=$(cd "$(dirname "$0")" && pwd)
SYSTEM=0; REMOVE=0
for a in "$@"; do
    case "$a" in
        --system) SYSTEM=1 ;;
        --uninstall) REMOVE=1 ;;
        *) echo "Неизвестный параметр / unknown option: $a"; exit 2 ;;
    esac
done
if [ $SYSTEM = 1 ]; then
    PREFIX=/usr/local
else
    PREFIX="$HOME/.local"
fi
SHARE="$PREFIX/share/$APP"; BIN="$PREFIX/bin/$APP"

if [ $REMOVE = 1 ]; then
    rm -rf "$SHARE"
    rm -f "$BIN" "$PREFIX/share/applications/$APP.desktop"
    find "$PREFIX/share/icons/hicolor" -name "$APP.png" -delete 2>/dev/null || true
    echo "Удалено / removed. Программы, поставленные через Менеджер, остались / installed apps are kept."
    exit 0
fi

if ! python3 -c 'import gi, cairo; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' 2>/dev/null; then
    echo "Нужны / required: Python 3, GTK 3 (PyGObject), pycairo."
    echo "  Ubuntu, Debian, Mint:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 flatpak"
    echo "  Fedora:                sudo dnf install python3-gobject python3-cairo gtk3 flatpak"
    echo "  Arch:                  sudo pacman -S python-gobject python-cairo gtk3 flatpak"
    exit 1
fi
command -v flatpak >/dev/null || echo "Совет / hint: поставьте flatpak, чтобы искать и ставить программы с Flathub / install flatpak for Flathub."
command -v apt-get >/dev/null || echo "Внимание / note: раздел системных программ (apt) работает только в Ubuntu и Debian; Flathub и AppImage — везде."

mkdir -p "$SHARE" "$PREFIX/bin" "$PREFIX/share/applications"
cp "$HERE"/src/*.py "$SHARE/"
rm -rf "$SHARE/robot"; cp -r "$HERE/robot" "$SHARE/robot"
cat > "$BIN" <<EOF
#!/bin/sh
# AVIX App Manager: Flathub и AppImage без пароля / Flathub and AppImage without root. Помощник / helper: Vix.
exec python3 -I "$SHARE/avix_manager.py" "\$@"
EOF
chmod 755 "$BIN"
for f in "$HERE"/icons/*/$APP.png; do
    size=$(basename "$(dirname "$f")")
    mkdir -p "$PREFIX/share/icons/hicolor/$size/apps"
    cp "$f" "$PREFIX/share/icons/hicolor/$size/apps/$APP.png"
done
sed "s|@BIN@|$BIN|" "$HERE/data/$APP.desktop" > "$PREFIX/share/applications/$APP.desktop"
gtk-update-icon-cache -q -t "$PREFIX/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$PREFIX/share/applications" 2>/dev/null || true
echo "Готово / done. Запуск / run: $BIN  (или «Менеджер приложений» в меню / or “App Manager” in the menu)"
