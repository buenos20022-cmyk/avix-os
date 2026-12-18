#!/bin/bash
# AVIX на Oracle: настройки для работы только по сети (RDP с другого континента).
# Запускается внутри контейнера от root; повторный запуск ничего не портит.
# Раскадровка владельца 18.12.2026: анимации окон по сети приходят 3–5 рывками,
# поэтому окна открываются, закрываются и меняют размер сразу. Меню — короткое появление,
# сворачивание (fly-out, одобрено владельцем 17.12) остаётся.
# use-damage не трогаем: с true picom v13 оставляет «лесенку» из копий окна (журнал, 17.12).
set -e
B=/var/tmp/avix-xrdp; install -d -m 755 $B

# 1. picom: общий блок анимаций — только сворачивание и возврат
C=/etc/xdg/picom.conf
[ -e $B/picom.conf.before-remote ] || cp -a $C $B/picom.conf.before-remote
python3 -I - "$C" <<'EOF'
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
new = """# по сети (Oracle): окна открываются, закрываются и меняют размер без анимации — см. arm64/remote-tune.sh
animations = (
  { triggers = [ "hide" ]; preset = "fly-out"; direction = "down"; duration = 0.28; },
  { triggers = [ "show" ]; preset = "fly-in"; direction = "up"; duration = 0.25; }
);"""
s2, n = re.subn(r"(?ms)^(# по сети \(Oracle\)[^\n]*\n)?animations = \(\n.*?^\);", new, s)
assert n == 1, "блок animations не найден"
open(p, "w", encoding="utf-8").write(s2)
EOF
grep -q '^use-damage = false;' $C

# 2. Док: увеличение остаётся 160 % (владелец: «дело не в увеличении dock и его проценте, а в скорости анимации»)
sed -i 's/set_dock zoom-percent 130$/set_dock zoom-percent 160/' /usr/local/bin/avix-dock

# 3. H.264: два потока кодировщика (действует со следующего подключения)
G=/etc/xrdp/gfx.toml
[ -e $B/gfx.toml.before-remote ] || cp -a $G $B/gfx.toml.before-remote
sed -i 's/^threads = 1\b/threads = 2/' $G
[ "$(grep -c '^threads = 2' $G)" = 1 ]

# 4. Часовые пояса: в образе docker нет tzdata. Сам пояс выбирают в «Настройки → Дата и время»
#    (avix-timezone); nspawn с Timezone=off его не перезаписывает.
[ -e /usr/share/zoneinfo/Europe/Minsk ] || DEBIAN_FRONTEND=noninteractive apt-get install -y -q tzdata
echo "remote-tune: ok (пояс $(readlink /etc/localtime | sed 's|.*/zoneinfo/||'), $(date +%H:%M))"
