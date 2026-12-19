# в отдельном звуковом сервере: «компьютер» 440 Гц, «микрофон» 1000 Гц
export HOME=$PWD/h XDG_RUNTIME_DIR=$PWD/r XDG_CONFIG_HOME=$PWD/h/c LANG=ru_RU.UTF-8; mkdir -p h/c r; chmod 700 r
pipewire >pw.log 2>&1 & sleep 1; wireplumber >wp.log 2>&1 & pipewire-pulse >pp.log 2>&1 & sleep 2
dev(){ S=$(pactl load-module module-null-sink sink_name=xrdp-sink); R=$(pactl load-module module-null-sink media.class=Audio/Source/Virtual sink_name=xrdp-source channel_map=front-left,front-right); sleep .5; for c in FL FR; do pw-link micbus:monitor_$c xrdp-source:input_$c; done; }
pactl load-module module-null-sink sink_name=micbus sink_properties="priority.session=-2000" >/dev/null; sleep .3; dev
ffmpeg -nostdin -v error -f lavfi -i "sine=1000:d=60" -af volume=-10dB -ac 2 -ar 48000 -f s16le mic.raw; ffmpeg -nostdin -v error -f lavfi -i "sine=440:d=60" -af volume=-10dB -ac 2 -ar 48000 -f s16le pc.raw
band(){ for f in 440 1000 3000; do echo -n "$1 $f Гц: "; ffmpeg -nostdin -hide_banner -nostats -f s16le -ar 48000 -ac 2 -i $2 -af "bandpass=f=$f:width_type=h:w=40,volumedetect" -f null - 2>&1 | grep mean_vol | sed 's/.*mean/mean/'; done; }
st(){ echo "[$1]"; pw-dump | python3 -I -c "
import json,sys
for o in json.load(sys.stdin):
    if o['type'].endswith('Node'):
        p=o['info']['props']; n=p.get('node.name','')
        if 'mix' in n or 'xrdp' in n: print('  ',n,o['info']['state'])"; }
bash ./avix-mix-source create; pipewire -c $PWD/avix-mix.conf > mix.log 2>&1 & M=$!; bash ./avix-mix-source link; echo "link $?"; sleep 1
pactl list short sources; pactl list sources | grep -E 'Описание'; pactl info | grep -i "по умолч"; sleep 6; st "никто не записывает"
rec(){ pacat -p -d micbus --format=s16le --rate=48000 --channels=2 mic.raw & A=$!; pacat -p -d xrdp-sink --format=s16le --rate=48000 --channels=2 pc.raw & B=$!; sleep 1
timeout 4 parec -d avix-mix --format=s16le --rate=48000 --channels=2 > out.raw & sleep 2; st "идёт запись $1" | grep -c running; sleep 2.5; kill $A $B; band "$1" out.raw; }
rec "первая"
pactl unload-module $R; pactl unload-module $S; sleep 1; echo "устройства пропали:"; pactl info | grep "умолчанию:" | tail -2; pw-link -l | grep -A2 "avix-mix-.*in:input_FL"
timeout 2 parec -d avix-mix --format=s16le --rate=48000 --channels=2 > out.raw; band "без устройств" out.raw
dev; sleep 1; echo "вернулись:"; pactl info | grep "умолчанию:" | tail -2; pw-link -l | grep -A2 "avix-mix-.*in:input_FL"; rec "после переподключения"
kill $M; bash ./avix-mix-source remove; sleep 1; echo "после остановки:"; pactl list short sources; cat mix.log | head
kill $(jobs -p) 2>/dev/null
