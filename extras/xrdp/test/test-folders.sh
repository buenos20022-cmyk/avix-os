#!/bin/bash
# Проверка вставки папок из буфера RDP. Запуск: bash test-folders.sh <папка собранного xrdp-0.10.7>
# Нужны fuse3 и /dev/fuse (в Docker: --privileged).
set -euo pipefail
X="$(cd "$1" && pwd)"; H="$(cd "$(dirname "$0")" && pwd)"; O="$X/sesman/chansrv"; T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
# функции проброса дисков (devredir_*) тесту не нужны, остальное обязано найтись
gcc -g -O1 -DHAVE_CONFIG_H -I"$X" -I"$X/common" -I"$O" "$H/fake-client.c" "$O/chansrv_fuse.o" "$O/chansrv_xfs.o" "$O/clipboard_file.o" \
    -o "$T/fake-client" -L"$X/common/.libs" -lcommon -Wl,-rpath,"$X/common/.libs" -lfuse3 -lX11 -Wl,--warn-unresolved-symbols 2> "$T/ld" || { cat "$T/ld"; exit 1; }
! grep -E 'undefined reference|неопредел' "$T/ld" | grep -v 'devredir_'
FAKE_CLIENT="$T/fake-client" python3 "$H/run.py"
