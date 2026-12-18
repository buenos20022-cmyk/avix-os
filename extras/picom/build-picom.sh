set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git ca-certificates meson ninja-build gcc pkg-config cmake libconfig-dev libdbus-1-dev libegl-dev libev-dev libgl-dev libepoxy-dev libpcre2-dev libpixman-1-dev libx11-xcb-dev libxcb1-dev libxcb-composite0-dev libxcb-damage0-dev libxcb-glx0-dev libxcb-image0-dev libxcb-present-dev libxcb-randr0-dev libxcb-render0-dev libxcb-render-util0-dev libxcb-shape0-dev libxcb-util-dev libxcb-xfixes0-dev uthash-dev python3 >/dev/null
cd /src
[ -d picom ] || git clone -q --depth 1 --branch v13 https://github.com/yshui/picom.git
cd picom; git log -1 --format='commit %H %cd'
git checkout -q . && git apply ../avix-clear-clip.patch   # очистка фона строго по области: без неё use-damage = true даёт «лесенку»
meson setup --buildtype=release --prefix=/usr -Dwith_docs=false build >/dev/null
ninja -C build >/dev/null
DESTDIR=/out ninja -C build install >/dev/null
ls -la /out/usr/bin/picom
