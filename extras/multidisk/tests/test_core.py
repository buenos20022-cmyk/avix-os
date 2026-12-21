"""Проверки без интернета: аккаунты, меню Thunar, поиск, состав пакета. HOME — временная папка."""
import json, os, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HOME = tempfile.TemporaryDirectory()
os.environ["HOME"] = HOME.name
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import core  # noqa: E402
import sendto  # noqa: E402


def sign_in(provider, slot=0):
    account = core.Account(provider, slot)
    account.config.parent.mkdir(parents=True, exist_ok=True)
    token = json.dumps({"access_token": "proba", "expiry": "2099-01-01T00:00:00Z"})
    account.config.write_text(f"[{account.provider.remote}]\ntoken = {token}\n", encoding="utf-8")
    return account


class Accounts(unittest.TestCase):
    def setUp(self):
        for f in core.CONFIG_DIR.glob("*"):
            f.unlink()

    def test_config_is_in_temporary_home(self):
        self.assertTrue(str(core.CONFIG_DIR).startswith(HOME.name))

    def test_two_accounts_and_forget(self):
        self.assertEqual(core.accounts("google"), [])
        first, second = sign_in("google"), sign_in("google", 1)
        self.assertEqual([a.id for a in core.accounts("google")], ["google:0", "google:1"])
        self.assertEqual(core.accounts("onedrive"), [])
        self.assertEqual(core.free_slot("google"), 2)
        first.forget()
        self.assertEqual([a.id for a in core.accounts("google")], [second.id])
        self.assertEqual(core.free_slot("google"), 0)

    def test_account_by_id(self):
        self.assertEqual(core.account_by_id("google").id, "google:0")
        self.assertEqual(core.account_by_id("google:1").slot, 1)
        for bad in ("dropbox", "google:x", ""):
            self.assertIsNone(core.account_by_id(bad))


class SecondAccount(unittest.TestCase):
    """Второй аккаунт с тем же именем — другой аккаунт; тот же номер — повтор."""

    def setUp(self):
        for f in core.CONFIG_DIR.glob("*"):
            f.unlink()
        self.first, self.second = sign_in("google"), sign_in("google", 1)
        self.first.remember_name("Анна")
        people = {"google:0": {"name": "Анна", "login": "a@example.com", "ident": "1"}}
        self.offline = False

        class Client:
            def __init__(me, account):
                me.account = account

            def who(me):
                if self.offline:
                    raise RuntimeError("нет связи")
                return people[me.account.id]
        real, core.make_client = core.make_client, Client
        self.addCleanup(setattr, core, "make_client", real)

    def test_same_name_is_another_account(self):
        info = {"name": "Анна", "login": "b@example.com", "ident": "2"}
        self.assertIsNone(core.twin_of(self.second, info))
        self.assertEqual(core.label_for(self.second, info), "Анна (b@example.com)")

    def test_same_ident_is_repeat(self):
        info = {"name": "Анна", "login": "a@example.com", "ident": "1"}
        self.assertEqual(core.twin_of(self.second, info).id, "google:0")

    def test_no_answer_keeps_new_account(self):
        self.offline = True
        self.assertIsNone(core.twin_of(self.second, {"name": "Анна", "ident": "1"}))

    def test_single_account_has_plain_name(self):
        self.second.forget()
        self.assertEqual(core.label_for(self.first, {"name": "Анна", "login": "a@example.com"}), "Анна")

    def test_login_page_lets_choose_account(self):
        fake = Path(HOME.name, "bin")
        fake.mkdir(exist_ok=True)
        Path(fake, "rclone").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/args"\n')
        Path(fake, "rclone").chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{fake}:{old}"
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        for key, need in (("yandex", "force_confirm=yes"), ("google", "prompt=select_account"),
                          ("onedrive", "prompt=select_account")):
            core.RcloneLogin(key).run(lambda url: None)
            args = Path(HOME.name, "args").read_text().splitlines()
            self.assertIn(need, args[args.index("auth_url") + 1])


class Menu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.uca = Path(self.tmp.name, "Thunar", "uca.xml")

    def ids(self):
        return [a.findtext("unique-id") for a in ET.parse(self.uca).getroot()]

    def test_foreign_items_stay(self):
        self.uca.parent.mkdir()
        self.uca.write_text("<actions><action><name>Свой</name><unique-id>my-1</unique-id>"
                            "<command>true %f</command></action></actions>", encoding="utf-8")
        accounts = [core.Account("google", 1), core.Account("yandex"), core.Account("google")]
        self.assertTrue(sendto.update_menu(accounts, self.uca))
        self.assertEqual(self.ids(), ["my-1", "multidisk-send-yandex", "multidisk-send-google", "multidisk-send-google-1"])
        sendto.update_menu([], self.uca)
        self.assertEqual(self.ids(), ["my-1"])

    def test_broken_file_is_not_overwritten(self):
        self.uca.parent.mkdir()
        self.uca.write_text("<actions><action>", encoding="utf-8")
        self.assertFalse(sendto.update_menu([core.Account("yandex")], self.uca))
        self.assertEqual(self.uca.read_text(encoding="utf-8"), "<actions><action>")


class Search(unittest.TestCase):
    FILES = [{"type": "file", "name": n, "path": f"disk:{p}/{n}"} for p, n in
             (("/Отпуск", "Море.jpg"), ("/Отпуск/2026", "план.pdf"), ("", "Еще\u0308.txt"))]

    def names(self, text):
        return [i["name"] for i in core.search(self.FILES, text, core.KIND_ALL)]

    def test_case_folders_and_unicode(self):
        self.assertEqual(self.names("море"), ["Море.jpg"])
        self.assertEqual(self.names("отпуск"), ["Отпуск"])
        self.assertEqual(self.names("ещё"), ["Еще\u0308.txt"])

    def test_without_removed_folder(self):
        left = core.without(self.FILES, ["disk:/Отпуск"])
        self.assertEqual([i["name"] for i in left], ["Еще\u0308.txt"])


class Package(unittest.TestCase):
    def test_deb_has_every_module(self):
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["cp", "-r", *map(str, ROOT.glob("*.py")), str(ROOT / "icons"), t], check=True)
            subprocess.run([sys.executable, f"{t}/build_deb.py"], check=True, stdout=subprocess.DEVNULL)
            deb = next(Path(t).glob("*.deb"))
            subprocess.run(["dpkg-deb", "-x", str(deb), f"{t}/out"], check=True)
            for f in ROOT.glob("*.py"):
                if f.name != "build_deb.py":
                    self.assertEqual(Path(t, "out/opt/multidisk", f.name).read_bytes(), f.read_bytes(), f.name)


if __name__ == "__main__":
    unittest.main()
