#!/bin/bash
# Пустит ли контейнер AVIX Android внутрь себя. Ничего не ставит и не меняет: всё в своих пространствах имён
# (mount, pid, ipc, uts, net, cgroup), после выхода исчезает. Запуск: sudo bash arm64/android/probe.sh
set -u
if [ "${1:-}" != inner ]; then
  [ "$(id -u)" = 0 ] || { echo "Нужен sudo"; exit 1; }
  exec unshare --mount --propagation private --pid --fork --ipc --uts --net --cgroup --kill-child bash "$(readlink -f "$0")" inner
fi
ok()  { echo "ДА   $1"; }
bad() { echo "НЕТ  $1: ${2:-}"; }
try() { local n=$1 o; shift; if o=$("$@" 2>&1); then ok "$n"; else bad "$n" "$(printf '%s' "$o" | tail -1)"; fi; }
# Создать устройства binder и спросить версию протокола
devices() { python3 -I - "$1" <<'PY'
import fcntl, os, struct, sys
d = sys.argv[1]
def iowr(t, n, size): return 3 << 30 | size << 16 | ord(t) << 8 | n
for name in ("binder", "hwbinder", "vndbinder"):
    try:
        if not os.path.exists(f"{d}/{name}"):
            fd = os.open(f"{d}/binder-control", os.O_RDONLY | os.O_CLOEXEC)
            # struct binderfs_device { char name[256]; __u32 major, minor; } — BINDER_CTL_ADD
            fcntl.ioctl(fd, iowr("b", 1, 264), bytearray(struct.pack("256sII", name.encode(), 0, 0)))
            os.close(fd)
        fd = os.open(f"{d}/{name}", os.O_RDWR | os.O_CLOEXEC)
        v = bytearray(4)
        fcntl.ioctl(fd, iowr("b", 9, 4), v)          # BINDER_VERSION
        os.close(fd)
        print(f"ДА   устройство {name}, версия протокола {struct.unpack('i', v)[0]}")
    except OSError as e:
        print(f"НЕТ  устройство {name}: {e}")
PY
}
T=/mnt
try "tmpfs" mount -t tmpfs tmpfs $T || true
mountpoint -q $T || { echo "Дальше нельзя: нет своего tmpfs"; exit 1; }
mkdir -p $T/{proc,binder,low,up,work,merged,cg,sys,dev}
try "новый /proc" mount -t proc proc $T/proc
try "новый /sys" mount -t sysfs sysfs $T/sys
try "cgroup2" mount -t cgroup2 cgroup2 $T/cg
try "overlayfs" mount -t overlay overlay -o lowerdir=$T/low,upperdir=$T/up,workdir=$T/work $T/merged
try "binderfs" mount -t binder binder $T/binder
mountpoint -q $T/binder && devices $T/binder
try "сеть: lo" ip link set lo up
try "сеть: мост" ip link add avbr0 type bridge
try "сеть: пара veth" ip link add avv0 type veth peer name avv1
try "сеть: tun" ip tuntap add dev avtap0 mode tap
try "вложенное пространство пользователей" unshare --user --map-root-user true
try "сеть во вложенном пространстве: lo" unshare --user --map-root-user --net ip link set lo up
try "сеть во вложенном пространстве: tap" unshare --user --map-root-user --net ip tuntap add dev t0 mode tap
try "binderfs во вложенном пространстве" unshare --user --map-root-user --mount --ipc mount -t binder binder $T/low
echo "Устройства во вложенном пространстве:"
export -f devices
unshare --user --map-root-user --mount --ipc bash -c "mount -t binder binder $T/low && devices $T/low"
try "привязка /dev/null" bash -c "touch $T/dev/null && mount --bind /dev/null $T/dev/null && echo x > $T/dev/null"
if ls /dev/loop* >/dev/null 2>&1; then ok "loop-устройства"; else bad "loop-устройства" "нет /dev/loop* (нужны не всем образам)"; fi
