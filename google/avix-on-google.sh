#!/bin/bash
# Полная оболочка AVIX на сервере Google (Ubuntu 24.04), где уже живут копии и VPN.
# Не трогаем: ядро, загрузчик, сеть, SSH, имя, часовой пояс (UTC: по нему таймеры копий), chrony, snap google-cloud-cli.
set -euo pipefail
A="$(cd "$(dirname "$0")/.." && pwd)"
. "$A/config/os.conf"; . /etc/os-release
[ "$(id -u)" = 0 ] && [ "$VERSION_CODENAME" = noble ]
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1 LANG=C.UTF-8
log() { printf '\n==> %s  %s\n' "$(date -u +%T)" "$*"; }
APT=(apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold)
put() { tar -C "$1" -cf - "${@:2}" . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -; }
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT

log "Снимок прежнего состояния"
B=/root/avix-before; mkdir -p $B
[ -e $B/etc.tar.gz ] || { tar -C / -czf $B/etc.tar.gz etc; chmod 600 $B/etc.tar.gz; dpkg --get-selections > $B/packages.txt; apt-mark showmanual > $B/manual.txt; }

log "Защита VPN и SSH от нехватки памяти"
for s in xray ssh; do
    install -d "/etc/systemd/system/$s.service.d"
    printf '[Service]\n# AVIX: при нехватке памяти первым закрывается рабочий стол, а не эта служба\nOOMScoreAdjust=-900\n' > "/etc/systemd/system/$s.service.d/50-avix-oom.conf"
    p=$(systemctl show "$s" -p MainPID --value); [ "$p" = 0 ] || echo -900 > "/proc/$p/oom_score_adj"
done
systemctl daemon-reload

log "Пакеты"
apt-get update -q
SKIP=' linux-generic linux-headers-generic linux-firmware intel-microcode amd64-microcode casper initramfs-tools
 plymouth plymouth-theme-spinner plymouth-label grub-efi-amd64 grub-efi-amd64-bin grub-pc-bin efibootmgr
 network-manager network-manager-gnome wpasupplicant wireless-regdb iw dkms bcmwl-kernel-source mbpfan thermald
 bluez blueman lightdm lightdm-gtk-greeter calamares cryptsetup cryptsetup-initramfs gparted
 virtualbox-guest-utils virtualbox-guest-x11 qemu-guest-agent spice-vdagent systemd-zram-generator systemd-timesyncd '
PK=()
for p in $(grep -hv '^\s*#' "$A/config/packages.list"); do
    tr -s ' \n' '\n' <<<"$SKIP" | grep -qxF -- "$p" || PK+=("$p")
done
# ничего серверного не должно удалиться
R="$(apt-get install -s --no-install-recommends "${PK[@]}" python3-pip | grep '^Remv' || true)"
[ -z "$R" ] || { echo "установка хочет удалить пакеты: $R"; exit 1; }
"${APT[@]}" "${PK[@]}" python3-pip
"${APT[@]}" $(grep -hv '^\s*#' "$A/config/packages-optional.list") || true
apt-get update -q

