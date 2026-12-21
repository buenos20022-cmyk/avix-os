"""Вход, запросы к Яндекс Диску и скачивание. Без окон: окно в app.py."""
import configparser
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

APP_NAME = "Мультидиск"
CONFIG_DIR = Path.home() / ".config" / "yandex_disk_downloader"
CONFIG_FILE = CONFIG_DIR / "config.json"

API_BASE = "https://cloud-api.yandex.net/v1/disk"
# Вход делает rclone: у него своя регистрация в Яндексе, поэтому создавать
# приложение не нужно. Доступ лежит в нашем отдельном файле настроек rclone.
RCLONE_CONFIG = CONFIG_DIR / "rclone.conf"
RCLONE_REMOTE = "yandex"


@dataclass(frozen=True)
class Provider:
    """Облачный диск. Вход у всех через rclone: у него свои регистрации в Яндексе, Google и Microsoft."""
    key: str
    name: str      # «Google Диск»
    where: str     # «на Google Диске»
    company: str   # «Google»: «Войти через Google», «на сайте Google»
    backend: str   # тип в rclone
    config: Path
    remote: str
    auth_url: str  # страница входа с выбором аккаунта: иначе браузер молча входит в тот же самый


PROVIDERS = {p.key: p for p in (
    Provider("yandex", "Яндекс Диск", "на Яндекс Диске", "Яндекс", "yandex", RCLONE_CONFIG, RCLONE_REMOTE,
             "https://oauth.yandex.com/authorize?force_confirm=yes"),
    Provider("google", "Google Диск", "на Google Диске", "Google", "drive", CONFIG_DIR / "rclone-google.conf", "google",
             "https://accounts.google.com/o/oauth2/auth?prompt=select_account+consent"),
    Provider("onedrive", "OneDrive", "в OneDrive", "Microsoft", "onedrive", CONFIG_DIR / "rclone-onedrive.conf",
             "onedrive", "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?prompt=select_account"),
)}
SEND_FOLDER = "/AVIX"  # сюда «Отправить на диск» из проводника копирует файлы
TIMEOUT = 30
PAGE_SIZE = 1000
THUMB_SIZE = "240x240"
VIEW_SIZE = "1920x1920"
FILE_FIELDS = ",".join(f"items.{name}" for name in (
    "name", "path", "type", "size", "modified", "md5", "mime_type", "media_type", "preview", "exif"))

KIND_ALL, KIND_MEDIA, KIND_OTHER = "all", "media", "other"
# Порядок здесь — порядок в списке типов.
KINDS = {
    KIND_ALL: "Все типы",
    KIND_MEDIA: "Фото и видео",
    "photo": "Фото",
    "video": "Видео",
    "audio": "Музыка и звук",
    "document": "Документы",
    "table": "Таблицы",
    "slides": "Презентации",
    "archive": "Архивы",
    "program": "Программы",
    KIND_OTHER: "Остальное",
}
# Сначала смотрим на расширение: Яндекс часто не узнаёт .apk, .docm, .msi и другие.
EXTENSIONS = {ext: kind for kind, text in {
    "photo": "jpg jpeg png heic heif gif webp bmp tif tiff svg raw dng cr2 nef arw",
    "video": "mp4 mov avi mkv 3gp webm m4v mpg mpeg wmv flv",
    "audio": "mp3 m4a m4r wav flac ogg oga opus aac wma amr aiff",
    "document": "doc docx docm dot dotx odt rtf txt md pdf djvu epub fb2 pages",
    "table": "xls xlsx xlsm xlsb ods csv tsv numbers",
    "slides": "ppt pptx pptm pps ppsx odp key",
    "archive": "zip rar 7z tar gz tgz bz2 xz zst cab",
    "program": "exe msi apk apks xapk aab deb rpm appimage dmg pkg ipa iso img",
}.items() for ext in text.split()}
MEDIA_TYPES = {"image": "photo", "video": "video", "audio": "audio", "document": "document", "book": "document",
               "spreadsheet": "table", "compressed": "archive", "executable": "program", "diskimage": "program"}


@dataclass
class AppConfig:
    download_folder: str = ""  # для автоскачивания
    recent_folders: list = field(default_factory=list)  # куда скачивали кнопкой, последняя первой
    remote_folder: str = "/LinuxSync"
    interval_seconds: int = 30
    delete_after_download: bool = False
    view: str = "tiles"
    provider: str = "yandex"
    accounts: dict = field(default_factory=dict)  # диск → номер выбранного аккаунта


def load_config() -> AppConfig:
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            base = asdict(AppConfig())
            base.update({k: v for k, v in data.items() if k in base})
            return AppConfig(**base)
        except Exception:
            pass
    return AppConfig()


