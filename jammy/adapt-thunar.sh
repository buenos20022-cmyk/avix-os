#!/bin/bash
# Ubuntu 22.04: Thunar 4.16.10. Своя правка (jammy/thunar/avix-copy-4.16.patch): в 4.16 нет .partial и журнала операций.
set -euo pipefail
H="$(cd "$(dirname "$0")" && pwd)"
cp "$H/thunar/avix-copy-4.16.patch" "$1/avix-copy.patch"
rm -f "$1"/*.deb      # готовые пакеты 24.04 в сборку не берём
sed -i "s|^V=4.18.8-1build3$|V=4.16.10-1|" "$1/build-thunar-deb.sh"
grep -q "^V=4.16.10-1$" "$1/build-thunar-deb.sh"
echo "adapt-thunar: ok"
