#!/bin/bash
# Ubuntu 22.04: исходники Plank той же версии 0.11.89, но другой ревизии пакета.
set -euo pipefail
sed -i 's|plank=0.11.89-4ubuntu5|plank=0.11.89-4ubuntu1~22.04|' "$1/build-plank.sh"
grep -q 'plank=0.11.89-4ubuntu1~22.04' "$1/build-plank.sh"
rm -f "$1"/*.deb      # готовые пакеты 24.04 в сборку не берём
echo "adapt-plank: ok"
