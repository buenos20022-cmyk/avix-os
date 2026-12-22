"""Ядро галереи: поиск файлов, индекс, миниатюры, правка фото и видео. Без окон."""
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps

import heif

PHOTO_EXT = {"jpg", "jpeg", "jpe", "png", "gif", "webp", "bmp", "tif", "tiff", "svg", "avif", "heic", "heif"}
VIDEO_EXT = {"mp4", "m4v", "mov", "mkv", "webm", "avi", "3gp", "3g2", "mpg", "mpeg", "wmv", "flv", "mts", "m2ts", "ogv"}
# Эти форматы можно переписать на месте. Остальные сохраняются только копией.
PHOTO_WRITE = {"jpg": "JPEG", "jpeg": "JPEG", "jpe": "JPEG", "png": "PNG", "webp": "WEBP", "bmp": "BMP",
               "tif": "TIFF", "tiff": "TIFF"}
VIDEO_WRITE = {"mp4", "m4v", "mov", "mkv"}
SKIP_DIRS = {"node_modules", "__pycache__", "site-packages", "snap", "lost+found"}
TYPE_NAMES = {"jpg": "JPEG", "jpe": "JPEG", "tif": "TIFF", "heif": "HEIC", "mpg": "MPEG"}
HEIC = ("heic", "heif")
THUMB = 360
HEIC_HELP = "Для фото HEIC нужны пакеты heif-gdk-pixbuf и libheif-plugin-libde265"


