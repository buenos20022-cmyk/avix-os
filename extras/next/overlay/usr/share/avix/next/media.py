"""Исходные файлы: сведения, миниатюры, киноплёнка для ленты, форма звука. Всё складывается в ~/.cache/avix-next."""
import array
import hashlib
import json
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".3gp", ".mts", ".m2ts", ".ts", ".mpg", ".mpeg", ".wmv", ".flv", ".ogv", ".gif"}
PHOTO = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
SOUND = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac", ".wma", ".aif", ".aiff"}
STRIP_H = 72  # высота киноплёнки
PEAKS = 50  # отметок громкости в секунду
FFMPEG = ["ffmpeg", "-v", "error", "-nostdin"]
_info, _lock = {}, threading.Lock()
pool = ThreadPoolExecutor(2)  # не больше двух фоновых задач, чтобы не мешать просмотру


def low():
    """Фоновые процессы уступают просмотру и рабочему столу."""
    os.nice(15)


def kind_of(path):
    ext = Path(path).suffix.lower()
    return "video" if ext in VIDEO else "photo" if ext in PHOTO else "sound" if ext in SOUND else None


def cache(path, tail):
    s = os.stat(path)
    # Без папки: копия в проекте — тот же файл, и готовое для неё пересчитывать не нужно
    name = hashlib.sha1(f"{os.path.basename(path)}|{s.st_mtime_ns}|{s.st_size}".encode()).hexdigest()
    folder = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "avix-next"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder / f"{name}{tail}"


def _make(path, tail, build):
    """Готовый файл из кэша. Пишется рядом и переименовывается: обрыв не оставит битый файл."""
    out = cache(path, tail)
    if not out.exists():
        temp = out.with_name(f"{out.stem}-{os.getpid()}-{threading.get_ident()}{out.suffix}")
        try:
            build(temp)
            os.replace(temp, out)
        finally:
            temp.unlink(missing_ok=True)
    return str(out)


def _rate(text):
    try:
        a, b = text.split("/")
        return float(a) / float(b)
    except (ValueError, ZeroDivisionError, AttributeError):
        return 0.0


def probe(path):
    """Сведения о файле. ValueError, если открыть нельзя."""
    path = str(path)
    try:
        s = os.stat(path)
    except OSError:
        raise ValueError("Файл не найден") from None
    key = path, s.st_mtime_ns, s.st_size
    with _lock:
        if key in _info:
            return _info[key]
    kind = kind_of(path)
    if kind == "photo":
        w, h = photo_size(path)
        info = {"kind": "photo", "dur": 0.0, "w": w, "h": h, "audio": False}
    else:
        r = subprocess.run(["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", "file:" + path],
                           capture_output=True, timeout=60)
        data = json.loads(r.stdout or b"{}")
        streams = data.get("streams") or []
        video = next((x for x in streams if x.get("codec_type") == "video" and not x.get("disposition", {}).get("attached_pic")), None)
        audio = any(x.get("codec_type") == "audio" for x in streams)
        if not video and not audio:
            raise ValueError("Не удалось прочитать файл")
        dur = float(data.get("format", {}).get("duration") or 0)
        if video:
            # Кадры кончаются раньше звука: конец клипа — по картинке
            dur = float(video.get("duration") or 0) or dur
            w, h = int(video["width"]), int(video["height"])
            turn = next((int(x["rotation"]) for x in video.get("side_data_list", []) if "rotation" in x), 0)
            if turn % 180:
                w, h = h, w
            info = {"kind": "video", "dur": dur, "w": w, "h": h, "audio": audio, "fps": _rate(video.get("avg_frame_rate")),
                    "codec": video.get("codec_name"),
                    "matrix": video.get("color_space"), "hdr": video.get("color_transfer") in ("arib-std-b67", "smpte2084")}
        else:
            info = {"kind": "sound", "dur": dur, "w": 0, "h": 0, "audio": True}
        if dur <= 0:
            raise ValueError("Не удалось узнать длину файла")
    with _lock:
        _info[key] = info
    return info


