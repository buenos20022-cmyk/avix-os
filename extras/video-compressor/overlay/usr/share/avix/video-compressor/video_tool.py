#!/usr/bin/env python3
"""Video Compressor (раньше Video Tool) — сжатие видео и раскадровка в ZIP (macOS; работает и в Linux, Windows).

Раскадровка: кадр каждые N мс, на кадре подпись — номер, время от начала видео и шаг.
После раскадровки показываются размеры видео и ZIP; в ZIP кладётся info.txt с теми же сведениями.
"""
import os
import subprocess
import sys
import tempfile
import shutil
import zipfile
import threading
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:
    DND_FILES = None
    TkinterDnD = None

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = None

APP_TITLE = "Video Compressor"

VIDEO_PATTERNS = "*.mp4 *.mov *.mkv *.MP4 *.MOV *.MKV"      # в Linux регистр букв важен, с iPhone приходят .MOV

# Поиск ffmpeg в PATH и типичных местах (macOS: MacPorts, Homebrew)
FFMPEG_PATH = None
FFPROBE_PATH = None


def find_tool(name):
    candidates = [
        shutil.which(name),
        f"/opt/local/bin/{name}",      # MacPorts
        f"/opt/homebrew/bin/{name}",   # Homebrew (Apple Silicon)
        f"/usr/local/bin/{name}",      # Homebrew (Intel)
        f"/usr/bin/{name}",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def check_ffmpeg():
    global FFMPEG_PATH, FFPROBE_PATH
    FFMPEG_PATH = find_tool("ffmpeg")
    FFPROBE_PATH = find_tool("ffprobe")
    return FFMPEG_PATH is not None


# Сжатие видео
VIDEO_COMPRESSION_PRESETS = {
    "10%": "18",
    "20%": "20",
    "30%": "22",
    "40%": "24",
    "50%": "26",
    "60%": "28",
    "70%": "30",
    "80%": "32",
    "90%": "34",
}

JPEG_QUALITY_PRESETS = {
    "95": "2",
    "90": "3",
    "85": "4",
    "80": "5",
    "75": "6",
    "70": "7",
    "60": "8",
    "50": "9",
}


def get_media_duration(input_path):
    probe = FFPROBE_PATH or find_tool("ffprobe")
    if not probe:
        return None
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", input_path],
            capture_output=True, text=True, check=True,
        )
        return float(result.stdout.strip())
    except Exception:
        return None


def format_size(bytes_count):
    if bytes_count is None:
        return "—"
    units = ["B", "KB", "MB", "GB"]
    size = float(bytes_count)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024


def format_duration(seconds):
    if seconds is None:
        return "—"
    m, s = divmod(seconds, 60)
    return f"{int(m)}:{s:06.3f}"


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


class Stopped(Exception):
    """Работу остановил пользователь."""


