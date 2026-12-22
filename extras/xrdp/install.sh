#!/bin/bash
# xrdp 0.10.7 + xorgxrdp 0.10.5 поверх пакетов Ubuntu 24.04 (там xrdp 0.9.24).
# Зачем: 0.9 передаёт экран кусками картинок, 0.10 — видеопотоком H.264, движение плавнее.
# Пятая, avix-unicode.patch: готовые буквы из Windows App (режим Unicode) через IBus; Punto Switcher на Mac исправляет и в AVIX.
# Шестая, avix-refine.patch: дорисовка замершего экрана, как у Windows — после крупной перерисовки (выход из полного экрана) картинка
# за полсекунды становится чёткой, а не остаётся «квадратами»; предел скорости тот же.
# Седьмая, avix-x264-time.patch: x264 получает настоящее время кадров. Раньше он считал, что кадры идут ровно 30 в секунду,
# и пока экран стоял, запас байт не восполнялся — выход из полного экрана после входа приходил «квадратами».
# Вторая правка, avix-clipboard.patch: файлы из буфера не теряются и не обрезаются, при обрыве связи ошибка вместо зависания.
# Восьмая, avix-clipboard-dirs.patch: из буфера вставляются и папки целиком. В архиве x86 с 18.12.2026 (заменён только usr/sbin/xrdp-chansrv).
# Третья, avix-camera.patch: границы сообщений в xrdpapi, нужны программе extras/camera.
# Четвёртая, avix-audio.patch: звук в AAC (libavcodec60); клиенту без AAC (Windows App на Mac) несжатый 22 кГц, вдвое легче; микрофон 16 кГц моно с усилением ×4 и ограничителем.
# С 22.12.2026 отставший звук сбрасывается, только если отставание держится около двух секунд, а не при каждой заминке сети.
# Исходники: github.com/neutrinolabs, сборка — build-xrdp.sh, правка — avix-gfx-32bpp.patch
# (Windows App на Mac просит H.264, но не ставит флаг 32 бит, и xrdp откатывался на старый способ).
# Ключей в архиве нет: они свои у каждого компьютера (см. avix-remote-access).
# Выполняется внутри собираемой системы, пакет xrdp из Ubuntu уже стоит (пользователь xrdp, службы).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SHA256=b1dcb4a3937644476960f863bd12ab3e05772622d103e19eadbf75954a048cc2
getent passwd xrdp >/dev/null || { echo "нет пользователя xrdp: пакет xrdp не установлен"; exit 1; }
echo "$SHA256  $HERE/xrdp-0.10.7-avix.tar.xz" | sha256sum -c -

DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    libimlib2t64 libx264-164 libjpeg-turbo8 libfuse3-3 libopus0 libmp3lame0 libpixman-1-0 \
    libxkbfile1 libxrandr2 libxfixes3 libssl3t64 libpam0g ssl-cert libibus-1.0-5
tar -C / --no-same-owner --keep-directory-symlink -xJf "$HERE/xrdp-0.10.7-avix.tar.xz"

# Xorg из Ubuntu: /usr/bin/Xorg — обёртка, которая не пускает запуск не с консоли
sed -i 's|^param=Xorg$|param=/usr/lib/xorg/Xorg|' /etc/xrdp/sesman.ini
# порт слушает отдельный пользователь xrdp, а не root (в пакете Ubuntu было так же)
sed -i 's/^#runtime_user=xrdp$/runtime_user=xrdp/; s/^#runtime_group=xrdp$/runtime_group=xrdp/' /etc/xrdp/xrdp.ini
grep -q '^runtime_user=xrdp$' /etc/xrdp/xrdp.ini || { echo "не удалось задать runtime_user в xrdp.ini"; exit 1; }
bash "$HERE/login-screen.sh"
# Буфер 2000 кбит (не 200): один кадр до ~250 КБ — перерисовка всего экрана приходит чёткой, а не «квадратами»;
# средняя скорость всё равно не выше предела ниже.
# Картинка экрана в H.264 без предела забивает слабый канал: TCP кончается на VPN, xrdp не видит очереди,
# и при звонке с камерой ввод вставал на десятки секунд. Предел 8 Мбит/с и 30 к/с (Windows App на Mac берёт [x264.lan] = default).
# Было 2 Мбит/с (16.12): анимации окон на весь экран шли «квадратами»; 17.12 поднято до 8 Мбит/с по решению владельца.
sed -i '/^\[x264\.default\]/,/^\[x264\.lan\]/ { s/^vbv_max_bitrate = \(0\|2000\) *$/vbv_max_bitrate = 8000/; s/^vbv_buffer_size = 0 *$/vbv_buffer_size = 2000/; s/^fps_num = 60 *$/fps_num = 30/ }' /etc/xrdp/gfx.toml
grep -q '^vbv_max_bitrate = 8000$' /etc/xrdp/gfx.toml || { echo "не удалось задать предел в gfx.toml"; exit 1; }
adduser --quiet xrdp ssl-cert
ldconfig

# обновление Ubuntu не должно вернуть 0.9 поверх этих файлов
apt-mark hold xrdp xorgxrdp
# hold не спасает от «apt install --reinstall»: у своих пакетов не должно быть кандидата из источников вовсе
printf '%s\n' '# AVIX: свои собранные пакеты — не обновлять и не переставлять из источников Ubuntu' \
    'Package: xrdp xorgxrdp' 'Pin: release *' 'Pin-Priority: -1' > /etc/apt/preferences.d/avix-own-xrdp

# все ли библиотеки на месте
missing="$(for f in /usr/sbin/xrdp /usr/sbin/xrdp-sesman /usr/sbin/xrdp-chansrv /usr/libexec/xrdp/xrdp-sesexec \
    /usr/lib/x86_64-linux-gnu/xrdp/*.so /usr/lib/xorg/modules/drivers/xrdpdev_drv.so; do ldd "$f" 2>/dev/null | grep 'not found' || true; done | sort -u)"
[ -z "$missing" ] || { echo "xrdp не хватает библиотек: $missing"; exit 1; }
/usr/sbin/xrdp --version | head -1