"""Проект AVIX NEXT: клипы, титры, звук, отмена, сохранение. Без окон и ffmpeg.

Клипы идут встык, как в iMovie: дырок не бывает, переход накладывает конец клипа на начало следующего.
Время на монтажной ленте считается в кадрах, в исходных файлах — в секундах.
"""
import copy
import json
import os
import re
import time
import uuid
from pathlib import Path

ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:3": (4, 3), "4:5": (4, 5)}


def sides(aspect):
    """Стороны кадра фильма. Кроме готовых форм бывает своя, по рамке обрезки: «1080:610»."""
    return ASPECTS.get(aspect) or tuple(int(v) for v in aspect.split(":"))


def aspect_of(w, h):
    """Название формы кадра w × h: готовая, если почти совпадает, иначе своя."""
    near = min(ASPECTS, key=lambda a: abs(ASPECTS[a][0] / ASPECTS[a][1] * h / w - 1))
    if abs(ASPECTS[near][0] / ASPECTS[near][1] * h / w - 1) < 0.015:
        return near
    return f"{max(1, round(w))}:{max(1, round(h))}"


SHORT = 0.1  # короче клип не сделать, секунды
CLIP = {"kind": "video", "path": "", "start": 0.0, "end": 4.0, "speed": 1.0, "volume": 1.0, "mute": False, "fit": "fit",
        "rotate": 0, "flip": False, "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "look": "none", "burns": False,
        "crop": None, "crop2": None, "temp": 0.0, "sharp": 0.0, "auto": None, "stab": False, "denoise": 0.0, "gain": 1.0, "eq": "none",
        "colors": ["#1c1c22", "#1c1c22"], "trans": None}
TITLE = {"text": "Ваш текст", "style": "title", "start": 0.0, "dur": 4.0, "size": 1.0, "color": "#ffffff", "font": "", "x": 0.0, "y": 0.0}
SOUND = {"path": "", "start": 0.0, "in": 0.0, "out": 1.0, "volume": 1.0, "mute": False, "fade_in": 0.0, "fade_out": 0.0, "link": False,
         "denoise": 0.0, "gain": 1.0, "eq": "none"}


def new_id():
    return uuid.uuid4().hex[:12]


def make(base, **values):
    return {**copy.deepcopy(base), **values, "id": new_id()}


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "avix-next"


