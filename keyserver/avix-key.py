#!/usr/bin/python3
"""AVIX: служба ключа доступа — один постоянный ключ Google Authenticator (TOTP, RFC 6238) для наших серверов.

Секрет хранится только здесь, на сервере ключа. Другие серверы (и админпанели) не знают секрета: они присылают
код, который ввёл человек, и получают «да» или «нет». Только стандартная библиотека Python, без пакетов.

  avix-key serve          — служба (systemd: avix-key.service), слушает только 127.0.0.1:13690
  avix-key check          — спросить код и проверить его через службу (sudo; для проверки привязки)
  avix-key client NAME    — выдать токен новому клиенту (серверу/панели); печатается один раз

Данные: $AVIX_KEY_DIR (служба: /var/lib/avix-key, StateDirectory):
  secret        — секрет (base32), создаётся при первом запуске службы
  enroll.txt    — ссылка otpauth:// и запасные коды; создаётся один раз, ОДИН РАЗ показывается владельцу и удаляется
  recovery.json — sha256 неиспользованных запасных кодов
  clients.json  — sha256 токенов клиентов; local.token — токен для avix-key check (только root и служба)
  state.json    — последний принятый шаг времени (повтор кода не проходит) и блокировки

Защита: окно ±1 шаг (30 с); код, уже принятый раз, второй раз не принимается; 5 неверных кодов подряд —
блокировка всех проверок на 5 минут (6 цифр иначе можно перебрать); токены клиентов сравниваются по sha256.

API: POST /v1/verify  {"code": "123456"}  заголовок Authorization: Bearer <токен клиента>
     → 200 {"ok": true} | 200 {"ok": false, "reason": "..."} | 401 | 429 {"ok": false, "locked": секунд}
     GET /v1/health → {"ok": true, "enrolled": true}
"""
import base64, hashlib, hmac, http.server, json, os, secrets, struct, sys, threading, time, urllib.parse

DIR = os.environ.get("AVIX_KEY_DIR") or os.environ.get("STATE_DIRECTORY") or "/var/lib/avix-key"
HOST, PORT = "127.0.0.1", int(os.environ.get("AVIX_KEY_PORT", "13690"))
ISSUER, ACCOUNT = "AVIX", "admin"
STEP, DIGITS, WINDOW = 30, 6, 1
MAX_FAILS, LOCK_SEC = 5, 300
LOCK = threading.Lock()


def path(name):
    return os.path.join(DIR, name)


