set -u
T=$(mktemp -d); export AVIX_KEY_DIR=$T AVIX_KEY_PORT=13790
P="$(cd "$(dirname "$0")" && pwd)/avix-key.py"
python3 -I $P serve 2>$T/log & S=$!; sleep 1.5
ls -la $T | awk 'NR>1{print $1, $NF}'
TOK=$(cat $T/local.token)
code() { python3 -I -c 'import sys,time,importlib.util as u; s=u.spec_from_file_location("k",sys.argv[1]); k=u.module_from_spec(s); s.loader.exec_module(k); print(k.totp(open(sys.argv[2]).read().strip(), int(time.time()//30)+int(sys.argv[3])))' $P $T/secret "$1"; }
v() { curl -s -H "Authorization: Bearer $2" -d "{\"code\": \"$1\"}" http://127.0.0.1:13790/v1/verify; echo; }
echo "health: $(curl -s http://127.0.0.1:13790/v1/health)"
C=$(code 0); echo -n "верный: "; v "$C" "$TOK"
echo -n "повтор: "; v "$C" "$TOK"
echo -n "без токена: "; v "$C" bad
echo -n "запасной: "; v "$(sed -n 2p $T/enroll.txt)" "$TOK"
echo -n "запасной повтор: "; v "$(sed -n 2p $T/enroll.txt)" "$TOK"
for i in 1 2 3 4; do v 000000 "$TOK" >/dev/null; done
echo -n "после 5 неверных: "; v "$(code 1)" "$TOK"
echo "client: $(AVIX_KEY_DIR=$T python3 -I $P client panel | wc -c) символов"; grep -c panel $T/clients.json
grep -c -E '[0-9]{6}' $T/log; tail -3 $T/log
python3 -I -c 'import sys,urllib.parse as p; u=sys.argv[1]; print(p.urlsplit(u).scheme, p.urlsplit(u).path, sorted(p.parse_qs(p.urlsplit(u).query)))' "$(head -1 $T/enroll.txt)"
kill $S; rm -rf "$T"
