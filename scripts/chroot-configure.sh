#!/bin/bash
# Выполняется ВНУТРИ chroot после установки пакетов и копирования overlay/.
set -euo pipefail
: "${OS_NAME:?}" "${OS_ID:?}" "${OS_VERSION:?}" "${LIVE_USER:?}" "${DEFAULT_TIMEZONE:?}"

echo "--- язык и время"
sed -i 's/^# *\(ru_RU.UTF-8\)/\1/; s/^# *\(en_US.UTF-8\)/\1/' /etc/locale.gen
locale-gen ru_RU.UTF-8 en_US.UTF-8
update-locale LANG=ru_RU.UTF-8 LANGUAGE=ru:en
ln -sf "/usr/share/zoneinfo/$DEFAULT_TIMEZONE" /etc/localtime
echo "$DEFAULT_TIMEZONE" > /etc/timezone

echo "--- клавиатура: английская и русская, переключение Alt+Shift (как в Windows) и Cmd+Пробел (как на macOS)"
cat > /etc/default/keyboard <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="us,ru"
XKBVARIANT=","
XKBOPTIONS="grp:alt_shift_toggle,grp:win_space_toggle"
BACKSPACE="guess"
EOF
cat > /etc/X11/xorg.conf.d/00-keyboard.conf <<'EOF'
Section "InputClass"
    Identifier "system-keyboard"
    MatchIsKeyboard "on"
    Option "XkbLayout" "us,ru"
    Option "XkbModel" "pc105"
    Option "XkbVariant" ","
    Option "XkbOptions" "grp:alt_shift_toggle,grp:win_space_toggle"
EndSection
EOF
debconf-set-selections <<'EOF'
keyboard-configuration keyboard-configuration/layoutcode string us,ru
keyboard-configuration keyboard-configuration/variantcode string ,
keyboard-configuration keyboard-configuration/optionscode string grp:alt_shift_toggle,grp:win_space_toggle
EOF

echo "--- название системы"
if ! dpkg-divert --list /usr/lib/os-release | grep -q avix; then
    dpkg-divert --local --rename --divert /usr/lib/os-release.ubuntu --add /usr/lib/os-release
fi
cat > /usr/lib/os-release <<EOF
PRETTY_NAME="$OS_NAME $OS_VERSION"
NAME="$OS_NAME"
VERSION="$OS_VERSION (на основе Ubuntu 24.04 LTS)"
VERSION_ID="24.04"
ID=ubuntu
ID_LIKE=debian
VERSION_CODENAME=noble
UBUNTU_CODENAME=noble
LOGO=avix-logo
EOF
ln -sf ../usr/lib/os-release /etc/os-release
cat > /etc/issue <<EOF
$OS_NAME $OS_VERSION \\n \\l

EOF
echo "$OS_NAME $OS_VERSION" > /etc/issue.net
# приветствие при входе в консоль и по SSH: без рекламы Ubuntu Pro и Landscape
sed -i "s/^DISTRIB_DESCRIPTION=.*/DISTRIB_DESCRIPTION=\"$OS_NAME $OS_VERSION\"/" /etc/lsb-release
chmod -x /etc/update-motd.d/10-help-text /etc/update-motd.d/50-motd-news \
         /etc/update-motd.d/91-contract-ua-esm-status 2>/dev/null || true
rm -f /etc/update-motd.d/50-landscape-sysinfo 2>/dev/null || true
sed -i 's/^ENABLED=1/ENABLED=0/' /etc/default/motd-news 2>/dev/null || true
echo "$OS_ID" > /etc/hostname
cat > /etc/hosts <<EOF
127.0.0.1 localhost
127.0.1.1 $OS_ID
::1 localhost ip6-localhost ip6-loopback
EOF

