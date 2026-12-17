#!/bin/bash
# picom v13 (github.com/yshui/picom, revision d87a5ba) — композитор с анимациями окон.
# В Ubuntu 24.04 только picom 10.2 без анимаций, поэтому бинарник собран отдельно: build-picom.sh.
# sha256 бинарника: bb4c93550870a54afe2cb1424f2f09164e41447c58fd886043e1c4b81c173639
set -e
echo "bb4c93550870a54afe2cb1424f2f09164e41447c58fd886043e1c4b81c173639  /usr/local/bin/picom" | sha256sum -c -
chmod 755 /usr/local/bin/picom
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    libdbus-1-3 libepoxy0 libev4t64 libpcre2-8-0 libpixman-1-0 libx11-6 libx11-xcb1 \
    libxcb1 libxcb-composite0 libxcb-damage0 libxcb-glx0 libxcb-present0 libxcb-randr0 \
    libxcb-render0 libxcb-render-util0 libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-util1 libxcb-xfixes0
/usr/local/bin/picom --version