def read_json(name, default):
    try:
        with open(path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_private(name, text):
    """Запись только для владельца файла, атомарно (через временный файл)."""
    tmp = path(name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path(name))


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def totp(secret_b32, step):
    key = base64.b32decode(secret_b32)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(n).zfill(DIGITS)


def enroll_if_needed():
    """Первый запуск: создать секрет и запасные коды. Существующий секрет не трогаем никогда."""
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    if os.path.exists(path("secret")):
        return
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    recovery = ["%s-%s" % (secrets.token_hex(2), secrets.token_hex(2)) for _ in range(10)]
    label = urllib.parse.quote("%s:%s" % (ISSUER, ACCOUNT))
    uri = "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d" % (
        label, secret, ISSUER, DIGITS, STEP)
    write_private("recovery.json", json.dumps([sha(c) for c in recovery]))
    write_private("enroll.txt", uri + "\n" + "\n".join(recovery) + "\n")
    write_private("secret", secret + "\n")   # последним: есть секрет — значит, всё остальное уже записано


def ensure_local_token():
    if not os.path.exists(path("local.token")):
        tok = secrets.token_urlsafe(32)
        clients = read_json("clients.json", {})
        clients["local"] = sha(tok)
        write_private("clients.json", json.dumps(clients))
        write_private("local.token", tok + "\n")


def verify(code):
    """Проверка кода. Вызывать под LOCK. Возвращает (ok, причина, секунд блокировки)."""
    st = read_json("state.json", {"last_step": 0, "fails": 0, "locked_until": 0})
    now = time.time()
    if st.get("locked_until", 0) > now:
        return False, "locked", int(st["locked_until"] - now) + 1
    code = "".join(code.split()).lower()
    ok, reason = False, "wrong"
    if code.isdigit() and len(code) == DIGITS:
        with open(path("secret"), encoding="utf-8") as f:
            secret = f.read().strip()
        cur = int(now // STEP)
        for step in range(cur - WINDOW, cur + WINDOW + 1):
            if hmac.compare_digest(totp(secret, step), code):
                if step <= st.get("last_step", 0):
                    reason = "reused"    # этот код (или более поздний) уже принят — повтор не проходит
                else:
                    ok, st["last_step"] = True, step
                break
    elif len(code) == 9 and code[4] == "-":   # запасной код: одноразовый
        rec = read_json("recovery.json", [])
        h = sha(code)
        if h in rec:
            rec.remove(h)
            write_private("recovery.json", json.dumps(rec))
            ok, reason = True, "recovery (осталось %d)" % len(rec)
    if ok:
        st["fails"] = 0
    else:
        st["fails"] = st.get("fails", 0) + 1
        if st["fails"] >= MAX_FAILS:
            st["fails"], st["locked_until"] = 0, now + LOCK_SEC
    write_private("state.json", json.dumps(st))
    return ok, (reason if not ok or reason.startswith("recovery") else ""), 0


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "avix-key"

    def log_message(self, fmt, *args):   # журнал systemd: кто и что, без кодов и токенов
        sys.stderr.write("%s\n" % (fmt % args))

    def reply(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def client(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        h = sha(auth[7:].strip())
        for name, known in read_json("clients.json", {}).items():
            if hmac.compare_digest(known, h):
                return name
        return None

    def do_GET(self):
        if self.path == "/v1/health":
            return self.reply(200, {"ok": True, "enrolled": os.path.exists(path("secret"))})
        self.reply(404, {"ok": False})

    def do_POST(self):
        if self.path != "/v1/verify":
            return self.reply(404, {"ok": False})
        name = self.client()
        if name is None:
            return self.reply(401, {"ok": False, "reason": "client"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            code = str(json.loads(self.rfile.read(min(n, 1024)) or b"{}").get("code", ""))
        except (ValueError, AttributeError):
            return self.reply(400, {"ok": False})
        with LOCK:
            ok, reason, locked = verify(code)
        sys.stderr.write("verify client=%s ok=%s %s\n" % (name, ok, reason))
        if locked:
            return self.reply(429, {"ok": False, "locked": locked})
        self.reply(200, {"ok": ok, "reason": reason} if reason else {"ok": ok})


def serve():
    enroll_if_needed()
    ensure_local_token()
    httpd = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    sys.stderr.write("avix-key: %s:%d, данные %s\n" % (HOST, PORT, DIR))
    httpd.serve_forever()


def check():
    import getpass, urllib.request
    with open(path("local.token"), encoding="utf-8") as f:
        tok = f.read().strip()
    code = getpass.getpass("Код из Google Authenticator: ")
    req = urllib.request.Request("http://%s:%d/v1/verify" % (HOST, PORT), data=json.dumps({"code": code}).encode(),
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        res = json.load(e)
    if res.get("ok"):
        print("Код верный." + (" " + res["reason"] if res.get("reason") else ""))
    elif res.get("locked"):
        print("Слишком много неверных кодов: проверки закрыты ещё на %d с." % res["locked"])
    else:
        print({"reused": "Этот код уже использован — дождитесь следующего.",
               "wrong": "Код неверный."}.get(res.get("reason"), "Отказ: %s" % res))
    return 0 if res.get("ok") else 1


def add_client(name):
    if not name.replace("-", "").replace("_", "").isalnum() or name == "local":
        sys.exit("имя клиента: буквы, цифры, - и _ (не local)")
    with LOCK:
        clients = read_json("clients.json", {})
        if name in clients:
            sys.exit("клиент %s уже есть" % name)
        tok = secrets.token_urlsafe(32)
        clients[name] = sha(tok)
        write_private("clients.json", json.dumps(clients))
    print(tok)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    # Файлы службы принадлежат пользователю avix-key: команды, запущенные через sudo, работают от его имени,
    # иначе root записал бы clients.json, который служба потом не прочтёт.
    if os.geteuid() == 0 and cmd in ("check", "client") and not os.environ.get("AVIX_KEY_DIR"):
        os.execvp("runuser", ["runuser", "-u", "avix-key", "--", sys.executable, "-I", os.path.abspath(__file__)] + sys.argv[1:])
    if cmd == "serve":
        serve()
    elif cmd == "check":
        sys.exit(check())
    elif cmd == "client" and len(sys.argv) == 3:
        add_client(sys.argv[2])
    else:
        sys.exit(__doc__)
