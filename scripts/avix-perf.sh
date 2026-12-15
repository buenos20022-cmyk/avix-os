#!/bin/bash
# Замеры производительности рабочего стола AVIX OS. Запускать в сеансе пользователя:
#   bash scripts/avix-perf.sh            — всё
#   bash scripts/avix-perf.sh idle       — только простой (память и процессор)
# Что меряется:
#   1. память в простое: всего занято и 15 самых тяжёлых процессов;
#   2. процессор в простое за 20 секунд: кто тратит время, когда никто ничего не делает;
#   3. время запуска программ: от команды до появления окна на экране (холодный и тёплый запуск);
#   4. время загрузки системы (только на настоящей машине с systemd).
# Ничего не меняет, кроме того что открывает и закрывает программы из списка.
set -u
LANG=C.UTF-8

say() { printf '\n== %s\n' "$*"; }
now() { date +%s.%N; }
ms_since() { awk -v a="$1" -v b="$(now)" 'BEGIN{printf "%d", (b-a)*1000}'; }

idle_mem() {
    say "Память в простое"
    free -m | awk 'NR==1{print "            " $0} NR==2{print}'
    awk '/MemTotal/{t=$2} /MemAvailable/{a=$2} END{printf "занято: %d МБ из %d МБ\n", (t-a)/1024, t/1024}' /proc/meminfo
    say "15 самых тяжёлых процессов (RSS, МБ)"
    ps -eo rss=,comm= --sort=-rss | head -15 | awk '{printf "%7.1f  %s\n", $1/1024, $2}'
}

idle_cpu() {
    say "Процессор в простое за 20 с (тики по процессам)"
    declare -A before
    for p in /proc/[0-9]*; do
        read -r -a f < "$p/stat" 2>/dev/null || continue
        before[${p#/proc/}]=$(( f[13] + f[14] ))
    done
    read -r _ u n s i rest < /proc/stat; t0=$((u+n+s)); i0=$i
    sleep 20
    read -r _ u n s i rest < /proc/stat; t1=$((u+n+s)); i1=$i
    awk -v b=$((t1-t0)) -v id=$((i1-i0)) 'BEGIN{printf "общая загрузка: %.1f%%\n", 100*b/(b+id)}'
    for p in /proc/[0-9]*; do
        pid=${p#/proc/}
        read -r -a f < "$p/stat" 2>/dev/null || continue
        d=$(( f[13] + f[14] - ${before[$pid]:-0} ))
        [ "$d" -gt 0 ] && printf '%6d  %s\n' "$d" "$(tr -d '\0' < "$p/comm")"
    done | sort -rn | head -10
    echo "(100 тиков = 1 секунда работы одного ядра)"
}

# launch NAME "КОМАНДА" "ЧАСТЬ ЗАГОЛОВКА ОКНА" ПРОЦЕСС-ДЛЯ-ЗАКРЫТИЯ
wins() {  # видимые окна верхнего уровня, в заголовке которых есть $1
    xwininfo -root -tree 2>/dev/null | grep -iF "$1" | awk '$1 ~ /^0x/ {print $1}' | while read -r id; do
        xwininfo -id "$id" 2>/dev/null | grep -q 'Map State: IsViewable' && echo "$id"
    done | sort
}

launch() {
    local name=$1 cmd=$2 title=$3 kill_pat=$4 t ms before
    for run in холодный тёплый; do
        pkill -f "$kill_pat" 2>/dev/null; sleep 2
        before=$(wins "$title")
        t=$(now)
        sh -c "$cmd" >/dev/null 2>&1 &
        ms=""
        for _ in $(seq 1 300); do
            if [ -n "$(comm -13 <(echo "$before") <(wins "$title"))" ]; then
                ms=$(ms_since "$t"); break
            fi
            sleep 0.05
        done
        if [ -n "$ms" ]; then res="$ms мс"; else res="окно не появилось за 15 с"; fi
        printf '%-22s %-9s %s\n' "$name" "$run" "$res"
        sleep 3
    done
    pkill -f "$kill_pat" 2>/dev/null
}

launches() {
    say "Время запуска (до появления окна)"
    launch "AVIX Браузер" "avix-browser about:blank" "AVIX Браузер" "avix_browser.py"
    launch "Файлы (Thunar)" "thunar" "Thunar" "thunar"
    launch "Терминал" "xfce4-terminal" "Terminal" "xfce4-terminal"
    launch "Текстовый редактор" "mousepad" "Mousepad" "mousepad"
    launch "LibreOffice Writer" "libreoffice --writer --norestore" "LibreOffice" "soffice"
    launch "Codex Mint" "avix-codex-mint" "Codex Mint" "avix_webapp.py --id codex-mint"
}

boot() {
    say "Загрузка системы"
    if command -v systemd-analyze >/dev/null && [ -d /run/systemd/system ]; then
        systemd-analyze
        echo "самые долгие службы:"; systemd-analyze blame | head -10
    else
        echo "systemd не запущен (контейнер): время загрузки меряется только на настоящей машине"
    fi
}

case "${1:-all}" in
    idle) idle_mem; idle_cpu ;;
    launch) launches ;;
    boot) boot ;;
    *) boot; idle_mem; idle_cpu; launches ;;
esac
