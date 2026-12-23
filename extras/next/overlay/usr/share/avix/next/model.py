"""Проект AVIX NEXT: клипы, титры, звук, отмена, сохранение. Без окон и ffmpeg.

Клипы идут встык, как в iMovie: дырок не бывает, переход накладывает конец клипа на начало следующего.
Время на монтажной ленте считается в кадрах, в исходных файлах — в секундах.
"""
import copy
import json
import os
import time
import uuid
from pathlib import Path

ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:3": (4, 3), "4:5": (4, 5)}
SHORT = 0.1  # короче клип не сделать, секунды
CLIP = {"kind": "video", "path": "", "start": 0.0, "end": 4.0, "speed": 1.0, "volume": 1.0, "mute": False, "fit": "fit",
        "rotate": 0, "flip": False, "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "look": "none", "burns": False,
        "crop": None, "crop2": None, "temp": 0.0, "sharp": 0.0, "auto": None, "stab": False, "denoise": 0.0, "gain": 1.0, "eq": "none",
        "colors": ["#1c1c22", "#1c1c22"], "trans": None}
TITLE = {"text": "Ваш текст", "style": "title", "start": 0.0, "dur": 4.0, "size": 1.0, "color": "#ffffff", "x": 0.0, "y": 0.0}
SOUND = {"path": "", "start": 0.0, "in": 0.0, "out": 1.0, "volume": 1.0, "mute": False, "fade_in": 0.0, "fade_out": 0.0, "link": False,
         "denoise": 0.0, "gain": 1.0, "eq": "none"}


def new_id():
    return uuid.uuid4().hex[:12]


def make(base, **values):
    return {**copy.deepcopy(base), **values, "id": new_id()}


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "avix-next"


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
        self.data = json.loads(source.pop())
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
    def save(self):
        if not self.file:
            folder = data_home() / "projects"
            folder.mkdir(parents=True, exist_ok=True)
            self.file = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{new_id()[:4]}.json"
        text = json.dumps(self.data, ensure_ascii=False, indent=1)
        if text == self.saved and self.file.exists():
            return
        temp = self.file.with_suffix(".tmp")
        with open(temp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, self.file)
        self.saved = text

    @classmethod
    def load(cls, file):
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("clips"), list):
            raise ValueError("Это не проект AVIX NEXT")
        return cls(data, file)


def projects():
    """Сохранённые проекты, свежие первыми: (файл, имя, время)."""
    out = []
    for f in (data_home() / "projects").glob("*.json"):
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8")).get("name") or "Без имени", f.stat().st_mtime))
        except (OSError, ValueError, AttributeError):
            pass
    return sorted(out, key=lambda x: -x[2])