echo "--- обои рабочего стола: только свои, стандартные Xfce убираются"
WP=/usr/share/backgrounds/avix/avix-01.jpg
[ -f "$WP" ] || { echo "нет $WP (overlay не скопирован?)"; exit 1; }
# Стандартные обои Xfce удаляются и не возвращаются при обновлении xfdesktop4-data
cat > /etc/dpkg/dpkg.cfg.d/90-avix-no-xfce-backgrounds <<'EOF'
path-exclude=/usr/share/backgrounds/xfce/*
EOF
# Имя встроенных в xfdesktop обоев по умолчанию берём из самой программы
# (оно меняется от версии к версии); по этому пути кладём ссылку на свои обои,
# чтобы и без настроек xfconf (новый монитор, сброс настроек) были обои AVIX.
DEFS="$(grep -aoE '/usr/share/backgrounds/xfce/[A-Za-z0-9._-]+' /usr/bin/xfdesktop 2>/dev/null | sort -u || true)"
[ -n "$DEFS" ] || DEFS=/usr/share/backgrounds/xfce/xfce-shapes.svg
for d in $(dpkg-divert --list | awk '$4 ~ /^\/usr\/share\/backgrounds\/xfce\// {print $4}'); do
    rm -f "$d"; dpkg-divert --local --rename --remove "$d" >/dev/null 2>&1 || true
done
rm -rf /usr/share/backgrounds/xfce
mkdir -p /usr/share/backgrounds/xfce
for d in $DEFS; do ln -sf "$WP" "$d"; echo "  $d -> $WP"; done
# Обои для всех мониторов и рабочих столов новых пользователей. Имя монитора
# в xfconf зависит от видеовыхода, поэтому перечислены частые варианты.
X=/etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xfce4-desktop.xml
{
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<channel name="xfce4-desktop" version="1.0">'
    echo '  <property name="backdrop" type="empty">'
    echo '    <property name="screen0" type="empty">'
    for m in 0 1 Virtual-1 Virtual1 Virtual-2 eDP-1 eDP1 eDP LVDS-1 LVDS1 LVDS HDMI-1 HDMI1 HDMI-A-1 HDMI-0 \
             DP-1 DP1 DP-0 DP-2 VGA-1 VGA1 VGA-0 DVI-I-1 DVI-D-1 DVI-0 Default screen; do
        echo "      <property name=\"monitor$m\" type=\"empty\">"
        for w in 0 1 2 3; do
            echo "        <property name=\"workspace$w\" type=\"empty\">"
            echo '          <property name="color-style" type="int" value="0"/>'
            echo '          <property name="image-style" type="int" value="5"/>'
            echo "          <property name=\"last-image\" type=\"string\" value=\"$WP\"/>"
            echo '        </property>'
        done
        echo '      </property>'
    done
    echo '    </property>'
    echo '  </property>'
    # Значки «Домашняя папка», «Файловая система», «Корзина» и дисков не показываем:
    # они есть в доке. Файлы, сохранённые на рабочий стол, по-прежнему видны.
    echo '  <property name="desktop-icons" type="empty">'
    echo '    <property name="style" type="int" value="2"/>'
    echo '    <property name="icon-size" type="uint" value="40"/>'
    echo '    <property name="use-custom-font-size" type="bool" value="true"/>'
    echo '    <property name="font-size" type="double" value="8.5"/>'
    echo '    <property name="file-icons" type="empty">'
    for k in show-home show-filesystem show-trash show-removable; do
        echo "      <property name=\"$k\" type=\"bool\" value=\"false\"/>"
    done
    echo '    </property>'
    echo '  </property>'
    echo '</channel>'
} > "$X"

echo "--- заставка загрузки"
T=/usr/share/plymouth/themes
update-alternatives --install "$T/default.plymouth" default.plymouth "$T/avix/avix.plymouth" 200
update-alternatives --set default.plymouth "$T/avix/avix.plymouth"

echo "--- права на программы AVIX (файлы могли прийти без флага запуска)"
groupadd -rf avix-apps          # «назначенный администратор»: ставит и удаляет программы (avix-apt --apps)
chmod 755 /usr/local/bin/avix-* /usr/local/sbin/avix-* /usr/local/bin/xfdesktop-settings 2>/dev/null || true

echo "--- меню и «Настройки»: свои окна AVIX вместо дублей и английских ярлыков пакетов"
# xscreensaver-settings → «Заставка»; nm-connection-editor → «Сеть»;
# calamares → «Установить AVIX OS» (только в доке живого режима)
for f in xscreensaver-settings.desktop nm-connection-editor.desktop \
         calamares.desktop install-debian.desktop; do
    f=/usr/share/applications/$f
    if [ -f "$f" ] && ! grep -q '^NoDisplay=' "$f"; then
        sed -i '/^\[Desktop Entry\]/a NoDisplay=true' "$f"
    fi
done

echo "--- удалённый рабочий стол (xrdp): по умолчанию выключен, включается в «Настройки → Удалённый доступ»"
if [ -f /etc/xrdp/startwm.sh ]; then
    systemctl disable xrdp xrdp-sesman 2>/dev/null || true
    # после обычного пароля — облачный пароль, и только потом рабочий стол
    if ! grep -q avix-remote-gate /etc/xrdp/startwm.sh; then
        # сразу после первой строки: так и в xrdp 0.9, и в 0.10, где startwm.sh устроен иначе
        sed -i '1a # AVIX: второй пароль при удалённом входе; без него сеанс закрывается\n/usr/local/libexec/avix-remote-gate || exit 1' \
            /etc/xrdp/startwm.sh
        grep -q avix-remote-gate /etc/xrdp/startwm.sh || { echo "не удалось вставить проверку облачного пароля в startwm.sh"; exit 1; }
    fi
    # пустой пароль по RDP не принимается (в отличие от входа за компьютером: nullok)
    sed -i 's/^@include common-auth$/auth\t[success=1 default=ignore]\tpam_unix.so\nauth\trequisite\tpam_deny.so\nauth\trequired\tpam_permit.so/' \
        /etc/pam.d/xrdp-sesman
    # раскладки при входе по RDP — как в системе (us,ru; Alt+Shift, Win+Пробел). Иначе xrdp ставит
    # одну раскладку по языку клиента (с русского Mac — только ru), и переключать нечего.
    K=/etc/xrdp/xrdp_keyboard.ini
    if [ -f "$K" ]; then
        sed -i 's/^rdp_layout_us=us$/rdp_layout_us=us,ru/; s/^rdp_layout_ru=ru$/rdp_layout_ru=us,ru/' "$K"
        grep -q '^\[rdp_keyboard_avix\]' "$K" || printf '\n; AVIX: клавиатура ПК и Mac (тип 4, подтип 0: Windows App, mstsc)\n[rdp_keyboard_avix]\nkeyboard_type=4\nkeyboard_subtype=0\nrdp_layouts=default_rdp_layouts\nlayouts_map=default_layouts_map\noptions=grp:alt_shift_toggle,grp:win_space_toggle\n' >> "$K"
    fi
    # сочетания и для Mac (тип 4, подтип 3) и для всех прочих: xrdp иначе пишет options [] (проверено 18.12.2026)
    [ -f "$K" ] && sed -i '/^layouts_map=default_layouts_map$/{n;/^options=/!i options=grp:alt_shift_toggle,grp:win_space_toggle
}; /^layouts_map=rdp_layouts_map_mac$/{n;/^options=/!i options=grp:alt_shift_toggle,grp:win_space_toggle
}' "$K"
    # IBus: настройки AVIX (90_avix-ibus.gschema.override) вступают в силу после компиляции схем
    glib-compile-schemas /usr/share/glib-2.0/schemas/ 2>/dev/null || true
    # при переподключении xrdp сбрасывает сочетания переключения раскладки — возвращаем их
    install -m 755 /usr/local/libexec/avix-xrdp-reconnect /etc/xrdp/reconnectwm.sh
    chmod 755 /usr/local/libexec/avix-remote-gate /usr/local/libexec/avix-pw-xrdp
    install -d -m 755 /var/lib/avix/remote
    # fail2ban не запустится, если журнала xrdp ещё нет
    touch /var/log/xrdp-sesman.log; chmod 640 /var/log/xrdp-sesman.log
    systemctl enable fail2ban 2>/dev/null || true
    # закрытые ключи в образ не кладём: avix-remote-access создаст свои при первом включении RDP
    rm -f /etc/xrdp/rsakeys.ini /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem /etc/avix/rdp-keys
fi

echo "--- магазин приложений: Flathub (Telegram, Discord, OBS и др.), без snap"
if command -v flatpak >/dev/null; then
    flatpak remote-add --if-not-exists --system flathub https://dl.flathub.org/repo/flathub.flatpakrepo \
        || echo "Flathub не подключён (нет сети при сборке) — подключится вручную"
fi

echo "--- значки: тема AVIX, мелкие размеры заранее в PNG (быстрее на слабом железе)"
A=/usr/share/icons/AVIX
# значки Gemini (решение владельца 16.12.2026): прежние плитки с теми же именами убрать ДО отрисовки SVG
sh /usr/lib/avix/avix-icon-aliases "$A"
# У документов (PDF, книги, LibreOffice) виден значок типа файла, а не страница: на 24 точках она — пустой прямоугольник
# (владелец, 21.12.2026). Миниатюры фото и видео остаются.
T=/etc/xdg/tumbler/tumbler.rc
if [ -f "$T" ]; then
    sed -i -E '/^\[(Poppler|Odf|Epub)Thumbnailer\]/,/^Disabled=/ s/^Disabled=false/Disabled=true/' "$T"
fi
E=/usr/share/thumbnailers/evince.thumbnailer
dpkg-divert --local --rename --divert "$E.avix-off" --add "$E"
if command -v rsvg-convert >/dev/null; then
    for ctx in apps categories places; do
        for s in 16 24 32 48; do
            mkdir -p "$A/${s}x${s}/$ctx"
            for f in "$A/scalable/$ctx"/*.svg; do
                rsvg-convert -w "$s" -h "$s" -o "$A/${s}x${s}/$ctx/$(basename "${f%.svg}").png" "$f" \
                    || echo "ВНИМАНИЕ: не удалось отрисовать $f"
            done
        done
    done
else
    echo "ВНИМАНИЕ: нет rsvg-convert, иконки AVIX останутся только в SVG"
fi
gtk-update-icon-cache -q -f "$A" || true
# Из Papirus нужны только светлый и тёмный варианты; остальные не ставим и при обновлениях
cat > /etc/dpkg/dpkg.cfg.d/90-avix-papirus <<'EOF'
path-exclude=/usr/share/icons/ePapirus/*
path-exclude=/usr/share/icons/ePapirus-Dark/*
path-exclude=/usr/share/icons/Papirus-Light/*
EOF
rm -rf /usr/share/icons/ePapirus /usr/share/icons/ePapirus-Dark /usr/share/icons/Papirus-Light
for t in hicolor Papirus Papirus-Dark AVIX; do
    [ -d "/usr/share/icons/$t" ] && gtk-update-icon-cache -f "/usr/share/icons/$t" || true
done

echo "--- курсоры Breeze по умолчанию (и для программ вне Xfce)"
BC=/usr/share/icons/breeze_cursors/cursor.theme
if update-alternatives --list x-cursor-theme 2>/dev/null | grep -qx "$BC"; then
    update-alternatives --set x-cursor-theme "$BC"
elif [ -d /usr/share/icons/breeze_cursors ]; then
    mkdir -p /usr/share/icons/default
    printf '[Icon Theme]\nInherits=breeze_cursors\n' > /usr/share/icons/default/index.theme
fi

echo "--- службы"
systemctl enable NetworkManager lightdm mbpfan unattended-upgrades earlyoom || true

echo "--- браузер по умолчанию: Google Chrome (avix-chrome поставит его, если ещё нет)"
update-alternatives --install /usr/bin/x-www-browser x-www-browser /usr/local/bin/avix-chrome 250
update-alternatives --set x-www-browser /usr/local/bin/avix-chrome
update-desktop-database -q /usr/share/applications || true
systemctl set-default graphical.target
# Живой режим и установщик не должны ждать сеть при загрузке
systemctl mask systemd-networkd-wait-online.service || true

# Лишний автозапуск: второй xscreensaver (из xfce4-session; наш — avix-xscreensaver) и демо-агент geoclue.
# Hidden=true в самом файле: это conffile, dpkg сохраняет правку при обновлениях.
for f in xscreensaver.desktop geoclue-demo-agent.desktop; do
    [ -f "/etc/xdg/autostart/$f" ] && ! grep -q '^Hidden=true' "/etc/xdg/autostart/$f" && \
        sed -i '/^\[Desktop Entry\]/a Hidden=true' "/etc/xdg/autostart/$f"
done
# Сетевые диски iSCSI и сбор статистики sysstat обычному компьютеру не нужны
systemctl disable open-iscsi.service iscsid.socket iscsid.service sysstat.service 2>/dev/null || true

echo "--- драйвер Wi-Fi Broadcom"
for k in /lib/modules/*; do
    kv="$(basename "$k")"
    if ! find "$k" -name 'wl.ko*' | grep -q .; then
        dkms autoinstall -k "$kv" || echo "ВНИМАНИЕ: драйвер wl не собрался для $kv"
    fi
done

echo "--- initramfs"
update-initramfs -d -k all 2>/dev/null || true
update-initramfs -c -k all

echo "--- уборка"
rm -f /usr/sbin/policy-rc.d /etc/apt/apt.conf.d/90avix-build-norecommends
apt-get clean
rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /tmp/* /var/tmp/*
rm -f /var/lib/dbus/machine-id
: > /etc/machine-id
find /var/log -type f -exec truncate -s 0 {} +
rm -f /root/.bash_history
echo "--- готово"

# AVIX: терминал по умолчанию — kitty (Ctrl+C копирует при выделении, Ctrl+V вставляет)
update-alternatives --set x-terminal-emulator /usr/bin/kitty || true