def save_config(cfg: AppConfig) -> None:
    """Рядом лежит доступ к Диску, поэтому папка открыта только владельцу."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(asdict(cfg), f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_FILE)


class Cancelled(Exception):
    """Пользователь остановил скачивание."""


class AuthError(RuntimeError):
    """Токен не действует, нужен новый вход."""


ACCOUNT_NAMES = CONFIG_DIR / "accounts.json"


def account_names() -> dict:
    try:
        data = json.loads(ACCOUNT_NAMES.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_names(names: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ACCOUNT_NAMES.with_suffix(".tmp")
    tmp.write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ACCOUNT_NAMES)


class Account:
    """Доступ к диску, который получил и хранит rclone. У каждого аккаунта свой файл настроек rclone:
    первый аккаунт диска — в прежнем файле (provider.config), добавленные — rclone-<диск>-<номер>.conf."""

    def __init__(self, provider: str = "yandex", slot: int = 0):
        self.provider = PROVIDERS[provider]
        self.slot = slot
        self.config = self.provider.config if slot == 0 else CONFIG_DIR / f"rclone-{provider}-{slot}.conf"
        self.id = f"{provider}:{slot}"
        self._lock = threading.Lock()
        self._token = None

    @property
    def label(self) -> str:
        """Имя аккаунта, каким его показал диск при последнем входе."""
        return account_names().get(self.id) or self.provider.name

    def remember_name(self, name: str):
        names = account_names()
        if name and names.get(self.id) != name:
            names[self.id] = name
            _save_names(names)

    def _read(self, path: Path) -> dict:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(path, encoding="utf-8")
            token = json.loads(parser.get(self.provider.remote, "token"))
            return token if token.get("access_token") else {}
        except (configparser.Error, ValueError, AttributeError):
            return {}

    @staticmethod
    def _expired(token: dict) -> bool:
        # rclone пишет доли секунды с точностью до наносекунд, Python столько не читает.
        text = re.sub(r"\.\d+", "", token.get("expiry") or "").replace("Z", "+00:00")
        try:
            expiry = datetime.fromisoformat(text)
            return expiry.year > 1 and expiry.timestamp() <= datetime.now().timestamp()
        except (ValueError, TypeError):
            return False

    def signed_in(self) -> bool:
        return bool(self._read(self.config))

    def adopt(self, config: Path) -> bool:
        """Принимает файл, созданный при входе. False, если доступа в нём нет."""
        if not self._read(config):
            return False
        with self._lock:
            os.chmod(config, 0o600)
            os.replace(config, self.config)
            self._token = None
        return True

    def forget(self):
        with self._lock:
            self.config.unlink(missing_ok=True)
            self._token = None
        names = account_names()
        if names.pop(self.id, None) is not None:
            _save_names(names)


    def access_token(self) -> str:
        with self._lock:
            if not self._token or self._expired(self._token):
                self._token = self._read(self.config)
                if self._token and self._expired(self._token):
                    self._refresh()
            if not self._token:
                raise AuthError(f"Вход не действует. Войдите через {self.provider.company} заново")
            return self._token["access_token"]

    def _refresh(self):
        """rclone сам продлевает истёкший доступ при любом обращении к Диску."""
        try:
            subprocess.run(["rclone", "--config", str(self.config), "--retries", "1",
                            "--low-level-retries", "1", "--contimeout", "15s", "--timeout", "30s",
                            "lsd", "--max-depth", "1", f"{self.provider.remote}:"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as e:
            self._token = None
            raise RuntimeError("Не удалось продлить вход, проверьте связь") from e
        self._token = self._read(self.config)
        if self._token and self._expired(self._token):
            self._token = None
            raise RuntimeError("Не удалось продлить вход. Проверьте связь или войдите заново")


def accounts(provider: str) -> list:
    """Аккаунты диска, в которые выполнен вход, по порядку добавления."""
    slots = {0}
    for path in CONFIG_DIR.glob(f"rclone-{provider}-*.conf"):
        tail = path.stem.rsplit("-", 1)[-1]
        if tail.isdigit() and int(tail) > 0:
            slots.add(int(tail))
    found = [Account(provider, n) for n in sorted(slots)]
    return [a for a in found if a.signed_in()]


def free_slot(provider: str) -> int:
    used = {a.slot for a in accounts(provider)}
    return next(n for n in range(len(used) + 1) if n not in used)


def account_by_id(ident: str):
    """«google:1» или просто «google» (первый аккаунт)."""
    key, _, slot = ident.partition(":")
    if key not in PROVIDERS or (slot and not slot.isdigit()):
        return None
    return Account(key, int(slot or 0))

GOOGLE_KEY = CONFIG_DIR / "google-key.json"
GOOGLE_ID_END = ".apps.googleusercontent.com"


def google_key():
    """Свой ключ OAuth владельца (номер и секрет) или None — тогда вход через общий ключ rclone."""
    try:
        data = json.loads(GOOGLE_KEY.read_text())
        if data.get("client_id", "").endswith(GOOGLE_ID_END) and data.get("client_secret"):
            return data["client_id"], data["client_secret"]
    except (OSError, ValueError, AttributeError):
        pass
    return None


def save_google_key(client_id: str, client_secret: str):
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(GOOGLE_ID_END):
        raise ValueError(f"Номер ключа должен оканчиваться на {GOOGLE_ID_END}")
    if not client_secret or any(c.isspace() for c in client_secret):
        raise ValueError("Секрет ключа пустой или с пробелами")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)
    tmp = GOOGLE_KEY.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"client_id": client_id, "client_secret": client_secret}, f)
    os.replace(tmp, GOOGLE_KEY)


def forget_google_key():
    GOOGLE_KEY.unlink(missing_ok=True)


def twin_of(account: Account, info: dict):
    """Уже добавленный аккаунт с тем же номером на диске, или None. Имена не сравниваем:
    у двух разных аккаунтов одного человека они часто одинаковые."""
    if not info.get("ident"):
        return None
    for other in accounts(account.provider.key):
        if other.id != account.id:
            try:
                if make_client(other).who().get("ident") == info["ident"]:
                    return other
            except (requests.RequestException, RuntimeError, ValueError, OSError):
                pass  # тот аккаунт сейчас недоступен: лучше оставить оба, чем потерять новый
    return None


def label_for(account: Account, info: dict) -> str:
    """Имя для меню. Если такое имя уже есть у другого аккаунта, добавляет почту или логин."""
    name, login = info["name"], info.get("login")
    others = [a.label for a in accounts(account.provider.key) if a.id != account.id]
    same = any(o == name or o.startswith(name + " (") for o in others)
    return f"{name} ({login})" if same and login and login != name else name


class RcloneLogin:
    """Один вход: rclone открывает страницу Яндекса, Google или Microsoft и ждёт разрешения."""

    def __init__(self, provider: str = "yandex"):
        self.provider = PROVIDERS[provider]
        self.config = CONFIG_DIR / f"rclone-login-{provider}.conf"
        self.process = None
        self.cancelled = False
        self._lock = threading.Lock()

    def run(self, on_url) -> bool:
        """True после входа, False после отмены."""
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(CONFIG_DIR, 0o700)
        self.config.unlink(missing_ok=True)
        with self._lock:
            if self.cancelled:
                return False
            try:
                # stdout не читаем: rclone печатает туда готовые настройки с токеном.
                command = ["rclone", "--config", str(self.config), "config", "create", self.provider.remote,
                           self.provider.backend, "auth_url", self.provider.auth_url]
                key = google_key() if self.provider.key == "google" else None
                if key:  # вход через своё приложение Google: общий лимит rclone не мешает
                    command += ["client_id", key[0], "client_secret", key[1], "scope", "drive"]
                self.process = subprocess.Popen(
                    # На вопросы после входа (общий диск Google, тип OneDrive) rclone берёт ответы по умолчанию.
                    command,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, text=True, errors="replace")
            except FileNotFoundError:
                raise RuntimeError("Не установлен rclone: sudo apt install rclone") from None
        output = []
        done = threading.Event()
        if self.provider.key == "onedrive":
            # После входа rclone спрашивает, какой диск OneDrive взять, и ждёт ответа, которого не будет.
            # Как только доступ записан, останавливаем его и выбираем диск сами (_pick_onedrive).
            threading.Thread(target=self._watch_token, args=(done,), daemon=True).start()
        for line in self.process.stderr:
            found = re.search(r"http://127\.0\.0\.1:\d+/auth\S*", line)
            if found:
                on_url(found.group())
            output.append(line.strip())
        code = self.process.wait()
        done.set()
        if self.cancelled:
            self.config.unlink(missing_ok=True)
            return False
        if self.provider.key == "onedrive" and self._has_token():
            self._pick_onedrive()
            return True
        text = "\n".join(output)
        if "address already in use" in text:
            raise RuntimeError("Порт 53682 занят: закройте другой вход через rclone")
        if code:
            if "access_denied" in text or "Auth Error" in text:
                raise RuntimeError(f"Доступ не разрешён на странице {self.provider.company}. Попробуйте ещё раз")
            reason = re.search(r"(Failed|Error|Fatal)[^\n]*", text)
            raise RuntimeError("rclone не смог войти" + (f": {reason.group()[:200]}" if reason else ""))
        return True

    def _has_token(self) -> bool:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(self.config, encoding="utf-8")
            return bool(json.loads(parser.get(self.provider.remote, "token")).get("access_token"))
        except (configparser.Error, ValueError, AttributeError):
            return False

    def _watch_token(self, done: threading.Event):
        while not done.wait(1):
            if self._has_token():
                if not done.wait(5):  # даём rclone дописать файл
                    with self._lock:
                        if self.process and self.process.poll() is None:
                            self.process.terminate()
                return

    def _pick_onedrive(self):
        """Дописывает в настройки основной диск OneDrive: rclone без него не работает."""
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(self.config, encoding="utf-8")
        if parser.has_option(self.provider.remote, "drive_id"):
            return
        token = json.loads(parser.get(self.provider.remote, "token"))["access_token"]
        try:
            r = requests.get(GRAPH_API, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            r.raise_for_status()
            drive = r.json()
            subprocess.run(["rclone", "--config", str(self.config), "config", "update", self.provider.remote,
                            "drive_id", drive["id"], "drive_type", drive["driveType"], "--non-interactive"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
        except (requests.RequestException, KeyError, ValueError, OSError, subprocess.SubprocessError) as e:
            self.config.unlink(missing_ok=True)
            raise RuntimeError(f"Не удалось найти диск OneDrive: {type(e).__name__}") from None

    def cancel(self):
        with self._lock:
            self.cancelled = True
            if self.process and self.process.poll() is None:
                self.process.terminate()


def is_yandex(scheme: str, host: str) -> bool:
    return scheme == "https" and host.endswith((".yandex.ru", ".yandex.net", ".yandex.com"))


class YandexDiskClient:
    def __init__(self, account: Account):
        self.session = requests.Session()

        def authorize(request):
            request.headers["Authorization"] = f"OAuth {account.access_token()}"
            return request

        self.session.auth = authorize

    @staticmethod
    def _raise(r):
        if r.status_code == 401:
            raise AuthError("Вход не действует или истёк. Войдите через Яндекс заново")
        if r.status_code == 403:
            raise RuntimeError("У приложения нет прав на это действие с Диском")
        if r.status_code >= 400:
            try:
                text = r.json().get("message")  # Яндекс объясняет причину по-русски
            except (ValueError, AttributeError):
                text = None
            raise RuntimeError(text or f"Яндекс ответил ошибкой {r.status_code}")

    @staticmethod
    def _user(data: dict) -> dict:
        user = data.get("user") or {}
        return {"name": user.get("display_name") or user.get("login") or "Аккаунт",
                "login": user.get("login"), "ident": user.get("uid") or user.get("login")}

    def who(self) -> dict:
        """Чей это Диск: имя, логин и постоянный номер."""
        r = self.session.get(API_BASE, timeout=TIMEOUT)
        self._raise(r)
        return self._user(r.json())

    def info(self) -> dict:
        """Проверяет доступ к Диску: имя аккаунта и место на Диске."""
        r = self.session.get(API_BASE, timeout=TIMEOUT)
        if r.status_code == 403:
            # Сведения о Диске требуют отдельного права, для работы хватает чтения.
            self._raise(self.session.get(f"{API_BASE}/resources", timeout=TIMEOUT,
                                         params={"path": "/", "limit": 1}))
            return {"name": "Аккаунт"}
        self._raise(r)
        data = r.json()
        return {**self._user(data), "used": data.get("used_space"), "total": data.get("total_space"),
                "trash": data.get("trash_size")}

    def list_remote(self, remote_path: str, missing_ok: bool = False):
        """Всё содержимое папки. API отдаёт его страницами."""
        items = []
        while True:
            r = self.session.get(f"{API_BASE}/resources", timeout=TIMEOUT, params={
                "path": remote_path, "limit": PAGE_SIZE, "offset": len(items), "sort": "name",
                "preview_size": THUMB_SIZE,
            })
            if r.status_code == 404:
                if missing_ok:
                    return []
                raise FileNotFoundError(f"На Диске нет папки {remote_path}")
            self._raise(r)
            embedded = r.json().get("_embedded", {})
            page = embedded.get("items", [])
            items.extend(page)
            if not page or len(items) >= embedded.get("total", 0):
                return items

    def list_all(self, progress=None):
        """Все файлы Диска из всех папок одним списком. Папок в нём нет."""
        workers = 4
        found = {}

        def page(number):
            # Соединение своё: один Session нельзя делить между потоками.
            r = requests.get(f"{API_BASE}/resources/files", auth=self.session.auth, timeout=60, params={
                "limit": PAGE_SIZE, "offset": number * PAGE_SIZE, "preview_size": THUMB_SIZE, "fields": FILE_FIELDS,
                "sort": "path"})  # без сортировки порядок плавает и файлы на стыке страниц теряются
            self._raise(r)
            return r.json().get("items", [])

        number = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                pages = list(pool.map(page, range(number, number + workers)))
                for items in pages:
                    found.update((i["path"], i) for i in items)
                if progress:
                    progress(len(found))
                if not all(pages):  # общего числа Яндекс не сообщает, конец — пустая страница
                    return list(found.values())
                number += workers

    def download_file(self, remote_path: str, local_file: Path, size=None, progress=None, cancelled=None):
        """Пишет во временный файл рядом: под своим именем файл появляется только целым."""
        dl = self.session.get(f"{API_BASE}/resources/download", params={"path": remote_path}, timeout=TIMEOUT)
        self._raise(dl)
        local_file.parent.mkdir(parents=True, exist_ok=True)
        part = local_file.with_name(f".{local_file.name[:80]}.part")
        done = 0
        try:
            with requests.get(dl.json()["href"], stream=True, timeout=TIMEOUT) as r:
                if not r.ok:  # без адреса: он длинный и человеку ничего не говорит
                    raise RuntimeError(f"сервер Яндекса ответил ошибкой {r.status_code}, попробуйте скачать ещё раз")
                with part.open("wb") as f:
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if cancelled and cancelled():
                            raise Cancelled()
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(len(chunk))
            if size is not None and done != size:
                raise RuntimeError(f"Файл скачался не полностью: {local_file.name}")
            os.replace(part, local_file)
        finally:
            part.unlink(missing_ok=True)

    def picture(self, url: str) -> bytes:
        """Миниатюра. Яндекс отдаёт её только с токеном, чужому адресу токен не отправляем."""
        parts = urlparse(url)
        host = parts.hostname or ""
        if not is_yandex(parts.scheme, host):
            raise RuntimeError("Неожиданный адрес миниатюры")
        r = self.session.get(url, timeout=TIMEOUT)
        self._raise(r)
        return r.content

    def view(self, item: dict) -> bytes:
        """Картинка для просмотра: большая миниатюра, а если её нет, сам файл."""
        r = self.session.get(f"{API_BASE}/resources", timeout=TIMEOUT,
                             params={"path": item["path"], "preview_size": VIEW_SIZE})
        self._raise(r)
        preview = r.json().get("preview")
        if preview:
            return self.picture(preview)
        if (item.get("size") or 0) > 50 * 1024 * 1024:
            raise RuntimeError("Файл слишком большой для просмотра, скачайте его")
        return self.content(item)

    def link(self, item: dict) -> str:
        """Временный адрес файла. Видео играет прямо по нему."""
        r = self.session.get(f"{API_BASE}/resources/download", params={"path": item["path"]}, timeout=TIMEOUT)
        self._raise(r)
        return r.json()["href"]

    def content(self, item: dict, cancelled=None) -> bytes:
        """Файл целиком в памяти, для просмотра."""
        data = bytearray()
        with requests.get(self.link(item), stream=True, timeout=TIMEOUT) as r:
            r.raise_for_status()
            for chunk in r.iter_content(chunk_size=256 * 1024):
                if cancelled and cancelled():
                    raise Cancelled()
                data += chunk
        return bytes(data)

    def delete(self, remote_path: str):
        """Переносит в Корзину Диска. Большие папки Яндекс удаляет не сразу, ждём конца."""
        r = self.session.delete(f"{API_BASE}/resources", params={"path": remote_path}, timeout=TIMEOUT)
        if r.status_code == 404:
            return
        self._raise(r)
        if r.status_code == 202:
            self._wait(r.json().get("href") or "")

    def _wait(self, url: str):
        parts = urlparse(url)
        if not is_yandex(parts.scheme, parts.hostname or ""):
            return
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            r = self.session.get(url, timeout=TIMEOUT)
            self._raise(r)
            status = r.json().get("status")
            if status == "failed":
                raise RuntimeError("Яндекс не смог выполнить действие")
            if status != "in-progress":
                return
            time.sleep(0.5)
        raise RuntimeError("Яндекс ещё выполняет действие, обновите папку позже")

    def make_folder(self, remote_path: str):
        self._raise(self.session.put(f"{API_BASE}/resources", params={"path": remote_path}, timeout=TIMEOUT))

    def upload_file(self, local_file: Path, remote_path: str, progress=None, cancelled=None):
        """Никогда не перезаписывает файл на Диске."""
        r = self.session.get(f"{API_BASE}/resources/upload", timeout=TIMEOUT,
                             params={"path": remote_path, "overwrite": "false"})
        self._raise(r)
        with local_file.open("rb") as f:
            # Адрес уже содержит разрешение на загрузку, токен туда не отправляем.
            r = requests.put(r.json()["href"], data=_Body(f, progress, cancelled), timeout=(TIMEOUT, 300))
        if r.status_code == 413:
            raise RuntimeError("Файл слишком большой для вашего Диска")
        if r.status_code == 507:
            raise RuntimeError("На Диске не хватает места")
        if r.status_code >= 400:
            raise RuntimeError(f"Яндекс не принял файл, ошибка {r.status_code}")


class _Body:
    """Файл для отправки: сообщает о ходе и умеет остановиться."""

    def __init__(self, f, progress, cancelled):
        self.f = f
        self.progress = progress
        self.cancelled = cancelled
        self.size = os.fstat(f.fileno()).st_size

    def __len__(self):
        return self.size

    def read(self, n=-1):
        if self.cancelled and self.cancelled():
            raise Cancelled()
        data = self.f.read(n)
        if self.progress and data:
            self.progress(len(data))
        return data


GOOGLE_API = "https://www.googleapis.com/drive/v3"
GRAPH_API = "https://graph.microsoft.com/v1.0/me/drive"
MIME_MEDIA = {"image": "image", "video": "video", "audio": "audio"}


def _trusted(provider: str, url: str) -> bool:
    """Куда можно отправлять токен этого диска."""
    parts = urlparse(url)
    host = parts.hostname or ""
    hosts = {"google": (".googleapis.com", ".googleusercontent.com"),
             "onedrive": ("graph.microsoft.com",)}[provider]
    return parts.scheme == "https" and any(host == h.lstrip(".") or host.endswith(h) for h in hosts)


class RcloneClient:
    """Google Диск и OneDrive: файлы через rclone, миниатюры и видео — напрямую по API с тем же доступом.

    Пути как у Яндекса, только без «disk:»: «/Папка/файл». Объекты — такие же словари.
    """

    def __init__(self, account: Account):
        self.account = account
        self.provider = account.provider
        self.session = requests.Session()

    # --- rclone ---

    def _target(self, path: str) -> str:
        return f"{self.provider.remote}:{clean_path(path).strip('/')}"

    def _args(self, *args):
        return ["rclone", "--config", str(self.account.config), "--low-level-retries", "3",
                "--contimeout", "15s", "--timeout", "60s", *args]

    def _error(self, text: str, missing=None):
        lines = [l for l in text.splitlines() if l.strip()]
        low = text.lower()
        if missing is not None and ("directory not found" in low or "object not found" in low
                                    or "not found" in low and "itemnotfound" in low.replace(" ", "")):
            raise FileNotFoundError(missing)
        if any(w in low for w in ("invalid_grant", "unauthorized", "token expired", "invalidauthenticationtoken",
                                  "401")):
            raise AuthError(f"Вход не действует или истёк. Войдите через {self.provider.company} заново")
        reason = next((l for l in reversed(lines) if "ERROR" in l or "Failed" in l), lines[-1] if lines else "")
        reason = re.sub(r"^.*?(ERROR|Failed)\s*:?\s*", "", reason)
        reason = re.sub(r"https?://\S+", "", reason).strip()
        raise RuntimeError(f"{self.provider.name}: {reason[:200] or 'rclone завершился с ошибкой'}")

    def _run(self, *args, missing=None, timeout=600) -> str:
        try:
            r = subprocess.run(self._args(*args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               errors="replace", timeout=timeout)
        except FileNotFoundError:
            raise RuntimeError("Не установлен rclone: sudo apt install rclone") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{self.provider.name} не ответил вовремя") from None
        if r.returncode:
            self._error(r.stderr, missing)
        return r.stdout

    def _item(self, data: dict, folder: str = "") -> dict:
        rel = data.get("Path") or data.get("Name") or ""
        path = (folder.rstrip("/") + "/" + rel) if folder else "/" + rel.lstrip("/")
        mime = data.get("MimeType") or ""
        item = {"name": data.get("Name") or rel.rpartition("/")[2], "path": path,
                "type": "dir" if data.get("IsDir") else "file", "modified": data.get("ModTime"),
                "mime_type": mime, "id": data.get("ID")}
        if not data.get("IsDir"):
            size = data.get("Size")
            item["size"] = size if isinstance(size, int) and size >= 0 else None  # документы Google без размера
            item["md5"] = (data.get("Hashes") or {}).get("md5")
            item["media_type"] = MIME_MEDIA.get(mime.partition("/")[0], "")
            if item["media_type"] in ("image", "video") and item["id"]:
                item["preview"] = f"thumb:{item['id']}"
        return item

    # --- то же, что у YandexDiskClient ---

    def who(self) -> dict:
        if self.provider.key == "google":
            r = self._get(f"{GOOGLE_API}/about", params={"fields": "user(displayName,emailAddress,permissionId)"})
            user = r.json().get("user") or {}
            login, ident = user.get("emailAddress"), user.get("permissionId") or user.get("emailAddress")
        else:
            user = (self._get(GRAPH_API, params={"$select": "owner"}).json().get("owner") or {}).get("user") or {}
            login, ident = user.get("email"), user.get("id")
        return {"name": user.get("displayName") or login or self.provider.name, "login": login, "ident": ident}

    def info(self) -> dict:
        about = json.loads(self._run("about", "--json", f"{self.provider.remote}:", timeout=120) or "{}")
        try:
            user = self.who()
        except (requests.RequestException, RuntimeError, ValueError):
            user = {"name": self.provider.name}
        return {**user, "used": about.get("used"), "total": about.get("total"),
                "trash": about.get("trashed")}

    def list_remote(self, remote_path: str, missing_ok: bool = False):
        folder = clean_path(remote_path) or "/"
        try:
            out = self._run("lsjson", "--hash", self._target(folder), missing=f"Нет папки {folder}")
        except FileNotFoundError:
            if missing_ok:
                return []
            raise
        items = [self._item(d, folder) for d in json.loads(out or "[]")]
        return sorted(items, key=lambda i: folded(i["name"]))

    def list_all(self, progress=None):
        out = self._run("lsjson", "-R", "--files-only", "--hash", self._target("/"), timeout=1800)
        items = [self._item(d) for d in json.loads(out or "[]")]
        if progress:
            progress(len(items))
        return items

    def _stream(self, remote_path, sink, progress=None, cancelled=None):
        """rclone cat: файл по кусочкам, с ходом работы и остановкой."""
        process = subprocess.Popen(self._args("cat", self._target(remote_path)), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            while chunk := process.stdout.read(256 * 1024):
                if cancelled and cancelled():
                    raise Cancelled()
                sink(chunk)
                if progress:
                    progress(len(chunk))
            error = process.stderr.read().decode(errors="replace")
            if process.wait():
                self._error(error, missing=f"Нет файла {clean_path(remote_path)}")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    def download_file(self, remote_path: str, local_file: Path, size=None, progress=None, cancelled=None):
        local_file.parent.mkdir(parents=True, exist_ok=True)
        part = local_file.with_name(f".{local_file.name[:80]}.part")
        done = 0
        try:
            with part.open("wb") as f:
                def sink(chunk):
                    nonlocal done
                    f.write(chunk)
                    done += len(chunk)
                self._stream(remote_path, sink, progress, cancelled)
            if size is not None and done != size:
                raise RuntimeError(f"Файл скачался не полностью: {local_file.name}")
            os.replace(part, local_file)
        finally:
            part.unlink(missing_ok=True)

    def content(self, item: dict, cancelled=None) -> bytes:
        data = bytearray()
        self._stream(item["path"], data.extend, None, cancelled)
        return bytes(data)

    def upload_file(self, local_file: Path, remote_path: str, progress=None, cancelled=None):
        """Имя на диске выбирает Uploader: такого файла там ещё нет."""
        size = local_file.stat().st_size
        process = subprocess.Popen(self._args("rcat", "--size", str(size), self._target(remote_path)),
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            with local_file.open("rb") as f:
                body = _Body(f, progress, cancelled)
                while data := body.read(256 * 1024):
                    process.stdin.write(data)
            process.stdin.close()
            error = process.stderr.read().decode(errors="replace")
            if process.wait():
                self._error(error)
        except BrokenPipeError:
            process.wait()
            self._error(process.stderr.read().decode(errors="replace"))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    def make_folder(self, remote_path: str):
        self._run("mkdir", self._target(remote_path))

    def delete(self, remote_path: str):
        """В корзину диска: так удаляют и Google Диск, и OneDrive."""
        try:
            stat = json.loads(self._run("lsjson", "--stat", self._target(remote_path), missing="нет") or "{}")
        except FileNotFoundError:
            return
        self._run("purge" if stat.get("IsDir") else "deletefile", self._target(remote_path))

    # --- напрямую по API ---

    def _get(self, url, **kwargs):
        if not _trusted(self.provider.key, url):
            raise RuntimeError("Неожиданный адрес")
        r = self.session.get(url, headers={"Authorization": f"Bearer {self.account.access_token()}"},
                             timeout=TIMEOUT, **kwargs)
        if r.status_code == 401:
            raise AuthError(f"Вход не действует или истёк. Войдите через {self.provider.company} заново")
        if r.status_code >= 400:
            raise RuntimeError(f"{self.provider.name} ответил ошибкой {r.status_code}")
        return r

    def picture(self, url: str, size: int = 240) -> bytes:
        """Миниатюра по метке «thumb:ID»."""
        if not url.startswith("thumb:"):
            raise RuntimeError("Неожиданный адрес миниатюры")
        file_id = url[6:]
        if self.provider.key == "google":
            link = self._get(f"{GOOGLE_API}/files/{file_id}", params={"fields": "thumbnailLink",
                                                                     "supportsAllDrives": "true"}).json()
            link = link.get("thumbnailLink")
            if not link:
                raise RuntimeError("Нет миниатюры")
            return self._get(re.sub(r"=s\d+$", f"=s{size}", link)).content
        return self._get(f"{GRAPH_API}/items/{file_id}/thumbnails/0/c{size}x{size}/content").content

    def view(self, item: dict) -> bytes:
        if item.get("preview"):
            try:
                return self.picture(item["preview"], 1920)
            except RuntimeError:
                pass
        if (item.get("size") or 0) > 50 * 1024 * 1024:
            raise RuntimeError("Файл слишком большой для просмотра, скачайте его")
        return self.content(item)

    def link(self, item: dict) -> str:
        """Адрес для проигрывателя. У OneDrive он готовый, у Google — через свой сервер на этом компьютере."""
        if self.provider.key == "onedrive":
            data = self._get(f"{GRAPH_API}/items/{item['id']}",
                             params={"select": "id,@microsoft.graph.downloadUrl"}).json()
            return data["@microsoft.graph.downloadUrl"]
        return _GoogleProxy.get(self.account).url(item["id"])


class _GoogleProxy:
    """Видео с Google Диска по адресу 127.0.0.1: проигрыватель не умеет передавать токен, мы передаём его сами.

    В адресе случайная метка: другие программы на компьютере файлы не получат.
    """
    _one = None
    _lock = threading.Lock()

    @classmethod
    def get(cls, account):
        with cls._lock:
            if cls._one is None:
                cls._one = cls(account)
            cls._one.account = account
            return cls._one

    def __init__(self, account):
        import secrets
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.account = account
        self.secret = secrets.token_urlsafe(24)
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.do_GET(body=False)

            def do_GET(self, body=True):
                parts = self.path.strip("/").split("/")
                if len(parts) != 2 or parts[0] != proxy.secret or not re.fullmatch(r"[\w-]+", parts[1]):
                    self.send_error(404)
                    return
                headers = {"Authorization": f"Bearer {proxy.account.access_token()}"}
                if self.headers.get("Range"):
                    headers["Range"] = self.headers["Range"]
                try:
                    with requests.get(f"{GOOGLE_API}/files/{parts[1]}", params={"alt": "media",
                                      "supportsAllDrives": "true"}, headers=headers, stream=True,
                                      timeout=TIMEOUT) as r:
                        self.send_response(r.status_code)
                        for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                            if r.headers.get(name):
                                self.send_header(name, r.headers[name])
                        self.end_headers()
                        if body:
                            for chunk in r.iter_content(256 * 1024):
                                self.wfile.write(chunk)
                except Exception:  # проигрыватель увидит ошибку, а не оборванное соединение
                    try:
                        self.send_error(502)
                    except OSError:
                        pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, file_id: str) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/{self.secret}/{file_id}"


def make_client(account: Account):
    return YandexDiskClient(account) if account.provider.key == "yandex" else RcloneClient(account)


class SyncEngine:
    def __init__(self, cfg: AppConfig, client: YandexDiskClient, log):
        self.cfg = cfg
        self.log = log
        self.client = client

    def _remote(self, *parts):
        base = self.cfg.remote_folder.rstrip("/")
        tail = "/".join(p.strip("/") for p in parts if p)
        return base + ("/" + tail if tail else "")

    def _walk_remote(self, remote_path: str, prefix: str = ""):
        for item in self.client.list_remote(remote_path, missing_ok=True):
            name = item.get("name", "")
            item_type = item.get("type")
            rel = f"{prefix}/{name}" if prefix else name
            if item_type == "dir":
                yield from self._walk_remote(self._remote(rel), rel)
            elif item_type == "file":
                yield {
                    "path": rel,
                    "size": item.get("size"),
                    "modified": item.get("modified"),
                }

    @staticmethod
    def _remote_modified_to_epoch(value):
        if not value:
            return None
        try:
            text = value.replace("Z", "+00:00")
            return datetime.fromisoformat(text).timestamp()
        except Exception:
            return None

    def sync_down(self):
        local_root = Path(self.cfg.download_folder).expanduser().resolve()
        if not local_root.exists():
            raise FileNotFoundError("Локальная папка не найдена")

        files = list(self._walk_remote(self.cfg.remote_folder))
        if not files:
            self.log("На Диске нет файлов в выбранной папке")
            return

        for item in files:
            rel = item["path"]
            remote_path = self._remote(rel)
            local_path = local_root / rel
            remote_mtime = self._remote_modified_to_epoch(item.get("modified"))
            need_download = True
            if local_path.exists():
                same_size = item.get("size") is not None and local_path.stat().st_size == item.get("size")
                same_time = remote_mtime is not None and abs(local_path.stat().st_mtime - remote_mtime) < 2
                if same_size and same_time:
                    self.log(f"Пропуск без изменений: {rel}")
                    need_download = False
            if not need_download:
                continue
            self.log(f"Скачивание: {rel}")
            self.client.download_file(remote_path, local_path, item.get("size"))
            if remote_mtime is not None:
                try:
                    local_path.touch()
                    os.utime(local_path, (remote_mtime, remote_mtime))
                except Exception:
                    pass
            if self.cfg.delete_after_download:
                self.log(f"Удаление с Диска: {rel}")
                self.client.delete(remote_path)

        self.log("Скачивание завершено")


def format_size(size) -> str:
    if size is None:
        return ""
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ТБ"


def format_date(value) -> str:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%d.%m.%Y %H:%M")
    except (AttributeError, ValueError):
        return ""


def is_photo(item: dict) -> bool:
    return item.get("type") == "file" and (
        item.get("media_type") == "image" or (item.get("mime_type") or "").startswith("image/"))


def kind_of(item: dict) -> str:
    """Тип файла, ключ из KINDS."""
    _, dot, ext = item["name"].rpartition(".")
    return (dot and EXTENSIONS.get(ext.lower())) or MEDIA_TYPES.get(item.get("media_type")) or KIND_OTHER


def view_kind(item: dict) -> str:
    """Чем открыть в просмотре: photo, video, pdf. Пусто, если не умеем."""
    if item.get("type") != "file":
        return ""
    if is_photo(item):
        return "photo"
    if item["name"].lower().endswith(".pdf") or item.get("mime_type") == "application/pdf":
        return "pdf"
    return "video" if kind_of(item) == "video" else ""


def has_kind(item: dict, kind: str) -> bool:
    return kind == KIND_ALL or kind_of(item) == kind or (kind == KIND_MEDIA and kind_of(item) in ("photo", "video"))


def clean_path(path: str) -> str:
    return path.removeprefix("disk:")


def folder_of(item: dict) -> str:
    return clean_path(item["path"]).rpartition("/")[0] or "/"


def folded(text: str) -> str:
    """Для сравнения: без регистра, а «й» и «ё» с Mac и с Windows одинаковы."""
    return unicodedata.normalize("NFC", text).casefold()


def matching(items: list, text: str, kind: str) -> list:
    """Объекты нужного типа, в имени которых есть все слова."""
    words = folded(text).split()
    return [i for i in items if has_kind(i, kind) and all(word in folded(i["name"]) for word in words)]


def search(files: list, text: str, kind: str) -> list:
    """Поиск по всему Диску. Без выбранного типа находит и папки: отдельного
    списка папок у Яндекса нет, поэтому берём их из путей файлов."""
    result = matching(files, text, kind)
    if text.strip() and kind == KIND_ALL:
        folders = set()
        for item in files:
            folder = folder_of(item)
            while folder != "/" and folder not in folders:
                folders.add(folder)
                folder = folder.rpartition("/")[0] or "/"
        result += matching([{"type": "dir", "name": path.rpartition("/")[2], "path": "disk:" + path}
                            for path in folders], text, kind)
    return result


def without(files: list, removed: list) -> list:
    """Список без удалённых файлов и без содержимого удалённых папок."""
    gone = set(removed)
    inside = tuple(path.rstrip("/") + "/" for path in removed)
    return [i for i in files if i["path"] not in gone and not i["path"].startswith(inside)]


def taken(item: dict) -> str:
    """Дата съёмки, а если её нет, дата файла. Годится для сортировки."""
    return (item.get("exif") or {}).get("date_time") or item.get("modified") or ""


def file_md5(path: Path, cancelled: threading.Event) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            if cancelled.is_set():
                raise Cancelled()
            digest.update(chunk)
    return digest.hexdigest()


class Downloader:
    """Скачивает выбранные файлы и папки целиком."""

    def __init__(self, client: YandexDiskClient, items: list, target: Path, progress):
        self.client = client
        self.items = items
        self.target = target
        self.progress = progress  # progress(готово файлов, всего, байт готово, байт всего, имя)
        self.cancelled = threading.Event()

    def _collect(self, items, folder: Path):
        for item in items:
            if self.cancelled.is_set():
                raise Cancelled()
            name = item["name"]
            if name in ("", ".", "..") or "/" in name or "\0" in name:
                raise RuntimeError(f"Недопустимое имя: {name!r}")
            if item["type"] == "dir":
                (folder / name).mkdir(parents=True, exist_ok=True)
                yield from self._collect(self.client.list_remote(item["path"]), folder / name)
            else:
                yield item, folder / name

    def _free_name(self, path: Path, item: dict):
        """Куда писать. None, если такой файл уже скачан. Чужие файлы не затираем."""
        candidate, n = path, 2
        while candidate.exists():
            # Размера мало: в разных папках бывают разные файлы с одним именем и размером.
            if candidate.is_file() and candidate.stat().st_size == item.get("size") and (
                    not item.get("md5") or file_md5(candidate, self.cancelled) == item["md5"]):
                return None
            candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
            n += 1
        return candidate

    def run(self) -> dict:
        result = {"done": 0, "skipped": 0, "errors": [], "cancelled": False}
        try:
            files = list(self._collect(self.items, self.target))
            total = sum(item.get("size") or 0 for item, _ in files)
            ready = 0
            for number, (item, path) in enumerate(files):
                size = item.get("size")
                self.progress(number, len(files), ready, total, item["name"])
                local = self._free_name(path, item)
                if local is None:
                    result["skipped"] += 1
                else:
                    got = 0

                    def step(n):
                        nonlocal got
                        got += n
                        self.progress(number, len(files), ready + got, total, item["name"])

                    try:
                        self.client.download_file(item["path"], local, size, step, self.cancelled.is_set)
                        stamp = SyncEngine._remote_modified_to_epoch(item.get("modified"))
                        if stamp:
                            os.utime(local, (stamp, stamp))
                        result["done"] += 1
                    except (Cancelled, AuthError):
                        raise
                    except (requests.RequestException, RuntimeError, OSError) as e:
                        result["errors"].append(f"{item['name']}: {e}")
                ready += size or 0
        except Cancelled:
            result["cancelled"] = True
        return result


class Uploader:
    """Загружает файлы и папки на Диск. Ничего на Диске не перезаписывает."""

    def __init__(self, client: YandexDiskClient, paths: list, folder: str, progress):
        self.client = client
        self.paths = [Path(p) for p in paths]
        self.folder = folder
        self.progress = progress
        self.cancelled = threading.Event()
        self.remote = {}  # папка на Диске -> {имя: объект}

    def _listing(self, folder: str) -> dict:
        if folder not in self.remote:
            self.remote[folder] = {i["name"]: i for i in self.client.list_remote(folder)}
        return self.remote[folder]

    def _enter(self, folder: str, name: str) -> str:
        """Папка на Диске, при необходимости создаёт её."""
        path = folder.rstrip("/") + "/" + name
        known = self._listing(folder).get(name)
        if known is None:
            self.client.make_folder(path)
            self._listing(folder)[name] = {"name": name, "type": "dir"}
            self.remote[path] = {}
        elif known["type"] != "dir":
            raise RuntimeError("на Диске уже есть файл с таким именем")
        return path

    def _collect(self, paths, folder, files, errors):
        for path in paths:
            if self.cancelled.is_set():
                raise Cancelled()
            try:
                if path.is_dir():
                    inner = self._enter(folder, path.name)
                    # Ссылки внутри папок пропускаем: они могут вести по кругу или наружу.
                    self._collect(sorted(p for p in path.iterdir() if not p.is_symlink()), inner, files, errors)
                elif path.is_file():
                    files.append((path, folder, path.stat().st_size))
                else:
                    errors.append(f"{path.name}: это не файл и не папка")
            except (Cancelled, AuthError):
                raise
            except (requests.RequestException, RuntimeError, OSError) as e:
                errors.append(f"{path.name}: {e}")

    def _free_name(self, path: Path, folder: str, size: int):
        """Имя на Диске. None, если точно такой же файл там уже есть."""
        known = self._listing(folder)
        name, n, digest = path.name, 2, None
        while name in known:
            same = known[name]
            if same["type"] == "file" and same.get("size") == size and same.get("md5"):
                digest = digest or file_md5(path, self.cancelled)
                if digest == same["md5"]:
                    return None
            name = f"{path.stem} ({n}){path.suffix}"
            n += 1
        return name

    def run(self) -> dict:
        result = {"done": 0, "skipped": 0, "errors": [], "cancelled": False}
        try:
            files = []
            self._collect(self.paths, self.folder, files, result["errors"])
            total = sum(size for _, _, size in files)
            ready = 0
            for number, (path, folder, size) in enumerate(files):
                if self.cancelled.is_set():
                    raise Cancelled()
                self.progress(number, len(files), ready, total, path.name)
                sent = 0

                def step(n):
                    nonlocal sent
                    sent += n
                    self.progress(number, len(files), ready + sent, total, path.name)

                try:
                    name = self._free_name(path, folder, size)
                    if name is None:
                        result["skipped"] += 1
                    else:
                        self.client.upload_file(path, folder.rstrip("/") + "/" + name, step, self.cancelled.is_set)
                        self._listing(folder)[name] = {"name": name, "type": "file"}
                        result["done"] += 1
                except (Cancelled, AuthError):
                    raise
                except (requests.RequestException, RuntimeError, OSError) as e:
                    result["errors"].append(f"{path.name}: {e}")
                ready += size
        except Cancelled:
            result["cancelled"] = True
        return result


class Deleter:
    """Переносит выбранное в Корзину Диска."""

    def __init__(self, client: YandexDiskClient, items: list, progress):
        self.client = client
        self.items = items
        self.progress = progress
        self.cancelled = threading.Event()
        self.removed = []  # пути того, что действительно удалено

    def run(self) -> dict:
        result = {"done": 0, "skipped": 0, "errors": [], "cancelled": False}
        for number, item in enumerate(self.items):
            if self.cancelled.is_set():
                result["cancelled"] = True
                break
            self.progress(number, len(self.items), 0, 0, item["name"])
            try:
                self.client.delete(item["path"])
                self.removed.append(item["path"])
                result["done"] += 1
            except AuthError:
                raise
            except (requests.RequestException, RuntimeError) as e:
                result["errors"].append(f"{item['name']}: {e}")
        return result