def calm():
    """Фоновый поток уступает процессор остальным программам."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 15)
    except OSError:
        pass


def behind():
    """Вся программа уступает процессор рабочему столу и удалённому экрану.

    Ядро делит время между группами (у каждого сеанса своя), поэтому обычного nice мало: нужна своя группа.
    """
    try:
        if os.isatty(0):
            return  # из терминала: иначе перестал бы работать Ctrl+C
        os.setsid()
        Path("/proc/self/autogroup").write_text("10")
        behind.on = True
    except (OSError, AttributeError):
        pass


behind.on = False


def hurry(video):
    """Пока играет видео, уступать нельзя: рвутся кадры и звук. True — получилось (ядро не даёт менять чаще 10 раз в секунду)."""
    try:
        if behind.on:  # группа своя, рабочий стол не заденет
            Path("/proc/self/autogroup").write_text("0" if video else "10")
        return True
    except OSError:
        return False


class GalleryError(Exception):
    """Ошибка с текстом, который можно показать человеку."""


@dataclass
class Item:
    path: str
    kind: str  # photo | video
    size: int
    mtime: float
    taken: float
    width: int = 0
    height: int = 0
    duration: float = 0
    camera: str = ""
    fav: bool = False
    content: str = ""  # что на снимке, см. ai.py

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def folder(self):
        return os.path.dirname(self.path)

    @property
    def ext(self):
        return ext_of(self.path)

    @property
    def type_name(self):
        return TYPE_NAMES.get(self.ext, self.ext.upper())

    @property
    def screenshot(self):
        name = self.name.lower()
        return any(s in name for s in ("screenshot", "снимок экрана", "screenrecorder", "screencast"))


def ext_of(path):
    return os.path.splitext(path)[1][1:].lower()


def kind_of(path):
    ext = ext_of(path)
    return "photo" if ext in PHOTO_EXT else "video" if ext in VIDEO_EXT else None


# ---------- Поиск ----------

def default_folders(home):
    """Изображения, Видео и Документы — под теми именами, которые заданы в системе."""
    try:
        text = Path(home, ".config/user-dirs.dirs").read_text(encoding="utf-8")
    except OSError:
        text = ""
    found = []
    for key, names in (("PICTURES", ("Изображения", "Pictures")), ("VIDEOS", ("Видео", "Videos")),
                       ("DOCUMENTS", ("Документы", "Documents"))):
        m = re.search(rf'^XDG_{key}_DIR="\$HOME/(.+?)/?"', text, re.M)
        path = next((p for p in (os.path.join(home, n) for n in ([m[1]] if m else []) + list(names)) if os.path.isdir(p)), None)
        if path and path not in found:
            found.append(path)
    return found


def inside(path, folder):
    return path == folder or path.startswith(folder + "/")

def scan(root, projects=False, stop=lambda: False, hidden=()):
    """Файлы (путь, размер, mtime) под root.

    Скрытые папки, чужие диски и ссылки пропускаются. Папки с .git — это исходники
    программ: их картинки показываются, только если projects=True.
    hidden — папки, которые человек скрыл вместе со вложенными.
    """
    root = str(root)
    device = os.stat(root).st_dev
    stack = [root]
    while stack and not stop():
        try:
            current = stack.pop()
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        if not projects and current != root and any(e.name == ".git" for e in entries):
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in SKIP_DIRS and e.path not in hidden and e.stat(follow_symlinks=False).st_dev == device:
                        stack.append(e.path)
                elif e.is_file(follow_symlinks=False) and kind_of(e.name):
                    st = e.stat(follow_symlinks=False)
                    if st.st_size:
                        yield e.path, st.st_size, st.st_mtime
            except OSError:
                continue


# ---------- Сведения о файле ----------

NAME_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)([-_.]?)(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])"
                       r"(?:[-_ T.]{1,3}([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?(?!\d)")


def date_from_name(name):
    m = NAME_DATE.search(name)
    if not m:
        return None
    y, _, mo, d, h, mi, s = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(h or 12), int(mi or 0), int(s or 0)).timestamp()
    except (ValueError, OverflowError):
        return None


def exif_meta(exif, info):
    sub = exif.get_ifd(0x8769)
    for raw in (sub.get(36867), sub.get(36868), exif.get(306)):
        try:
            info["taken"] = datetime.strptime(str(raw).strip("\0 ")[:19], "%Y:%m:%d %H:%M:%S").timestamp()
            break
        except (ValueError, OverflowError):
            continue
    info["camera"] = " ".join(str(exif.get(t, "")).strip("\0 ") for t in (271, 272)).strip()


def photo_meta(path):
    info = {}
    try:
        if ext_of(path) in HEIC:
            info["width"], info["height"], raw = heif.read(path)
            exif = Image.Exif()
            exif.load(raw)
            exif_meta(exif, info)
            return info
        with Image.open(path) as im:
            info["width"], info["height"] = im.size
            exif = im.getexif()
            if exif.get(274, 1) in (5, 6, 7, 8):
                info["width"], info["height"] = im.size[::-1]
            exif_meta(exif, info)
    except Exception:  # битый файл или формат не для Pillow: останутся дата и размер
        pass
    return info


def video_meta(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json", "-show_entries",
             "stream=width,height,duration:stream_side_data=rotation:format=duration:format_tags=creation_time", path],
            capture_output=True, timeout=30).stdout
        data = json.loads(out)
        stream = data["streams"][0]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
        return {}
    info = {"width": stream.get("width", 0), "height": stream.get("height", 0)}
    if any(int(s.get("rotation", 0)) % 180 for s in stream.get("side_data_list", [])):
        info["width"], info["height"] = info["height"], info["width"]
    fmt = data.get("format", {})
    try:
        info["duration"] = float(fmt.get("duration") or stream.get("duration") or 0)
    except ValueError:
        pass
    try:
        when = datetime.fromisoformat(fmt["tags"]["creation_time"].replace("Z", "+00:00")).timestamp()
        if when > 86400 * 365:  # камеры без часов пишут 1904 или 1970 год
            info["taken"] = when
    except (KeyError, ValueError, OverflowError):
        pass
    return info


# ---------- Индекс ----------

class Library:
    def __init__(self, home=None, data=None, cache=None):
        # Только папка пользователя (/home/имя). Весь диск не просматривается никогда
        self.home = str(Path(home or Path.home()).resolve())
        if self.home in ("/", "/home", "/root"):
            raise GalleryError("Не удалось определить папку пользователя")
        self.data = Path(data or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "avix-gallery")
        self.cache = Path(cache or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "avix-gallery")
        self.originals = self.data / "originals"
        self.thumbs = self.cache / "thumbs"
        for folder in (self.originals, self.thumbs):
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            folder.parent.chmod(0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.data / "library.db", check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS media(path TEXT PRIMARY KEY, kind TEXT, size INT, mtime REAL, taken REAL,
                width INT, height INT, duration REAL, camera TEXT);
            CREATE TABLE IF NOT EXISTS fav(path TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS taken(path TEXT PRIMARY KEY, taken REAL);
            CREATE TABLE IF NOT EXISTS original(path TEXT PRIMARY KEY, backup TEXT, mtime REAL);
            CREATE TABLE IF NOT EXISTS content(path TEXT PRIMARY KEY, mtime REAL, text TEXT);
            CREATE TABLE IF NOT EXISTS setting(name TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS digest(path TEXT PRIMARY KEY, size INT, mtime REAL, hash TEXT);
        """)

    def _write(self, sql, args=()):
        with self.lock, self.db:
            self.db.execute(sql, args)

    def _one(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def setting(self, name, default=None):
        row = self._one("SELECT value FROM setting WHERE name=?", (name,))
        return json.loads(row[0]) if row else default

    def set_setting(self, name, value):
        self._write("INSERT OR REPLACE INTO setting VALUES(?,?)", (name, json.dumps(value)))

    def folders(self):
        """Папки, из которых собирается медиатека."""
        return self.setting("folders") or default_folders(self.home)

    def scope(self):
        """От чего зависит список файлов. Изменилось во время поиска — нужно искать заново."""
        return [self.folders(), self.setting("hidden", []), self.setting("projects", False)]

    def items(self):
        """То, что нашли в прошлый раз: окно открывается сразу, не дожидаясь поиска."""
        with self.lock:
            rows = self.db.execute("""SELECT m.path, kind, size, m.mtime, COALESCE(t.taken, m.taken), width, height,
                duration, camera, f.path IS NOT NULL, COALESCE(c.text, '') FROM media m
                LEFT JOIN taken t ON t.path=m.path LEFT JOIN fav f ON f.path=m.path
                LEFT JOIN content c ON c.path=m.path AND c.mtime=m.mtime""").fetchall()
        return [Item(*r[:9], bool(r[9]), r[10]) for r in rows]

    def add(self, path, size=None, mtime=None):
        """Читает сведения о файле и заносит его в индекс."""
        if size is None:
            st = os.stat(path)
            size, mtime = st.st_size, st.st_mtime
        kind = kind_of(path)
        info = photo_meta(path) if kind == "photo" else video_meta(path)
        taken = info.get("taken") or date_from_name(os.path.basename(path)) or mtime
        self._write("INSERT OR REPLACE INTO media VALUES(?,?,?,?,?,?,?,?,?)",
                    (path, kind, size, mtime, taken, info.get("width", 0), info.get("height", 0),
                     info.get("duration", 0), info.get("camera", "")))

    def refresh(self, projects=False, progress=lambda done, total: None, stop=lambda: False):
        """Сверяет индекс с диском. Возвращает True, если что-то изменилось."""
        hidden = set(self.setting("hidden", []))
        found = {}
        for folder in self.folders():
            if os.path.isdir(folder):
                found.update((p, (s, m)) for p, s, m in scan(folder, projects, stop, hidden))
        if stop():
            return False
        with self.lock:
            # HEIC без размеров записан прежней версией, которая их не читала: прочесть ещё раз
            known = {p: (s, m) if w or ext_of(p) not in HEIC else None
                     for p, s, m, w in self.db.execute("SELECT path, size, mtime, width FROM media")}
        gone = [(p,) for p in known if p not in found]
        if gone:
            with self.lock, self.db:
                self.db.executemany("DELETE FROM media WHERE path=?", gone)
                # папку могли убрать на время: описание пропадает только вместе с файлом
                self.db.executemany("DELETE FROM content WHERE path=?", [g for g in gone if not os.path.exists(g[0])])
        new = sorted((p for p in found if known.get(p) != found[p]), key=lambda p: -found[p][1])
        for i, path in enumerate(new):
            if stop():
                break
            try:
                self.add(path, *found[path])
            except OSError:
                continue
            progress(i + 1, len(new))
        self._clean_thumbs(found)
        return bool(gone or new)

    def set_fav(self, path, on):
        self._write("INSERT OR IGNORE INTO fav VALUES(?)" if on else "DELETE FROM fav WHERE path=?", (path,))

    def forget(self, path):
        self._write("DELETE FROM media WHERE path=?", (path,))
        self._write("DELETE FROM content WHERE path=?", (path,))
        self._write("DELETE FROM digest WHERE path=?", (path,))

    def set_content(self, path, mtime, text):
        self._write("INSERT OR REPLACE INTO content VALUES(?,?,?)", (path, mtime, text))

    # ---------- Дубли ----------

    def duplicates(self, items, progress=lambda done, total: None, stop=lambda: False):
        """Группы одинаковых файлов: [[тот, что останется, копия, …], …].

        Одинаковые — байт в байт: сначала совпадает размер, потом отпечаток содержимого.
        Отпечатки хранятся в индексе, второй поиск читает только новые и изменённые файлы.
        """
        by_size = {}
        for i in items:
            by_size.setdefault(i.size, []).append(i)
        alike = [i for same in by_size.values() if len(same) > 1 for i in same]
        with self.lock:
            known = {p: (s, m, h) for p, s, m, h in self.db.execute("SELECT path, size, mtime, hash FROM digest")}
        by_hash = {}
        for n, i in enumerate(alike):
            if stop():
                return None
            k = known.get(i.path)
            if k and k[0] == i.size and k[1] == i.mtime:
                h = k[2]
            else:
                try:
                    h = file_digest(i.path, stop)
                except OSError:
                    continue
                if h is None:
                    return None
                self._write("INSERT OR REPLACE INTO digest VALUES(?,?,?,?)", (i.path, i.size, i.mtime, h))
            by_hash.setdefault((i.size, h), []).append(i)
            progress(n + 1, len(alike))
        folders = self.folders()
        groups = [sorted(g, key=lambda i: keep_order(i, folders)) for g in by_hash.values() if len(g) > 1]
        return sorted(groups, key=lambda g: natural(g[0].name))

    def merge_into(self, keep, copies):
        """Избранное и описание копий переходят к файлу, который остаётся. Сами копии удаляет окно."""
        if any(c.fav for c in copies) and not keep.fav:
            keep.fav = True
            self.set_fav(keep.path, True)
        text = next((c.content for c in copies if c.content), "")
        if text and not keep.content:
            keep.content = text
            self.set_content(keep.path, keep.mtime, text)

    def clear_content(self):
        self._write("DELETE FROM content")

    # ---------- Миниатюры ----------

    def thumb_path(self, path, mtime):
        return self.thumbs / (hashlib.md5(f"{path}\0{mtime}".encode("utf-8", "surrogateescape")).hexdigest() + ".png")

    def has_thumb(self, path, mtime):
        return self.thumb_path(path, mtime).exists()

    def thumb(self, path, mtime, duration=0):
        """Путь к готовой миниатюре. Создаёт её при первом обращении."""
        target = self.thumb_path(path, mtime)
        if target.exists():
            return str(target)
        if kind_of(path) == "video":
            im = video_frame(path, min(1.0, duration / 4), THUMB)
        else:
            # Полный HEIC разбирается около секунды, готовая миниатюра из файла — мгновенно
            im = ext_of(path) in HEIC and heic_thumb(path) or load_image(path, THUMB)
        im.thumbnail((THUMB, THUMB), Image.LANCZOS)
        temp = target.with_suffix(f".{uuid.uuid4().hex}.tmp")
        im.save(temp, "PNG" if im.mode == "RGBA" else "JPEG", quality=88)
        os.replace(temp, target)
        return str(target)

    def _clean_thumbs(self, found):
        keep = {self.thumb_path(p, m).name for p, (s, m) in found.items()}
        for f in self.thumbs.iterdir():
            if f.suffix == ".png" and f.name not in keep:
                f.unlink(missing_ok=True)

    # ---------- Сохранение правок ----------

    def has_original(self, path):
        row = self._one("SELECT backup FROM original WHERE path=?", (path,))
        return bool(row) and (self.originals / row[0]).exists()

    def commit(self, temp, source, as_copy, ext):
        """Ставит готовый временный файл на место. Исходник перед заменой уходит в запас."""
        row = self._one("SELECT COALESCE(t.taken, m.taken) FROM media m LEFT JOIN taken t ON t.path=m.path "
                        "WHERE m.path=?", (source,))
        taken = row[0] if row else os.stat(source).st_mtime
        shutil.copymode(source, temp)
        if as_copy:
            target = place_copy(temp, source, ext)
        else:
            target = source
            if not self.has_original(source):
                backup = uuid.uuid4().hex + os.path.splitext(source)[1]
                mtime = os.stat(source).st_mtime
                shutil.copy2(source, self.originals / backup)
                self._write("INSERT OR REPLACE INTO original VALUES(?,?,?)", (source, backup, mtime))
            os.replace(temp, target)
        self._write("INSERT OR REPLACE INTO taken VALUES(?,?)", (target, taken))
        self.add(target)
        return target

    def revert(self, path):
        row = self._one("SELECT backup FROM original WHERE path=?", (path,))
        if not row or not (self.originals / row[0]).exists():
            raise GalleryError("Исходный файл не сохранился")
        backup = self.originals / row[0]
        temp = temp_beside(path, ext_of(path))
        try:
            shutil.copy2(backup, temp)
            os.replace(temp, path)
        finally:
            remove(temp)
        backup.unlink()
        self._write("DELETE FROM original WHERE path=?", (path,))
        self.add(path)

    def wallpaper(self, path):
        """Файл для фона рабочего стола: сам снимок или копия, если стол его не прочтёт или положит набок."""
        if ext_of(path) in ("jpg", "jpeg", "png", "bmp"):
            with Image.open(path) as im:
                if im.getexif().get(274, 1) == 1:
                    return path
        im = load_image(path)
        # Новое имя на каждый раз: иначе рабочий стол не заметит, что картинка сменилась
        target = self.data / f"wallpaper-{uuid.uuid4().hex}.png"
        im.save(target)
        for old in self.data.glob("wallpaper-*.png"):
            if old != target:
                old.unlink(missing_ok=True)
        return str(target)

    def set_wallpaper(self, path):
        """Меняет фон штатной программой AVIX: на всех мониторах и рабочих местах."""
        try:
            target = self.wallpaper(path)
        except (OSError, Image.DecompressionBombError) as e:
            raise GalleryError("Файл не читается") from e
        try:
            subprocess.run(["avix-wallpaper", target], capture_output=True, timeout=60)
            state = subprocess.run(["xfconf-query", "-c", "xfce4-desktop", "-lv"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GalleryError("Не сработала программа «Обои» (avix-wallpaper)") from e
        if os.path.realpath(target) not in state:
            raise GalleryError("Рабочий стол не принял картинку")

    def save_photo(self, path, edit, as_copy):
        ext = ext_of(path)
        with_alpha = None
        if not can_replace(path):
            if not as_copy:
                raise GalleryError("Этот файл можно сохранить только копией")
            if ext not in PHOTO_WRITE:
                with_alpha = load_image(path).mode == "RGBA"
                ext = "png" if with_alpha else "jpg"
        options = {}
        image = apply_edit(load_image(path), edit)
        try:
            with Image.open(path) as src:
                exif = src.getexif()
                exif[274] = 1  # поворот уже применён к самим точкам
                options["exif"] = exif.tobytes()
                if src.mode in ("RGB", "RGBA", "P") and src.info.get("icc_profile"):
                    options["icc_profile"] = src.info["icc_profile"]
        except Exception:
            options = {}
        fmt = PHOTO_WRITE[ext]
        if fmt == "JPEG":
            image = flatten(image)
            options.update(quality=95, subsampling=0)
        elif fmt == "WEBP":
            options.update(quality=95)
        elif fmt == "BMP":
            image, options = flatten(image), {}
        elif fmt == "TIFF":
            options.pop("exif", None)
            options.update(compression="tiff_lzw")
        temp = temp_beside(path, ext)
        try:
            image.save(temp, fmt, **options)
            return self.commit(temp, path, as_copy, ext)
        finally:
            remove(temp)

    def save_video(self, item, edit, start, end, as_copy, progress=lambda part: None, cancel=None):
        ext = item.ext if item.ext in VIDEO_WRITE else "mp4"
        if not as_copy and not can_replace(item.path):
            raise GalleryError("Этот файл можно сохранить только копией")
        temp = temp_beside(item.path, ext)
        try:
            export_video(item, edit, start, end, temp, progress, cancel or threading.Event())
            return self.commit(temp, item.path, as_copy, ext)
        finally:
            remove(temp)


def remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def temp_beside(path, ext):
    """Временный файл в той же папке: замена готовым файлом происходит одним действием."""
    return os.path.join(os.path.dirname(path), f".avix-gallery-{uuid.uuid4().hex}.{ext}")


def place_copy(temp, source, ext):
    """Ставит файл рядом с исходником под свободным именем, ничего не затирая."""
    base = re.sub(r" \(правка(?: \d+)?\)$", "", os.path.splitext(source)[0])
    n = 1
    while True:
        target = f"{base} (правка{'' if n == 1 else f' {n}'}).{ext}"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            n += 1
            continue
        os.replace(temp, target)
        return target


def copy_files(paths, folder, progress=lambda done, total: None, stop=lambda: False):
    """Копирует файлы в папку. Исходные не меняются, одноимённые не затираются: копия получит имя «имя (1)».
    Возвращает (готовые копии, [(файл, ошибка), …])."""
    copies, problems = [], []
    for n, source in enumerate(paths):
        if stop():
            break
        progress(n, len(paths))
        temp = temp_beside(os.path.join(folder, "x"), "part")  # недописанный файл скрыт и в галерею не попадёт
        try:
            with open(source, "rb") as src, open(temp, "xb") as dst:
                for block in iter(lambda: src.read(1 << 20), b""):
                    if stop():
                        break
                    dst.write(block)
            if stop():
                break
            try:
                shutil.copystat(source, temp)
            except OSError:
                pass  # флешка или сетевой диск: дату и права сохраняют не все
            copies.append(place_as(temp, folder, os.path.basename(source)))
        except OSError as e:
            problems.append((source, e.strerror or str(e)))
        finally:
            remove(temp)
    return copies, problems


def place_as(temp, folder, name):
    """Ставит готовый файл в папку под этим именем или ближайшим свободным."""
    base, ext = os.path.splitext(name)
    n = 0
    while True:
        target = os.path.join(folder, f"{base} ({n}){ext}" if n else name)
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            n += 1
            continue
        try:
            os.replace(temp, target)
        except OSError:
            remove(target)
            raise
        return target


def can_replace(path):
    ext = ext_of(path)
    if ext in VIDEO_WRITE:
        return True
    if ext not in PHOTO_WRITE:
        return False
    try:
        with Image.open(path) as im:
            return getattr(im, "n_frames", 1) == 1  # у анимации пропали бы остальные кадры
    except Exception:
        return False


# ---------- Фото ----------

def load_image(path, limit=None):
    """Картинка RGB или RGBA в правильной ориентации. limit — до какого размера можно уменьшить при чтении."""
    ext = ext_of(path)
    if ext == "svg" or ext in HEIC:
        return load_by_gdk(path, ext, limit)
    try:
        with Image.open(path) as im:
            if limit:
                im.draft("RGB", (limit, limit))
            im.load()
            im = ImageOps.exif_transpose(im)
            return normal_mode(im)
    except Image.DecompressionBombError:
        raise GalleryError("Изображение слишком большое")
    except Exception as e:
        if ext == "avif":
            return video_frame(path, 0)
        raise GalleryError("Файл повреждён или формат не поддерживается") from e


def heic_thumb(path):
    try:
        im = heif.thumbnail(path)
    except (OSError, ValueError):
        return None
    return im if im and max(im.size) >= 240 else None


def normal_mode(im):
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode.startswith("I;16") or im.mode in ("I", "F"):
        return im.convert("F").point(lambda v: v / 257).convert("L").convert("RGB")
    alpha = im.mode in ("LA", "PA", "La", "RGBa") or "transparency" in im.info
    return im.convert("RGBA" if alpha else "RGB")


def load_by_gdk(path, ext, limit):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib
    try:
        if ext == "svg":
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, limit or 1600, limit or 1600, True)
        else:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
    except GLib.Error as e:
        raise GalleryError(HEIC_HELP if ext != "svg" else "Не удалось прочитать SVG") from e
    mode = "RGBA" if pb.get_has_alpha() else "RGB"
    return Image.frombuffer(mode, (pb.get_width(), pb.get_height()), pb.get_pixels(), "raw", mode,
                            pb.get_rowstride(), 1).copy()


def flatten(im):
    if im.mode != "RGBA":
        return im.convert("RGB")
    white = Image.new("RGB", im.size, "white")
    white.paste(im, mask=im.getchannel("A"))
    return white


FULL = (0.0, 0.0, 1.0, 1.0)


@dataclass(frozen=True)
class Edit:
    """Правка. Порядок: отражение, четверти поворота по часовой, выравнивание, обрезка, цвет."""
    flip: bool = False
    quarter: int = 0
    angle: float = 0.0
    crop: tuple = FULL  # доли повёрнутого кадра: лево, верх, право, низ
    brightness: float = 1.0
    contrast: float = 1.0
    color: float = 1.0

    def rotate_right(self):
        l, t, r, b = self.crop
        return replace(self, quarter=(self.quarter + 1) % 4, crop=(1 - b, l, 1 - t, r))

    def rotate_left(self):
        return self.rotate_right().rotate_right().rotate_right()

    def mirror(self):
        """Отражает слева направо то, что сейчас видно."""
        l, t, r, b = self.crop
        return replace(self, flip=not self.flip, quarter=-self.quarter % 4, angle=-self.angle, crop=(1 - r, t, 1 - l, b))

    def mirror_vertical(self):
        return self.mirror().rotate_right().rotate_right()

    def size(self, w, h):
        return (h, w) if self.quarter % 2 else (w, h)


def apply_edit(im, edit, crop=True):
    if edit.flip:
        im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if edit.quarter:
        im = im.transpose({1: Image.Transpose.ROTATE_270, 2: Image.Transpose.ROTATE_180,
                           3: Image.Transpose.ROTATE_90}[edit.quarter])
    if edit.angle:
        im = straighten(im, edit.angle)
    if crop and edit.crop != FULL:
        im = im.crop(crop_box(edit.crop, *im.size))
    if (edit.brightness, edit.contrast, edit.color) != (1, 1, 1):
        alpha = im.getchannel("A") if im.mode == "RGBA" else None
        im = im.convert("RGB")
        for enhance, value in ((ImageEnhance.Brightness, edit.brightness), (ImageEnhance.Contrast, edit.contrast),
                               (ImageEnhance.Color, edit.color)):
            if value != 1:
                im = enhance(im).enhance(value)
        if alpha:
            im.putalpha(alpha)
    return im


def straighten(im, angle):
    """Наклон по часовой стрелке. Кадр приближается ровно настолько, чтобы не было пустых углов."""
    from math import cos, radians, sin
    w, h = im.size
    a = radians(angle)
    c, s = cos(a), sin(a)
    zoom = abs(c) + abs(s) * max(w / h, h / w)
    c, s = c / zoom, s / zoom
    cx, cy = w / 2, h / 2
    return im.transform((w, h), Image.Transform.AFFINE,
                        (c, s, cx - c * cx - s * cy, -s, c, cy + s * cx - c * cy), Image.Resampling.BICUBIC)


def crop_box(crop, w, h):
    l, t, r, b = crop
    x, y = min(round(l * w), w - 1), min(round(t * h), h - 1)
    return x, y, max(x + 1, min(w, round(r * w))), max(y + 1, min(h, round(b * h)))


# ---------- Видео ----------

def video_frame(path, at, limit=None):
    """Кадр видео в секунду at. Если там пусто — самый первый."""
    scale = ["-vf", f"scale='min({limit},iw)':'min({limit},ih)':force_original_aspect_ratio=decrease"] if limit else []
    for second in ((at, 0) if at else (0,)):
        try:
            out = subprocess.run(["nice", "ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-ss", f"{second:.3f}",
                                  "-i", path, "-map", "0:v:0", "-frames:v", "1", *scale, "-c:v", "ppm", "-f", "image2pipe", "-"],
                                 capture_output=True, timeout=60).stdout
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GalleryError("Не удалось прочитать видео") from e
        if out:
            return Image.open(io.BytesIO(out)).convert("RGB")
    raise GalleryError("Видео повреждено или формат не поддерживается")


def plain_video(path, target):
    """Копия без перекодирования: только изображение и звук. Для файлов, на которых застревает проигрыватель."""
    out = subprocess.run(["nice", "ffmpeg", "-v", "error", "-nostdin", "-y", "-i", path, "-map", "0:v:0", "-map", "0:a:0?",
                          "-c", "copy", "-f", "mov", target], capture_output=True, timeout=120)
    if out.returncode:
        raise GalleryError("Видео повреждено или формат не поддерживается")


def video_filter(edit, width, height):
    chain = []
    if edit.flip:
        chain.append("hflip")
    chain += {0: [], 1: ["transpose=clock"], 2: ["hflip", "vflip"], 3: ["transpose=cclock"]}[edit.quarter]
    w, h = edit.size(width, height)
    x, y, r, b = crop_box(edit.crop, w, h)
    # H.264 принимает только чётные стороны
    cw, ch = max(2, (r - x) // 2 * 2), max(2, (b - y) // 2 * 2)
    if (cw, ch) != (w, h):
        chain.append(f"crop={cw}:{ch}:{x}:{y}")
    return ",".join(chain)


def half_cpus():
    """Половина ядер списком для taskset. На всех сразу кодировщик подвешивает рабочий стол и удалённый экран."""
    cpus = sorted(os.sched_getaffinity(0))
    return ",".join(map(str, cpus[len(cpus) // 2:]))


def export_video(item, edit, start, end, target, progress, cancel):
    length = max(0.1, end - start)
    vf = video_filter(edit, item.width, item.height)
    cmd = ["nice", "-n", "19", "taskset", "-c", half_cpus(), "ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", item.path,
           "-t", f"{length:.3f}", "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0",
           *(["-vf", vf] if vf else []),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
           *([] if target.endswith("mkv") else ["-movflags", "+faststart"]), "-progress", "pipe:1", target]
    # Своя группа: пока играет видео, «Галерея» процессор не уступает (hurry), а кодировщик должен уступать всегда
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                          start_new_session=True) as proc:
        for _ in range(5):
            try:
                Path(f"/proc/{proc.pid}/autogroup").write_text("19")
                break
            except BlockingIOError:  # ядро не даёт менять чаще 10 раз в секунду
                time.sleep(0.12)
            except OSError:
                break
        tail = []
        # Отмена должна сработать, даже если ffmpeg молчит
        watcher_done = threading.Event()

        def watch():
            while not watcher_done.wait(0.2):
                if cancel.is_set():
                    proc.terminate()
                    return
        threading.Thread(target=watch, daemon=True).start()
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                progress(min(1.0, max(0, int(value) / 1e6 / length)))
            elif not re.fullmatch(r"[a-z_0-9]+", key):
                tail.append(line.strip())
        code = proc.wait()
        watcher_done.set()
    if cancel.is_set():
        raise GalleryError("Сохранение отменено")
    if code or not os.path.exists(target) or not video_meta(target).get("width"):
        raise GalleryError("Не удалось сохранить видео: " + (tail[-1] if tail else f"код {code}"))


# ---------- Сортировка и подписи ----------

MONTHS = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь".split()
MONTHS_OF = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
SORTS = (("taken", "Дата создания"), ("mtime", "Дата изменения"), ("type", "Тип файла"), ("size", "Размер"), ("name", "Имя"))


def date_text(stamp):
    d = datetime.fromtimestamp(stamp)
    return f"{d.day} {MONTHS_OF[d.month - 1]} {d.year}, {d:%H:%M}"


def size_text(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" or n >= 100 else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024


def files_text(n):
    one, few = n % 10 == 1 and n % 100 != 11, n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    return f"{n} " + ("файл" if one else "файла" if few else "файлов")


def time_text(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def natural(text):
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", text.lower()) if p]


COPY_MARK = re.compile(r"\(\d+\)|копия|copy|дубл", re.I)


def file_digest(path, stop=lambda: False):
    """Отпечаток содержимого. None — если остановили."""
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            if stop():
                return None
            h.update(block)
    return h.hexdigest()


def keep_order(item, folders=()):
    """Какой из одинаковых файлов оставить: в избранном, без «(1)» и «копия» в имени,
    из папки, что выше в списке галереи, ближе к её началу, с более коротким путём."""
    root = next((n for n, f in enumerate(folders) if inside(item.path, f)), len(folders))
    return (not item.fav, bool(COPY_MARK.search(os.path.splitext(item.name)[0])), root,
            item.path.count("/"), len(item.path), item.path)


def arrange(items, sort="taken", newest=True, scale="month"):
    """Группы [(заголовок, [файлы])] для сетки."""
    if sort in ("taken", "mtime"):
        items = sorted(items, key=lambda i: (getattr(i, sort), i.path), reverse=newest)

        def title(i):
            d = datetime.fromtimestamp(getattr(i, sort))
            return {"year": f"{d.year}", "month": f"{MONTHS[d.month - 1]} {d.year}",
                    "day": f"{d.day} {MONTHS_OF[d.month - 1]} {d.year}, {DAYS[d.weekday()]}"}.get(scale, "")
    elif sort == "type":
        items = sorted(items, key=lambda i: -i.taken if newest else i.taken)
        items.sort(key=lambda i: (i.kind, i.type_name))

        def title(i):
            return f"{'Фото' if i.kind == 'photo' else 'Видео'} · {i.type_name}"
    else:
        key = (lambda i: (i.size, i.path)) if sort == "size" else (lambda i: natural(i.name))
        items = sorted(items, key=key, reverse=newest if sort == "size" else not newest)

        def title(i):
            return ""
    groups = []
    for i in items:
        name = title(i)
        if not groups or groups[-1][0] != name:
            groups.append((name, []))
        groups[-1][1].append(i)
    return groups