HDR = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"


def heavy(info):
    """Процессору тяжело показывать такое видео на лету."""
    return info["kind"] == "video" and (info["codec"] in ("hevc", "av1", "vp9") or info["w"] * info["h"] * (info["fps"] or 30) > 1300 * 740 * 31)


def bring(source, folder, progress=lambda part: None, stop=None):
    """Скопировать файл в папку проекта. Под своим именем он появляется, только когда записан целиком."""
    from model import free_name
    folder, name = Path(folder), Path(source)
    folder.mkdir(parents=True, exist_ok=True)
    with open(source, "rb") as src:  # открытый файл дочитается, даже если его сейчас удалят
        s = os.fstat(src.fileno())
        for same in folder.iterdir():
            t = same.stat()
            if same.name.startswith(".") and same.suffix == ".part":  # след прерванного копирования: пишем по одному
                same.unlink()
            elif same.suffix == name.suffix and same.name.startswith(name.stem) and (t.st_size, t.st_mtime_ns) == (s.st_size, s.st_mtime_ns):
                return str(same)  # уже скопирован
        if shutil.disk_usage(folder).free < s.st_size + 300 * 2 ** 20:
            raise ValueError("на диске не хватает места")
        part = folder / f".{new_part()}.part"
        try:
            with open(part, "wb") as out:
                done = 0
                while data := src.read(4 * 2 ** 20):
                    if stop and stop.is_set():
                        raise Stopped
                    out.write(data)
                    done += len(data)
                    progress(done / max(1, s.st_size))
                out.flush()
                os.fsync(out.fileno())
            if done < s.st_size:
                raise ValueError("файл прочитался не до конца")
            os.utime(part, ns=(s.st_atime_ns, s.st_mtime_ns))
            out = free_name(folder, name.stem, name.suffix)
            os.rename(part, out)
            return str(out)
        finally:
            part.unlink(missing_ok=True)


def clips_folder():
    """Новая папка для клипа, скопированного с ленты. Прошлые живут сутки: вдруг их ещё вставляют."""
    import time
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "avix-next" / "clips"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in root.iterdir():
        if old.stat().st_mtime < time.time() - 86400:
            shutil.rmtree(old, ignore_errors=True)
    out = root / new_part()
    out.mkdir()
    return out


def new_part():
    import uuid
    return uuid.uuid4().hex[:12]


def light(path):
    """Готовая лёгкая копия для просмотра или None."""
    try:
        out = cache(path, "-light.mp4")
        return str(out) if out.exists() else None
    except OSError:
        return None


def make_light(path):
    """Лёгкая копия без звука: 540 точек по короткой стороне, частые опорные кадры. Экспорт её не использует."""
    info = probe(path)

    def build(out):
        source = "" if info.get("matrix") or info["h"] < 720 else ":in_color_matrix=bt709"
        size = "scale=-2:'min(540,ih)'" if info["w"] >= info["h"] else "scale='min(540,iw)':-2"
        chain = f"{size}{source}," + (HDR + "," if info["hdr"] else "") + "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
        _run([*FFMPEG, "-threads", "2", "-i", "file:" + path, "-an", "-sn", "-dn", "-map_metadata", "-1", "-vf", chain, "-fps_mode", "passthrough",
              "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-g", "15", "-threads", "2", "-colorspace", "bt709", "-color_range", "tv",
              "-y", "file:" + str(out)])
    return _make(path, "-light.mp4", build)


class Stopped(Exception):
    """Долгую работу прервали."""


_steady = threading.Lock()


def stable(path):
    """Готовая устойчивая копия или None."""
    try:
        out = cache(path, "-stable.mp4")
        return str(out) if out.exists() else None
    except OSError:
        return None


