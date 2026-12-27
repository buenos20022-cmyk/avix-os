#!/bin/bash
# Оболочка AVIX поверх уже работающего сервера с Ubuntu 22.04 (jammy). Отдельная версия: сборка для 24.04
# (scripts/avix-on-server.sh, extras/) не меняется. Наши программы — из jammy/out (собраны jammy/build-in-chroot.sh).
#
# Сервер не перестраиваем: не трогаем ядро, загрузчик, сеть, SSH, имя сервера, /etc/hosts, /etc/os-release,
# часовой пояс и язык системы (русский — только в графическом сеансе), Docker и работающие службы.
# Работающие службы (xray, docker, containerd, ssh) защищаем от нехватки памяти: при ней закрывается рабочий стол.
# Без zram: настройки памяти под zram (swappiness 150) на сервере с подкачкой на диске не ставятся.
# Запуск от root из распакованной папки проекта: bash jammy/avix-on-server-jammy.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; A="$(cd "$HERE/.." && pwd)"; OUT="$HERE/out"
. "$A/config/os.conf"
. /etc/os-release
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
[ "${VERSION_CODENAME:-}" = jammy ] || { echo "нужна Ubuntu 22.04"; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1 LANG=C.UTF-8
log() { printf '\n==> %s  %s\n' "$(date -u +%T)" "$*"; }
APT=(apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold)

# новые службы (xrdp) не должны запуститься и открыться наружу во время установки
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT

log "Защита работающих служб от нехватки памяти"
for s in xray docker containerd ssh; do
    systemctl cat "$s.service" >/dev/null 2>&1 || continue
    install -d "/etc/systemd/system/$s.service.d"
    printf '[Service]\n# AVIX: при нехватке памяти первым закрывается рабочий стол, а не эта служба\nOOMScoreAdjust=-900\n' \
        > "/etc/systemd/system/$s.service.d/50-avix-oom.conf"
    # уже запущенным — сразу, без перезапуска служб
    for p in $(systemctl show "$s.service" -p ControlGroup --value | xargs -r -I{} cat /sys/fs/cgroup{}/cgroup.procs 2>/dev/null); do
        echo -900 > "/proc/$p/oom_score_adj" 2>/dev/null || true
    done
done
# процессы в контейнерах Docker (Marzban и др.)
for c in $(docker ps -q 2>/dev/null); do
    for p in $(cat "/sys/fs/cgroup/system.slice/docker-$(docker inspect -f '{{.Id}}' "$c").scope/cgroup.procs" 2>/dev/null); do
        echo -900 > "/proc/$p/oom_score_adj" 2>/dev/null || true
    done
done
systemctl daemon-reload

log "Пакеты Ubuntu"
apt-get update -q
dpkg -s snapd >/dev/null 2>&1 && [ -z "$(ls /var/lib/snapd/snaps/*.snap 2>/dev/null)" ] && { systemctl stop snapd.socket snapd.service || true; apt-get purge -y snapd; }
install -m644 "$A/config/apt-preferences" /etc/apt/preferences.d/avix-no-snap
# не для сервера: ядро, загрузка, сеть, установщик, железо. Нет в 22.04: PipeWire-звук RDP (вместо него PulseAudio), PyQt6 (с PyPI)
SKIP=' linux-generic linux-headers-generic linux-firmware intel-microcode amd64-microcode casper initramfs-tools
 plymouth plymouth-theme-spinner plymouth-label grub-efi-amd64 grub-efi-amd64-bin grub-pc-bin efibootmgr os-prober
 network-manager network-manager-gnome wpasupplicant wireless-regdb iw dkms bcmwl-kernel-source mbpfan thermald
 bluez blueman lightdm lightdm-gtk-greeter calamares cryptsetup cryptsetup-initramfs gparted
 virtualbox-guest-utils virtualbox-guest-x11 qemu-guest-agent spice-vdagent systemd-zram-generator
 pipewire pipewire-pulse pipewire-alsa wireplumber pipewire-module-xrdp python3-pyqt6 '
PK=()
for p in $(grep -hv '^\s*#' "$A/config/packages.list"); do
    tr -s ' \n' '\n' <<<"$SKIP" | grep -qxF -- "$p" || PK+=("$p")
done
"${APT[@]}" "${PK[@]}" pulseaudio pulseaudio-utils python3-pip
"${APT[@]}" $(grep -hv '^\s*#' "$A/config/packages-optional.list") || true
# Каталог программ (AppStream) для менеджера: названия, описания, значки. apt скачивает его только при установленном
# пакете appstream, а значки в 22.04 по умолчанию выключены (в 24.04 включены) — без этого менеджер пуст (imex, 17.12.2026).
cat > /etc/apt/apt.conf.d/51avix-appstream-icons <<'EOF'
// AVIX: значки программ для менеджера приложений (в Ubuntu 22.04 выключены по умолчанию, в 24.04 включены)
Acquire::IndexTargets::deb::DEP-11-icons-small::DefaultEnabled "true";
Acquire::IndexTargets::deb::DEP-11-icons::DefaultEnabled "true";
EOF
apt-config dump >/dev/null
apt-get update -q
ls /var/lib/app-info/yaml/*.yml.gz >/dev/null && ls -d /var/lib/app-info/icons/*/64x64 >/dev/null

log "xrdp 0.10.7 (свой, собран под 22.04)"
getent passwd xrdp >/dev/null || { echo "нет пользователя xrdp: пакет xrdp не установлен"; exit 1; }
"${APT[@]}" libimlib2 libx264-163 libjpeg-turbo8 libfuse3-3 libopus0 libmp3lame0 libpixman-1-0 \
    libxkbfile1 libxrandr2 libxfixes3 libssl3 libpam0g ssl-cert libibus-1.0-5 libavcodec58 libavutil56
# ключи RDP в проект не входят (см. jammy/build-in-chroot.sh); исключение — на случай старой копии jammy/out
tar -C "$OUT/xrdp/xrdp" -cf - --exclude=./etc/xrdp/rsakeys.ini --exclude=./etc/xrdp/key.pem --exclude=./etc/xrdp/cert.pem . \
    | tar -C / --no-same-owner --keep-directory-symlink -xf -
tar -C "$OUT/xrdp/xorgxrdp" -cf - . | tar -C / --no-same-owner --keep-directory-symlink -xf -
# дальше — те же настройки, что у extras/xrdp/install.sh (без распаковки архива 24.04 и без пакетов t64)
sed -i 's|^param=Xorg$|param=/usr/lib/xorg/Xorg|' /etc/xrdp/sesman.ini
sed -i 's/^#runtime_user=xrdp$/runtime_user=xrdp/; s/^#runtime_group=xrdp$/runtime_group=xrdp/' /etc/xrdp/xrdp.ini
grep -q '^runtime_user=xrdp$' /etc/xrdp/xrdp.ini || { echo "не удалось задать runtime_user в xrdp.ini"; exit 1; }
bash "$A/extras/xrdp/login-screen.sh"
sed -i '/^\[x264\.default\]/,/^\[x264\.lan\]/ { s/^vbv_max_bitrate = \(0\|2000\) *$/vbv_max_bitrate = 8000/; s/^vbv_buffer_size = 0 *$/vbv_buffer_size = 2000/; s/^fps_num = 60 *$/fps_num = 30/ }' /etc/xrdp/gfx.toml
grep -q '^vbv_max_bitrate = 8000$' /etc/xrdp/gfx.toml || { echo "не удалось задать предел в gfx.toml"; exit 1; }
adduser --quiet xrdp ssl-cert
# Свои ключи RDP у каждого сервера. До 18.12.2026 установщик ставил общий ключ из jammy/out/xrdp, он лежал
# на GitHub и считается раскрытым: если на сервере он (или key.pem/cert.pem — обычные файлы, а не ссылки
# на snakeoil), создаются новые. Работающий xrdp читает ключи при каждом подключении, перезапуск не нужен.
LEAKED_RSAKEYS_SHA256=d6611e5ee23ed64528d226b176aee9c12660c2068ec4f71294d4fa9006b3bfc8
if [ ! -s /etc/xrdp/rsakeys.ini ] || [ ! -L /etc/xrdp/key.pem ] || [ ! -L /etc/xrdp/cert.pem ] \
   || [ "$(sha256sum < /etc/xrdp/rsakeys.ini | cut -d' ' -f1)" = "$LEAKED_RSAKEYS_SHA256" ]; then
    make-ssl-cert generate-default-snakeoil --force-overwrite
    rm -f /etc/xrdp/rsakeys.ini
    (umask 077; xrdp-keygen xrdp /etc/xrdp/rsakeys.ini >/dev/null)
    chown root:xrdp /etc/xrdp/rsakeys.ini; chmod 640 /etc/xrdp/rsakeys.ini
    ln -sf /etc/ssl/certs/ssl-cert-snakeoil.pem /etc/xrdp/cert.pem
    ln -sf /etc/ssl/private/ssl-cert-snakeoil.key /etc/xrdp/key.pem
    echo "ключи RDP: созданы свои для этого сервера"
fi
[ "$(sha256sum < /etc/xrdp/rsakeys.ini | cut -d' ' -f1)" != "$LEAKED_RSAKEYS_SHA256" ] || { echo "раскрытый ключ RDP не заменён"; exit 1; }
ldconfig
apt-mark hold xrdp xorgxrdp
printf '%s\n' '# AVIX: свои собранные пакеты — не обновлять и не переставлять из источников Ubuntu' \
    'Package: xrdp xorgxrdp' 'Pin: release *' 'Pin-Priority: -1' > /etc/apt/preferences.d/avix-own-xrdp
missing="$(for f in /usr/sbin/xrdp /usr/sbin/xrdp-sesman /usr/sbin/xrdp-chansrv /usr/libexec/xrdp/xrdp-sesexec \
    /usr/lib/x86_64-linux-gnu/xrdp/*.so /usr/lib/xorg/modules/drivers/xrdpdev_drv.so; do ldd "$f" 2>/dev/null | grep 'not found' || true; done | sort -u)"
[ -z "$missing" ] || { echo "xrdp не хватает библиотек: $missing"; exit 1; }
/usr/sbin/xrdp --version | head -1

log "Звук RDP: PulseAudio + pulseaudio-module-xrdp"
tar -C "$OUT/paxrdp/inst" -cf - . | tar -C / --no-same-owner --keep-directory-symlink -xf -
ls /usr/lib/pulse-*/modules/module-xrdp-sink.so

log "picom v13, Plank, Thunar, камера"
[ -d "$A/extras/picom/overlay" ] && tar -C "$A/extras/picom/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -m 755 "$OUT/picom/usr/bin/picom" /usr/local/bin/picom
"${APT[@]}" libconfig9 libdbus-1-3 libepoxy0 libev4 libpcre2-8-0 libpixman-1-0 libx11-6 libx11-xcb1 libxcb1 \
    libxcb-composite0 libxcb-damage0 libxcb-glx0 libxcb-present0 libxcb-randr0 libxcb-render0 libxcb-render-util0 \
    libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-util1 libxcb-xfixes0
! ldd /usr/local/bin/picom | grep 'not found'
/usr/local/bin/picom --version

"${APT[@]}" --allow-change-held-packages "$OUT"/plank/*.deb
bash "$A/extras/plank/install.sh"

"${APT[@]}" --allow-change-held-packages "$OUT"/thunar/*.deb
tar -C "$OUT/thunar/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
bash "$A/extras/thunar/install.sh"

"${APT[@]}" libavcodec58 libswscale5 libavutil56
# модуль ядра собирается под ядро сервера; не вышло — без камеры, но и без недонастроенного пакета в dpkg
"${APT[@]}" v4l2loopback-dkms || { echo "камера RDP: модуль v4l2loopback не собрался — без камеры"; dpkg --purge v4l2loopback-dkms || true; }
[ -d "$A/extras/camera/overlay" ] && tar -C "$A/extras/camera/overlay" -cf - . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -o root -g root -m 755 "$OUT/camera/avix-camera" /usr/local/bin/avix-camera
! ldd /usr/local/bin/avix-camera | grep 'not found'

log "python-xlib 0.33 (в 22.04 — 0.29 без Xlib.ext.res)"
# Наблюдатель дока (avix-dock, dock_watch) импортирует Xlib.ext.res — в 0.29 его нет: наблюдатель падал и
# перезапускался каждые 3 с (лишняя нагрузка), окна не разворачивались под док (imex, 17.12.2026).
# /usr/local/lib/python3.10/dist-packages стоит в sys.path раньше системного — берётся эта версия, и с -I тоже.
python3 -m pip install -q --no-cache-dir 'python-xlib==0.33'
python3 -I -c 'import Xlib.ext.res, Xlib.ext.xinput'

log "PyQt6 для заставок (в 22.04 пакета нет — с PyPI, со своими библиотеками Qt)"
PQ=/usr/lib/avix/pyqt6
python3 -m pip install -q --no-cache-dir --target "$PQ" "PyQt6==$BROWSER_PYQT6"
echo "$PQ" > /usr/lib/python3/dist-packages/avix-pyqt6.pth
python3 -I -c 'from PyQt6.QtWidgets import QApplication; print("PyQt6 ok")'
# Qt ≥ 6.5 для вывода на экран (модуль xcb) требует libxcb-cursor0, сам pip его не ставит: без него заставка
# падала «could not load the Qt platform plugin xcb» (imex, 17.12.2026). Проверяем все библиотеки модуля.
"${APT[@]}" libxcb-cursor0
! ldd "$PQ/PyQt6/Qt6/plugins/platforms/libqxcb.so" | grep 'not found'

log "Файлы AVIX"
# pipewire-xrdp: в jammy звук RDP идёт через PulseAudio, этот автозапуск не нужен
tar -C "$A/overlay" -cf - --exclude=.DS_Store --exclude=./etc/casper.conf --exclude=./etc/calamares \
    --exclude=./etc/default/grub.d --exclude=./etc/grub.d --exclude=./etc/lightdm --exclude=./etc/modules-load.d \
    --exclude=./etc/systemd/system/mbpfan.service.d --exclude=./etc/X11/xorg.conf.d/30-avix-touchpad.conf \
    --exclude=./etc/xdg/autostart/avix-live-setup.desktop --exclude=./usr/local/bin/avix-live-setup \
    --exclude=./etc/xdg/autostart/pipewire-xrdp.desktop --exclude=./usr/local/libexec/avix-pw-xrdp \
    --exclude=./usr/share/applications/avix-installer.desktop --exclude=./usr/share/applications/avix-network.desktop \
    --exclude=./etc/opt/chrome --exclude=./etc/chromium --exclude=./usr/local/sbin/avix-install-chrome \
    --exclude=./usr/share/applications/avix-chrome.desktop --exclude=./usr/share/applications/avix-install-chrome.desktop \
    --exclude=./etc/sysctl.d/90-avix-memory.conf --exclude=./etc/systemd/zram-generator.conf \
    --exclude=./usr/share/plymouth . | tar -C / --no-same-owner --no-overwrite-dir --keep-directory-symlink -xf -
install -d /etc/X11/xorg.conf.d
install -D -m 644 "$A/config/packages.list" /usr/share/avix/base-packages   # состав AVIX: назначенный администратор его не удаляет

log "Настройка (разделы chroot-configure.sh, безопасные для работающего сервера)"
locale-gen ru_RU.UTF-8 en_US.UTF-8 >/dev/null
# русский — только в графическом сеансе; язык системы и служб не меняем
printf '# AVIX: русский в графическом сеансе (язык системы сервера не меняется)\nexport LANG=ru_RU.UTF-8 LANGUAGE=ru:en\n' \
    > /etc/X11/Xsession.d/05avix-locale
CFG="$(mktemp)"
{ echo 'set -euo pipefail'
  awk '/^echo "--- /{k=($0 ~ /--- (клавиатура|обои|права|меню|удалённый|магазин|значки|курсоры)/)} k' \
      "$A/scripts/chroot-configure.sh"
} > "$CFG"
OS_NAME="$OS_NAME" OS_ID="$OS_ID" OS_VERSION="$OS_VERSION" DEFAULT_TIMEZONE="$(cat /etc/timezone 2>/dev/null || echo UTC)" bash "$CFG"
rm -f "$CFG"

log "Пользователи, созданные до установки: шаблоны AVIX из /etc/skel"
# /etc/skel копируется только при создании пользователя. Без этого у прежних пользователей xscreensaver
# не знает заставок AVIX, а у Thunar нет действий AVIX (imex, 17.12.2026). Свои настройки сохраняются в *.before-avix.
for H in $(awk -F: '$3>=1000 && $3<60000 {print $6}' /etc/passwd); do
    [ -d "$H" ] || continue
    U=$(stat -c %U "$H")
    for f in .xscreensaver .config/Thunar/uca.xml; do
        [ -f "/etc/skel/$f" ] || continue
        if [ -f "$H/$f" ]; then cmp -s "/etc/skel/$f" "$H/$f" && continue; cp -a "$H/$f" "$H/$f.before-avix"; fi
        install -D -o "$U" -g "$(id -gn "$U")" -m 644 "/etc/skel/$f" "$H/$f"
    done
done

log "earlyoom: не трогать службы сервера"
sed -i 's/^EARLYOOM_ARGS=.*/EARLYOOM_ARGS="-r 3600 -m 5 -s 10 --avoid ^(xray|dockerd|containerd|containerd-shim.*|sshd|systemd|python|uvicorn)$ --prefer ^(Xorg|xfce4-.*|plank|picom|thunar|python3|avix-.*)$"/' /etc/default/earlyoom
grep '^EARLYOOM_ARGS' /etc/default/earlyoom

log "Chromium"
bash "$A/extras/chromium/install.sh"
bash "$A/extras/avix-keys/install.sh"

log "Службы"
rm -f /usr/sbin/policy-rc.d
systemctl daemon-reload
sysctl -q --system || true
systemctl enable earlyoom fail2ban
systemctl restart earlyoom fail2ban
apt-get clean
log "ГОТОВО-AVIX-JAMMY. RDP пока выключен: avix-remote-access cloud-set, затем avix-remote-access rdp on"
