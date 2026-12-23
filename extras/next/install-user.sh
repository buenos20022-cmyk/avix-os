#!/bin/sh
# Ставит AVIX NEXT в меню текущего пользователя. Пароль не нужен. Удалить: ./install-user.sh --remove (проекты останутся)
set -e
here=$(cd "$(dirname "$0")" && pwd)
share="${XDG_DATA_HOME:-$HOME/.local/share}"
app="$share/avix-next/app"
desktop="$share/applications/avix-next.desktop"
icons="$share/icons/hicolor"
if [ "$1" = "--remove" ]; then
    rm -rf "$app"
    rm -f "$desktop" "$icons"/*/apps/avix-next.png
else
    for tool in ffmpeg ffprobe python3; do
        command -v $tool >/dev/null || { echo "Нет $tool. Поставьте: sudo apt install ffmpeg python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-pil"; exit 1; }
    done
    python3 -c 'import cairo, gi, PIL; gi.require_version("Gtk", "3.0"); gi.require_foreign("cairo")' ||
        { echo "Поставьте: sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-pil"; exit 1; }
    rm -rf "$app.new"
    mkdir -p "$app.new/icons" "$(dirname "$desktop")"
    cp "$here"/overlay/usr/share/avix/next/*.py "$app.new/"
    cp "$here"/overlay/usr/share/avix/next/icons/*.png "$app.new/icons/"
    rm -rf "$app"
    mv "$app.new" "$app"
    for size in 16 24 32 48 64 128 256; do
        mkdir -p "$icons/${size}x$size/apps"
        cp "$here/overlay/usr/share/icons/hicolor/${size}x$size/apps/avix-next.png" "$icons/${size}x$size/apps/"
    done
    cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AVIX NEXT
Comment=Light video editor
Comment[ru]=Лёгкий видеоредактор: склейка, титры, переходы, музыка
Exec=/usr/bin/python3 "$app/app.py" %F
Icon=avix-next
Terminal=false
StartupNotify=true
StartupWMClass=avix-next
Categories=AudioVideo;Video;AudioVideoEditing;
Keywords=video;editor;montage;movie;видео;монтаж;редактор;фильм;ролик;титры;imovie;
EOF
fi
touch "$icons"  # чтобы меню и док заметили новую иконку
update-desktop-database "$share/applications" 2>/dev/null || true
