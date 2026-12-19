set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq build-essential autoconf automake libtool pkg-config nasm curl ca-certificates \
  libssl-dev libpam0g-dev libx11-dev libxfixes-dev libxrandr-dev libjpeg-turbo8-dev libfuse3-dev \
  libmp3lame-dev libopus-dev libx264-dev libpixman-1-dev libimlib2-dev libxkbfile-dev check libavcodec-dev libavutil-dev \
  xserver-xorg-dev libepoxy-dev libgbm-dev libdrm-dev libibus-1.0-dev >/dev/null
cd /src
curl -fsSLO https://github.com/neutrinolabs/xrdp/releases/download/v0.10.7/xrdp-0.10.7.tar.gz
curl -fsSLO https://github.com/neutrinolabs/xorgxrdp/releases/download/v0.10.5/xorgxrdp-0.10.5.tar.gz
sha256sum *.tar.gz
tar xf xrdp-0.10.7.tar.gz && tar xf xorgxrdp-0.10.5.tar.gz
patch -d xrdp-0.10.7 -p0 --forward < avix-gfx-32bpp.patch || patch -d xrdp-0.10.7 -p1 --forward < avix-gfx-32bpp.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-clipboard.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-clipboard-dirs.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-clipboard-dirs-out.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-camera.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-audio.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-unicode.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-refine.patch
patch -d xrdp-0.10.7 -p1 --forward < avix-x264-time.patch
patch -d xorgxrdp-0.10.5 -p1 --forward < avix-scroll.patch
cd xrdp-0.10.7
./bootstrap >/tmp/bs.log 2>&1 || { tail -20 /tmp/bs.log; exit 1; }
./configure --prefix=/usr --sysconfdir=/etc --localstatedir=/var --libdir=/usr/lib/x86_64-linux-gnu \
  --enable-fuse --enable-jpeg --enable-x264 --enable-pixman --enable-opus --enable-mp3lame \
  --enable-ipv6 --enable-vsock --enable-ibus --with-imlib2 --with-systemdsystemunitdir=/usr/lib/systemd/system >/tmp/cfg.log 2>&1 || { tail -30 /tmp/cfg.log; exit 1; }
grep -A40 'xrdp will be compiled with' /tmp/cfg.log | head -40
make -j"$(nproc)" >/tmp/make.log 2>&1 || { tail -40 /tmp/make.log; exit 1; }
make install DESTDIR=/out/xrdp >/dev/null
cd ../xorgxrdp-0.10.5
PKG_CONFIG_PATH=/out/xrdp/usr/lib/x86_64-linux-gnu/pkgconfig CFLAGS="-I/out/xrdp/usr/include" \
  ./configure --prefix=/usr --libdir=/usr/lib/x86_64-linux-gnu >/tmp/cfg2.log 2>&1 || { tail -30 /tmp/cfg2.log; exit 1; }
make -j"$(nproc)" >/tmp/make2.log 2>&1 || { tail -40 /tmp/make2.log; exit 1; }
make install DESTDIR=/out/xorgxrdp >/dev/null
LD_LIBRARY_PATH=/out/xrdp/usr/lib/x86_64-linux-gnu/xrdp:/out/xrdp/usr/lib/x86_64-linux-gnu /out/xrdp/usr/sbin/xrdp --version | head -20
echo BUILD-OK