def make_stable(path, stop=None):
    """Убрать дрожание рук: первый проход запоминает движение, второй его сглаживает. Копия полного размера, идёт и в экспорт."""
    info = probe(path)

    def run(args, folder):
        p = subprocess.Popen(args, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, preexec_fn=low)
        try:
            while True:
                try:
                    _, err = p.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if stop and stop.is_set():
                        raise Stopped from None
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()
        if p.returncode:
            raise ValueError(err.decode("utf-8", "replace").strip()[-300:] or "Стабилизация не удалась")

    def build(out):
        moves = out.with_suffix(".trf")  # имя без пути: в фильтр не попадут чужие знаки
        source, size = "file:" + os.path.abspath(path), "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        if not info.get("matrix") and info["h"] >= 720:
            size += ":in_color_matrix=bt709"
        chain = size + "," + (HDR + "," if info["hdr"] else "") + "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
        try:
            run([*FFMPEG, "-threads", "3", "-i", source, "-an", "-sn", "-dn", "-vf",
                 f"{chain},vidstabdetect=shakiness=6:accuracy=12:result={moves.name}", "-fps_mode", "passthrough", "-f", "null", "-"], out.parent)
            run([*FFMPEG, "-threads", "3", "-i", source, "-an", "-sn", "-dn", "-map_metadata", "-1", "-vf",
                 f"{chain},vidstabtransform=input={moves.name}:smoothing=20:optzoom=1:interpol=bilinear", "-fps_mode", "passthrough", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "16", "-g", "30", "-threads", "3", "-colorspace", "bt709", "-color_range", "tv", "-y",
                 "file:" + str(out)], out.parent)
        finally:
            moves.unlink(missing_ok=True)
    with _steady:
        return _make(path, "-stable.mp4", build)


