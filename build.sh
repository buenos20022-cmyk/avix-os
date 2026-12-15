#!/bin/bash
# Сборка загрузочного образа AVIX OS (ISO).
# Запуск: sudo ./build.sh            — полная сборка
#         sudo ./build.sh iso        — только пересобрать ISO из готового chroot
# Нужна машина с Ubuntu 24.04 или Debian 12+ (x86_64), около 15 ГБ свободного места и интернет.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config/os.conf
source "$HERE/config/os.conf"

WORK="${WORK:-$HERE/work}"
OUT="${OUT:-$HERE/out}"
CHROOT="$WORK/chroot"
ISODIR="$WORK/iso"
ISO_NAME="${OS_ID}-os-${OS_VERSION}-amd64.iso"

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "запустите через sudo"
[ "$(uname -m)" = "x86_64" ] || die "сборка возможна только на x86_64"

need_host_tools() {
    local missing=()
    for t in debootstrap mksquashfs xorriso grub-mkrescue mformat; do
        command -v "$t" >/dev/null || missing+=("$t")
    done
    [ -d /usr/lib/grub/x86_64-efi ] || missing+=("grub-efi-amd64-bin")
    [ -d /usr/lib/grub/i386-pc ] || missing+=("grub-pc-bin")
    python3 -m pip --version >/dev/null 2>&1 || missing+=("python3-pip")
    if [ ${#missing[@]} -gt 0 ]; then
        log "Ставлю инструменты сборки"
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y debootstrap squashfs-tools xorriso \
            grub-efi-amd64-bin grub-pc-bin mtools dosfstools python3-pip
    fi
    # debootstrap на Debian не знает кодовых имён Ubuntu без ключа архива
    [ -e "/usr/share/debootstrap/scripts/$BASE_SUITE" ] || die "debootstrap не знает '$BASE_SUITE', обновите debootstrap"
}

mount_chroot() {
    # На время сборки внутри chroot нужен DNS хоста
    if [ -L "$CHROOT/etc/resolv.conf" ] || [ ! -s "$CHROOT/etc/resolv.conf" ]; then
        rm -f "$CHROOT/etc/resolv.conf"
        cp -L /etc/resolv.conf "$CHROOT/etc/resolv.conf"
    fi
    local m
    for m in dev dev/pts proc sys run; do mkdir -p "$CHROOT/$m"; done
    mountpoint -q "$CHROOT/dev"     || mount --bind /dev "$CHROOT/dev"
    mountpoint -q "$CHROOT/dev/pts" || mount --bind /dev/pts "$CHROOT/dev/pts"
    mountpoint -q "$CHROOT/proc"    || mount -t proc proc "$CHROOT/proc"
    mountpoint -q "$CHROOT/sys"     || mount -t sysfs sysfs "$CHROOT/sys"
    mountpoint -q "$CHROOT/run"     || mount -t tmpfs tmpfs "$CHROOT/run"
}

umount_chroot() {
    # На время сборки внутри chroot нужен DNS хоста
    if [ -L "$CHROOT/etc/resolv.conf" ] || [ ! -s "$CHROOT/etc/resolv.conf" ]; then
        rm -f "$CHROOT/etc/resolv.conf"
        cp -L /etc/resolv.conf "$CHROOT/etc/resolv.conf"
    fi
    local m
    for m in run sys proc dev/pts dev; do
        mountpoint -q "$CHROOT/$m" && umount -l "$CHROOT/$m" || true
    done
}
trap umount_chroot EXIT

in_chroot() { chroot "$CHROOT" /usr/bin/env -i HOME=/root TERM="${TERM:-xterm}" \
    PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"; }

stage_bootstrap() {
    log "1/5 Базовая система ($BASE_SUITE)"
    rm -rf "$CHROOT"
    mkdir -p "$CHROOT"
    debootstrap --arch=amd64 --components=main,restricted,universe,multiverse \
        "$BASE_SUITE" "$CHROOT" "$MIRROR"

    cat > "$CHROOT/etc/apt/sources.list.d/ubuntu.sources" <<EOF
Types: deb
URIs: $MIRROR
Suites: $BASE_SUITE $BASE_SUITE-updates $BASE_SUITE-backports
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu/
Suites: $BASE_SUITE-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF
    : > "$CHROOT/etc/apt/sources.list"
    install -m644 "$HERE/config/apt-preferences" "$CHROOT/etc/apt/preferences.d/avix-no-snap"
    echo "$OS_ID" > "$CHROOT/etc/hostname"
}

# Настройки apt на время сборки (уборка в chroot-configure.sh их снимает,
# поэтому ставим заново перед каждым шагом с установкой пакетов)
build_apt_guard() {
    printf 'APT::Install-Recommends "false";\n' > "$CHROOT/etc/apt/apt.conf.d/90avix-build-norecommends"
    # Службы не должны запускаться внутри chroot во время сборки
    printf '#!/bin/sh\nexit 101\n' > "$CHROOT/usr/sbin/policy-rc.d"
    chmod +x "$CHROOT/usr/sbin/policy-rc.d"
}

stage_packages() {
    log "2/5 Пакеты: ядро, Xfce, драйверы, установщик"
    build_apt_guard
    mount_chroot
    in_chroot apt-get update
    in_chroot apt-get -y -o Dpkg::Options::=--force-confold dist-upgrade
    # Заголовки ядра ставим первыми, чтобы драйвер Wi-Fi Broadcom собрался под ядро образа
    in_chroot apt-get install -y linux-generic linux-headers-generic
    # shellcheck disable=SC2046
    in_chroot apt-get install -y -o Dpkg::Options::=--force-confold \
        $(grep -v '^\s*#' "$HERE/config/packages.list" | tr '\n' ' ')
    # необязательные пакеты по одному: отсутствие любого из них сборку не останавливает
    local p
    for p in $(grep -v '^\s*#' "$HERE/config/packages-optional.list" 2>/dev/null || true); do
        in_chroot apt-get install -y -o Dpkg::Options::=--force-confold "$p" \
            || echo "ВНИМАНИЕ: необязательный пакет $p не установлен"
    done
}

stage_chrome() {
    [ "$CHROME_AT_BUILD" = "no" ] && { log "Chrome не встраиваю (CHROME_AT_BUILD=no)"; return 0; }
    log "Google Chrome"
    local deb="$CHROOT/tmp/google-chrome.deb"
    if curl -fL --retry 3 -o "$deb" \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb; then
        build_apt_guard
        mount_chroot
        in_chroot apt-get install -y /tmp/google-chrome.deb
        rm -f "$deb"
    else
        rm -f "$deb"
        [ "$CHROME_AT_BUILD" = "yes" ] && die "не удалось скачать Chrome"
        echo "Chrome не скачался при сборке: система поставит его сама при первом подключении к интернету."
    fi
}

stage_browser() {
    log "AVIX Браузер (Chromium через Qt WebEngine $BROWSER_WEBENGINE)"
    local wh="$HERE/cache/wheels"
    mkdir -p "$wh"
    # колёса PyQt6 скачиваются один раз и хранятся в cache/ (для Python 3.12 из Ubuntu 24.04)
    if ! ls "$wh"/[Pp]y[Qq]t6_[Ww]eb[Ee]ngine-"$BROWSER_WEBENGINE"-*.whl >/dev/null 2>&1; then
        python3 -m pip download --quiet --dest "$wh" --only-binary=:all: \
            --python-version 312 --platform manylinux_2_39_x86_64 --platform manylinux_2_34_x86_64 --platform manylinux_2_28_x86_64 --platform manylinux_2_5_x86_64 \
            --platform manylinux1_x86_64 --implementation cp \
            "PyQt6==$BROWSER_PYQT6" "PyQt6-WebEngine==$BROWSER_WEBENGINE" \
            || die "не удалось скачать PyQt6-WebEngine с PyPI"
    fi
    build_apt_guard
    mount_chroot
    rm -rf "$CHROOT/opt/avix-browser" "$CHROOT/tmp/wheels"
    mkdir -p "$CHROOT/opt/avix-browser" "$CHROOT/tmp/wheels"
    cp "$wh"/*.whl "$CHROOT/tmp/wheels/"
    install -m644 "$HERE/browser/avix_browser.py" "$CHROOT/opt/avix-browser/avix_browser.py"
    install -m644 "$HERE/browser/avix_webapp.py" "$CHROOT/opt/avix-browser/avix_webapp.py"
    install -m755 "$HERE/browser/trim-qt.sh" "$CHROOT/opt/avix-browser/trim-qt.sh"
    in_chroot python3 -m venv /opt/avix-browser/venv
    in_chroot /opt/avix-browser/venv/bin/pip install --quiet --disable-pip-version-check \
        --no-index --find-links /tmp/wheels "PyQt6==$BROWSER_PYQT6" "PyQt6-WebEngine==$BROWSER_WEBENGINE"
    in_chroot bash -c '/opt/avix-browser/trim-qt.sh /opt/avix-browser/venv/lib/python3*/site-packages/PyQt6'
    rm -rf "$CHROOT/tmp/wheels"
    in_chroot /opt/avix-browser/venv/bin/python3 -I -m compileall -q /opt/avix-browser/avix_browser.py \
        /opt/avix-browser/avix_webapp.py
    # проверка: все библиотеки движка на месте
    if in_chroot bash -c 'cd /opt/avix-browser/venv/lib/python3*/site-packages/PyQt6/Qt6 &&
        for f in lib/*.so* libexec/QtWebEngineProcess ../*.so; do
            LD_LIBRARY_PATH=$PWD/lib ldd "$f" | grep "not found" && echo "  ^ $f"; done' | grep -q .; then
        in_chroot bash -c 'cd /opt/avix-browser/venv/lib/python3*/site-packages/PyQt6/Qt6 &&
            for f in lib/*.so* libexec/QtWebEngineProcess ../*.so; do
            LD_LIBRARY_PATH=$PWD/lib ldd "$f" | grep "not found"; done | sort -u'
        die "браузеру не хватает системных библиотек (см. выше), добавьте их в config/packages.list"
    fi
    in_chroot /opt/avix-browser/venv/bin/python3 -I -c \
        'from PyQt6.QtWebEngineCore import qWebEngineChromiumVersion as v; print("Chromium", v())'
}

# Лёгкие приложения на Tauri (Codex Mint, IMEX): готовые .deb из apps/dist (или $APPS_DIST).
# Их собирает apps/build-debs.sh (в GitHub Actions — отдельной задачей перед сборкой ISO).
# Без пакетов система всё равно получает обе программы: ярлыки откроют их
# в окне на движке AVIX Браузера.
stage_apps() {
    local dist="${APPS_DIST:-$HERE/apps/dist}" f
    if ! ls "$dist"/*.deb >/dev/null 2>&1; then
        [ "${APPS_REQUIRED:-no}" = "yes" ] && die "нет пакетов приложений в $dist"
        log "Пакетов Tauri-приложений нет в $dist: Codex Mint и IMEX откроются на движке AVIX Браузера"
        return 0
    fi
    log "Приложения Tauri: $(cd "$dist" && ls ./*.deb | tr '\n' ' ')"
    build_apt_guard
    mount_chroot
    rm -rf "$CHROOT/tmp/apps"; mkdir -p "$CHROOT/tmp/apps"
    for f in "$dist"/*.deb; do cp "$f" "$CHROOT/tmp/apps/"; done
    in_chroot bash -c 'apt-get install -y -o Dpkg::Options::=--force-confold /tmp/apps/*.deb'
    rm -rf "$CHROOT/tmp/apps"
}

# Дополнительные компоненты (например, сервер удалённого доступа AVIX):
# каждая папка в extras/ (или в $EXTRAS_DIR) может содержать
#   *.deb        — пакеты, ставятся через apt со всеми зависимостями
#   overlay/     — файлы, которые кладутся в систему как есть
#   install.sh   — скрипт, выполняется внутри системы после копирования
stage_extras() {
    # (циклы в mount_chroot/umount_chroot идут по local m, иначе они перезаписали бы d)
    local base="${EXTRAS_DIR:-$HERE/extras}" d
    [ -d "$base" ] || { log "Дополнительных компонентов нет (папка $base пуста)"; return 0; }
    for d in "$base"/*/; do
        [ -d "$d" ] || continue
        log "Дополнительный компонент: $(basename "$d")"
        build_apt_guard
        mount_chroot
        rm -rf "$CHROOT/tmp/extra"; mkdir -p "$CHROOT/tmp/extra"
        cp -a "$d." "$CHROOT/tmp/extra/"
        if ls "$CHROOT"/tmp/extra/*.deb >/dev/null 2>&1; then
            in_chroot bash -c 'apt-get install -y -o Dpkg::Options::=--force-confold /tmp/extra/*.deb'
        fi
        [ -d "$d/overlay" ] && cp -a "$d/overlay/." "$CHROOT/"
        if [ -f "$d/install.sh" ]; then
            in_chroot bash /tmp/extra/install.sh || die "install.sh компонента $(basename "$d") завершился с ошибкой"
        fi
        rm -rf "$CHROOT/tmp/extra"
    done
}

stage_configure() {
    log "3/5 Настройка системы"
    cp -a "$HERE/overlay/." "$CHROOT/"
    install -m755 "$HERE/scripts/chroot-configure.sh" "$CHROOT/tmp/chroot-configure.sh"
    mount_chroot
    in_chroot env OS_NAME="$OS_NAME" OS_ID="$OS_ID" OS_VERSION="$OS_VERSION" \
        LIVE_USER="$LIVE_USER" DEFAULT_TIMEZONE="$DEFAULT_TIMEZONE" /tmp/chroot-configure.sh
    rm -f "$CHROOT/tmp/chroot-configure.sh"
}

stage_squashfs() {
    log "4/5 Сжатие системы (squashfs, это самый долгий шаг)"
    umount_chroot
    # Вернуть системный DNS (systemd-resolved) вместо копии с машины сборки
    rm -f "$CHROOT/etc/resolv.conf"
    ln -s ../run/systemd/resolve/stub-resolv.conf "$CHROOT/etc/resolv.conf"
    rm -rf "$ISODIR"
    cp -a "$HERE/iso-template" "$ISODIR"
    mkdir -p "$ISODIR/casper" "$ISODIR/.disk"
    local kver
    kver="$(ls "$CHROOT"/boot/vmlinuz-* | sed 's|.*/vmlinuz-||' | sort -V | tail -1)"
    cp "$CHROOT/boot/vmlinuz-$kver" "$ISODIR/casper/vmlinuz"
    cp "$CHROOT/boot/initrd.img-$kver" "$ISODIR/casper/initrd"
    chroot "$CHROOT" dpkg-query -W --showformat='${Package} ${Version}\n' > "$ISODIR/casper/filesystem.manifest"
    # Эти пакеты нужны только живому режиму: установщик удалит их с диска после установки
    printf '%s\n' casper calamares > "$ISODIR/casper/filesystem.manifest-remove"
    mksquashfs "$CHROOT" "$ISODIR/casper/filesystem.squashfs" -noappend \
        -comp xz -Xbcj x86 -b 1M -wildcards \
        -e 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'var/tmp/*' 'var/cache/apt/archives/*.deb'
    du -sx --block-size=1 "$CHROOT" | cut -f1 > "$ISODIR/casper/filesystem.size"
    echo "$OS_NAME $OS_VERSION \"$BASE_SUITE\" - amd64 ($(date +%Y%m%d))" > "$ISODIR/.disk/info"
    sed -i "s/@OS_NAME@/$OS_NAME/g" "$ISODIR/boot/grub/grub.cfg"
}

stage_iso() {
    log "5/5 Образ ISO"
    mkdir -p "$OUT"
    # grub-mkrescue делает гибридный образ: грузится и как диск, и с флешки,
    # в режиме UEFI (так грузятся Mac) и в старом BIOS
    grub-mkrescue -o "$OUT/$ISO_NAME" "$ISODIR" -- -volid "AVIX_OS"
    (cd "$OUT" && sha256sum "$ISO_NAME" > "$ISO_NAME.sha256")
    log "Готово: $OUT/$ISO_NAME ($(du -h "$OUT/$ISO_NAME" | cut -f1))"
}

need_host_tools
STAGES=("$@")
[ ${#STAGES[@]} -eq 0 ] && STAGES=(bootstrap packages browser chrome apps extras configure squashfs iso)
for s in "${STAGES[@]}"; do
    case "$s" in
        bootstrap|packages|browser|chrome|apps|extras|configure|squashfs|iso) "stage_$s" ;;
        *) die "неизвестный шаг: $s" ;;
    esac
done
