#!/usr/bin/env python3
"""Менеджер приложений AVIX OS. Помощник — робот Викс: доставляет программы, следит за обновлениями, помогает.

Без пароля администратора, в папке пользователя:
  • Flathub — поиск, установка (`flatpak install --user`), удаление, обновление;
  • AppImage — «Добавить AppImage…»: файл кладётся в ~/Applications, ярлык — в меню;
  • веб-приложения Chromium — открыть, удалить (сам Chromium на это время должен быть закрыт).
С паролем администратора (окно системы, правило polkit org.avix.apt, помощник /usr/local/sbin/avix-apt):
  • программы Ubuntu (apt) — поиск, установка, удаление, обновление всех; ставятся для всех пользователей.
Только готовая команда с кнопкой «Скопировать»: Flatpak, поставленные для всех пользователей.

Каталог Flathub: `flatpak search` отвечает ~12 с (каждый раз читает каталог 53 МБ), поэтому каталог
разбирается сам раз в сутки (~1,5 с) в ~/.cache/avix-manager/flathub.json, поиск по нему мгновенный.
Викс двигается только при деле и 4 с после, не чаще 30 кадров/с; в покое картинка стоит — экран по RDP
не перерисовывается зря. Через 3 минуты без дела Викс засыпает.
"""
import glob
import grp
import gzip
import hashlib
import codecs
import fcntl
import json
import math
import os
import pty
import re
import select
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import xml.etree.ElementTree as ET

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROBOT = os.path.join(HERE, "robot")
HOME = os.path.expanduser("~")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache"), "avix-manager")
# flathub2.json: имя программы из <bundle> (в <id> у части программ «….desktop», flatpak так не ставит)
INDEX = os.path.join(CACHE, "flathub2.json")
FLAT = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "flatpak")
STREAM = os.path.join(FLAT, "appstream", "flathub", os.uname().machine, "active")      # x86_64 или aarch64
APPS = os.path.join(HOME, "Applications")
DATA = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
MENU = os.path.join(DATA, "applications")
ICONS = os.path.join(DATA, "icons", "avix-appimage")
FLATHUB_REPO = "https://dl.flathub.org/repo/flathub.flatpakrepo"
DAY = 24 * 3600
C = dict(os.environ, LC_ALL="C.UTF-8", LANG="C.UTF-8")      # вывод программ — для разбора, не для людей
# части оболочки: удалять их командой из Менеджера опасно, кнопки нет
CORE = re.compile(r"^(xfce4|xfwm4|xfdesktop4|xfconf|thunar|plank|libplank|lightdm|xrdp|xorgxrdp|xserver|ubuntu-|"
                  r"pipewire|pulseaudio|network-manager|policykit|gnome-keyring|dbus|systemd|python3|libgtk|gtk|avix)")


APT_HELPER = "/usr/local/sbin/avix-apt"


def desktop_info(path):
    """DesktopAppInfo или None: на кривых ярлыках (kcm_trash.desktop, org.kde.kded5.desktop из пакетов KDE,
    пришли с Falkon) PyGObject бросает TypeError «constructor returned NULL» — раньше это роняло список."""
    try:
        return Gio.DesktopAppInfo.new_from_filename(path)
    except TypeError:
        return None


def package_app(pkg):
    """Ярлык программы из пакета Ubuntu (для кнопки «Открыть»), если он есть."""
    _c, out, _e = run(["dpkg-query", "-L", pkg], 20)
    for f in out.splitlines():
        if f.startswith("/usr/share/applications/") and f.endswith(".desktop"):
            try:
                app = Gio.DesktopAppInfo.new_from_filename(f)
                if app and app.should_show():
                    return app
            except TypeError:
                pass
    return None