def analyse(path, start=0.0, end=0.0):
    """Подобрать улучшение картинки: чёрная и белая точки, середина, баланс белого, насыщенность."""
    info = probe(path)
    if info["kind"] == "photo":
        looks = [["-i", "file:" + photo_file(path)]]
    else:
        source = light(path) or path
        looks = [["-ss", f"{start + (end - start) * k:.3f}", "-i", "file:" + source] for k in (0.1, 0.35, 0.6, 0.85)]
    data = b""
    for look in looks:
        data += _run([*FFMPEG, *look, "-an", "-frames:v", "1", "-vf", (HDR + "," if info.get("hdr") and not light(path) else "") + "scale=96:96",
                      "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], timeout=60)
    if not data:
        raise ValueError("Не удалось прочитать кадры")
    channels = [sorted(data[i::3]) for i in range(3)]
    n = len(channels[0])
    lows, highs = ([c[int(n * q)] / 255 for c in channels] for q in (0.005, 0.995))
    # Наполовину по каждому цвету, наполовину общее: оттенок выравнивается, но закат не становится полднем
    lo = [min(0.14, 0.5 * v + 0.5 * min(lows)) for v in lows]
    hi = [max(0.62, 0.5 * v + 0.5 * max(highs)) for v in highs]
    mean = sum(max(0.0, min(1.0, (sum(c) / n / 255 - a) / (b - a))) for c, a, b in zip(channels, lo, hi)) / 3
    import math
    gamma = max(0.85, min(1.35, 1 + 0.6 * (math.log(max(0.02, min(0.98, mean))) / math.log(0.46) - 1)))
    rough = sum(max(data[i:i + 3]) - min(data[i:i + 3]) for i in range(0, len(data) - 2, 3)) / n / 255
    return {"lo": [round(v, 3) for v in lo], "hi": [round(v, 3) for v in hi], "gamma": round(gamma, 3), "sat": 1.15 if rough < 0.2 else 1.05}


def loudness(path, start, end):
    """Громкость куска на слух, LUFS. None — тишина."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{max(0.5, end - start):.3f}", "-i", "file:" + path,
                        "-vn", "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, preexec_fn=low, timeout=600)
    found = [x.split()[1] for x in r.stderr.decode("utf-8", "replace").splitlines() if x.strip().startswith("I:")]
    try:
        value = float(found[-1])
    except (IndexError, ValueError):
        return None
    return value if value > -60 else None


def tidy(days=45):
    """Убрать из кэша то, чем давно не пользовались."""
    import time
    folder = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "avix-next"
    for f in folder.glob("*-*.*"):
        try:
            s = f.stat()
            if max(s.st_atime, s.st_mtime) < time.time() - days * 86400:
                f.unlink()
        except OSError:
            pass


def _photo(path):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib
    try:  # через GdkPixbuf открываются и HEIC, и повёрнутые снимки
        w, h = GdkPixbuf.Pixbuf.get_file_info(path)[1:]
        if max(w, h) > 4096:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_size(path, 4096, 4096)
        else:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
        return pb.apply_embedded_orientation()
    except GLib.Error as e:
        raise ValueError(f"Не удалось открыть фото: {e.message}") from None


def photo_size(path):
    from PIL import Image
    try:
        with Image.open(path) as im:
            w, h = im.size
            return (h, w) if im.getexif().get(0x0112, 1) >= 5 else (w, h)
    except Exception:
        pb = _photo(path)
        return pb.get_width(), pb.get_height()


def photo_file(path):
    """Фото в виде PNG, понятном ffmpeg: повёрнутое как надо, не больше 4096 точек."""
    return _make(path, "-photo.png", lambda out: _photo(path).savev(str(out), "png", ["compression"], ["1"]))


def _run(args, **kw):
    r = subprocess.run(args, capture_output=True, preexec_fn=low, **kw)
    if r.returncode:
        raise ValueError(r.stderr.decode("utf-8", "replace").strip()[-300:] or "ffmpeg не справился")
    return r.stdout


def thumb(path):
    info = probe(path)
    if info["kind"] == "sound":
        return None

    def build(out):
        source = photo_file(path) if info["kind"] == "photo" else path
        seek = [] if info["kind"] == "photo" else ["-ss", f"{min(1.0, info['dur'] * 0.2):.2f}"]
        _run([*FFMPEG, *seek, "-i", "file:" + source, "-frames:v", "1", "-vf", "scale=320:240:force_original_aspect_ratio=decrease",
              "-q:v", "4", "-update", "1", "-y", "file:" + str(out)], timeout=60)
    return _make(path, "-thumb.jpg", build)


def strip_plan(info):
    """Сколько кадров в киноплёнке, их ширина и шаг в секундах."""
    width = max(16, min(240, round(STRIP_H * info["w"] / max(1, info["h"]) / 2) * 2))
    n = max(1, min(120, 30000 // width, int(info["dur"]) + 1))
    return n, width, info["dur"] / n


def strip(path):
    """Киноплёнка: один длинный снимок, кадры подряд. Читаются только опорные кадры, поэтому быстро."""
    info = probe(path)

    def build(out):
        if info["kind"] == "photo":
            source, n, args = photo_file(path), 1, []
            width = max(16, min(240, round(STRIP_H * info["w"] / max(1, info["h"]) / 2) * 2))
            vf = f"scale={width}:{STRIP_H}"
        else:
            source, args = path, (["-skip_frame", "nokey"] if info["dur"] > 20 else [])
            n, width, step = strip_plan(info)
            vf = f"fps={1 / step:.6f}:start_time=0:round=up,scale={width}:{STRIP_H},tpad=stop=-1:stop_mode=clone,tile={n}x1"
        _run([*FFMPEG, "-threads", "2", *args, "-i", "file:" + source, "-an", "-vf", vf, "-frames:v", "1", "-q:v", "4", "-update", "1",
              "-y", "file:" + str(out)], timeout=900)
    return _make(path, "-strip.jpg", build)


def peaks(path):
    """Громкость по времени, байт на 1/50 секунды."""
    def build(out):
        rate, step = PEAKS * 80, 80
        p = subprocess.Popen([*FFMPEG, "-i", "file:" + path, "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=low)
        with open(out, "wb") as f, p:
            while data := p.stdout.read(step * 2 * 500):
                a = array.array("h", data[:len(data) // 2 * 2])
                f.write(bytes(min(255, max(max(a[i:i + step]), -min(a[i:i + step])) >> 7) for i in range(0, len(a), step)))
    return Path(_make(path, "-peaks.bin", build)).read_bytes()
