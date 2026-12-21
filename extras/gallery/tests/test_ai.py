"""Поиск по содержимому на поддельном OpenRouter: в интернет ничего не уходит."""
import http.server, json, os, re, stat, sys, tempfile, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "overlay/usr/share/avix/gallery"))
import ai, core
from PIL import Image

KEY = "sk-or-v1-proba-0123456789"
OPENAI = "sk-proj-proba-0123456789"
MODELS = [{"id": "x/text:free", "architecture": {"input_modalities": ["text"]}},
          {"id": "z/eyes:free", "architecture": {"input_modalities": ["text", "image"]}},
          {"id": "google/gemma-9:free", "architecture": {"input_modalities": ["image", "text"]}},
          *({"id": i, "architecture": {"input_modalities": ["image"]}, "pricing": {"prompt": p, "completion": p}} for i, p in
            (("openai/gpt-9", "0.001"), ("openai/gpt-6-luna", "0.0001"), ("openai/gpt-9-pro", "0.1"), ("openai/gpt-6-luna:batch", "0.01"))),
          {"id": "paid/eyes", "architecture": {"input_modalities": ["image"]}}]


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, data):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/key" and self.headers.get("Authorization") != f"Bearer {KEY}":
            return self.reply(401, {"error": {"message": "No auth", "code": 401}})
        if self.path == "/models" and "sk-proj" in (self.headers.get("Authorization") or ""):
            ok = self.headers["Authorization"] == f"Bearer {OPENAI}"
            return self.reply(200 if ok else 401, {"data": [{"id": "gpt-5.4-nano"}, {"id": "gpt-6-luna"}, {"id": "gpt-9"}]} if ok else {"error": {"message": "Incorrect API key"}})
        self.reply(200, {"data": MODELS} if self.path == "/models" else {"data": {}})

    def do_POST(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s.seen.append(body)
        code, data = s.script.pop(0) if s.script else (200, None)
        if data is None:
            n = sum(c["type"] == "image_url" for c in body["messages"][0]["content"])
            words = {str(k): "собака, пёс, трава" if k % 2 else ["чек", "документ"] for k in range(1, n + 1)}
            data = {"choices": [{"message": {"content": "Вот:\n```json\n" + json.dumps(words) + "\n```"}}]}
        self.reply(code, data)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "home").mkdir()
        self.lib = core.Library(t / "home", t / "data", t / "cache")
        self.lib.set_setting("folders", [str(t / "home")])
        for n in range(13):
            Image.new("RGB", (600, 400), (n * 15, 90, 90)).save(t / "home" / f"паспорт-{n:02}.jpg")
        self.lib.refresh()
        self.web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.web.seen, self.web.script = [], []
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.or_, self.oa = ai.SERVICES["openrouter"], ai.SERVICES["openai"]
        for s in (self.or_, self.oa):
            s.api, s.pause = f"http://127.0.0.1:{self.web.server_port}", 0
        self.stop = threading.Event()

    def tearDown(self):
        self.web.shutdown(); self.web.server_close(); self.lib.db.close(); self.tmp.cleanup()

    def go(self, key=KEY, progress=lambda *a: None, service=None):
        return ai.run(self.lib, service or self.or_, key, [i for i in self.lib.items() if not i.content], progress, self.stop)

    def described(self):
        return sum(bool(i.content) for i in self.lib.items())

    def test_describes_and_finds(self):
        steps = []
        self.assertEqual(self.go(progress=lambda *a: steps.append(a)), (13, 0))
        self.assertEqual(steps, [(10, 10, 13), (13, 13, 13)])
        found = [i for i in self.lib.items() if ai.matches("собаки", i.content)]
        self.assertEqual(len(found), 7)
        self.assertEqual(self.web.seen[0]["models"], ["openrouter/free"])
        sent = json.dumps(self.web.seen, ensure_ascii=False)
        for secret in ("паспорт", self.tmp.name, KEY):
            self.assertNotIn(secret, sent)

    def test_errors_are_explained_and_progress_kept(self):
        day = {"error": {"message": "Rate limit exceeded: free-models-per-day", "code": 429}}
        self.web.script = [(200, None), (429, day)]
        with self.assertRaisesRegex(ai.AiError, "на сегодня закончились"):
            self.go()
        self.assertEqual((self.described(), len(self.web.seen)), (10, 2))  # готовое цело, лишних попыток нет
        self.assertEqual(self.go(), (3, 0))

    def test_retries_then_gives_up(self):
        busy = {"error": {"message": "Provider returned error", "code": 429, "metadata": {"raw": "temporarily rate-limited"}}}
        self.web.script = [(429, busy), (200, {"error": {"code": 502, "message": "bad"}})]
        self.assertEqual(self.go(), (13, 0))
        free = ["openrouter/free"]
        self.assertEqual([b["models"] for b in self.web.seen], [free, ["google/gemma-9:free", "z/eyes:free"], free, free])
        self.lib.clear_content()
        self.web.seen.clear()
        self.web.script = [(503, b"<html>")] * ai.TRIES
        with self.assertRaisesRegex(ai.AiError, "не работает"):
            self.go()
        self.assertEqual(len(self.web.seen), ai.TRIES)

    def test_bad_key_sends_nothing(self):
        with self.assertRaisesRegex(ai.AiError, "не принял ключ") as e:
            self.go("sk-or-v1-chuzhoi-000")
        self.assertNotIn("chuzhoi", str(e.exception))
        self.assertEqual(self.web.seen, [])

    def test_silent_server_and_nonsense(self):
        for text in ("не знаю", "[1]", '{"1": 5}'):
            self.web.seen.clear()
            self.web.script = [(200, {"choices": [{"message": {"content": text}}]})] * ai.TRIES
            try:
                self.go()
            except ai.AiError:
                pass
            self.lib.clear_content()
        self.web.script = []
        self.or_.api = "http://127.0.0.1:1"
        with self.assertRaisesRegex(ai.AiError, "не отвечает"):
            self.go()

    def test_stop_and_broken_file(self):
        Path(self.lib.home, "паспорт-12.jpg").write_bytes(b"x")
        self.lib.refresh()
        self.assertEqual(self.go(progress=lambda *a: self.stop.set())[0] + 0, self.described())
        self.assertLess(self.described(), 13)
        self.stop.clear()
        self.assertEqual(self.go()[1], 0 if self.described() == 13 else 1)
        self.assertEqual(self.described(), 12)

    def test_content_follows_file(self):
        self.go()
        item = self.lib.items()[0]
        self.lib.forget(item.path)
        self.lib.add(item.path)
        self.assertEqual(self.described(), 12)  # удалили — описания нет
        other = next(i for i in self.lib.items() if i.content)
        Image.new("RGB", (50, 50)).save(other.path); os.utime(other.path, (1, 1))
        self.lib.refresh()
        self.assertEqual(self.described(), 11)  # снимок изменился — старое описание не годится

    def test_key_file(self):
        k = ai.Key(self.or_, Path(self.tmp.name) / "conf/g")
        self.assertEqual(k.read(), "")
        k.save(f"  {KEY}\n"); k.save(KEY)
        self.assertEqual((k.read(), stat.S_IMODE(os.stat(k.file).st_mode)), (KEY, 0o600))
        for bad in ("", "короткий ключ", "a b" * 9, "x\r\nHost: y" * 3):
            with self.assertRaises(ai.AiError):
                k.save(bad)
        k.remove(); k.remove()
        self.assertEqual(k.read(), "")

    def test_openai(self):
        self.assertEqual(self.go(OPENAI, service=self.oa), (13, 0))
        body = self.web.seen[0]
        self.assertEqual((body["model"], "models" in body, "temperature" in body, body["store"]), ("gpt-6-luna", False, False, False))
        self.lib.clear_content()
        self.web.seen.clear()
        self.web.script = [(429, {"error": {"message": "You exceeded your quota", "code": "insufficient_quota"}})]
        with self.assertRaisesRegex(ai.AiError, "нет денег"):
            self.go(OPENAI, service=self.oa)
        self.assertEqual(len(self.web.seen), 1)
        with self.assertRaisesRegex(ai.AiError, "OpenAI не принял ключ"):
            self.go("sk-proj-chuzhoi-000", service=self.oa)

    def test_chosen_model(self):
        items = self.lib.items()
        ai.run(self.lib, self.or_, KEY, items[:3], lambda *a: None, self.stop, "z/eyes:free")
        self.assertEqual((self.web.seen[0]["models"], self.or_.used), (["z/eyes:free"], "z/eyes:free"))
        self.web.seen.clear()
        bad = (404, {"error": {"message": "The model `gpt-x` does not exist", "code": "model_not_found"}})
        self.web.script = [bad]
        with self.assertRaisesRegex(ai.AiError, "другую в настройках"):
            ai.run(self.lib, self.oa, OPENAI, items[:3], lambda *a: None, self.stop, "gpt-x")
        self.assertEqual(len(self.web.seen), 1)  # ту же модель повторять незачем
        self.web.script = [bad]
        ai.run(self.lib, self.oa, OPENAI, items[:3], lambda *a: None, self.stop)
        self.assertEqual([b["model"] for b in self.web.seen[1:]], ["gpt-6-luna", "gpt-5.4-nano"])  # «Авто» берёт следующую

    def test_catalog(self):
        found = ai.catalog()
        self.assertEqual(found["openrouter"], [("google/gemma-9:free", "gemma-9"), ("z/eyes:free", "eyes")])
        self.assertEqual([m for m, _ in found["openai"]], ["gpt-6-luna"])  # без ключа только проверенные
        self.assertEqual([m for m, _ in ai.catalog(OPENAI)["openai"]], ["gpt-6-luna", "gpt-9"])  # с ключом — доступные ему

    def test_keys_are_separate(self):
        """Ключи хранятся рядом, и чужому сервису ключ не уходит даже по ошибке."""
        folder = Path(self.tmp.name) / "conf"
        a, b = ai.Key(self.or_, folder), ai.Key(self.oa, folder)
        a.save(KEY); b.save(OPENAI)
        self.assertEqual((a.read(), b.read()), (KEY, OPENAI))
        for service, key in ((self.or_, OPENAI), (self.oa, KEY)):
            with self.assertRaisesRegex(ai.AiError, "не похоже на ключ"):
                ai.check(service, key)

    def test_words(self):
        for word, text, yes in (("собаки", "собака", 1), ("кот", "кот, трава", 1), ("кот", "котлета", 0), ("море", "моря", 1),
                                ("ёлка", "Елки", 1), ("машина", "машины", 1), ("чек", "человек", 0), ("дом", "домашний", 0),
                                ("собакой", "собака", 1), ("поездом", "поезд", 1), ("городом", "город", 1), ("красных", "красный", 1),
                                ("кошек", "кошка", 1), ("дверью", "дверь", 1), ("день", "дни", 1), ("цветы", "цветок", 1),
                                ("деревья", "дерево", 1), ("здания", "здание", 1), ("снимки", "снимок", 1), ("человека", "человек", 1),
                                ("уроки", "урок", 1), ("окон", "окно", 1), ("людей", "люди", 1), ("ребёнка", "ребёнок", 1),
                                ("голубой", "голубое", 1), ("горы", "город", 0), ("голубь", "голубое", 0), ("голубой", "голубь", 0),
                                ("поезд", "поездка", 0), ("кот", "кто", 0), ("лес", "лестница", 0), ("стол", "столовая", 0)):
            self.assertEqual(ai.matches(ai.words(word)[0], text), bool(yes), (word, text))


if __name__ == "__main__":
    unittest.main()