def run(cmd, timeout=600):
    """Команда без окна: (код, вывод, ошибки)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=C, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def later(fn, *a):
    GLib.idle_add(lambda: fn(*a) and False)


def in_thread(work, done=None):
    def go():
        try:
            r = work()
        except Exception as e:      # noqa: BLE001 — показать ошибку Викса, а не уронить окно
            r = e
        if done:
            later(done, r)
    threading.Thread(target=go, daemon=True).start()


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FLAT_ROW = re.compile(r"^(\d+)\.\s+(?:\[.\]\s+)?([A-Za-z0-9_.-]+\.[A-Za-z0-9_.-]+)\s")   # « 2.  org.kde.Platform  6.8  i …»
FLAT_STEP = re.compile(r"\s(\d+)/(\d+)…")                                              # «Установка 2/3… ███ 45%»
FLAT_PCT = re.compile(r"(\d{1,3})%")


def flat_part(ref, app_id, app_name):
    """Понятное название части установки Flatpak."""
    if ref == app_id:
        return app_name
    if ref.endswith(".Locale"):
        base = ref[:-len(".Locale")]
        return "переводы" + ("" if base == app_id else " библиотек")
    for key, text in (("org.kde.Platform", "библиотеки KDE"), ("org.gnome.Platform", "библиотеки GNOME"),
                      (".GL.", "драйверы графики"), ("GL32", "драйверы графики"), ("codecs", "кодеки видео"),
                      ("ffmpeg", "кодеки видео"), ("Gtk3theme", "тема оформления"), ("openh264", "кодек видео"),
                      ("org.freedesktop.Platform", "основные библиотеки"), ("org.freedesktop.Sdk", "основные библиотеки")):
        if key in ref:
            return text
    return ref


def last_line(text):
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    return lines[-1][:200] if lines else ""


# Разделы для кнопок над результатами: категории freedesktop из каталогов AppStream (у Ubuntu и у Flathub одни и те же)
CATEGORIES = [
    ("Все", None),
    ("Игры", {"Game"}),
    ("Офис", {"Office"}),
    ("Графика и фото", {"Graphics", "Photography"}),
    ("Музыка и видео", {"AudioVideo", "Audio", "Video"}),
    ("Интернет", {"Network"}),
    ("Учёба и наука", {"Education", "Science"}),
    ("Разработка", {"Development"}),
    ("Система", {"System", "Settings", "Utility"}),
]


def in_category(a, cat):
    return cat is None or not cat.isdisjoint(a.get("cat") or ())


# ---------------------------------------------------------------- каталог Flathub
class Flathub:
    def __init__(self):
        self.apps = []
        self.ready = False

    def has_remote(self):
        code, out, _e = run(["flatpak", "remotes", "--user", "--columns=name"])
        return code == 0 and "flathub" in out.split()

    def prepare(self, say):
        """Свой каталог Flathub у пользователя: подключить, обновить раз в сутки, разобрать. Долго — в потоке."""
        if not self.has_remote():
            say("Подключаю каталог Flathub. Это один раз: около 120 МБ и полминуты.")
            code, _o, err = run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB_REPO], 120)
            if code:
                raise RuntimeError("Каталог Flathub не подключился: " + last_line(err))
        xml_path = os.path.join(STREAM, "appstream.xml")
        gz_path = xml_path + ".gz"
        have = xml_path if os.path.exists(xml_path) else gz_path if os.path.exists(gz_path) else None
        checked = False
        if not have or not os.path.exists(INDEX) or time.time() - os.path.getmtime(INDEX) > DAY:
            if have:
                say("Обновляю каталог Flathub…")
            code, _o, err = run(["flatpak", "update", "--user", "--appstream", "flathub"], 600)
            if code and not have:
                raise RuntimeError("Каталог Flathub не скачался: " + last_line(err))
            have = xml_path if os.path.exists(xml_path) else gz_path if os.path.exists(gz_path) else None
            checked = not code
        self.load()
        stale = self.apps and "cat" not in self.apps[0]          # каталог собран до разделов
        # Дата самих файлов каталога всегда 1970 год (так их кладёт flatpak), поэтому новый ли каталог, видно по ссылке
        # active. По дате файла список не обновлялся никогда, а каталог качался при каждом запуске (21.12.2026).
        if have and (stale or not os.path.exists(INDEX) or os.path.getmtime(INDEX) < os.lstat(STREAM).st_mtime):
            self.build(have)
            self.load()
        elif checked and os.path.exists(INDEX):
            os.utime(INDEX)          # нового нет: следующая проверка через сутки

    @staticmethod
    def build(path):
        apps = []
        lang = "{http://www.w3.org/XML/1998/namespace}lang"
        f = gzip.open(path) if path.endswith(".gz") else open(path, "rb")
        with f:
            for _ev, el in ET.iterparse(f):
                if el.tag != "component":
                    continue
                if el.get("type") in ("desktop-application", "desktop", "console-application"):
                    bundle = el.findtext("bundle") or ""
                    if bundle.startswith("app/"):
                        a = {"id": bundle.split("/")[1], "name": "", "ru": "", "sum": "", "sru": "",
                             "icon": "", "con": el.get("type") == "console-application"}
                        for n in el.findall("name"):
                            a["ru" if n.get(lang) == "ru" else "name" if not n.get(lang) else "_"] = (n.text or "").strip()
                        for n in el.findall("summary"):
                            a["sru" if n.get(lang) == "ru" else "sum" if not n.get(lang) else "_"] = (n.text or "").strip()
                        for n in el.findall("icon"):
                            if n.get("type") == "cached" and (n.get("height") in ("64", None) or not a["icon"]):
                                a["icon"] = (n.text or "").strip()
                        a.pop("_", None)
                        a["cat"] = [(c.text or "").strip() for c in el.findall("categories/category")]
                        if a["name"]:
                            apps.append(a)
                el.clear()
        os.makedirs(CACHE, exist_ok=True)
        tmp = INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(apps, f, ensure_ascii=False)
        os.replace(tmp, INDEX)
        try:
            os.remove(os.path.join(CACHE, "flathub.json"))     # прежний каталог с именами из <id>
        except OSError:
            pass

    def load(self):
        try:
            with open(INDEX, encoding="utf-8") as f:
                self.apps = json.load(f)
        except (OSError, ValueError):
            self.apps = []
        self.ready = bool(self.apps)

    def search(self, q, limit=40, cat=None):
        q = q.lower().strip()
        found = []
        apps = [a for a in self.apps if in_category(a, cat)]
        if q:
            apps = narrow(apps, q, lambda a: (a["ru"] + " " + a["name"]).lower(),
                          lambda a: " ".join((a["ru"], a["name"], a["id"], a["sru"], a["sum"])).lower())
        for a in apps:
            names = (a["ru"].lower(), a["name"].lower())
            score = 0
            for n in names:
                if n == q:
                    score = max(score, 100)
                elif n.startswith(q):
                    score = max(score, 70)
                elif q in n:
                    score = max(score, 50)
            if q in a["id"].lower():
                score = max(score, 40)
            score -= 15 * a["con"] + len(a["name"]) / 100
            found.append((score, a))
        if q:
            found.sort(key=lambda x: -x[0])
        else:                                   # только раздел — по алфавиту, консольные в конце
            found.sort(key=lambda x: (x[1]["con"], (x[1]["ru"] or x[1]["name"]).lower()))
        return [a for _s, a in found[:limit]]

    @staticmethod
    def icon(a):
        for size in ("64x64", "128x128"):
            p = os.path.join(STREAM, "icons", size, a.get("icon") or "")
            if a.get("icon") and os.path.isfile(p):
                return p
        return None


def flatpak_installed():
    """{id: (installation, имя, версия)} для приложений Flatpak."""
    code, out, _e = run(["flatpak", "list", "--app", "--columns=application,installation,name,version"])
    got = {}
    for line in out.splitlines() if code == 0 else []:
        f = line.split("\t")
        if len(f) >= 3:
            got[f[0]] = (f[1], f[2], f[3] if len(f) > 3 else "")
    return got


APT = {"rows": None}
APT_LOCK = threading.Lock()


def apt_list():
    """Все пакеты Ubuntu [(имя, описание, текст для поиска)]: `apt-cache search .` один раз (~1 с, ~90 тыс. строк).
    Раньше на каждую букву запускался `apt-cache search` (~2 с, по букве — параллельно), и список ждал его."""
    with APT_LOCK:
        if APT["rows"] is None:
            code, out, _e = run(["apt-cache", "search", "."], 120)
            if code:
                return []
            rows = []
            for line in out.splitlines():
                name, _, summary = line.partition(" - ")
                name = name.strip()
                if name:
                    rows.append((name, summary.strip(), (name + " " + summary).lower()))
            APT["rows"] = rows
        return APT["rows"]


def dpkg_state(names):
    """{пакет: установлен ли}."""
    state = {}
    if names:
        _c, out, _e = run(["dpkg-query", "-W", "-f", "${Package}\t${db:Status-Abbrev}\n"] + list(names))
        for line in out.splitlines():
            p, _, st = line.partition("\t")
            state[p] = st.startswith("ii")
    return state


def narrow(rows, q, name, text, names_only=False):
    """Оставить подходящее к запросу, лучшее сверху: слово названия начинается с запроса («chr» — Chromium), запрос внутри
    названия (office — LibreOffice), слово описания начинается с запроса. Совпадения в середине слов описания («chr» —
    synchronize) — только если больше ничего нет: в них тонуло нужное (владелец, 19.12.2026).
    names_only — при совпадениях в названиях описания не показывать (библиотеки и прочие пакеты)."""
    words = q.lower().split()
    starts = [re.compile(r"(?<![^\W_])" + re.escape(w)) for w in words]
    tiers = ([], [], [], [])
    for r in rows:
        t = text(r)
        if not all(w in t for w in words):
            continue
        n = name(r)
        if all(w in n for w in words):
            tiers[0 if all(p.search(n) for p in starts) else 1].append(r)
        else:
            tiers[2 if all(p.search(t) for p in starts) else 3].append(r)
    named = tiers[0] + tiers[1]
    return named if named and names_only else named + tiers[2] or tiers[3]


def apt_search(q, limit=25, skip=()):
    ql = q.lower()
    rows = narrow([r for r in apt_list() if r[0] not in skip], q, lambda r: r[0].lower(), lambda r: r[2], True)
    rows = [(n, s) for n, s, _t in rows]
    rows.sort(key=lambda r: (r[0] != ql, not r[0].startswith(ql), ql not in r[0], len(r[0])))
    rows = rows[:limit]
    state = dpkg_state(r[0] for r in rows)
    return [{"src": "apt", "id": n, "name": n, "summary": s, "installed": "system" if state.get(n) else None}
            for n, s in rows]


# Администратор ли этот пользователь (группа sudo): остальным программы Ubuntu без чужого пароля не поставить
def my_groups():
    names = set()
    for g in os.getgroups():
        try:
            names.add(grp.getgrgid(g).gr_name)
        except KeyError:
            pass
    return names


ADMIN = os.getuid() == 0 or bool(my_groups() & {"sudo", "admin"})
# «Назначенный администратор» (группа avix-apps): программы Ubuntu ставит и удаляет своим паролем, систему не меняет
DELEGATE = not ADMIN and "avix-apps" in my_groups()
HELPER = APT_HELPER + "-apps" if DELEGATE else APT_HELPER
WHOSE = "ваш пароль" if DELEGATE else "пароль администратора"


# Программы Ubuntu (не библиотеки и не дополнения) — из каталога AppStream, который apt кладёт в /var/lib/app-info:
# название и описание (по-русски, если есть), ключевые слова, значок 64x64. Разбор ~90 тыс. строк YAML — пара
# секунд, поэтому один раз: итог в ~/.cache/avix-manager/ubuntu-apps.json, пока каталог не обновится.
APPINFO = "/var/lib/app-info"
UBU = {"rows": None}
UBU_LOCK = threading.Lock()


def parse_dep11(path, out):
    origin, doc, key, sub = "", {}, None, None

    def flush():
        pkg = doc.get("pkg")
        if doc.get("type") != "desktop-application" or not pkg:
            return
        names, sums = doc.get("Name", {}), doc.get("Summary", {})
        icon = None
        for name in doc.get("icons", []):
            for size in ("64x64", "48x48", "128x128"):
                f = os.path.join(APPINFO, "icons", origin, size, name)
                if os.path.isfile(f):
                    icon = f
                    break
            if icon:
                break
        old = out.get(pkg)
        if old and old["icon"] and not icon:      # у пакета несколько программ — оставляем ту, что со значком
            return
        name = names.get("ru") or names.get("C") or pkg
        summary = sums.get("ru") or sums.get("C") or ""
        text = " ".join([pkg, *names.values(), *sums.values(), *doc.get("kw", [])]).lower()
        out[pkg] = {"pkg": pkg, "name": name, "summary": summary, "icon": icon, "text": text,
                    "cat": doc.get("cat", [])}

    def value(v):
        v = v.strip()
        if v in (">-", ">", "|", "|-"):
            return ""
        if len(v) > 1 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1].replace("''", "'")
        return v

    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if line == "---":
                flush()
                doc, key, sub = {}, None, None
                continue
            if line and line[0] not in " -":
                key, _, v = line.partition(":")
                sub = None
                v = v.strip()
                if key == "Origin":
                    origin = v
                elif key == "Type":
                    doc["type"] = v
                elif key == "Package":
                    doc["pkg"] = value(v)
                continue
            st = line.strip()
            if key in ("Name", "Summary") and line.startswith("  ") and not line.startswith("   "):
                lang, _, v = st.partition(":")
                if lang in ("C", "ru"):
                    v = value(v)
                    if v:
                        doc.setdefault(key, {})[lang] = v
            elif key == "Categories" and st.startswith("- "):
                doc.setdefault("cat", []).append(value(st[2:]))
            elif key == "Keywords":
                if not st.startswith("-") and st.endswith(":"):
                    sub = st[:-1]
                elif st.startswith("- ") and sub in ("C", "ru"):
                    doc.setdefault("kw", []).append(value(st[2:]))
            elif key == "Icon":
                if not st.startswith("-") and st.endswith(":") and not st.startswith("name"):
                    sub = st[:-1]
                elif sub == "cached" and st.startswith("- name:"):
                    doc.setdefault("icons", []).append(value(st[7:]))
    flush()


def ubuntu_apps():
    with UBU_LOCK:
        if UBU["rows"] is not None:
            return UBU["rows"]
        files = sorted(glob.glob(os.path.join(APPINFO, "yaml", "*.yml.gz")))
        stamp = max((os.path.getmtime(f) for f in files), default=0)
        cache = os.path.join(CACHE, "ubuntu-apps.json")
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("stamp") == stamp and data.get("files") == len(files) and data.get("v") == 3:
                UBU["rows"] = data["rows"]
                return UBU["rows"]
        except (OSError, ValueError):
            pass
        out = {}
        # сначала основной выпуск, потом security/backports: более новые записи заменяют старые
        for f in sorted(files, key=lambda f: ("security" in f or "backports" in f, f)):
            try:
                parse_dep11(f, out)
            except (OSError, EOFError):
                pass
        rows = sorted(out.values(), key=lambda a: a["name"].lower())
        try:
            os.makedirs(CACHE, exist_ok=True)
            tmp = cache + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"v": 3, "stamp": stamp, "files": len(files), "rows": rows}, f, ensure_ascii=False)
            os.replace(tmp, cache)
        except OSError:
            pass
        UBU["rows"] = rows
        return rows


UBUNTU_SKIP = {"steam-installer"}     # не ставится без i386 (Steam есть в Flathub)


# Программы из подключённых AVIX источников без каталога AppStream: без этого Chromium оказался бы внизу, среди библиотек
EXTRA_APPS = [{"pkg": "chromium", "name": "Chromium", "summary": "Браузер: основа Google Chrome, без служб Google",
               "icon": "/usr/share/icons/hicolor/128x128/apps/chromium.png",
               "text": "chromium chrome браузер интернет browser web", "cat": ["Network", "WebBrowser"]}]


def extra_apps():
    have = {n for n, _s, _t in apt_list()}
    return [a for a in EXTRA_APPS if a["pkg"] in have]


def ubuntu_app_search(q, limit=20, cat=None):
    ql = q.lower()
    rows = [a for a in ubuntu_apps() + extra_apps() if a["pkg"] not in UBUNTU_SKIP and in_category(a, cat)]
    if ql:
        rows = narrow(rows, q, lambda a: (a["name"] + " " + a["pkg"]).lower(),
                      lambda a: a["name"].lower() + " " + a["text"])
    rows.sort(key=lambda a: (a["name"].lower() != ql and a["pkg"] != ql, not a["name"].lower().startswith(ql),
                             ql not in a["name"].lower() and ql not in a["pkg"], a["icon"] is None, len(a["name"])))
    if not ql:                      # только раздел — по алфавиту
        rows.sort(key=lambda a: a["name"].lower())
    rows = rows[:limit]
    state = dpkg_state(a["pkg"] for a in rows)
    return [{"src": "apt", "id": a["pkg"], "name": a["name"], "summary": a["summary"], "icon": a["icon"],
             "installed": "system" if state.get(a["pkg"]) else None} for a in rows]


def ubuntu_search(q, cat=None):
    """(программы Ubuntu со значками, прочие пакеты Ubuntu). Выбран раздел — только программы: у пакетов разделов нет."""
    apps = ubuntu_app_search(q, 20 if q else 150, cat)
    if cat is not None or not q:
        return apps, []
    return apps, apt_search(q, 15, {a["id"] for a in apps})


def desktop_apps():
    """Программы Ubuntu с ярлыками в меню: [(пакет, DesktopAppInfo)]."""
    files = sorted(glob.glob("/usr/share/applications/*.desktop"))
    _c, out, _e = run(["dpkg-query", "-S"] + files) if files else (0, "", "")
    owner = {}
    for line in out.splitlines():
        pkgs, _, path = line.partition(": ")
        if path:
            owner[path.strip()] = pkgs.split(",")[0].strip()
    apps = []
    for f in files:
        info = desktop_info(f)
        # «Браузер», «Терминал», «Почта», «Файлы» из xfce4-settings — не программы, а ярлыки на выбранную
        # по умолчанию (exo-open --launch WebBrowser…): в списке они выглядят как лишний браузер
        if (info.get_commandline() or "").startswith("exo-open --launch") if info else False:
            continue
        if info and info.should_show() and f in owner:
            apps.append((owner[f], info))
    apps.sort(key=lambda x: x[1].get_name().lower())
    return apps


# ---------------------------------------------------------------- Викс
class Vix(Gtk.DrawingArea):
    POSES = ["idle", "greeting", "search", "thinking", "install", "remove", "success", "error",
             "wink", "cheer", "curious", "idea", "card", "rush", "gift", "sleep"]

    def __init__(self):
        super().__init__()
        self.set_size_request(240, 192)
        self.frames = {}
        self.pose, self.old, self.fade = "greeting", None, 1.0
        self.busy = False
        self.until = time.monotonic() + 4
        self.last_deed = time.monotonic()
        self.t0 = time.monotonic()
        self.timer = None
        self.back = None
        self.connect("draw", self.on_draw)
        self.connect("map", lambda *_a: self.wake())
        GLib.timeout_add_seconds(20, self.doze)

    def frame(self, name):
        if name not in self.frames:
            try:
                self.frames[name] = cairo.ImageSurface.create_from_png(os.path.join(ROBOT, name + ".png"))
            except (cairo.Error, OSError):
                self.frames[name] = None
        return self.frames[name]

    def show_pose(self, pose, hold=None):
        """Сменить позу плавно; hold — через сколько секунд вернуться к «idle»."""
        self.last_deed = time.monotonic()
        if self.back:
            GLib.source_remove(self.back)
            self.back = None
        if pose != self.pose:
            self.old, self.pose, self.fade = self.pose, pose, 0.0
        if hold:
            self.back = GLib.timeout_add(int(hold * 1000), self.rest)
        self.wake()

    def rest(self):
        self.back = None
        if not self.busy:
            self.show_pose("idle")
        return False

    def working(self, on, pose="rush"):
        self.busy = on
        if on:
            self.show_pose(pose)
        self.wake()

    def wake(self, secs=4):
        self.until = max(self.until, time.monotonic() + secs)
        if self.timer is None and self.get_mapped():
            self.timer = GLib.timeout_add(33, self.tick)        # не чаще 30 кадров/с

    def doze(self):
        if not self.busy and time.monotonic() - self.last_deed > 180 and self.pose != "sleep":
            self.old, self.pose, self.fade = self.pose, "sleep", 0.0
            self.wake(2)
        return True

    def tick(self):
        win = self.get_toplevel()
        hidden = not self.get_mapped() or (win.get_window() and
                                            win.get_window().get_state() & Gdk.WindowState.ICONIFIED)
        t = time.monotonic() - self.t0
        calm = abs(math.sin(t * 2 * math.pi / 2.6)) < 0.12
        if hidden or (not self.busy and time.monotonic() > self.until and self.fade >= 1 and calm):
            self.timer = None
            self.queue_draw()
            return False
        self.fade = min(1.0, self.fade + 0.12)
        self.queue_draw()
        return True

    def on_draw(self, _w, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        moving = self.timer is not None and self.pose != "sleep"
        t = time.monotonic() - self.t0
        dy = 4 * math.sin(t * 2 * math.pi / 2.6) if moving else 0
        tilt = (0.035 if self.busy else 0.015) * math.sin(t * 2 * math.pi / 3.7) if moving else 0
        k = min(w / 320, h / 256)
        for name, alpha in ((self.old, 1 - self.fade), (self.pose, self.fade)):
            img = self.frame(name) if name else None
            if not img or alpha <= 0:
                continue
            cr.save()
            cr.translate(w / 2, h / 2 + dy)
            cr.rotate(tilt)
            cr.scale(k, k)
            cr.translate(-160, -128)
            cr.set_source_surface(img, 0, 0)
            cr.get_source().set_filter(cairo.FILTER_GOOD)
            cr.paint_with_alpha(alpha)
            cr.restore()


# ---------------------------------------------------------------- окно
CSS = b"""
.vix-panel { background-image: linear-gradient(180deg, #0d1a52, #0a1440); }
.vix-bubble { background-color: rgba(92, 224, 255, 0.13); border-radius: 14px; padding: 12px 14px; }
.vix-panel label { color: #ffffff; }
.vix-panel label.vix-name { color: #5ce0ff; font-weight: 700; font-size: 120%; }
.src { color: #6b7aa8; font-size: 90%; }
.command { font-family: monospace; background-color: rgba(10, 20, 64, 0.08); border-radius: 6px; padding: 6px 8px; }
.section { font-weight: 700; font-size: 110%; margin-top: 10px; }
"""


class Manager(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Менеджер приложений")
        self.set_default_size(1000, 640)
        self.set_icon_name("avix-manager")
        self.hub = Flathub()
        self.installed = {}
        self.query_no = 0
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        root = Gtk.Box()
        self.add(root)
        # слева Викс и его слова
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=14)
        left.set_size_request(270, -1)
        panel = Gtk.Box()
        panel.get_style_context().add_class("vix-panel")
        panel.pack_start(left, True, True, 0)
        root.pack_start(panel, False, False, 0)
        self.vix = Vix()
        left.pack_start(self.vix, False, False, 0)
        name = Gtk.Label(label="Викс", xalign=0)
        name.get_style_context().add_class("vix-name")
        left.pack_start(name, False, False, 0)
        self.words = Gtk.Label(xalign=0, yalign=0, wrap=True, max_width_chars=28, selectable=False)
        self.words.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        bubble = Gtk.Box()
        bubble.get_style_context().add_class("vix-bubble")
        bubble.pack_start(self.words, True, True, 0)
        left.pack_start(bubble, False, False, 0)

        # справа вкладки
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        root.pack_start(right, True, True, 0)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switch = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER)
        right.pack_start(switch, False, False, 0)
        right.pack_start(self.stack, True, True, 0)
        self.stack.add_titled(self.search_page(), "search", "Поиск")
        self.stack.add_titled(self.installed_page(), "installed", "Установленные")
        self.stack.add_titled(self.updates_page(), "updates", "Обновления")
        self.stack.connect("notify::visible-child-name", self.on_page)

        self.say("Привет! Я Викс. Доставляю программы, слежу за обновлениями и помогаю с установленными. "
                 "Напишите, что нужно: «фото», «видео», «telegram»…", "greeting", 5)
        self.show_all()
        self.vix.working(True, "rush")
        in_thread(lambda: self.hub.prepare(lambda t: later(self.say, t, "rush")), self.hub_ready)
        in_thread(apt_list)
        in_thread(ubuntu_apps)

    # --- Викс говорит
    def say(self, text, pose=None, hold=None):
        self.words.set_text(text)
        if pose:
            self.vix.show_pose(pose, hold)
        else:
            self.vix.wake()

    def hub_ready(self, r):
        self.vix.working(False)
        if isinstance(r, Exception):
            self.say(f"{r}\nПрограммы Ubuntu ищу как обычно. Проверьте интернет и откройте меня снова.", "error", 6)
        else:
            self.say(f"Каталог готов: {len(self.hub.apps)} программ Flathub. Что найти?", "wink", 4)
            if self.entry.get_text().strip():
                self.on_search(self.entry)
        self.entry.grab_focus()

    def on_page(self, *_a):
        page = self.stack.get_visible_child_name()
        if page == "installed":
            self.fill_installed()
        elif page == "updates" and not self.checked:
            self.check_updates()

    # ------------------------------------------------------------ поиск
    def search_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.entry = Gtk.SearchEntry(placeholder_text="Название или для чего: «редактор фото», «vlc», «торрент»")
        self.entry.connect("search-changed", self.on_typed)      # ищет сам, пока печатают (с 2 букв)
        # AVIX Punto держит набираемое слово у себя до пробела или Enter: в поле его ещё нет и search-changed молчит
        self.draft, self.draft_timer, self.asked = "", 0, None
        self.entry.connect("preedit-changed", self.on_draft)
        self.entry.connect("activate", self.on_search)           # Enter — искать сейчас же
        line = Gtk.Box(spacing=6)
        line.pack_start(self.entry, True, True, 0)
        find = Gtk.Button(label="Найти")
        find.get_style_context().add_class("suggested-action")
        find.connect("clicked", lambda *_a: self.on_search(self.entry))
        line.pack_start(find, False, False, 0)
        box.pack_start(line, False, False, 0)
        # Flathub (песочница) — по умолчанию скрыт (решение владельца 17.12.2026): обычный выбор — пакеты Ubuntu
        self.sandbox = Gtk.CheckButton(label="Показать программы-песочницы Flathub (свежие версии, ставятся только вам)")
        self.sandbox.set_active(not ADMIN and not DELEGATE)       # без прав администратора доступен только Flathub — показываем сразу
        self.sandbox.connect("toggled", lambda *_a: self.on_search(self.entry))
        # разделы: «Игры», «Офис»… — показывают программы раздела, вместе с поиском сужают его
        self.cat, self.cat_label = None, "Все"
        cats = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False, column_spacing=4,
                           row_spacing=4, max_children_per_line=9)
        first = None
        for label, cat in CATEGORIES:
            b = Gtk.RadioButton.new_with_label_from_widget(first, label)
            b.set_mode(False)                  # кнопка, а не кружок
            first = first or b
            b.connect("toggled", self.on_category, label, cat)
            cats.add(b)
        box.pack_start(cats, False, False, 0)
        box.pack_start(self.sandbox, False, False, 0)
        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.add(self.results)
        box.pack_start(scroll, True, True, 0)
        return box

    def on_category(self, button, label, cat):
        if not button.get_active():
            return
        self.cat, self.cat_label = cat, label
        self.on_search(self.entry)

    def on_draft(self, _entry, draft):
        self.draft = draft
        if self.draft_timer:
            GLib.source_remove(self.draft_timer)
        self.draft_timer = GLib.timeout_add(200, self.draft_search)

    def draft_search(self):
        self.draft_timer = 0
        self.on_typed()
        return False

    def on_typed(self, *_a):
        if self.typed() != self.asked:      # иначе слово просто передано полю — ответ уже на экране
            self.on_search(self.entry)

    def typed(self):
        """Текст поля вместе со словом, которое ещё набирают."""
        text, at = self.entry.get_text(), self.entry.get_position()
        return (text[:at] + self.draft + text[at:]).strip()

    def on_search(self, entry):
        q = self.typed()
        self.asked = q
        cat = self.cat
        self.query_no += 1
        number = self.query_no
        for r in self.results.get_children():
            r.destroy()
        if len(q) < 2 and cat is None:
            return
        if len(q) < 2:
            q = ""
        self.say(f"Ищу «{q}»…" if q else f"Собираю раздел «{self.cat_label}»…", "search")

        def work():
            inst = flatpak_installed()
            hub = [{"src": "flathub", "id": a["id"], "name": a["ru"] or a["name"], "summary": a["sru"] or a["sum"],
                    "icon": Flathub.icon(a), "installed": inst.get(a["id"], (None,))[0]}
                   for a in self.hub.search(q, 40 if q else 150, cat)]
            return inst, hub
        in_thread(work, lambda r: self.found(r, number, q))

    def found(self, r, number, q):
        if number != self.query_no:         # уже ищут другое
            return
        if isinstance(r, Exception):
            self.say(f"Поиск не вышел: {r}", "error", 5)
            return
        self.installed, hub = r
        # Ubuntu первым (решение владельца 17.12.2026): обычные пакеты для всех, с паролем администратора;
        # Flathub ниже — свежее, но в песочнице. Поиск по Ubuntu в памяти — доли секунды, ждём его и рисуем оба.
        cat = self.cat
        in_thread(lambda: ubuntu_search(q, cat), lambda a: self.found_apt(a, number, q, hub))

    def found_apt(self, apt, number, q, hub):
        if number != self.query_no:         # уже ищут другое
            return
        apps, apt = ([], []) if isinstance(apt, Exception) else apt
        hidden = 0 if self.sandbox.get_active() else len(hub)
        if hidden:
            hub = []
        groups = [("Ubuntu — для всех пользователей, " + ("спрошу " + WHOSE if ADMIN or DELEGATE else
                                                          "нужен пароль администратора"), apps),
                  ("Flathub — свежие версии, в песочнице; ставлю только вам, без пароля", hub)]
        for title, items in groups if ADMIN or DELEGATE else reversed(groups):     # обычному пользователю сверху то, что он поставит сам
            if items:
                self.results.add(self.header(title))
                for item in items:
                    self.results.add(self.row(item))
        if DELEGATE:     # назначенному администратору — только программы
            apt = []
        if apt:          # библиотеки, дополнения, программы без ярлыка — ниже всех
            self.results.add(self.header("Другие пакеты Ubuntu — дополнения, библиотеки, программы для терминала"))
            for item in apt:
                self.results.add(self.row(item))
        self.results.show_all()
        apt = apps + apt
        where = f" в разделе «{self.cat_label}»" if self.cat is not None else ""
        if not hub and not apt and hidden:
            self.say(f"В Ubuntu такого нет, а в песочнице Flathub есть: {hidden}. Отметьте галочку "
                     "«Показать программы-песочницы».", "curious", 8)
        elif not hub and not apt and not q:
            self.say(f"В разделе «{self.cat_label}» пусто.", "curious", 5)
        elif not q:
            self.say(f"Раздел «{self.cat_label}»: программ {len(apps) + len(hub)}. Можно сузить поиском.", "idea", 4)
        elif not hub and not apt:
            self.say(f"По «{q}»{where} ничего нет. Попробуйте другое слово или по-английски: «photo», «music».", "curious", 5)
        elif hidden or not self.sandbox.get_active():
            more = f" Ещё {hidden} — в песочнице Flathub: отметьте галочку, чтобы увидеть." if hidden else ""
            self.say(f"Нашёл: {len(apt)}. Ставлю для всех пользователей, спрошу {WHOSE}.{more}",
                     "idea", 6)
        elif not self.hub.ready:
            self.say(f"Нашёл в Ubuntu: {len(apt)}. Каталог Flathub ещё готовится.", "idea", 4)
        else:
            self.say(f"Нашёл: Ubuntu {len(apt)}, Flathub {len(hub)}. Программы Ubuntu ставлю для всех "
                     f"(спрошу {WHOSE}), Flathub — только вам.", "idea", 4)

    @staticmethod
    def header(text):
        r = Gtk.ListBoxRow(activatable=False, selectable=False)
        lab = Gtk.Label(label=text, xalign=0, margin_top=8, margin_bottom=2, margin_start=6)
        lab.get_style_context().add_class("section")
        r.add(lab)
        return r

    def row(self, item):
        r = Gtk.ListBoxRow(activatable=False, selectable=False)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=6)
        line = Gtk.Box(spacing=10)
        outer.pack_start(line, False, False, 0)
        icon = None
        if item.get("icon") and os.path.isfile(item["icon"]):
            try:
                icon = Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(item["icon"], 48, 48))
            except GLib.Error:
                icon = None
        if icon is None:
            icon = Gtk.Image.new_from_icon_name(item.get("icon_name") or (
                "application-x-executable" if item["src"] == "appimage" else "package-x-generic"), Gtk.IconSize.DIALOG)
            icon.set_pixel_size(48)
        line.pack_start(icon, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name = Gtk.Label(xalign=0)
        name.set_markup(f"<b>{GLib.markup_escape_text(item['name'])}</b>")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        summary = Gtk.Label(label=item.get("summary") or "", xalign=0)
        summary.set_ellipsize(Pango.EllipsizeMode.END)
        src = Gtk.Label(label=self.where(item), xalign=0)
        src.get_style_context().add_class("src")
        for x in (name, summary, src):
            text.pack_start(x, False, False, 0)
        line.pack_start(text, True, True, 0)
        buttons = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        line.pack_start(buttons, False, False, 0)
        extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        outer.pack_start(extra, False, False, 0)
        r.add(outer)
        r.item, r.buttons, r.extra, r.src = item, buttons, extra, src
        self.fill_buttons(r)
        return r

    @staticmethod
    def where(item):
        return {"flathub": "Flathub · " + item["id"], "apt": "Ubuntu · пакет " + item["id"],
                "appimage": "AppImage · " + item.get("path", ""), "webapp": "Веб-приложение · Chromium", "desktop": "Ubuntu · пакет " + item["id"]}.get(
            item["src"], item["src"]) + {"user": " · установлена у вас", "system": " · установлена для всех"}.get(
            item.get("installed"), "")

    def fill_buttons(self, r):
        for b in r.buttons.get_children():
            b.destroy()
        item = r.item
        r.src.set_text(self.where(item))        # «установлена у вас» появляется сразу после установки
        add = lambda label, fn, style=None: self.button(r.buttons, label, fn, style)   # noqa: E731
        src, inst = item["src"], item.get("installed")
        if src == "flathub":
            if inst:
                add("Открыть", lambda *_a: self.launch_flatpak(item))
            if inst == "user":
                add("Удалить", lambda *_a: self.remove_flatpak(r), "destructive-action")
            elif inst == "system":
                add("Как удалить", lambda *_a: self.command(r, f"sudo flatpak uninstall -y {item['id']}", "удалить"))
            else:
                add("Установить", lambda *_a: self.install_flatpak(r), "suggested-action")
        elif src in ("apt", "desktop"):
            if item.get("app"):
                add("Открыть", lambda *_a: item["app"].launch([], None))
            if inst:
                if CORE.match(item["id"]):
                    lab = Gtk.Label(label="часть системы")
                    lab.get_style_context().add_class("src")
                    r.buttons.pack_start(lab, False, False, 0)
                else:
                    add("Удалить", lambda *_a: self.remove_apt(r), "destructive-action")
            else:
                add("Установить", lambda *_a: self.install_apt(r), "suggested-action")
        elif src == "upgrade":
            add("Обновить", lambda *_a: self.upgrade_apt(r), "suggested-action")
        elif src == "appimage":
            if item.get("app"):
                add("Открыть", lambda *_a: item["app"].launch([], None))
            add("Удалить", lambda *_a: self.remove_appimage(r), "destructive-action")
        elif src == "webapp":
            add("Открыть", lambda *_a: item["app"].launch([], None))
            add("Удалить", lambda *_a: self.remove_webapp(r), "destructive-action")
        r.buttons.show_all()

    @staticmethod
    def button(box, label, fn, style=None):
        b = Gtk.Button(label=label)
        if style:
            b.get_style_context().add_class(style)
        b.connect("clicked", fn)
        box.pack_start(b, False, False, 0)
        return b

    # --- команда для терминала
    def command(self, r, cmd, what):
        for x in r.extra.get_children():
            x.destroy()
        line = Gtk.Box(spacing=6)
        text = Gtk.Label(label=cmd, xalign=0, selectable=True)
        text.get_style_context().add_class("command")
        line.pack_start(text, True, True, 0)
        copy = Gtk.Button(label="Скопировать")

        def do_copy(_b):
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(cmd, -1)
            copy.set_label("Скопировано")
        copy.connect("clicked", do_copy)
        line.pack_start(copy, False, False, 0)
        r.extra.pack_start(line, False, False, 0)
        r.extra.show_all()
        self.say(f"Чтобы {what} это, нужен пароль администратора. Скопируйте команду, вставьте в терминал "
                 "и нажмите Enter: терминал спросит пароль.", "card", 6)

    # --- Flatpak
    def progress(self, r, text):
        for x in r.extra.get_children():
            x.destroy()
        bar = Gtk.ProgressBar(show_text=True, text=text)
        r.extra.pack_start(bar, False, False, 0)
        r.extra.show_all()
        for b in r.buttons.get_children():
            b.set_sensitive(False)

        def pulse():
            if bar.get_parent() is None or getattr(bar, "steps", False):   # пошли настоящие шаги — бегать не нужно
                return False
            bar.pulse()
            return True
        GLib.timeout_add(200, pulse)
        return bar

    def flatpak_job(self, r, cmd, doing, done_text, pose_do, after):
        bar = self.progress(r, doing)
        self.vix.working(True, pose_do)
        self.say(doing, pose_do)

        app_id = cmd[-1]
        app_name = (r.item or {}).get("name") or app_id
        parts = {}

        def show(n, m, pct):
            bar.steps = True
            name = parts.get(n)
            bar.set_fraction(min((n - 1 + pct / 100) / max(m, 1), 1))
            bar.set_text(f"Шаг {n} из {m}: {name} — {pct}%" if name else f"Шаг {n} из {m} — {pct}%")

        def work():
            # Проценты и шаги («2/3… 45%») flatpak печатает, только когда видит терминал и без --noninteractive
            # (-y и так ничего не спрашивает); поэтому — псевдотерминал. Язык обычный: ошибку Викс покажет по-русски.
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 250, 0, 0))   # широкий: имена не режутся
            try:
                p = subprocess.Popen(cmd, stdout=slave, stderr=slave, stdin=subprocess.DEVNULL, start_new_session=True)
            finally:
                os.close(slave)
            dec = codecs.getincrementaldecoder("utf-8")("replace")
            tail = []
            buf = ""

            def line(text):
                text = ANSI.sub("", text).strip()
                if not text:
                    return
                row = FLAT_ROW.match(text)
                if row:
                    parts[int(row.group(1))] = flat_part(row.group(2), app_id, app_name)
                    return
                step = FLAT_STEP.search(" " + text)
                if step:
                    pct = FLAT_PCT.search(text)
                    later(show, int(step.group(1)), int(step.group(2)), min(int(pct.group(1)), 100) if pct else 0)
                    return
                tail.append(text)
                del tail[:-6]

            while True:
                try:
                    data = os.read(master, 4096)
                except OSError:          # flatpak закончил: у псевдотерминала больше нет пишущей стороны
                    break
                if not data:
                    break
                buf += dec.decode(data)
                *done, buf = re.split(r"[\r\n]", buf)
                for text in done:
                    line(text)
            line(buf + dec.decode(b"", True))
            os.close(master)
            return p.wait(), "\n".join(tail)

        def finish(res):
            self.vix.working(False)
            for x in r.extra.get_children():
                x.destroy()
            if isinstance(res, Exception) or res[0]:
                why = str(res) if isinstance(res, Exception) else last_line(res[1])
                self.say(f"Не получилось. {why}", "error", 8)
            else:
                after()
                self.say(done_text, "cheer", 5)
            self.fill_buttons(r)
        in_thread(work, finish)

    def install_flatpak(self, r):
        item = r.item

        def after():
            item["installed"] = "user"
        self.flatpak_job(r, ["flatpak", "install", "--user", "-y", "flathub", item["id"]],
                         f"Доставляю {item['name']}…", f"Готово! Доставил {item['name']}: уже в меню, открыть можно и здесь.",
                         "install", after)

    def remove_flatpak(self, r):
        item = r.item
        if not self.ask(f"Удалить {item['name']}?", "Программа уйдёт из меню. Её настройки и файлы в папке "
                        "~/.var/app останутся, если захотите вернуть."):
            return

        def after():
            item["installed"] = None
            run(["flatpak", "uninstall", "--user", "-y", "--noninteractive", "--unused"], 300)   # ненужные библиотеки
        self.flatpak_job(r, ["flatpak", "uninstall", "--user", "-y", item["id"]],
                         f"Убираю {item['name']}…", f"Убрал {item['name']}. Вернуть можно здесь же.", "remove", after)

    # --- пакеты Ubuntu: через pkexec и помощник avix-apt (окно пароля администратора с объяснением)
    def apt_job(self, r, args, doing, done_text, pose_do, after):
        bar = self.progress(r, f"Жду {WHOSE}…")
        self.vix.working(True, pose_do)
        verb = {"install": "Устанавливаю", "remove": "Удаляю", "upgrade": "Обновляю"}[args[0]]

        def show(text, frac=None):
            bar.steps = True
            bar.set_text(text)
            if frac is not None:
                bar.set_fraction(min(max(frac, 0), 1))

        def work():
            p = subprocess.Popen(["pkexec", HELPER] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, text=True, errors="replace")
            tail, loaded = [], False
            for text in p.stdout:
                text = text.strip()
                if text.startswith("avix:log "):
                    continue
                if text == "avix:stage:lists":
                    later(show, "Обновляю список программ Ubuntu…")
                elif text == "avix:stage:repair":          # dpkg упал — помощник доделывает настройку и повторяет
                    later(show, "Доделываю настройку системы и повторяю…")
                elif text.startswith("avix:stage:"):
                    later(show, f"{verb}…")
                elif text.startswith("dlstatus:"):        # dlstatus:N:ПРОЦЕНТ:текст — скачивание
                    loaded = True
                    pct = float(text.split(":")[2])
                    later(show, f"Скачиваю — {pct:.0f}%", pct / 200)
                elif text.startswith("pmstatus:"):        # pmstatus:ПАКЕТ:ПРОЦЕНТ:текст — установка/удаление
                    _k, pkg, pct, *_r = text.split(":")
                    pct = float(pct)
                    base = 0.5 if loaded else 0
                    pkg = pkg.split(":")[0]
                    name = "" if pkg.startswith("dpkg-") else " " + pkg     # dpkg-exec — служебный шаг dpkg
                    later(show, f"{verb}{name} — {pct:.0f}%", base + pct / 100 * (1 - base))
                elif text:
                    tail.append(text)
                    del tail[:-6]
            return p.wait(), "\n".join(tail)

        def finish(res):
            self.vix.working(False)
            for x in r.extra.get_children():
                x.destroy()
            code = res if isinstance(res, Exception) else res[0]
            if code == 127 and "authentication agent" in res[1]:     # программа запущена вне сеанса рабочего стола
                self.say("Окно для пароля не открылось, поэтому ничего не менял. Выйдите из системы, войдите снова "
                         "и повторите.", "error", 10)
            elif code in (126, 127):   # окно пароля закрыли или пароль не подошёл
                self.say("Без пароля ничего не менял.", "card", 6)
            elif isinstance(res, Exception) or code:
                why = str(res) if isinstance(res, Exception) else last_line(res[1])
                self.say(f"Не получилось. {why}", "error", 8)
            else:
                self.say(done_text, "cheer", 6)
                after()                     # может уточнить сказанное
            self.fill_buttons(r)
        in_thread(work, finish)

    def install_apt(self, r):
        item = r.item
        self.say(f"Ставлю {item['name']} для всех пользователей компьютера. Система спросит {WHOSE}: "
                 "без него программы в систему не ставятся.", "card")

        def after():
            item["installed"] = "system"
            item["app"] = package_app(item["id"])
            if item["app"]:
                self.say(f"Готово! Установил {item['name']} для всех: уже в меню, открыть можно и здесь.", "cheer", 6)
        self.apt_job(r, ["install", item["id"]], f"Устанавливаю {item['name']}…",
                     f"Готово! Установил {item['name']} для всех.", "install", after)

    def remove_apt(self, r):
        item = r.item
        if not self.ask(f"Удалить {item['name']}?", f"Программа уйдёт у всех пользователей компьютера. Система спросит "
                        f"{WHOSE}. Настройки в домашних папках останутся."):
            return

        def after():
            item["installed"] = None
            item["app"] = None
        self.say(f"Удаляю {item['name']}. Нужен {WHOSE}.", "card")
        self.apt_job(r, ["remove", item["id"]], f"Удаляю {item['name']}…",
                     f"Убрал {item['name']}. Вернуть можно здесь же.", "remove", after)

    def upgrade_apt(self, r):
        self.say("Обновляю программы Ubuntu для всех. Система спросит пароль администратора.", "card")
        self.apt_job(r, ["upgrade"], "Обновляю…", "Готово, программы Ubuntu обновлены.", "rush",
                     lambda: GLib.timeout_add(500, lambda: self.check_updates() and False))

    def launch_flatpak(self, item):
        subprocess.Popen(["flatpak", "run", item["id"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=True)
        self.say(f"Открываю {item['name']}.", "wink", 3)

    def ask(self, title, text):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.OK_CANCEL, text=title)
        d.format_secondary_text(text)
        d.set_default_response(Gtk.ResponseType.OK)
        ok = d.run() == Gtk.ResponseType.OK
        d.destroy()
        return ok

    # ------------------------------------------------------------ установленные
    def installed_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        top = Gtk.Box(spacing=8)
        self.button(top, "Добавить AppImage…", self.add_appimage)
        box.pack_start(top, False, False, 0)
        self.mine = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.add(self.mine)
        box.pack_start(scroll, True, True, 0)
        return box

    def fill_installed(self):
        self.say("Смотрю, что установлено…", "search")

        def work():
            return flatpak_installed(), appimages(), desktop_apps(), webapps()
        in_thread(work, self.show_installed)

    def show_installed(self, res):
        for x in self.mine.get_children():
            x.destroy()
        if isinstance(res, Exception):
            self.say(f"Не смог прочитать список: {res}", "error", 5)
            return
        flat, imgs, debs, webs = res
        icons = {a["id"]: Flathub.icon(a) for a in self.hub.apps if a["id"] in flat}
        user = [k for k, v in flat.items() if v[0] == "user"]
        system = [k for k, v in flat.items() if v[0] != "user"]
        groups = [
            ("Ваши программы Flatpak — без пароля", [
                {"src": "flathub", "id": k, "name": flat[k][1], "summary": "Версия " + flat[k][2] if flat[k][2] else "",
                 "icon": icons.get(k), "installed": "user"} for k in sorted(user, key=lambda k: flat[k][1].lower())]),
            ("Веб-приложения — без пароля", webs),
            ("AppImage — папка ~/Applications", imgs),
            ("Flatpak для всех пользователей — нужен пароль", [
                {"src": "flathub", "id": k, "name": flat[k][1], "summary": "Версия " + flat[k][2] if flat[k][2] else "",
                 "icon": icons.get(k), "installed": "system"} for k in sorted(system, key=lambda k: flat[k][1].lower())]),
            ("Программы Ubuntu — нужен пароль", [
                {"src": "desktop", "id": pkg, "name": info.get_name(), "summary": info.get_description() or "",
                 "icon_name": None, "installed": "system", "app": info, "gicon": info.get_icon()}
                for pkg, info in debs]),
        ]
        for title, items in groups:
            if not items:
                continue
            self.mine.add(self.header(f"{title} ({len(items)})"))
            for it in items:
                row = self.row(it)
                if it.get("gicon"):
                    img = row.get_child().get_children()[0].get_children()[0]
                    img.set_from_gicon(it["gicon"], Gtk.IconSize.DIALOG)
                    img.set_pixel_size(48)
                self.mine.add(row)
        self.mine.show_all()
        self.say(f"У вас в папке: Flatpak {len(user)}, веб-приложений {len(webs)}, AppImage {len(imgs)}. Для всех: Flatpak {len(system)}, "
                 f"программ Ubuntu {len(debs)}.", "card", 4)

    # --- AppImage
    def add_appimage(self, *_a):
        d = Gtk.FileChooserNative(title="Выберите AppImage", transient_for=self, action=Gtk.FileChooserAction.OPEN)
        f = Gtk.FileFilter()
        f.set_name("AppImage")
        f.add_pattern("*.AppImage")
        f.add_pattern("*.appimage")
        d.add_filter(f)
        if d.run() != Gtk.ResponseType.ACCEPT:
            return
        path = d.get_filename()
        self.vix.working(True, "install")
        self.say(f"Ставлю {os.path.basename(path)}…", "install")
        in_thread(lambda: install_appimage(path), self.appimage_done)

    def appimage_done(self, r):
        self.vix.working(False)
        if isinstance(r, Exception):
            self.say(f"Не получилось: {r}", "error", 6)
        else:
            self.say(f"Готово! Доставил {r}: уже в меню и в списке ниже.", "cheer", 5)
        self.fill_installed()

    def remove_appimage(self, r):
        item = r.item
        if not self.ask(f"Удалить {item['name']}?", f"Файл {item['path']} и ярлык в меню будут удалены."):
            return
        for p in (item["path"], item.get("desktop"), item.get("iconfile")):
            if p and os.path.exists(p):
                os.remove(p)
        r.destroy()
        self.say(f"Убрал {item['name']}.", "remove", 4)

    # --- веб-приложения Chromium
    def remove_webapp(self, r):
        item = r.item
        if chromium_running(item["profile_root"]):
            self.say(f"Сейчас открыт Chromium. Закройте все его окна и веб-приложения, потом нажмите «Удалить» "
                     f"ещё раз: при открытом Chromium убрать {item['name']} нельзя.", "card", 8)
            return
        if not self.ask(f"Удалить {item['name']}?", "Веб-приложение, его ярлык и значок в доке будут удалены. "
                        "Вход на сайт и его данные останутся в Chromium.\n\nНе открывайте Chromium, пока я не закончу."):
            return
        self.progress(r, "Удаляю…")
        self.vix.working(True, "remove")
        self.say(f"Удаляю {item['name']}…", "remove")

        def done(res):
            self.vix.working(False)
            if isinstance(res, Exception):
                self.say(f"Не получилось удалить {item['name']}: {res}", "error", 8)
                for x in r.extra.get_children():
                    x.destroy()
                self.fill_buttons(r)
                return
            r.destroy()
            self.say(f"Убрал {item['name']}.", "remove", 4)
        in_thread(lambda: uninstall_webapp(item), done)

    # ------------------------------------------------------------ обновления
    def updates_page(self):
        self.checked = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        top = Gtk.Box(spacing=8)
        self.button(top, "Проверить", lambda *_a: self.check_updates())
        self.update_all = self.button(top, "Обновить всё (Flatpak)", lambda *_a: self.do_update(), "suggested-action")
        self.update_all.set_sensitive(False)
        box.pack_start(top, False, False, 0)
        self.upd = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.add(self.upd)
        box.pack_start(scroll, True, True, 0)
        return box

    def check_updates(self):
        self.checked = True
        self.vix.working(True, "search")
        self.say("Проверяю обновления: Flathub и Ubuntu…", "search")
        in_thread(check_updates, self.show_updates)

    def show_updates(self, res):
        self.vix.working(False)
        for x in self.upd.get_children():
            x.destroy()
        if isinstance(res, Exception):
            self.say(f"Проверка не вышла: {res}", "error", 5)
            return
        user, system, apt, apt_date = res
        self.update_all.set_sensitive(bool(user))

        def group(title, names, cmd=None):
            if not names:
                return
            self.upd.add(self.header(f"{title} ({len(names)})"))
            for n in names[:60]:
                r = Gtk.ListBoxRow(activatable=False, selectable=False)
                r.add(Gtk.Label(label=n, xalign=0, margin_start=12))
                self.upd.add(r)
            if len(names) > 60:
                r = Gtk.ListBoxRow(activatable=False, selectable=False)
                r.add(Gtk.Label(label=f"…и ещё {len(names) - 60}", xalign=0, margin_start=12))
                self.upd.add(r)
            if cmd:
                r = Gtk.ListBoxRow(activatable=False, selectable=False)
                holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6)
                r.add(holder)
                r.extra = holder
                self.upd.add(r)
                self.command(r, cmd, "обновить")
        group("Ваши программы Flatpak — обновлю сам", user)
        group("Flatpak для всех пользователей", system, "sudo flatpak update -y")
        group(f"Программы Ubuntu (список от {apt_date})", apt)
        if apt and not DELEGATE:      # обновить все — сами, с окном пароля администратора
            r = Gtk.ListBoxRow(activatable=False, selectable=False)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6, spacing=6)
            r.buttons = Gtk.Box(spacing=6)
            r.buttons.pack_start(Gtk.Label(label="Обновить их все (нужен пароль администратора)", xalign=0),
                                 True, True, 0)
            r.extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            r.src = Gtk.Label()
            r.item = {"src": "upgrade", "id": "", "name": "программы Ubuntu"}
            box.pack_start(r.buttons, False, False, 0)
            box.pack_start(r.extra, False, False, 0)
            r.add(box)
            self.upd.add(r)
            self.button(r.buttons, "Обновить", lambda *_a: self.upgrade_apt(r), "suggested-action")
        self.upd.show_all()
        if user or system or apt:
            self.say(f"Есть обновления: ваших {len(user)}, для всех {len(system) + len(apt)}. "
                     + ("Ваши обновлю кнопкой «Обновить всё»." if user else "Обновлю их, если введёте пароль администратора."), "gift", 6)
        else:
            self.say("Всё свежее, обновлять нечего.", "success", 4)

    def do_update(self):
        self.update_all.set_sensitive(False)
        self.vix.working(True, "rush")
        self.say("Обновляю ваши программы Flatpak…", "rush")
        in_thread(lambda: run(["flatpak", "update", "--user", "-y", "--noninteractive"], 3600), self.updated)

    def updated(self, res):
        self.vix.working(False)
        if isinstance(res, Exception) or res[0]:
            self.say("Обновление не вышло: " + (str(res) if isinstance(res, Exception) else last_line(res[2] or res[1])),
                     "error", 8)
        else:
            self.say("Готово, ваши программы обновлены.", "cheer", 5)
        self.check_updates()


def check_updates():
    def ids(scope):
        code, out, _e = run(["flatpak", "remote-ls", scope, "--updates", "--app", "--columns=application"], 300)
        return sorted(x.strip() for x in out.splitlines() if x.strip()) if code == 0 else []
    _c, out, _e = run(["apt", "list", "--upgradable"], 60)
    apt = [line.split("/")[0] for line in out.splitlines() if "/" in line and "upgradable" in line]
    lists = glob.glob("/var/lib/apt/lists/*_InRelease")
    when = time.strftime("%d.%m", time.localtime(max(map(os.path.getmtime, lists)))) if lists else "?"
    return ids("--user"), ids("--system"), apt, when


def appimages():
    found = []
    desktops = {}
    for d in glob.glob(os.path.join(MENU, "appimage-*.desktop")):
        info = desktop_info(d)
        if info:
            desktops[info.get_string("X-AVIX-AppImage") or ""] = (d, info)
    for p in sorted(glob.glob(os.path.join(APPS, "*.AppImage")) + glob.glob(os.path.join(APPS, "*.appimage"))):
        d, info = desktops.get(p, (None, None))
        found.append({"src": "appimage", "id": os.path.basename(p), "path": p, "desktop": d, "app": info,
                      "name": info.get_name() if info else os.path.basename(p),
                      "summary": (info.get_description() if info else "") or "",
                      "icon": info.get_string("Icon") if info else None,
                      "iconfile": info.get_string("Icon") if info else None, "installed": "user"})
    return found


# --- веб-приложения Chromium: ярлыки chrome-<код>-<профиль>.desktop кладёт сам Chromium
def webapps():
    found = []
    for d in glob.glob(os.path.join(MENU, "chrome-*.desktop")):
        info = desktop_info(d)
        try:
            args = shlex.split(info.get_commandline() or "") if info else []
        except ValueError:
            continue
        opts = dict(a[2:].split("=", 1) for a in args if a.startswith("--") and "=" in a)
        if not args or not os.path.basename(args[0]).startswith("chromium") \
                or not re.fullmatch("[a-p]{32}", opts.get("app-id", "")):
            continue
        icon = info.get_string("Icon") or ""
        found.append({"src": "webapp", "id": opts["app-id"], "name": info.get_name(), "desktop": d, "app": info,
                      "summary": info.get_description() or "", "icon": icon if os.path.isabs(icon) else None,
                      "icon_name": None if os.path.isabs(icon) else icon, "browser": args[0],
                      "profile": opts.get("profile-directory", "Default"),
                      "profile_root": opts.get("user-data-dir") or os.path.join(
                          os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "chromium")})
    return sorted(found, key=lambda a: a["name"].lower())


def chromium_running(root):
    """Открыт ли Chromium с этим профилем: SingletonLock — ссылка «компьютер-номер процесса»."""
    try:
        pid = os.readlink(os.path.join(root, "SingletonLock")).rpartition("-")[2]
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            return b"chrom" in f.read()
    except (OSError, ValueError):
        return False


def webapp_code(manifest_id):
    """Код приложения Chromium (app-id) по его адресу."""
    h = hashlib.sha256(hashlib.sha256(manifest_id.encode()).digest()).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in h)


class Chromium:
    """Chromium без окна, команды — по каналу (--remote-debugging-pipe), сетевой порт не открывается.
    Не headless: тот берёт пустой временный профиль и может иначе расшифровывать cookies."""
    def __init__(self, item):
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        # Chromium ждёт каналы под номерами 3 и 4: их переставляет bash (sh не умеет номера больше 9)
        high = [fcntl.fcntl(x, fcntl.F_DUPFD_CLOEXEC, 10) for x in (r1, w2)]
        cmd = ["/bin/bash", "-c", f'exec 3<&{high[0]} 4>&{high[1]}; exec "$@"', "bash", item["browser"],
               "--remote-debugging-pipe", "--no-startup-window", "--no-first-run",
               "--user-data-dir=" + item["profile_root"], "--profile-directory=" + item["profile"]]
        self.p = subprocess.Popen(cmd, pass_fds=high, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        for x in (r1, w2, *high):
            os.close(x)
        self.w, self.r, self.n, self.buf = w1, r2, 0, b""

    def call(self, method, session=None, wait=30, **params):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        try:
            os.write(self.w, json.dumps(msg).encode() + b"\0")
        except OSError:
            raise RuntimeError("Chromium не запустился или уже открыт") from None
        end = time.time() + wait
        while time.time() < end:
            while b"\0" in self.buf:
                one, self.buf = self.buf.split(b"\0", 1)
                one = json.loads(one)
                if one.get("id") == self.n:
                    if "error" in one:
                        raise RuntimeError(one["error"].get("message", "ошибка Chromium"))
                    return one.get("result", {})
            if select.select([self.r], [], [], 0.5)[0]:
                data = os.read(self.r, 65536)
                if not data:
                    raise RuntimeError("Chromium не запустился или уже открыт")
                self.buf += data
        raise RuntimeError("Chromium не ответил")

    def installed(self):
        """{код: адрес} установленных веб-приложений — со служебной страницы chrome://web-app-internals."""
        for i in range(60):         # сразу после запуска профиль ещё не готов, и Chromium отказывает — повторяем
            try:
                tab = self.call("Target.createTarget", url="chrome://web-app-internals/", hidden=True)["targetId"]
                break
            except RuntimeError:
                if i == 59 or self.p.poll() is not None:
                    raise
                time.sleep(0.25)
        session = self.call("Target.attachToTarget", targetId=tab, flatten=True)["sessionId"]
        js = """(()=>{let o='';const w=n=>{if(n.shadowRoot)w(n.shadowRoot);for(const c of n.childNodes)
                if(c.nodeType==3)o+=c.data;else if(!/^(SCRIPT|STYLE)$/.test(c.nodeName))w(c)};w(document);return o})()"""
        for _i in range(40):
            text = self.call("Runtime.evaluate", session, expression=js, returnByValue=True)["result"].get("value", "")
            start = text.find('{\n  "InstalledWebApps"')
            if start >= 0:
                try:
                    apps = json.JSONDecoder().raw_decode(text[start:])[0]["InstalledWebApps"]["Details"]
                except ValueError:          # страница ещё дописывается
                    apps = None
                if apps is not None:
                    self.call("Target.closeTarget", targetId=tab)
                    urls = set(re.findall(r'"(https?://[^"\\]+)"', json.dumps(apps)))
                    # присутствие — по коду в самом списке, адрес — только тот, что даёт этот код
                    codes = set(re.findall(r'"([a-p]{32})"', json.dumps(apps)))
                    known = {webapp_code(u): u for u in urls}
                    return {c: known.get(c) for c in codes}
            time.sleep(0.25)
        raise RuntimeError("Chromium не показал список веб-приложений")

    def close(self):
        try:
            self.call("Browser.close", wait=10)
        except RuntimeError:
            pass
        try:
            self.p.wait(20)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            self.p.wait(10)
        os.close(self.w)
        os.close(self.r)


def uninstall_webapp(item):
    if chromium_running(item["profile_root"]):
        raise RuntimeError("открыт Chromium, закройте его и повторите")
    web = Chromium(item)
    try:
        apps = web.installed()
        if item["id"] in apps:
            if not apps[item["id"]]:
                raise RuntimeError("не нашёл его адрес в Chromium. Удалите на странице chrome://apps")
            web.call("PWA.uninstall", manifestId=apps[item["id"]])
            # PWA.uninstall отвечает «успешно», даже если ничего не удалил, — смотрим список сами
            for _i in range(10):
                if item["id"] not in web.installed():
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("Chromium его не удалил (возможно, оно закреплено правилами)")
    finally:
        web.close()
    # что Chromium мог не убрать за собой: значок в доке, ярлык, иконки
    uri = Gio.File.new_for_path(item["desktop"]).get_uri()
    for f in glob.glob(os.path.join(HOME, ".config", "plank", "*", "launchers", "*.dockitem")):
        with open(f, encoding="utf-8", errors="replace") as fh:
            ours = ("Launcher=" + uri) in fh.read().splitlines()
        if ours:
            os.remove(f)
    base = os.path.basename(item["desktop"])[:-len(".desktop")]
    for f in [item["desktop"]] + glob.glob(os.path.join(DATA, "icons", "hicolor", "*", "apps", glob.escape(base) + ".png")):
        if os.path.exists(f):
            os.remove(f)


def install_appimage(src):
    """Копия в ~/Applications, флаг запуска, ярлык в меню с названием и значком из самого AppImage."""
    os.makedirs(APPS, exist_ok=True)
    dst = os.path.join(APPS, os.path.basename(src))
    if os.path.abspath(src) != os.path.abspath(dst):
        shutil.copy2(src, dst)
    os.chmod(dst, 0o755)
    base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(dst).rsplit(".", 1)[0])
    name, icon, cats = base, None, "Utility;"
    with tempfile.TemporaryDirectory() as tmp:
        for pattern in ("*.desktop", ".DirIcon", "*.png", "*.svg"):
            subprocess.run([dst, "--appimage-extract", pattern], cwd=tmp, capture_output=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        root = os.path.join(tmp, "squashfs-root")
        for d in glob.glob(os.path.join(root, "*.desktop")):
            kf = GLib.KeyFile()
            try:
                kf.load_from_file(d, GLib.KeyFileFlags.NONE)
                name = kf.get_locale_string("Desktop Entry", "Name", None) or name
                cats = kf.get_string("Desktop Entry", "Categories") or cats
                icon_name = kf.get_string("Desktop Entry", "Icon")
            except GLib.Error:
                icon_name = None
            for c in ([os.path.join(root, icon_name + ext) for ext in (".png", ".svg")] if icon_name else []) + \
                     [os.path.join(root, ".DirIcon")]:
                if os.path.isfile(c):
                    icon = c
                    break
            break
        icon_path = None
        if icon:
            os.makedirs(ICONS, exist_ok=True)
            ext = ".svg" if open(icon, "rb").read(256).lstrip().startswith((b"<?xml", b"<svg")) else ".png"
            icon_path = os.path.join(ICONS, base + ext)
            shutil.copyfile(icon, icon_path)
    os.makedirs(MENU, exist_ok=True)
    entry = os.path.join(MENU, f"appimage-{base}.desktop")
    q = dst.replace("\\", "\\\\").replace('"', '\\"')
    with open(entry, "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\n"
                f"Name={name}\nExec=\"{q}\" %U\nIcon={icon_path or 'application-x-executable'}\n"
                f"Categories={cats}\nTerminal=false\nX-AVIX-AppImage={dst}\n")
    return name


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="uk.avix.Manager", flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.win = None

    def do_activate(self):
        if self.win is None:
            self.win = Manager(self)
        self.win.present()


if __name__ == "__main__":
    GLib.set_prgname("avix-manager")        # класс окна: док показывает один значок, а не два
    sys.exit(App().run(sys.argv))
