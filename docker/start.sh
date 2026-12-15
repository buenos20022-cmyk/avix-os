#!/bin/bash
# Запуск рабочего стола AVIX OS в контейнере: Xvnc (экран :1) + Xfce + noVNC на порту 6080.
set -u
GEOMETRY="${GEOMETRY:-1600x900}"
U=live
UID_LIVE="$(id -u $U)"

# machine-id живёт в домашней папке (том avix-home): RustDesk шифрует им свой номер (ID)
# и постоянный пароль, и без этого после каждой пересборки образа номер менялся бы.
MID="/home/$U/.config/avix/machine-id"
if [ -s "$MID" ]; then
    cp "$MID" /etc/machine-id
else
    mkdir -p "$(dirname "$MID")"; cp /etc/machine-id "$MID"; chown -R $U:$U "/home/$U/.config/avix"
fi

# После «docker restart» /tmp сохраняется: старая блокировка экрана :1 не даёт Xvnc запуститься
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1 /run/dbus/pid

mkdir -p /run/dbus "/run/user/$UID_LIVE" /tmp/.X11-unix
chmod 1777 /tmp/.X11-unix
chown $U:$U "/run/user/$UID_LIVE"; chmod 700 "/run/user/$UID_LIVE"
dbus-daemon --system --fork 2>/dev/null || true

XA=/home/$U/.Xauthority
as_live() { runuser -u $U -- env HOME=/home/$U USER=$U LOGNAME=$U DISPLAY=:1 XAUTHORITY="$XA" \
    XDG_RUNTIME_DIR="/run/user/$UID_LIVE" XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=XFCE \
    LANG="$LANG" LANGUAGE="$LANGUAGE" "$@"; }

# Ключ доступа к экрану, как у настоящего сеанса: без него программы удалённого доступа
# не находят, чем подключиться к дисплею.
as_live bash -c "rm -f '$XA'; touch '$XA'; chmod 600 '$XA'; xauth -q -f '$XA' add :1 . \$(mcookie)"

# экран без пароля VNC: порт VNC открыт только внутри контейнера, снаружи доступен лишь noVNC,
# а его порт run.sh открывает только на 127.0.0.1 сервера (вход через SSH-туннель)
as_live Xtigervnc :1 -auth "$XA" -geometry "$GEOMETRY" -depth 24 -SecurityTypes None -localhost=1 \
    -rfbport 5901 -AlwaysShared -AcceptSetDesktopSize=1 >/tmp/xvnc.log 2>&1 &
for _ in $(seq 50); do [ -e /tmp/.X11-unix/X1 ] && break; sleep 0.2; done

# Размер экрана не задаём жёстко: подключающийся сам выбирает его под свой экран.
# noVNC с resize=remote меняет размер сам, а RustDesk (меню монитора → «Разрешение» →
# «Как на этом компьютере») выбирает из списка режимов экрана. Добавляем в список ходовые
# размеры ноутбуков и мониторов, иначе нужного там может не оказаться.
as_live bash -c '
O=$(xrandr | awk "/ connected/{print \$1; exit}")
for m in 1280x720 1280x800 1280x832 1366x768 1440x900 1470x956 1512x982 1536x864 1600x900 \
         1680x1050 1728x1117 1920x1080 1920x1200 2048x1152 2560x1440 2560x1600 2880x1800; do
    xrandr | grep -q "^ *$m " && continue
    w=${m%x*}; h=${m#*x}
    xrandr --newmode "$m" 0 "$w" 0 0 0 "$h" 0 0 0 2>/dev/null
    xrandr --addmode "$O" "$m" 2>/dev/null
done' >/dev/null 2>&1

as_live dbus-launch --exit-with-session startxfce4 >/tmp/xfce.log 2>&1 &

# Звук. В контейнере нет звуковой карты и systemd --user, который в системе запускает PipeWire.
# Создаём «виртуальные динамики»: программы играют в них, AVIX Connect передаёт звук клиенту.
mkdir -p /etc/pipewire/pipewire.conf.d /etc/wireplumber/bluetooth.lua.d
cat > /etc/pipewire/pipewire.conf.d/90-avix-null-sink.conf <<'EOF'
context.objects = [
    { factory = adapter
        args = {
            factory.name     = support.null-audio-sink
            node.name        = "avix-speaker"
            node.description = "Динамики (удалённый сеанс)"
            media.class      = Audio/Sink
            audio.position   = [ FL FR ]
            monitor.channel-volumes = true
            object.linger    = true
        }
    }
]
EOF
# без Bluetooth и logind WirePlumber иначе сразу завершается
echo 'bluez_monitor.enabled = false' > /etc/wireplumber/bluetooth.lua.d/90-avix-container.lua

# AVIX Connect (RustDesk): в системе его запускает служба systemd, в контейнере её нет — запускаем
# сервер сами, в сеансе live (экран :1). Номер (ID) и настройки лежат в ~/.config/rustdesk
# (том avix-home), поэтому номер не меняется при перезапуске контейнера.
(
    # дождаться рабочего стола: PipeWire нужна шина D-Bus сеанса Xfce
    for _ in $(seq 60); do pgrep -x xfce4-session >/dev/null && break; sleep 0.5; done
    sleep 2
    BUS=$(tr '\0' '\n' < /proc/$(pgrep -x xfce4-session)/environ | grep '^DBUS_SESSION_BUS_ADDRESS=' | cut -d= -f2-)
    for p in pipewire wireplumber pipewire-pulse; do
        as_live env DBUS_SESSION_BUS_ADDRESS="$BUS" $p >/tmp/$p.log 2>&1 &
        sleep 1
    done
    sleep 3
    # Звук AVIX Connect берёт через «диспетчер подключений» (--cm, канал ipc_pa). В системе его
    # запускает служба от root; сервер без root его не поднимает, поэтому держим его сами.
    ( while true; do as_live env DBUS_SESSION_BUS_ADDRESS="$BUS" rustdesk --cm >>/tmp/rustdesk-cm.log 2>&1; sleep 5; done ) &
    while true; do
        # «Настройки → Удалённый доступ» может выключить AVIX Connect
        [ -e /etc/avix/connect-disabled ] || as_live rustdesk --server >>/tmp/rustdesk.log 2>&1
        sleep 5
    done
) &

# Удалённый рабочий стол (RDP), если его включили в «Настройки → Удалённый доступ»
if [ -e /etc/avix/rdp-enabled ] && command -v xrdp >/dev/null; then
    rm -f /var/run/xrdp/*.pid
    /usr/sbin/xrdp-sesman; XRDP_GFX_FRAMES_IN_FLIGHT=8 /usr/sbin/xrdp
fi

echo "AVIX OS: откройте http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=remote"
exec websockify --web /usr/share/novnc 6080 127.0.0.1:5901
