#!/bin/bash
# Оболочка AVIX OS внутри контейнера (systemd-nspawn) на сервере ARM (arm64, Ubuntu 24.04). Отдельная версия:
# сборки для x86 (scripts/avix-on-server.sh, jammy/) не меняются. Наши программы — из arm64/out (arm64/build-arm64.sh).
# Контейнер — своя система: язык, имя, меню AVIX ставятся как в обычной установке. Не ставятся: ядро, загрузчик,
# сеть, драйверы, zram, earlyoom (память ограничивает сам контейнер), fail2ban (сеть общая с сервером, своих правил
# брандмауэра у контейнера нет; вход защищён пределом iptables на сервере), камера (нужен модуль ядра), Chrome (нет под ARM).
# Первый вход: administrator без пароля; в поле пароля RDP — код Google Authenticator, затем окно «Создайте пароль».
# Запуск от root внутри контейнера из распакованной папки проекта: bash arm64/avix-in-container.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; A="$(cd "$HERE/.." && pwd)"; OUT="$HERE/out"
. "$A/config/os.conf"
. /etc/os-release
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
[ "${VERSION_CODENAME:-}" = noble ] || { echo "нужна Ubuntu 24.04"; exit 1; }
[ "$(dpkg --print-architecture)" = arm64 ] || { echo "нужна arm64"; exit 1; }
[ -s /etc/avix/key-token ] || { echo "нет /etc/avix/key-token (клиент службы ключа)"; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1 LANG=C.UTF-8
log() { printf '\n==> %s  %s\n' "$(date -u +%T)" "$*"; }
APT=(apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold)
RDP_PORT=3391

printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT

log "Пакеты"
# в образе Docker ubuntu убраны man, документация и часть файлов — для обычной системы возвращаем
rm -f /etc/dpkg/dpkg.cfg.d/excludes /etc/apt/apt.conf.d/docker-clean
# и настройки apt образа Docker: без переводов описаний (Languages none), без автообновлений (Periodic 0),
# сжатые списки, AutoRemove — на рабочем столе всё это мешает (18.12.2026)
rm -f /etc/apt/apt.conf.d/docker-*
apt-get update -q
install -m644 "$A/config/apt-preferences" /etc/apt/preferences.d/avix-no-snap
SKIP=' linux-generic linux-headers-generic linux-firmware intel-microcode amd64-microcode casper initramfs-tools
 plymouth plymouth-theme-spinner plymouth-label grub-efi-amd64 grub-efi-amd64-bin grub-pc-bin efibootmgr
 network-manager network-manager-gnome wpasupplicant wireless-regdb iw dkms bcmwl-kernel-source mbpfan thermald
 bluez blueman lightdm lightdm-gtk-greeter calamares cryptsetup cryptsetup-initramfs gparted
 virtualbox-guest-utils virtualbox-guest-x11 qemu-guest-agent spice-vdagent systemd-zram-generator
 earlyoom fail2ban v4l2loopback-dkms '
PK=()
for p in $(grep -hv '^\s*#' "$A/config/packages.list"); do
    tr -s ' \n' '\n' <<<"$SKIP" | grep -qxF -- "$p" || PK+=("$p")
done
"${APT[@]}" "${PK[@]}" python3-pip curl file
for p in $(grep -hv '^\s*#' "$A/config/packages-optional.list"); do "${APT[@]}" "$p" || echo "необязательный пакет $p не встал"; done
# Менеджер приложений: значки и названия программ Ubuntu — из каталога AppStream. В 24.04 значки каталога
# выключены, включает их apt-config-icons (60icons); без них поиск Ubuntu пуст, программы без значков (18.12.2026).
"${APT[@]}" appstream apt-config-icons
apt-get update -q
[ -n "$(ls /var/lib/swcatalog/yaml 2>/dev/null)" ] || { echo "нет каталога AppStream (yaml)"; exit 1; }
[ -n "$(ls /var/lib/swcatalog/icons 2>/dev/null)" ] || { echo "нет значков AppStream"; exit 1; }

log "xrdp 0.10.7 (свой, собран под arm64)"
X="$(mktemp -d)"; cp -a "$A/extras/xrdp/." "$X/"; rm -f "$X"/*.tar.xz
cp "$OUT/xrdp/xrdp-0.10.7-avix-arm64.tar.xz" "$X/xrdp-0.10.7-avix.tar.xz"
sed -i "s/^SHA256=.*/SHA256=$(sha256sum "$X/xrdp-0.10.7-avix.tar.xz" | cut -d' ' -f1)/; s/x86_64-linux-gnu/aarch64-linux-gnu/g" "$X/install.sh"
bash "$X/install.sh"; rm -rf "$X"

log "picom v13, Plank, Thunar"
[ -d "$A/extras/picom/overlay" ] && tar -C "$A/extras/picom/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -m 755 "$OUT/picom/usr/bin/picom" /usr/local/bin/picom
sed "s/^echo \"[0-9a-f]\{64\}  /echo \"$(sha256sum /usr/local/bin/picom | cut -d' ' -f1)  /" "$A/extras/picom/install.sh" | bash
"${APT[@]}" --allow-change-held-packages "$OUT"/plank/*.deb
bash "$A/extras/plank/install.sh"
"${APT[@]}" --allow-change-held-packages "$OUT"/xfdesktop/*.deb
bash "$A/extras/xfdesktop/install.sh"
tar -C "$A/extras/thunar/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -m 644 "$OUT/thunar/thunar-avix.so" /usr/lib/avix/thunar-avix.so
"${APT[@]}" --allow-change-held-packages "$OUT"/thunar/*.deb
bash "$A/extras/thunar/install.sh"
for f in /usr/local/bin/picom /usr/lib/avix/thunar-avix.so; do ! ldd "$f" | grep 'not found'; file -b "$f" | grep -q aarch64; done

log "Галерея"
bash "$A/extras/gallery/install.sh"

log "AVIX NEXT"
bash "$A/extras/next/install.sh"

log "Мультидиск"
bash "$A/extras/multidisk/install.sh"

log "Файлы AVIX"
tar -C "$A/overlay" -cf - --exclude=.DS_Store --exclude=./etc/casper.conf --exclude=./etc/calamares \
    --exclude=./etc/default/grub.d --exclude=./etc/lightdm --exclude=./etc/modules-load.d \
    --exclude=./etc/systemd/system/mbpfan.service.d --exclude=./etc/X11/xorg.conf.d/30-avix-touchpad.conf \
    --exclude=./etc/xdg/autostart/avix-live-setup.desktop --exclude=./usr/local/bin/avix-live-setup \
    --exclude=./usr/share/applications/avix-installer.desktop --exclude=./usr/share/applications/avix-network.desktop \
    --exclude=./etc/opt/chrome --exclude=./etc/chromium --exclude=./usr/local/sbin/avix-install-chrome \
    --exclude=./usr/share/applications/avix-chrome.desktop --exclude=./usr/share/applications/avix-install-chrome.desktop \
    --exclude=./usr/local/bin/avix-chrome \
    --exclude=./etc/sysctl.d/90-avix-memory.conf --exclude=./etc/systemd/zram-generator.conf \
    --exclude=./usr/share/plymouth . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -d /etc/X11/xorg.conf.d
install -D -m 644 "$A/config/packages.list" /usr/share/avix/base-packages   # состав AVIX: назначенный администратор его не удаляет

log "Настройка (разделы chroot-configure.sh)"
CFG="$(mktemp)"
{ echo 'set -euo pipefail'
  awk '/^echo "--- /{k=($0 ~ /--- (язык|клавиатура|название|обои|права|меню|удалённый|магазин|значки|курсоры)/)} k' \
      "$A/scripts/chroot-configure.sh" | grep -vE '^systemctl (set-default|mask)|^# Живой режим|fail2ban'
} > "$CFG"
OS_NAME="$OS_NAME" OS_ID="$OS_ID" OS_VERSION="$OS_VERSION" DEFAULT_TIMEZONE="$DEFAULT_TIMEZONE" bash "$CFG"
rm -f "$CFG"

log "Браузер: Chromium (deb, без песочницы); без Flatpak"
bash "$HERE/browser-chromium.sh"
bash "$A/extras/avix-keys/install.sh"
# Программы Flathub в контейнере не запускаются (песочнице bwrap нужны пространства имён, на сервере запрещены).
# Владелец: «Нам нужны реальные приложения» — только пакеты deb; Flatpak убираем, чтобы не предлагал нерабочее.
apt-get purge -y -q flatpak; rm -rf /var/lib/flatpak

log "python-xlib для наблюдателя дока"
python3 -I -c 'import Xlib.ext.res, Xlib.ext.xinput'

log "Администратор и первый вход по коду ключа"
getent passwd administrator >/dev/null || useradd -m -s /bin/bash -c "Администратор" administrator
for g in sudo adm lpadmin; do getent group $g >/dev/null && usermod -aG $g administrator; done
usermod -L administrator
install -d -m 755 /var/lib/avix
F="$HERE/first-login"
install -m 755 "$F/avix-first-login-gate" /usr/local/libexec/avix-first-login-gate
install -m 755 "$F/avix-first-password-set" /usr/local/sbin/avix-first-password-set
install -m 755 "$F/avix-first-password" /usr/local/bin/avix-first-password
install -m 644 "$F/avix-first-password.desktop" /etc/xdg/autostart/avix-first-password.desktop
install -m 440 "$F/sudoers" /etc/sudoers.d/avix-first-login
visudo -cf /etc/sudoers.d/avix-first-login
chown root:root /etc/avix/key-token; chmod 600 /etc/avix/key-token
# код ключа — до обычного пароля; при успехе пропускаются pam_unix и pam_deny
P=/etc/pam.d/xrdp-sesman
grep -q avix-first-login-gate $P || sed -i '0,/^auth\t\[success=1 default=ignore\]\tpam_unix.so$/s||auth\t[success=2 default=ignore]\tpam_exec.so quiet type=auth expose_authtok /usr/local/libexec/avix-first-login-gate\n&|' $P
grep -q 'success=2.*avix-first-login-gate' $P || { echo "не удалось вставить проверку кода в $P"; exit 1; }
[ -n "$(getent shadow administrator | cut -d: -f2 | grep -v '^!')" ] || touch /var/lib/avix/first-login

log "RDP на порту $RDP_PORT, облачный пароль выключен"
# только в [Globals]: у сеанса [Xorg] своя строка port=-1 (связь с сеансом через sesman), её не трогать
sed -i "0,/^port=.*/s||port=tcp://:$RDP_PORT|" /etc/xrdp/xrdp.ini
grep -q "^port=tcp://:$RDP_PORT$" /etc/xrdp/xrdp.ini
[ "$(sed -n '/^\[Xorg\]/,/^\[/p' /etc/xrdp/xrdp.ini | grep -c '^port=-1$')" = 1 ] || { echo "в [Xorg] нет port=-1"; exit 1; }
# sesman слушает только внутри (общая сеть с сервером)
grep -q '^ListenAddress=127.0.0.1$' /etc/xrdp/sesman.ini || sed -i 's/^ListenAddress=.*/ListenAddress=127.0.0.1/' /etc/xrdp/sesman.ini
install -d -m 755 /var/lib/avix/remote
echo off > /var/lib/avix/remote/administrator; chown root:administrator /var/lib/avix/remote/administrator; chmod 640 /var/lib/avix/remote/administrator

log "Claude Code для administrator (владелец: «Я тебя приглашаю в AVIX»)"
# официальный установщик: ставит в домашнюю папку пользователя (~/.local/bin/claude), сверяет контрольную сумму.
# Вход в аккаунт Claude — сам владелец при первом запуске. Ярлык в меню «Разработка».
runuser -u administrator -- env HOME=/home/administrator bash -c '
set -e
curl -fsSL -o /tmp/claude-install.sh https://claude.ai/install.sh
bash /tmp/claude-install.sh; rm -f /tmp/claude-install.sh
~/.local/bin/claude --version
D=~/.local/share/applications; mkdir -p $D
printf "%s\n" "[Desktop Entry]" "Type=Application" "Name=Claude Code" \
  "Comment=Claude в терминале: код, файлы, команды" \
  "Exec=kitty --title \"Claude Code\" bash -lc \"cd ~; ~/.local/bin/claude; exec bash\"" \
  "Icon=utilities-terminal" "Terminal=false" "Categories=Development;" "Keywords=claude;ai;код;помощник;" \
  > $D/claude-code.desktop' || echo "Claude Code не встал — поставить позже: curl -fsSL https://claude.ai/install.sh | bash"

log "Отрисовка по сети и часовой пояс"
bash "$HERE/remote-tune.sh"

log "Службы"
rm -f /usr/sbin/policy-rc.d
systemctl daemon-reload
SUDO_UID=0 /usr/local/sbin/avix-remote-access rdp on
apt-get clean
log "ГОТОВО-AVIX-ARM64"
