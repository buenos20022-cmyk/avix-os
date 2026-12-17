#!/bin/sh
# AVIX Widgets — установка / install.
#   ./install.sh            — для себя, без пароля (~/.local)       / for the current user, no root
#   sudo ./install.sh --system — для всех пользователей (/usr/local) / system-wide
#   ./install.sh --uninstall  (или sudo ./install.sh --system --uninstall)
set -e
APP=avix-widgets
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
    PREFIX=/usr/local; AUTOSTART=/etc/xdg/autostart
else
    PREFIX="$HOME/.local"
    AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
fi
SHARE="$PREFIX/share/$APP"; BIN="$PREFIX/bin/$APP"

if [ $REMOVE = 1 ]; then
    rm -rf "$SHARE"
    rm -f "$BIN" "$PREFIX/share/applications/$APP.desktop" "$AUTOSTART/$APP.desktop"
    find "$PREFIX/share/icons/hicolor" -name "$APP.png" -delete 2>/dev/null || true
    pkill -f "$SHARE/avix_widgets.py" 2>/dev/null || true
    echo "Удалено / removed. Настройки остались / settings kept: ~/.config/avix/widgets.json"
    exit 0
fi

# зависимости / dependencies
if ! python3 -c 'import gi, cairo; gi.require_version("Gtk", "3.0"); gi.require_version("PangoCairo", "1.0"); from gi.repository import Gtk, PangoCairo' 2>/dev/null; then
    echo "Нужны / required: Python 3, GTK 3 (PyGObject), pycairo."
    echo "  Ubuntu, Debian, Mint:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-xlib fonts-noto-color-emoji"
    echo "  Fedora:                sudo dnf install python3-gobject python3-cairo gtk3 python3-xlib google-noto-emoji-color-fonts"
    echo "  Arch:                  sudo pacman -S python-gobject python-cairo gtk3 python-xlib noto-fonts-emoji"
    exit 1
fi
python3 -c 'import Xlib' 2>/dev/null || echo "Совет / hint: python3-xlib (python-xlib) — для умной расстановки значков и индикатора вставки."
[ "${XDG_SESSION_TYPE:-x11}" = "wayland" ] && echo "Внимание / note: виджеты рассчитаны на сеанс X11 (Xfce, MATE, Cinnamon); в Wayland окна могут вести себя иначе."

mkdir -p "$SHARE" "$PREFIX/bin" "$PREFIX/share/applications" "$AUTOSTART"
cp "$HERE"/src/*.py "$SHARE/"
[ -d "$HERE/smiles" ] && { rm -rf "$SHARE/smiles"; cp -r "$HERE/smiles" "$SHARE/smiles"; }
cat > "$BIN" <<EOF
#!/bin/sh
# AVIX Widgets. --settings — окно настроек / settings window, --menu — меню виджетов / widget menu
if [ "\${1:-}" = "--login" ]; then sleep 3; shift; fi
exec python3 -I "$SHARE/avix_widgets.py" "\$@"
EOF
chmod 755 "$BIN"
for f in "$HERE"/icons/*/$APP.png; do
    size=$(basename "$(dirname "$f")")
    mkdir -p "$PREFIX/share/icons/hicolor/$size/apps"
    cp "$f" "$PREFIX/share/icons/hicolor/$size/apps/$APP.png"
done
sed "s|@BIN@|$BIN|" "$HERE/data/$APP.desktop" > "$PREFIX/share/applications/$APP.desktop"
sed "s|@BIN@|$BIN|" "$HERE/data/$APP-autostart.desktop" > "$AUTOSTART/$APP.desktop"
gtk-update-icon-cache -q -t "$PREFIX/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$PREFIX/share/applications" 2>/dev/null || true
echo "Готово / done. Запуск / run: $BIN --settings   (виджеты стартуют сами при входе / widgets start at login)"
