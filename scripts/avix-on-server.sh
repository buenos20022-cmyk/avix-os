#!/bin/bash
# Оболочка AVIX OS поверх готового сервера с Ubuntu 24.04: без ядра, загрузчика, установщика,
# драйверов и NetworkManager (сеть сервера не трогаем). Вход — только по RDP.
# Запуск от root из распакованной папки проекта: bash scripts/avix-on-server.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
. "$HERE/config/os.conf"
. /etc/os-release
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
[ "${VERSION_CODENAME:-}" = noble ] || { echo "нужна Ubuntu 24.04"; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1 LANG=C.UTF-8
log() { printf '\n==> %s  %s\n' "$(date -u +%T)" "$*"; }
APT=(apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold)

# новые службы (xrdp) не должны открыться наружу раньше, чем настроен облачный пароль
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT

log "Пакеты"
apt-get update -q
dpkg -s snapd >/dev/null 2>&1 && [ -z "$(ls /var/lib/snapd/snaps/*.snap 2>/dev/null)" ] && { systemctl stop snapd.socket snapd.service || true; apt-get purge -y snapd; }
install -m644 "$HERE/config/apt-preferences" /etc/apt/preferences.d/avix-no-snap
SKIP=' linux-generic linux-headers-generic linux-firmware intel-microcode amd64-microcode casper initramfs-tools
 plymouth plymouth-theme-spinner plymouth-label grub-efi-amd64 grub-efi-amd64-bin grub-pc-bin efibootmgr os-prober
 network-manager network-manager-gnome wpasupplicant wireless-regdb iw dkms bcmwl-kernel-source mbpfan thermald
 bluez blueman lightdm lightdm-gtk-greeter calamares cryptsetup cryptsetup-initramfs gparted
 virtualbox-guest-utils virtualbox-guest-x11 '
PK=()
for p in $(grep -v '^\s*#' "$HERE/config/packages.list"); do
    grep -qw -- "$p" <<<"$(tr -s ' \n' '\n' <<<"$SKIP" | grep -xF -- "$p" || true)" || PK+=("$p")
done
"${APT[@]}" "${PK[@]}" python3-pip
"${APT[@]}" $(grep -v '^\s*#' "$HERE/config/packages-optional.list") || true

log "Dock, анимации, RDP"
for c in picom plank xfdesktop thunar xrdp camera chromium avix-keys video-compressor gallery next multidisk; do
    [ -d "$HERE/extras/$c/overlay" ] && tar -C "$HERE/extras/$c/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
    if ls "$HERE/extras/$c"/*.deb >/dev/null 2>&1; then "${APT[@]}" --allow-change-held-packages "$HERE/extras/$c"/*.deb; fi
    bash "$HERE/extras/$c/install.sh"
done

log "Файлы AVIX"
tar -C "$HERE/overlay" -cf - --exclude=.DS_Store --exclude=./etc/casper.conf --exclude=./etc/calamares \
    --exclude=./etc/default/grub.d --exclude=./etc/grub.d --exclude=./etc/lightdm --exclude=./etc/modules-load.d \
    --exclude=./etc/systemd/system/mbpfan.service.d --exclude=./etc/X11/xorg.conf.d/30-avix-touchpad.conf \
    --exclude=./etc/xdg/autostart/avix-live-setup.desktop --exclude=./usr/local/bin/avix-live-setup \
    --exclude=./usr/share/applications/avix-installer.desktop --exclude=./usr/share/applications/avix-network.desktop \
    --exclude=./usr/share/plymouth . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -d /etc/X11/xorg.conf.d
install -D -m 644 "$HERE/config/packages.list" /usr/share/avix/base-packages   # состав AVIX: назначенный администратор его не удаляет

log "Настройка (нужные разделы chroot-configure.sh)"
CFG="$(mktemp)"
{ echo 'set -euo pipefail'
  awk '/^echo "--- /{k=($0 ~ /--- (язык|клавиатура|название|обои|права|меню|удалённый|магазин|значки|курсоры|браузер)/)} k' \
      "$HERE/scripts/chroot-configure.sh" | grep -vE '^systemctl (set-default|mask)|^# Живой режим'
} > "$CFG"
OS_NAME="$OS_NAME" OS_ID="$OS_ID" OS_VERSION="$OS_VERSION" DEFAULT_TIMEZONE="$DEFAULT_TIMEZONE" bash "$CFG"
rm -f "$CFG"
echo 'preserve_hostname: true' > /etc/cloud/cloud.cfg.d/90-avix-hostname.cfg
hostnamectl set-hostname "$OS_ID" || true

log "Google Chrome"
/usr/local/sbin/avix-install-chrome

log "Службы"
rm -f /usr/sbin/policy-rc.d
systemctl daemon-reload
sysctl -q --system || true
systemctl enable earlyoom fail2ban
systemctl restart earlyoom fail2ban
systemctl start systemd-zram-setup@zram0 || true
apt-get clean
log "ГОТОВО-AVIX"