class Job:
    """Одна работа (сжатие или раскадровка), которую можно остановить из другого потока."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._stopped = False

    @property
    def stopped(self):
        return self._stopped

    def check(self):
        if self._stopped:
            raise Stopped()

    def start(self, cmd):
        # Если программу убьют или она упадёт, ядро само завершит ffmpeg: иначе он работает дальше без окна
        if sys.platform.startswith("linux") and shutil.which("setpriv"):
            cmd = ["setpriv", "--pdeathsig", "KILL", "--"] + cmd
        with self._lock:        # «Остановить» не проскочит между проверкой и запуском
            self.check()
            self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True, bufsize=1,
                                          encoding="utf-8", errors="replace")
            return self._proc

    def stop(self):
        """Завершает ffmpeg принудительно (SIGKILL); подпись кадров и упаковка прервутся на ближайшем кадре."""
        with self._lock:
            self._stopped = True
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()


def remove_file(path):
    try:
        os.remove(path)
    except OSError:
        pass


def run_ffmpeg(cmd, total_seconds, progress_cb, text, scale=1.0, job=None):
    """ffmpeg с ходом работы (0–100 × scale). Ошибка — RuntimeError с хвостом вывода ffmpeg, остановка — Stopped."""
    job = job or Job()
    proc = job.start(cmd)
    err = []
    t = threading.Thread(target=lambda: err.extend(proc.stderr.readlines()), daemon=True)
    t.start()
    try:
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_ms=") and total_seconds and progress_cb:
                try:
                    out_time_us = int(line.split("=", 1)[1])
                    pct = min(100, max(0, int(out_time_us / (total_seconds * 1_000_000) * 100)))
                    progress_cb(int(pct * scale), f"{text} {pct}%")
                except ValueError:
                    pass
        proc.wait()
        t.join(5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()
    job.check()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg вернул ошибку:\n" + "".join(err[-15:]))


def compress_video(input_path, output_path, compression_pct, progress_cb=None, job=None):
    if os.path.exists(output_path) and os.path.samefile(input_path, output_path):
        raise RuntimeError("Выходное видео совпадает с входным. Укажите другой путь.")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    # Пишем во временный файл рядом: недоделанное видео не останется и прежний результат не испортит
    base, ext = os.path.splitext(output_path)
    part_path = f"{base}.part{ext}"
    crf = VIDEO_COMPRESSION_PRESETS.get(compression_pct, "23")
    cmd = [FFMPEG_PATH or "ffmpeg", "-y", "-i", input_path,
           "-c:v", "libx264", "-crf", crf,
           "-c:a", "aac", "-b:a", "128k",
           "-progress", "pipe:1", "-nostats",
           part_path]
    try:
        run_ffmpeg(cmd, get_media_duration(input_path), progress_cb, "Сжимаю видео…", job=job)
        os.replace(part_path, output_path)
    finally:
        remove_file(part_path)
    if progress_cb:
        progress_cb(100, "Готово")


# Подпись на кадре: шрифт с кириллицей — системный, иначе подпись латиницей
FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",      # macOS
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Verdana.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",    # Linux
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",                       # Windows
]


def load_font(size):
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size), True
            except OSError:
                pass
    try:
        return ImageFont.load_default(size=size), False
    except TypeError:          # Pillow < 10.1
        return ImageFont.load_default(), False


def stamp_text(index, t_seconds, step_ms, cyrillic):
    if cyrillic:
        return f"#{index:04d}   {format_duration(t_seconds)}   шаг {step_ms} мс"
    return f"#{index:04d}   {format_duration(t_seconds)}   step {step_ms} ms"


def stamp_frames(files, start_ms, step_ms, quality, progress_cb=None, job=None):
    """Подписывает кадры: номер, время от начала видео, шаг. Сверху слева, на полупрозрачной плашке."""
    font = None
    q = int(quality) if str(quality).isdigit() else 90
    for i, path in enumerate(files, 1):
        if job:
            job.check()
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            if font is None:
                size = max(14, h // 32)
                font, cyrillic = load_font(size)
                pad = max(4, size // 3)
            text = stamp_text(i, start_ms / 1000.0 + (i - 1) * step_ms / 1000.0, step_ms, cyrillic)
            overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(overlay)
            x0, y0, x1, y1 = d.textbbox((pad, pad), text, font=font)
            d.rectangle((0, 0, x1 + pad, y1 + pad), fill=(0, 0, 0, 160))
            d.text((pad, pad), text, font=font, fill=(255, 235, 59, 255))
            out = Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")
            out.save(path, "JPEG", quality=q)
        if progress_cb and (i % 10 == 0 or i == len(files)):
            progress_cb(80 + int(15 * i / len(files)), f"Подписываю кадры… {i}/{len(files)}")


def frames_zip_path(input_path, step_ms):
    return f"{input_path}.frames_{step_ms}ms.zip"


def extract_frames_zip(input_path, step_ms, start_ms=0, end_ms=None, jpeg_quality="90", stamp=True,
                       progress_cb=None, job=None):
    """Кадр каждые step_ms мс в ZIP. Возвращает сведения: путь ZIP, число кадров, размеры, длительности."""
    if not check_ffmpeg():
        raise RuntimeError("Не найден ffmpeg (PATH, Homebrew, MacPorts).")
    if stamp and Image is None:
        raise RuntimeError("Для подписи кадров нужен Pillow: python3 -m pip install pillow")
    if end_ms is not None and end_ms <= start_ms:
        raise RuntimeError("«До» должно быть больше «С».")

    job = job or Job()
    video_seconds = get_media_duration(input_path)
    total_seconds = video_seconds
    if total_seconds is not None:
        if end_ms is not None:
            total_seconds = min(total_seconds, end_ms / 1000.0)
        total_seconds = max(0.0, total_seconds - start_ms / 1000.0)

    tmpdir = tempfile.mkdtemp(prefix="vt_frames_")
    try:
        cmd = [FFMPEG_PATH, "-y"]
        if start_ms:
            cmd += ["-ss", f"{start_ms / 1000.0:.3f}"]
        cmd += ["-i", input_path]
        if end_ms is not None:
            # -ss перед -i обнуляет время, поэтому конец — длительностью куска, а не -to
            cmd += ["-t", f"{(end_ms - start_ms) / 1000.0:.3f}"]
        qv = JPEG_QUALITY_PRESETS.get(str(jpeg_quality), "3")
        cmd += ["-an", "-vf", f"fps=1000/{step_ms}", "-fps_mode", "vfr", "-q:v", qv,
                "-progress", "pipe:1", "-nostats", os.path.join(tmpdir, "frame_%04d.jpg")]
        run_ffmpeg(cmd, total_seconds, progress_cb, "Извлекаю кадры…", scale=0.8 if stamp else 0.95,
                   job=job)

        files = sorted(os.path.join(tmpdir, f) for f in os.listdir(tmpdir) if f.endswith(".jpg"))
        if not files:
            raise RuntimeError("ffmpeg не выдал ни одного кадра (проверьте «С» и «До»).")
        if stamp:
            stamp_frames(files, start_ms, step_ms, jpeg_quality, progress_cb, job)

        video_size = file_size(input_path)
        info = [
            f"Видео: {os.path.basename(input_path)}",
            f"Размер видео: {format_size(video_size)} ({video_size} байт)",
            f"Длительность видео: {format_duration(video_seconds)}",
            f"Шаг: {step_ms} мс",
            f"Отрезок: с {start_ms} мс" + (f" до {end_ms} мс" if end_ms is not None else " до конца"),
            f"Кадров: {len(files)}",
            f"Подпись на кадрах: {'номер, время от начала видео (мин:сек), шаг' if stamp else 'нет'}",
            f"Сделано: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        ]
        if progress_cb:
            progress_cb(96, "Упаковываю ZIP…")
        zip_path = frames_zip_path(input_path, step_ms)
        part_path = zip_path + ".part"
        try:
            with zipfile.ZipFile(part_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("info.txt", "\n".join(info) + "\n")
                for path in files:
                    job.check()
                    zf.write(path, arcname=os.path.basename(path))
            job.check()
            os.replace(part_path, zip_path)
        finally:
            remove_file(part_path)
        if progress_cb:
            progress_cb(100, "Готово")
        return {"zip": zip_path, "frames": len(files), "zip_size": file_size(zip_path),
                "video_size": video_size, "video_seconds": video_seconds, "part_seconds": total_seconds}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --- Tkinter UI ---
if TkinterDnD:
    root = TkinterDnD.Tk()
else:
    root = tk.Tk(className="Video-compressor")      # класс окна: по нему док находит значок программы
root.title(APP_TITLE)
root.geometry("760x500")
root.minsize(760, 500)
root.resizable(True, True)
check_ffmpeg()

notebook = ttk.Notebook(root)
notebook.pack(fill="both", expand=True, padx=10, pady=10)

# ---- Вкладка 1: Сжатие ----
frame_compress = ttk.Frame(notebook)
frame_compress.columnconfigure(1, weight=1)
notebook.add(frame_compress, text="Сжать видео")

_compress_folder = None


def desktop_dir():
    """Рабочий стол; в Linux он может называться по-русски, настоящий путь знает xdg-user-dir."""
    if sys.platform.startswith("linux") and shutil.which("xdg-user-dir"):
        path = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip()
        if os.path.isdir(path):
            return path
    return os.path.join(os.path.expanduser("~"), "Desktop")


def desktop_compress_dir():
    global _compress_folder
    if _compress_folder and os.path.isdir(_compress_folder):
        return _compress_folder
    desktop = desktop_dir()
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    _compress_folder = os.path.join(desktop, f"Compress{stamp}")
    os.makedirs(_compress_folder, exist_ok=True)
    return _compress_folder


def compressed_output_path(input_path):
    folder = desktop_compress_dir()
    base = os.path.basename(input_path)
    name, _ext = os.path.splitext(base)
    return os.path.join(folder, f"PR{name}.mp4")


def create_progress_window(title, text, on_stop):
    win = tk.Toplevel(root)
    win.title(title)
    win.resizable(False, False)
    win.transient(root)
    win.grab_set()
    win.geometry("390x170")
    win.update_idletasks()
    x = root.winfo_rootx() + (root.winfo_width() - 390) // 2
    y = root.winfo_rooty() + (root.winfo_height() - 170) // 2
    win.geometry(f"390x170+{max(x, 0)}+{max(y, 0)}")
    ttk.Label(win, text=text).pack(pady=(16, 6))
    bar = ttk.Progressbar(win, mode="determinate", maximum=100, length=320)
    bar.pack(padx=20, pady=(0, 6))
    status = ttk.Label(win, text="0%")
    status.pack()
    btn_stop = ttk.Button(win, text="Остановить", command=on_stop)
    btn_stop.pack(pady=(10, 0))
    win.protocol("WM_DELETE_WINDOW", on_stop)      # крестик окна хода — то же, что «Остановить»
    return win, bar, status, btn_stop


def update_sizes(input_path=None, output_path=None):
    size = file_size(input_path) if input_path else None
    lbl_in_size.config(text=f"Размер до сжатия: {format_size(size)}")
    size = file_size(output_path) if output_path else None
    lbl_out_size.config(text=f"Размер после сжатия: {format_size(size)}")


def drop_path(data):
    """Путь из перетаскивания: {путь с пробелами} или путь; берётся первый файл."""
    data = data.strip()
    if data.startswith("{"):
        return data[1:data.index("}")] if "}" in data else data.strip("{}")
    return data.split()[0] if os.path.exists(data.split()[0]) and not os.path.exists(data) else data


def set_input_path(path):
    if path:
        path = drop_path(path)
        ent_in.delete(0, "end")
        ent_in.insert(0, path)
        ent_out.delete(0, "end")
        ent_out.insert(0, compressed_output_path(path))
        update_sizes(path, None)


def browse_input():
    path = filedialog.askopenfilename(filetypes=[("Video files", VIDEO_PATTERNS)])
    set_input_path(path)


def clear_compress_fields():
    ent_in.delete(0, "end")
    ent_out.delete(0, "end")
    update_sizes(None, None)


def browse_output():
    path = ent_in.get().strip()
    if not path:
        messagebox.showwarning("Внимание", "Сначала выберите входное видео.")
        return
    ent_out.delete(0, "end")
    ent_out.insert(0, compressed_output_path(path))


lbl_in = ttk.Label(frame_compress, text="Входное видео:")
lbl_in.grid(row=0, column=0, sticky="w", padx=5, pady=5)
ent_in = ttk.Entry(frame_compress)
ent_in.grid(row=0, column=1, sticky="ew", padx=5, pady=5)
btn_in = ttk.Button(frame_compress, text="Обзор", command=browse_input)
btn_in.grid(row=0, column=2, padx=5, pady=5)
btn_clear_in = ttk.Button(frame_compress, text="Очистить", command=clear_compress_fields)
btn_clear_in.grid(row=2, column=2, padx=5, pady=5, sticky="e")

lbl_out = ttk.Label(frame_compress, text="Выходное видео:")
lbl_out.grid(row=1, column=0, sticky="w", padx=5, pady=5)
ent_out = ttk.Entry(frame_compress)
ent_out.grid(row=1, column=1, sticky="ew", padx=5, pady=5)
btn_out = ttk.Button(frame_compress, text="Авто-путь", command=browse_output)
btn_out.grid(row=1, column=2, padx=5, pady=5)

lbl_in_size = ttk.Label(frame_compress, text="Размер до сжатия: —", foreground="gray")
lbl_in_size.grid(row=2, column=0, columnspan=2, sticky="w", padx=5, pady=2)
lbl_out_size = ttk.Label(frame_compress, text="Размер после сжатия: —", foreground="gray")
lbl_out_size.grid(row=3, column=0, columnspan=2, sticky="w", padx=5, pady=2)

lbl_video_quality = ttk.Label(frame_compress, text="Сжатие видео, %:")
lbl_video_quality.grid(row=4, column=0, sticky="w", padx=5, pady=5)
combo_video_quality = ttk.Combobox(frame_compress, values=list(VIDEO_COMPRESSION_PRESETS.keys()), width=8, state="readonly")
combo_video_quality.set("30%")
combo_video_quality.grid(row=4, column=1, sticky="w", padx=5, pady=5)


_stop_current = None        # остановка идущей работы; None — ничего не идёт
_closing = False


def close_app():
    """Закрытие программы: идущая работа останавливается, ffmpeg не остаётся в фоне."""
    global _closing
    if _stop_current is not None:
        if not messagebox.askyesno("Закрыть программу?", "Работа ещё идёт. Остановить её и закрыть программу?"):
            return
    if _stop_current is None:       # работы нет или она закончилась, пока висел вопрос
        root.destroy()
        return
    _closing = True                 # окно закроет finish(), когда поток уберёт временные файлы
    _stop_current()


root.protocol("WM_DELETE_WINDOW", close_app)


def run_in_background(title, text, button, work, on_done):
    """Работа в потоке с окном хода; окна и сообщения — только из главного потока Tk."""
    global _stop_current
    job = Job()

    def stop():
        btn_stop.config(state="disabled")
        status.config(text="Останавливаю…")
        job.stop()

    progress, bar, status, btn_stop = create_progress_window(title, text, stop)
    button.config(state="disabled")
    _stop_current = stop

    def set_progress(pct, msg):
        def _update():
            if job.stopped:
                return
            bar["value"] = pct
            status.config(text=msg)
        root.after(0, _update)

    def worker():
        try:
            result, error = work(set_progress, job), None
        except Exception as e:      # ошибка ffmpeg, диска, Pillow
            result, error = None, e

        def finish():
            global _stop_current
            _stop_current = None
            if _closing:
                root.destroy()
                return
            button.config(state="normal")
            progress.destroy()
            if isinstance(error, Stopped):
                return
            if error is not None:
                messagebox.showerror("Ошибка", str(error))
            else:
                on_done(result)
        root.after(0, finish)

    threading.Thread(target=worker, daemon=True).start()


def do_compress():
    inp = ent_in.get().strip()
    out = ent_out.get().strip()
    compression_pct = combo_video_quality.get().strip()
    if not inp:
        messagebox.showwarning("Внимание", "Укажите входное видео.")
        return
    if not out:
        out = compressed_output_path(inp)
        ent_out.delete(0, "end")
        ent_out.insert(0, out)
    if not check_ffmpeg():
        messagebox.showerror("ffmpeg не найден", "Не найден ffmpeg (PATH, Homebrew, MacPorts).")
        return

    def done(_r):
        update_sizes(inp, out)
        messagebox.showinfo("Готово", f"Видео сжато ({compression_pct}):\n{out}\n\n"
                                      f"До: {format_size(file_size(inp))}\nПосле: {format_size(file_size(out))}")

    run_in_background("Сжатие видео", "Сжимаю видео…", btn_compress,
                      lambda cb, job: compress_video(inp, out, compression_pct, progress_cb=cb, job=job), done)


btn_compress = ttk.Button(frame_compress, text="Сжать", command=do_compress)
btn_compress.grid(row=5, column=0, columnspan=3, pady=10)

# ---- Вкладка 2: Извлечь кадры ----
frame_frames = ttk.Frame(notebook)
frame_frames.columnconfigure(1, weight=1)
notebook.add(frame_frames, text="Извлечь кадры")


def show_video_info(path):
    if path and os.path.isfile(path):
        dur = get_media_duration(path)
        lbl_vid_info.config(text=f"Видео: {format_size(file_size(path))}, длительность {format_duration(dur)}")
    else:
        lbl_vid_info.config(text="Видео: —")
    lbl_zip_info.config(text="ZIP: —")


def set_video_path(path):
    if path:
        path = drop_path(path)
        ent_vid.delete(0, "end")
        ent_vid.insert(0, path)
        show_video_info(path)


def browse_video():
    set_video_path(filedialog.askopenfilename(filetypes=[("Video files", VIDEO_PATTERNS)]))


def clear_video_path():
    ent_vid.delete(0, "end")
    show_video_info(None)


lbl_vid = ttk.Label(frame_frames, text="Видео:")
lbl_vid.grid(row=0, column=0, sticky="w", padx=5, pady=5)
ent_vid = ttk.Entry(frame_frames)
ent_vid.grid(row=0, column=1, sticky="ew", padx=5, pady=5)
ent_vid.bind("<FocusOut>", lambda _e: show_video_info(ent_vid.get().strip()))
btn_vid = ttk.Button(frame_frames, text="Обзор", command=browse_video)
btn_vid.grid(row=0, column=2, padx=5, pady=5)
btn_clear_vid = ttk.Button(frame_frames, text="Очистить", command=clear_video_path)
btn_clear_vid.grid(row=0, column=3, padx=5, pady=5)

# перетаскивание: файл попадает в поле той вкладки, которая открыта
if DND_FILES:
    def on_drop(e):
        if notebook.index(notebook.select()) == 0:
            set_input_path(e.data)
        else:
            set_video_path(e.data)
    for widget in (root, frame_compress, ent_in, frame_frames, ent_vid):
        widget.drop_target_register(DND_FILES)
        widget.dnd_bind("<<Drop>>", on_drop)

lbl_step = ttk.Label(frame_frames, text="Шаг (мс): от 10 до 2000")
lbl_step.grid(row=1, column=0, sticky="w", padx=5, pady=5)
ent_step = ttk.Entry(frame_frames, width=10)
ent_step.insert(0, "100")
ent_step.grid(row=1, column=1, sticky="w", padx=5, pady=5)

lbl_start = ttk.Label(frame_frames, text="С (мс, опционально):")
lbl_start.grid(row=2, column=0, sticky="w", padx=5, pady=5)
ent_start = ttk.Entry(frame_frames, width=10)
ent_start.insert(0, "0")
ent_start.grid(row=2, column=1, sticky="w", padx=5, pady=5)

lbl_end = ttk.Label(frame_frames, text="До (мс, опционально):")
lbl_end.grid(row=3, column=0, sticky="w", padx=5, pady=5)
ent_end = ttk.Entry(frame_frames, width=10)
ent_end.grid(row=3, column=1, sticky="w", padx=5, pady=5)

lbl_jpeg_quality = ttk.Label(frame_frames, text="Качество JPEG:")
lbl_jpeg_quality.grid(row=4, column=0, sticky="w", padx=5, pady=5)
combo_jpeg_quality = ttk.Combobox(frame_frames, values=list(JPEG_QUALITY_PRESETS.keys()), width=8, state="readonly")
combo_jpeg_quality.set("90")
combo_jpeg_quality.grid(row=4, column=1, sticky="w", padx=5, pady=5)

var_stamp = tk.BooleanVar(value=True)
chk_stamp = ttk.Checkbutton(frame_frames, text="Подписать кадры: номер, время от начала видео, шаг",
                            variable=var_stamp)
chk_stamp.grid(row=5, column=0, columnspan=3, sticky="w", padx=5, pady=5)

lbl_vid_info = ttk.Label(frame_frames, text="Видео: —", foreground="gray")
lbl_vid_info.grid(row=6, column=0, columnspan=3, sticky="w", padx=5, pady=2)
lbl_zip_info = ttk.Label(frame_frames, text="ZIP: —", foreground="gray")
lbl_zip_info.grid(row=7, column=0, columnspan=3, sticky="w", padx=5, pady=2)


def do_extract():
    vid = ent_vid.get().strip()
    try:
        step = int(ent_step.get())
        if step < 10 or step > 2000:
            raise ValueError
    except ValueError:
        messagebox.showerror("Ошибка", "Шаг должен быть целым числом от 10 до 2000 (мс).")
        return
    try:
        start_ms_val = int(ent_start.get().strip() or 0)
        end_ms_val = int(ent_end.get().strip()) if ent_end.get().strip() else None
    except ValueError:
        messagebox.showerror("Ошибка", "«С» и «До» — целые числа в миллисекундах.")
        return
    if not vid or not os.path.isfile(vid):
        messagebox.showwarning("Внимание", "Выберите видео.")
        return
    if not check_ffmpeg():
        messagebox.showerror("ffmpeg не найден", "Не найден ffmpeg (PATH, Homebrew, MacPorts).")
        return
    show_video_info(vid)
    jpeg_quality = combo_jpeg_quality.get().strip()
    stamp = var_stamp.get()

    def done(r):
        lbl_vid_info.config(text=f"Видео: {format_size(r['video_size'])}, длительность {format_duration(r['video_seconds'])}")
        lbl_zip_info.config(text=f"ZIP: {format_size(r['zip_size'])}, кадров {r['frames']} (шаг {step} мс)")
        messagebox.showinfo("Готово", f"Кадры сохранены в:\n{r['zip']}\n\n"
                                      f"Кадров: {r['frames']}, шаг {step} мс\n"
                                      f"Видео: {format_size(r['video_size'])}\n"
                                      f"ZIP: {format_size(r['zip_size'])}")

    run_in_background("Извлечение кадров", "Извлекаю кадры…", btn_extract,
                      lambda cb, job: extract_frames_zip(vid, step, start_ms_val, end_ms_val, jpeg_quality, stamp,
                                                         progress_cb=cb, job=job), done)


btn_extract = ttk.Button(frame_frames, text="Извлечь кадры в ZIP", command=do_extract)
btn_extract.grid(row=8, column=0, columnspan=3, pady=10)

note = f"ffmpeg: {FFMPEG_PATH or 'не найден'}"
lbl_note = ttk.Label(root, text=note, foreground="gray")
lbl_note.pack(side="bottom", fill="x", padx=5, pady=5)

if __name__ == "__main__" and "--selftest" not in sys.argv:
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):      # «Открыть с помощью» в файлах
        set_input_path("{" + os.path.abspath(sys.argv[1]) + "}")
    root.mainloop()