log "Dock, анимации, RDP"
for c in picom plank thunar xrdp; do
    [ -d "$A/extras/$c/overlay" ] && put "$A/extras/$c/overlay"
    if ls "$A/extras/$c"/*.deb >/dev/null 2>&1; then "${APT[@]}" --allow-change-held-packages "$A/extras/$c"/*.deb; fi
    bash "$A/extras/$c/install.sh"
done
log "Камера RDP"
if "${APT[@]}" "linux-headers-$(uname -r)" && bash "$A/extras/camera/install.sh"; then put "$A/extras/camera/overlay"
else echo "КАМЕРА-НЕ-ВСТАЛА"; dpkg --purge v4l2loopback-dkms || true; fi

log "Файлы AVIX"
put "$A/overlay" --exclude=.DS_Store --exclude=./etc/casper.conf --exclude=./etc/calamares \
    --exclude=./etc/default/grub.d --exclude=./etc/lightdm --exclude=./etc/modules-load.d \
    --exclude=./etc/systemd/system/mbpfan.service.d --exclude=./etc/X11/xorg.conf.d/30-avix-touchpad.conf \
    --exclude=./etc/xdg/autostart/avix-live-setup.desktop --exclude=./usr/local/bin/avix-live-setup \
    --exclude=./usr/share/applications/avix-installer.desktop --exclude=./usr/share/applications/avix-network.desktop \
    --exclude=./etc/sysctl.d/90-avix-memory.conf --exclude=./etc/systemd/zram-generator.conf \
    --exclude=./usr/share/plymouth
install -d /etc/X11/xorg.conf.d

log "Настройка"
locale-gen ru_RU.UTF-8 en_US.UTF-8 >/dev/null
printf '# AVIX: русский в графическом сеансе (язык системы сервера не меняется)\nexport LANG=ru_RU.UTF-8 LANGUAGE=ru:en\n' > /etc/X11/Xsession.d/05avix-locale
CFG="$(mktemp)"
{ echo 'set -euo pipefail'
  awk '/^echo "--- /{k=($0 ~ /--- (клавиатура|обои|права|меню|удалённый|магазин|значки|курсоры)/)} k' "$A/scripts/chroot-configure.sh"
} > "$CFG"
OS_NAME="$OS_NAME" OS_ID="$OS_ID" OS_VERSION="$OS_VERSION" bash "$CFG"; rm -f "$CFG"
for f in xscreensaver.desktop geoclue-demo-agent.desktop; do
    f=/etc/xdg/autostart/$f; [ -f "$f" ] && ! grep -q '^Hidden=true' "$f" && sed -i '/^\[Desktop Entry\]/a Hidden=true' "$f"
done || true
update-alternatives --set x-terminal-emulator /usr/bin/kitty || true
for H in /home/administrator; do
    for f in .xscreensaver .config/Thunar/uca.xml; do
        [ -f "/etc/skel/$f" ] && [ ! -e "$H/$f" ] && install -D -m644 "/etc/skel/$f" "$H/$f"
    done; chown -R administrator: $H/.config $H/.xscreensaver
done

log "Окна по дальней сети: без анимации открытия (как arm64/remote-tune.sh)"
python3 -I - <<'PY'
import re
p="/etc/xdg/picom.conf"; s=open(p,encoding="utf-8").read()
new='''animations = (
  { triggers = [ "hide" ]; preset = "fly-out"; direction = "down"; duration = 0.28; },
  { triggers = [ "show" ]; preset = "fly-in"; direction = "up"; duration = 0.25; }
);'''
s,n=re.subn(r"(?ms)^animations = \(\n.*?^\);",lambda m:new,s); assert n==1
open(p,"w",encoding="utf-8").write(s)
PY

log "Память, медленный диск и сеть"
[ -e /swapfile ] || { fallocate -l 5G /swapfile; chmod 600 /swapfile; mkswap /swapfile; swapon /swapfile; }
grep -q ^/swapfile /etc/fstab || echo "/swapfile none swap sw 0 0" >> /etc/fstab
echo "vm.swappiness = 60" > /etc/sysctl.d/70-swapfile.conf
printf 'net.core.default_qdisc = fq\nnet.ipv4.tcp_congestion_control = bbr\n' > /etc/sysctl.d/61-avix-bbr.conf
printf 'w /sys/module/zswap/parameters/%s - - - - %s\n' compressor lz4 max_pool_percent 25 enabled 1 > /etc/tmpfiles.d/avix-zswap.conf
echo lz4 > /etc/modules-load.d/avix-zswap.conf; modprobe lz4; systemd-tmpfiles --create /etc/tmpfiles.d/avix-zswap.conf
# без этого при запуске Chrome диск занят на 90+ % и VPN не отвечал по 8 с
systemctl set-property system.slice MemoryMin=120M
for x in xray.service:60M ssh.service:20M; do systemctl set-property "${x%:*}" "MemoryMin=${x#*:}"; done

log "Вход только изнутри сервера"
sed -i '0,/^port=3389$/s||port=tcp://127.0.0.1:3389|' /etc/xrdp/xrdp.ini
[ "$(grep -m1 '^port=' /etc/xrdp/xrdp.ini)" = 'port=tcp://127.0.0.1:3389' ]

log "earlyoom: первым закрывается браузер, VPN и копии не трогать"
echo 'EARLYOOM_ARGS="-r 3600 -m 4 -s 8 --prefer ^(chrome|QtWebEngineProc)$ --avoid ^(xray|sshd|rsync|rrsync|systemd|Xorg|xfwm4|google_.*)$"' > /etc/default/earlyoom

log "Google Chrome"
/usr/local/sbin/avix-install-chrome
update-alternatives --install /usr/bin/x-www-browser x-www-browser /usr/local/bin/avix-chrome 250
update-alternatives --set x-www-browser /usr/local/bin/avix-chrome

log "Службы"
rm -f /usr/sbin/policy-rc.d
systemctl daemon-reload; sysctl -q --system || true
systemctl enable earlyoom fail2ban; systemctl restart earlyoom fail2ban
apt-get clean
log "ГОТОВО-AVIX"
