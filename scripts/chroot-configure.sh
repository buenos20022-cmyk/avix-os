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

echo "--- клавиатура: английская и русская, переключение Cmd+Пробел как на macOS"
cat > /etc/default/keyboard <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="us,ru"
XKBVARIANT=","
XKBOPTIONS="grp:win_space_toggle"
BACKSPACE="guess"
EOF
cat > /etc/X11/xorg.conf.d/00-keyboard.conf <<'EOF'
Section "InputClass"
    Identifier "system-keyboard"
    MatchIsKeyboard "on"
    Option "XkbLayout" "us,ru"
    Option "XkbModel" "pc105"
    Option "XkbVariant" ","
    Option "XkbOptions" "grp:win_space_toggle"
EndSection
EOF
debconf-set-selections <<'EOF'
keyboard-configuration keyboard-configuration/layoutcode string us,ru
keyboard-configuration keyboard-configuration/variantcode string ,
keyboard-configuration keyboard-configuration/optionscode string grp:win_space_toggle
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

echo "--- обои рабочего стола по умолчанию"
DEF=/usr/share/backgrounds/xfce/xfce-shapes.svg
if ! dpkg-divert --list "$DEF" | grep -q avix; then
    dpkg-divert --local --rename --divert "$DEF.xfce" --add "$DEF"
fi
ln -sf /usr/share/backgrounds/avix/avix-light.png "$DEF"

echo "--- заставка загрузки"
T=/usr/share/plymouth/themes
update-alternatives --install "$T/default.plymouth" default.plymouth "$T/avix/avix.plymouth" 200
update-alternatives --set default.plymouth "$T/avix/avix.plymouth"

echo "--- значки"
gtk-update-icon-cache -f /usr/share/icons/hicolor || true

echo "--- службы"
systemctl enable NetworkManager lightdm mbpfan unattended-upgrades earlyoom avix-browser-update.timer || true

echo "--- браузер по умолчанию: AVIX Браузер"
update-alternatives --install /usr/bin/x-www-browser x-www-browser /usr/local/bin/avix-browser 250
update-alternatives --set x-www-browser /usr/local/bin/avix-browser
update-desktop-database -q /usr/share/applications || true
systemctl set-default graphical.target
# Живой режим и установщик не должны ждать сеть при загрузке
systemctl mask systemd-networkd-wait-online.service || true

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