def documents():
    """Папка «Документы» пользователя."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "user-dirs.dirs"
    try:
        found = re.search(r'^XDG_DOCUMENTS_DIR="(.+)"', config.read_text(encoding="utf-8"), re.M)
        if found:
            return Path(found[1].replace("$HOME", str(Path.home())))
    except OSError:
        pass
    return Path.home() / "Documents"


FILE, MEDIA = "Проект.json", "Медиа"  # что лежит в папке проекта


def library():
    """Где лежат папки проектов."""
    return Path(os.environ.get("AVIX_NEXT_HOME") or documents() / "AVIX NEXT")


def free_name(folder, name, tail=""):
    """Свободное имя: «Отпуск», «Отпуск 2»…"""
    out, n = folder / (name + tail), 2
    while out.exists():
        out, n = folder / f"{name} {n}{tail}", n + 1
    return out


def folder_name(name):
    name = re.sub(r'[/\\:*?"<>|\s]+', " ", name).strip(" .")
    while len(name.encode()) > 120:
        name = name[:-1]
    return name.strip() or "Фильм"


class Placed:
    """Место клипа на ленте: первый кадр, число кадров, сколько кадров занимает переход в начале и в конце."""
    __slots__ = ("clip", "at", "n", "tin", "tout")

    def __init__(self, clip, at, n, tin, tout):
        self.clip, self.at, self.n, self.tin, self.tout = clip, at, n, tin, tout

    @property
    def end(self):
        return self.at + self.n


class Project:
    def __init__(self, data=None, file=None):
        self.data = {"version": 1, "name": "Новый фильм", "aspect": "16:9", "fps": 30, "media": [], "clips": [], "titles": [], "sounds": []}
        if data:
            self.data.update(data)
            for key, base in (("clips", CLIP), ("titles", TITLE), ("sounds", SOUND)):
                self.data[key] = [{**copy.deepcopy(base), **item} for item in self.data[key]]
        self.file = Path(file) if file else None
        self.gone, self.lost = False, set()  # убран в корзину; файлы, которые не скопировались
        self.old, self.dropped = None, set()  # прежний файл без папки; убранное из списка, но ещё нужное отмене
        for item in self._files():
            if item[1] and not os.path.isabs(item[1]) and self.folder:
                item[0][item[2]] = str(self.folder / item[1])
        self.undos, self.redos, self.saved = [], [], None
        self._mark = None

    clips = property(lambda s: s.data["clips"])
    titles = property(lambda s: s.data["titles"])
    sounds = property(lambda s: s.data["sounds"])
    fps = property(lambda s: s.data["fps"])

    # --- время ---
    def frames(self, clip):
        return max(1, round((clip["end"] - clip["start"]) / clip["speed"] * self.fps))

    def layout(self):
        clips, out, at, tin = self.clips, [], 0, 0
        sizes = [self.frames(c) for c in clips]
        for i, c in enumerate(clips):
            tout = 0
            if c["trans"] and i + 1 < len(clips):
                tout = max(0, min(round(c["trans"]["dur"] * self.fps), sizes[i] // 2, sizes[i + 1] // 2))
            out.append(Placed(c, at, sizes[i], tin, tout))
            at, tin = at + sizes[i] - tout, tout
        return out

    def clips_end(self):
        places = self.layout()
        return places[-1].end if places else 0

    def total(self):
        """Длина фильма в кадрах: до конца последнего клипа или титра. Музыка фильм не удлиняет, если есть клипы."""
        end = self.clips_end()
        for t in self.titles:
            end = max(end, round((t["start"] + t["dur"]) * self.fps))
        if not end:
            end = max((round((s["start"] + s["out"] - s["in"]) * self.fps) for s in self.sounds), default=0)
        return end

    def find(self, id):
        for kind in ("clips", "titles", "sounds"):
            for i, item in enumerate(self.data[kind]):
                if item["id"] == id:
                    return kind, i, item
        return None, -1, None

    def at(self, frame):
        """Клип под кадром. В переходе — тот, которого больше видно."""
        for p in self.layout():
            if frame < p.end - p.tout / 2:
                return p
        return None

    # --- правки ---
    def snapshot(self):
        return json.dumps(self.data, ensure_ascii=False)

    def begin(self):
        """Начало правки. Вложенные вызовы (протяжка мышью) отменяются одним шагом."""
        if self._mark is None:
            self._mark = self.snapshot()
            self._ties = self._tie()

    def commit(self):
        if self._mark is None:
            return False
        before, self._mark = self._mark, None
        if before == self.snapshot():
            return False
        self.undos.append(before)
        del self.undos[:-200]
        self.redos.clear()
        return True

    def cancel(self):
        if self._mark is not None:
            self.data, self._mark = json.loads(self._mark), None

    def _tie(self):
        """Титры и отделённый звук держатся за клип, над которым стоят."""
        ties, places = {}, self.layout()
        for item in self.titles + [s for s in self.sounds if s["link"]]:
            frame = item["start"] * self.fps
            for p in places:
                if p.at <= frame < p.end - p.tout:
                    c = p.clip
                    ties[item["id"]] = (c["id"], c["start"] + (frame - p.at) / self.fps * c["speed"])
                    break
        return ties

    def ripple(self):
        """После правки клипов вернуть привязанное на свои места."""
        places = {p.clip["id"]: p for p in self.layout()}
        for item in self.titles + self.sounds:
            clip, source = self._ties.get(item["id"], (None, 0))
            if p := places.get(clip):
                local = (source - p.clip["start"]) / p.clip["speed"]
                item["start"] = p.at / self.fps + max(0.0, min(local, (p.n - 1) / self.fps))

    def edit(self, action, ripple=False):
        self.begin()
        result = action()
        if ripple:
            self.ripple()
        self.commit()
        return result

    def _step(self, source, target):
        if not source or self._mark is not None:
            return False
        target.append(self.snapshot())
        media = self.data["media"]
        self.data = json.loads(source.pop())  # список файлов отмена не трогает, только возвращает нужное ленте
        self.data["media"] = list(dict.fromkeys(media + [x["path"] for x in self.clips + self.sounds if x["path"]]))
        return True

    def undo(self):
        return self._step(self.undos, self.redos)

    def redo(self):
        return self._step(self.redos, self.undos)

    def split(self, frame):
        """Разрезать клип под кадром. Возвращает правую половину."""
        for i, p in enumerate(self.layout()):
            if p.at + max(1, p.tin) <= frame < p.end - p.tout:
                def cut():
                    left, right = p.clip, copy.deepcopy(p.clip)
                    right["id"] = new_id()
                    left["end"] = right["start"] = left["start"] + (frame - p.at) / self.fps * left["speed"]
                    left["trans"] = None
                    self.clips.insert(i + 1, right)
                    return right
                return self.edit(cut)
        return None

    def split_item(self, id, frame):
        """Разрезать титр или звук."""
        kind, i, item = self.find(id)
        cut = frame / self.fps - (item["start"] if item else 0)
        length = item and (item["dur"] if kind == "titles" else item["out"] - item["in"])
        if not item or not SHORT <= cut <= length - SHORT:
            return None

        def work():
            right = copy.deepcopy(item)
            right["id"], right["start"] = new_id(), item["start"] + cut
            if kind == "titles":
                item["dur"], right["dur"] = cut, length - cut
            else:
                item["out"] = right["in"] = item["in"] + cut
                item["fade_out"] = right["fade_in"] = 0.0
            self.data[kind].insert(i + 1, right)
            return right
        return self.edit(work)

    def remove(self, ids):
        def work():
            for kind in ("clips", "titles", "sounds"):
                self.data[kind] = [c for c in self.data[kind] if c["id"] not in ids]
        self.edit(work, ripple=True)

    def detach(self, id):
        """Отделить звук клипа: сам клип замолкает, звук ложится отдельной полосой."""
        _, i, clip = self.find(id)
        place = self.layout()[i]

        def work():
            sound = make(SOUND, path=clip["path"], start=place.at / self.fps, **{"in": clip["start"]}, out=clip["end"],
                         volume=clip["volume"], link=True, denoise=clip["denoise"], gain=clip["gain"], eq=clip["eq"])
            clip["mute"] = True
            self.sounds.append(sound)
            return sound
        return self.edit(work)

    # --- файлы ---
    @property
    def folder(self):
        """Папка проекта. Её нет у нового проекта и у проектов первых версий."""
        return self.file.parent if self.file and self.file.name == FILE else None

    def _files(self, data=None):
        """Все места, где записан путь к файлу: (где, путь, ключ)."""
        data = data or self.data
        out = [(data["media"], p, i) for i, p in enumerate(data["media"])]
        return out + [(x, x["path"], "path") for x in data["clips"] + data["sounds"]]

    def settle(self):
        """Завести папку проекта, если её ещё нет."""
        if not self.folder:
            home = library()
            home.mkdir(parents=True, exist_ok=True)
            folder = free_name(home, folder_name(self.data["name"]))
            (folder / MEDIA).mkdir(parents=True)
            self.old, self.file, self.saved = self.file, folder / FILE, None
        return self.folder

    def owns(self, path):
        return bool(self.folder) and str(path).startswith(f"{self.folder}/")

    def strangers(self):
        """Файлы фильма, которые лежат вне папки проекта."""
        return [p for p in dict.fromkeys(x[1] for x in self._files()) if p and not self.owns(p)]

    def swap(self, old, new):
        """Файл теперь читается с нового места — и в истории отмены тоже."""
        for where, path, key in self._files():
            if path == old:
                where[key] = new
        self.data["media"][:] = dict.fromkeys(self.data["media"])
        a, b = json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)
        self.undos[:], self.redos[:] = [x.replace(a, b) for x in self.undos], [x.replace(a, b) for x in self.redos]
        if self._mark is not None:
            self._mark = self._mark.replace(a, b)

    def uses(self, path):
        return any(p == path for _, p, _ in self._files())

    def spare(self):
        """Копии, которые убрали из проекта: их пора в корзину. Чужого, положенного в папку руками, здесь нет."""
        return [p for p in self.dropped if self.owns(p) and not self.uses(p) and os.path.exists(p)]

    def rename_folder(self):
        """Папка называется так же, как фильм. Только когда проект закрывают: пока он открыт, файлы читаются."""
        if not self.folder or re.fullmatch(re.escape(folder_name(self.data["name"])) + r"( \d+)?", self.folder.name):
            return
        old, new = self.folder, free_name(self.folder.parent, folder_name(self.data["name"]))
        os.rename(old, new)
        self.file = new / FILE
        for where, path, key in self._files():
            if path.startswith(f"{old}/"):
                where[key] = str(new) + path[len(str(old)):]

    def save(self):
        self.settle()
        data = copy.deepcopy(self.data)
        for where, path, key in self._files(data):  # внутри папки — без полного пути: её можно перенести
            if self.owns(path):
                where[key] = path[len(str(self.folder)) + 1:]
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if text == self.saved and self.file.exists():
            return
        temp = self.file.with_suffix(".tmp")
        with open(temp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, self.file)
        self.saved = text
        if self.old:  # проект первых версий переехал в свою папку
            self.old.rename(self.old.with_suffix(".json.old"))
            self.old = None

    @classmethod
    def load(cls, file):
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("clips"), list):
            raise ValueError("Это не проект AVIX NEXT")
        return cls(data, file)


def projects():
    """Сохранённые проекты, свежие первыми: (файл, имя, время)."""
    out = []
    for f in [*library().glob(f"*/{FILE}"), *(data_home() / "projects").glob("*.json")]:
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8")).get("name") or "Без имени", f.stat().st_mtime))
        except (OSError, ValueError, AttributeError):
            pass
    return sorted(out, key=lambda x: -x[2])
