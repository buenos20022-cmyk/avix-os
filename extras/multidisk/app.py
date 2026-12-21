"""Окно Yandex Disk Downloader (GTK 3)."""
import re
import threading
import webbrowser
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

import core  # noqa: E402
import sendto  # noqa: E402
import pdf  # noqa: E402
from views import PdfView, VideoView  # noqa: E402

PRG = "multidisk"
# Класс окна. Должен совпадать со StartupWMClass в ярлыке (build_deb.py),
# иначе док не свяжет окно с приложением.
WM_CLASS = "Multidisk"
TILE = 150
COL_PIXBUF, COL_NAME, COL_TIP, COL_INDEX, COL_READY, COL_SMALL, COL_SIZE, COL_DATE, COL_FOLDER = range(9)
CHECK_SIZE = 22
# Галочки темы в списке мелкие и бледные: рисуем рамку темнее, а отмеченную заливаем цветом.
CSS = b"""
.view check { color: #ffffff; background: #ffffff; border: 2px solid #5f6368; border-radius: 4px; box-shadow: none; }
.view check:checked, .view check.files:checked:selected, .view check.files:checked:selected:backdrop { color: #ffffff; background: #1a73e8; border-color: #ffffff;
  -gtk-icon-source: -gtk-icontheme("object-select-symbolic"); }
.files:selected, .files:selected:backdrop { background-color: #c6dcfb; color: #202124; }
"""
PDF_LIMIT = 200 * 1024 * 1024  # PDF читается в память целиком
RECENT = 5
SORT_NAME, SORT_NEW, SORT_OLD, SORT_BIG = range(4)


def run_async(work, done, failed):
    """work идёт в потоке, done и failed вызываются в потоке окна."""
    def job():
        try:
            result = work()
        except Exception as e:
            GLib.idle_add(lambda error=e: failed(error) and False)
        else:
            GLib.idle_add(lambda: done(result) and False)

    threading.Thread(target=job, daemon=True).start()


def decode(data: bytes, limit=None):
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(data)
    finally:
        loader.close()
    pixbuf = loader.get_pixbuf()
    pixbuf = pixbuf.apply_embedded_orientation() or pixbuf
    return fit(pixbuf, limit, limit) if limit else pixbuf


def fit(pixbuf, width, height):
    """Уменьшает до рамки с сохранением пропорций. Не увеличивает."""
    scale = min(width / pixbuf.get_width(), height / pixbuf.get_height(), 1)
    if scale == 1:
        return pixbuf
    return pixbuf.scale_simple(max(1, round(pixbuf.get_width() * scale)),
                               max(1, round(pixbuf.get_height() * scale)), GdkPixbuf.InterpType.BILINEAR)


def icon_button(icon, tip, handler):
    button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    button.set_tooltip_text(tip)
    button.connect("clicked", lambda b: handler())
    return button


def text_button(text, handler):
    button = Gtk.Button(label=text)
    button.connect("clicked", lambda b: handler())
    return button


def make_menu(entries):
    menu = Gtk.Menu()
    for text, handler in entries:  # вместо действия может быть список — вложенное меню; пустой текст — черта
        entry = Gtk.MenuItem(label=text) if text else Gtk.SeparatorMenuItem()
        if isinstance(handler, list):
            entry.set_submenu(make_menu(handler))
        elif handler:
            entry.connect("activate", lambda m, h=handler: h())
        menu.append(entry)
    menu.show_all()
    return menu


def menu_button(label, entries):
    button = Gtk.MenuButton(label=label)
    button.set_popup(make_menu(entries))
    return button


class FolderTree(Gtk.TreeView):
    """Дерево папок. Содержимое ветки загружается, когда её раскрывают."""

    def __init__(self, app):
        self.app = app
        self.model = Gtk.TreeStore(str, str)  # имя, путь; путь пуст у строки «загрузка»
        super().__init__(model=self.model, headers_visible=False, activate_on_single_click=True)
        column = Gtk.TreeViewColumn()
        icon = Gtk.CellRendererPixbuf(icon_name="folder")
        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        column.pack_start(icon, False)
        column.pack_start(name, True)
        column.add_attribute(name, "text", 0)
        self.append_column(column)
        self.connect("row-activated", lambda v, p, c: self._open(p))
        self.connect("row-expanded", lambda v, i, p: self._expanded(i))
        self.connect("button-press-event", self._pressed)
        self.reset()

    def reset(self):
        self.model.clear()
        self.loaded = set()
        self.nodes = {"/": self.model.append(None, ["Диск", "/"])}

    def _open(self, tree_path):
        path = self.model[tree_path][1]
        if path and (path != self.app.path or self.app.searching()):
            self.app.open(path)

    def folder(self, tree_path):
        """Папка в этой строке. None у корня и у строки «загрузка»."""
        path = self.model[tree_path][1] if tree_path else ""
        if path in ("", "/"):
            return None
        return {"type": "dir", "name": path.rpartition("/")[2], "path": "disk:" + path}

    def _pressed(self, view, event):
        if event.button != 3 or event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        hit = self.get_path_at_pos(int(event.x), int(event.y))
        item = self.folder(hit[0]) if hit else None
        if item:
            self.app.show_menu([item], event)
        return True

    def forget(self, path):
        if path in self.nodes:
            self._forget(path)

    def _expanded(self, node):
        path = self.model[node][1]
        if path in self.loaded:
            return
        session = self.app.session

        def done(items):
            if session == self.app.session:
                self.fill(path, items)

        def failed(error):
            if session == self.app.session and path in self.nodes:
                self.collapse_row(self.model.get_path(self.nodes[path]))

        run_async(lambda: self.app.client().list_remote(path), done, failed)

    def _add(self, parent, name, position=-1):
        path = parent.rstrip("/") + "/" + name
        self.nodes[path] = self.model.insert(self.nodes[parent], position, [name, path])
        self.model.append(self.nodes[path], ["Загрузка…", ""])
        return path

    def _forget(self, path):
        self.model.remove(self.nodes[path])
        for known in [p for p in self.nodes if p == path or p.startswith(path + "/")]:
            del self.nodes[known]
            self.loaded.discard(known)

    def fill(self, path, items):
        """Приводит ветку к тому, что на Диске, не сворачивая остальное."""
        if path not in self.nodes:
            return
        names = sorted((i["name"] for i in items if i["type"] == "dir"), key=str.lower)
        prefix = path.rstrip("/") + "/"
        for known in [p for p in self.nodes if p != "/" and p.rsplit("/", 1)[0] + "/" == prefix]:
            if known[len(prefix):] not in names:
                self._forget(known)
        for position, name in enumerate(names):
            if prefix + name not in self.nodes:
                self._add(path, name, position)
        node = self.model.iter_children(self.nodes[path])
        while node:
            following = self.model.iter_next(node)
            if not self.model[node][1]:
                self.model.remove(node)
            node = following
        self.loaded.add(path)

    def show_path(self, path, items):
        """Раскрывает дерево до открытой папки и выделяет её."""
        parent = "/"
        for name in [p for p in path.split("/") if p]:
            here = parent.rstrip("/") + "/" + name
            if here not in self.nodes:
                self._add(parent, name)
            parent = here
        self.fill(path, items)
        tree_path = self.model.get_path(self.nodes[path])
        self.expand_to_path(tree_path)
        self.get_selection().select_path(tree_path)
        self.scroll_to_cell(tree_path, None, False, 0, 0)


class Viewer(Gtk.Window):
    """Просмотр фото, видео и PDF: стрелки листают, Esc закрывает."""

    def __init__(self, app, files, index):
        super().__init__(title="Просмотр")
        self.app = app
        self.files = files
        self.index = index
        self.cache = OrderedDict()
        self.loading = set()
        self.ticket = 0  # меняется при каждом переходе: опоздавший ответ не покажется
        self.pixbuf = None
        self.shown = None
        self.set_transient_for(app)
        self.set_default_size(1100, 680)
        self.maximize()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(box)
        self.image = Gtk.Image()
        self.area = Gtk.ScrolledWindow()
        # Без полос: картинка всегда вписана в окно, а окно можно уменьшать.
        self.area.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.EXTERNAL)
        self.area.add(self.image)
        self.area.connect("size-allocate", lambda w, a: GLib.idle_add(self._draw))
        self.message = Gtk.Label(wrap=True, max_width_chars=60)
        self.stack = Gtk.Stack()
        self.spinner = Gtk.Spinner(width_request=48, height_request=48,
                                   halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.stack.add_named(self.area, "image")
        self.stack.add_named(self.spinner, "loading")
        self.stack.add_named(self.message, "error")
        self.video = VideoView(lambda: self._ready("video"), self._show)
        self.stack.add_named(self.video, "video")
        self.pdf = PdfView()
        self.stack.add_named(self.pdf, "pdf")
        box.pack_start(self.stack, True, True, 0)

        bar = Gtk.Box(spacing=8, margin=8)
        bar.pack_start(icon_button("go-previous-symbolic", "Предыдущее (←)", lambda: self.step(-1)), False, False, 0)
        bar.pack_start(icon_button("go-next-symbolic", "Следующее (→)", lambda: self.step(1)), False, False, 0)
        self.caption = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, xalign=0)
        bar.pack_start(self.caption, True, True, 8)
        self.status = Gtk.Label()
        bar.pack_start(self.status, False, False, 8)
        self.save_button = text_button("Скачать…", self.save)
        bar.pack_start(self.save_button, False, False, 0)
        bar.pack_start(text_button("Закрыть", self.destroy), False, False, 0)
        box.pack_start(bar, False, False, 0)
        self.connect("key-press-event", self._key)
        self.connect("destroy", lambda w: self._close_file())
        self.show_all()
        self.show_current()

    def _key(self, widget, event):
        part = {"video": self.video, "pdf": self.pdf}.get(self.stack.get_visible_child_name())
        if part and part.key(Gdk.keyval_name(event.keyval)):
            pass
        elif event.keyval in (Gdk.KEY_Left, Gdk.KEY_Page_Up):
            self.step(-1)
        elif event.keyval in (Gdk.KEY_Right, Gdk.KEY_Page_Down, Gdk.KEY_space):
            self.step(1)
        elif event.keyval == Gdk.KEY_Escape:
            self.destroy()
        else:
            return False
        return True

    def step(self, delta):
        new = self.index + delta
        if 0 <= new < len(self.files):
            self.index = new
            self.show_current()

    def _close_file(self):
        self.ticket += 1
        self.video.close()
        self.pdf.close()

    def _ready(self, name):
        self.spinner.stop()
        self.stack.set_visible_child_name(name)

    def show_current(self):
        self._close_file()
        item = self.files[self.index]
        kind = core.view_kind(item)
        self.status.set_text("")
        self.caption.set_text(f"{self.index + 1} из {len(self.files)}   {item['name']}   "
                              f"{core.format_size(item.get('size'))}   {core.format_date(core.taken(item))}")
        self.pixbuf = None
        if item["path"] in self.cache:
            self._show(self.cache[item["path"]])
        else:
            self.spinner.start()
            self.stack.set_visible_child_name("loading")
            {"photo": self._load, "video": self._open_video, "pdf": self._open_pdf}[kind](item)
        for near in (self.index + 1, self.index - 1):  # соседние фото заранее
            if 0 <= near < len(self.files) and core.view_kind(self.files[near]) == "photo":
                self._load(self.files[near])

    def _open(self, work, show):
        ticket = self.ticket

        def done(result):
            if ticket == self.ticket:
                try:
                    show(result)
                except (OSError, RuntimeError) as e:
                    self._show(e)

        run_async(work, done, lambda error: ticket == self.ticket and self._show(error))

    def _open_video(self, item):
        self._open(lambda: self.app.client().link(item), self.video.open)

    def _open_pdf(self, item):
        ticket = self.ticket

        def work():
            if (item.get("size") or 0) > PDF_LIMIT:
                raise RuntimeError("файл слишком большой для просмотра, скачайте его")
            return pdf.Document(self.app.client().content(item, lambda: ticket != self.ticket))

        def show(doc):
            self._ready("pdf")
            self.pdf.open(doc)

        self._open(work, show)

    def _load(self, item):
        path = item["path"]
        if path in self.cache or path in self.loading:
            return
        self.loading.add(path)

        def finish(result):
            self.loading.discard(path)
            self.cache[path] = result
            while len(self.cache) > 12:
                self.cache.popitem(last=False)
            if self.files[self.index]["path"] == path and self.get_visible():
                self._show(result)

        def failed(error):
            finish(error)
            self.cache.pop(path, None)  # при возврате к фото попробуем снова

        run_async(lambda: decode(self.app.client().view(item)), finish, failed)

    def _show(self, result):
        self.spinner.stop()
        if isinstance(result, Exception):
            self.video.close()
            self.message.set_text(f"Не удалось показать: {result}")
            self.stack.set_visible_child_name("error")
        else:
            self.pixbuf, self.shown = result, None
            self.stack.set_visible_child_name("image")
            self._draw()

    def _draw(self):
        size = (self.area.get_allocated_width(), self.area.get_allocated_height())
        if self.pixbuf and min(size) > 1 and size != self.shown:
            self.shown = size
            self.image.set_from_pixbuf(fit(self.pixbuf, *size))
        return False

    def save(self):
        item = self.files[self.index]
        self.app.ask_target(self.save_button, [item], self, lambda: self.status.set_text("Скачиваю…"))


class AutoWindow(Gtk.Window):
    """Автоскачивание одной папки Диска по таймеру."""

    def __init__(self, app):
        super().__init__(title="Автоскачивание")
        self.app = app
        self.set_transient_for(app)
        self.set_default_size(620, 420)
        self.connect("delete-event", lambda w, e: self.hide() or True)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10, margin=14)
        self.add(grid)
        grid.attach(Gtk.Label(label="Папка на Диске:", xalign=0), 0, 0, 1, 1)
        self.remote = Gtk.Entry(text=app.cfg.remote_folder, hexpand=True)
        grid.attach(self.remote, 1, 0, 1, 1)
        grid.attach(text_button("Взять открытую", lambda: self.remote.set_text(app.path)), 2, 0, 1, 1)
        grid.attach(Gtk.Label(label="Проверять каждые, сек:", xalign=0), 0, 1, 1, 1)
        self.interval = Gtk.SpinButton.new_with_range(5, 86400, 5)
        self.interval.set_value(app.cfg.interval_seconds)
        self.interval.set_halign(Gtk.Align.START)
        grid.attach(self.interval, 1, 1, 1, 1)
        grid.attach(Gtk.Label(label="Скачивать в:", xalign=0), 0, 2, 1, 1)
        self.chooser = Gtk.FileChooserButton(title="Куда скачивать", action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.chooser.set_current_folder(str(app.target()))
        grid.attach(self.chooser, 1, 2, 2, 1)
        self.delete = Gtk.CheckButton(label="Удалять с Диска после скачивания")
        self.delete.set_active(app.cfg.delete_after_download)
        grid.attach(self.delete, 0, 3, 3, 1)
        row = Gtk.Box(spacing=8)
        self.toggle = text_button("Включить автоскачивание", self.toggle_running)
        row.pack_start(self.toggle, False, False, 0)
        row.pack_start(text_button("Скачать сейчас", self.sync_now), False, False, 0)
        grid.attach(row, 0, 4, 3, 1)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, left_margin=6, top_margin=6)
        scroll = Gtk.ScrolledWindow(expand=True, shadow_type=Gtk.ShadowType.IN)
        scroll.add(self.log_view)
        grid.attach(scroll, 0, 5, 3, 1)
        grid.show_all()
        self.running = False
        self.syncing = False
        self.timer = None

    def log(self, text):
        buffer = self.log_view.get_buffer()
        if buffer.get_line_count() > 2000:
            buffer.delete(buffer.get_start_iter(), buffer.get_iter_at_line(1000))
        buffer.insert(buffer.get_end_iter(), f"{datetime.now():%H:%M:%S}  {text}\n")
        self.log_view.scroll_to_mark(buffer.get_insert(), 0, False, 0, 0)
        return False

    def save(self):
        cfg = self.app.cfg
        cfg.remote_folder = "/" + self.remote.get_text().strip().strip("/")
        cfg.interval_seconds = self.interval.get_value_as_int()
        cfg.delete_after_download = self.delete.get_active()
        cfg.download_folder = self.chooser.get_filename() or str(self.app.target())
        core.save_config(cfg)

    def toggle_running(self):
        if self.running:
            self.stop()
            self.log("Автоскачивание выключено")
        elif self.app.signed_in():
            self.running = True
            self.toggle.set_label("Выключить автоскачивание")
            self.log("Автоскачивание включено")
            self._tick()

    def stop(self):
        self.running = False
        self.toggle.set_label("Включить автоскачивание")
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def _tick(self):
        self.timer = None
        if self.running:
            if not self.syncing:
                self.sync_now()
            self.timer = GLib.timeout_add_seconds(self.interval.get_value_as_int(), self._tick)
        return False

    def sync_now(self):
        # Второе скачивание поверх идущего писало бы в те же файлы.
        if self.syncing:
            self.log("Скачивание уже идёт")
            return
        if not self.app.accounts["yandex"].signed_in():
            self.log("Сначала войдите в Яндекс Диск")
            return
        self.save()
        self.syncing = True
        engine = core.SyncEngine(replace(self.app.cfg), self.app.client("yandex"),
                                 lambda text: GLib.idle_add(self.log, text))

        def finish(error=None):
            self.syncing = False
            if error:
                self.log(f"Ошибка скачивания: {error}")
                if self.app.cfg.provider == "yandex":  # вход в другой диск это не касается
                    self.app.on_error(error)

        run_async(engine.sync_down, lambda _: finish(), finish)


class App(Gtk.Window):
    def __init__(self):
        super().__init__(title=core.APP_NAME)
        self.cfg = core.load_config()
        self.accounts = {key: self._chosen_account(key) for key in core.PROVIDERS}
        self.adding = None  # аккаунт, к которому вернуться, если добавление нового отменят
        if self.cfg.provider not in core.PROVIDERS:
            self.cfg.provider = "yandex"
        self.session = 0   # меняется при каждом входе и выходе
        self.request = 0   # меняется при каждом открытии папки
        self.path = "/"
        self.history = []
        self.stale = False       # открытая папка удалена из поиска, надо открыть её родителя
        self.quiet = False       # поля поиска меняет программа, а не человек
        self.all_items = []
        self.items = []
        self.index = None        # все файлы Диска для поиска, читаются при первом поиске
        self.index_load = None   # метка идущего чтения
        self.login = None
        self.fresh = None  # только что добавленный аккаунт: проверить, не добавлен ли он уже
        self.login_url = None
        self.job = None
        self.note = ""
        self.bulk = False
        self.local = threading.local()
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.thumbs = OrderedDict()
        self.wanted = set()
        self.icons = {}
        self.set_default_size(1120, 660)
        self.connect("destroy", self._quit)
        self.connect("key-press-event", self._key)
        # Ctrl+F узнаём по клавише, а не по букве: в русской раскладке там «а».
        found, keys = Gdk.Keymap.get_for_display(Gdk.Display.get_default()).get_entries_for_keyval(Gdk.KEY_f)
        self.find_key = keys[0].keycode if found and keys else 41
        self._build()
        self.auto = AutoWindow(self)
        self.show_all()
        self._show_provider()
        self._send_menu()

    # --- окно ---------------------------------------------------------------

    def _build(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(box)

        top = Gtk.Box(spacing=6, margin=8)
        box.pack_start(top, False, False, 0)
        self.disk = Gtk.ComboBoxText(tooltip_text="Какой диск показывать")
        for key, provider in core.PROVIDERS.items():
            self.disk.append(key, provider.name)
        self.disk.set_active_id(self.cfg.provider)
        self.disk.connect("changed", lambda c: self._provider_changed())
        top.pack_start(self.disk, False, False, 0)
        bar = Gtk.Box(spacing=6)
        top.pack_start(bar, True, True, 0)
        self.back_button = icon_button("go-previous-symbolic", "Назад", self.go_back)
        self.up_button = icon_button("go-up-symbolic", "На уровень выше", self.go_up)
        self.reload_button = icon_button("view-refresh-symbolic", "Обновить", self.reload)
        for button in (self.back_button, self.up_button, self.reload_button):
            bar.pack_start(button, False, False, 0)
        self.crumbs = Gtk.Box(spacing=2)
        crumbs = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER,
                                    hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        crumbs.add(self.crumbs)
        bar.pack_start(crumbs, True, True, 4)
        self.sort = Gtk.ComboBoxText()
        for text in ("По имени", "Сначала новые", "Сначала старые", "Сначала большие"):
            self.sort.append_text(text)
        self.sort.set_active(0)
        self.sort.connect("changed", lambda c: self._fill())
        bar.pack_start(self.sort, False, False, 0)
        self.list_button = Gtk.ToggleButton()
        self.list_button.add(Gtk.Image.new_from_icon_name("view-list-symbolic", Gtk.IconSize.BUTTON))
        self.list_button.set_tooltip_text("Вид: список или плитки")
        self.list_button.set_active(self.cfg.view == "list")
        self.list_button.connect("toggled", lambda b: self._switch_view())
        bar.pack_start(self.list_button, False, False, 0)
        self.account_button = Gtk.MenuButton(label="Аккаунт", tooltip_text="Аккаунты этого диска")
        self._fill_account_menu()  # сразу: кнопка без меню в GTK серая и не нажимается
        bar.pack_start(self.account_button, False, False, 0)
        self.bar = bar

        find = Gtk.Box(spacing=6, margin_start=8, margin_end=8, margin_bottom=8)
        box.pack_start(find, False, False, 0)
        self.entry = Gtk.SearchEntry(placeholder_text="Найти по имени (Ctrl+F)")
        self.entry.connect("search-changed", lambda e: self._search_changed())
        self.entry.connect("stop-search", lambda e: self.leave_search())
        find.pack_start(self.entry, True, True, 0)
        self.kind = Gtk.ComboBoxText()
        for kind, text in core.KINDS.items():
            self.kind.append(kind, text)
        self.kind.set_active_id(core.KIND_ALL)
        self.scope = Gtk.ComboBoxText()
        for text in ("На всём Диске", "Только в этой папке"):
            self.scope.append_text(text)
        self.scope.set_active(0)
        for combo in (self.kind, self.scope):
            combo.connect("changed", lambda c: self._search_changed())
            find.pack_start(combo, False, False, 0)
        self.clear_button = text_button("Сбросить", self.leave_search)
        find.pack_start(self.clear_button, False, False, 0)
        self.find = find

        actions = Gtk.Box(spacing=8, margin_start=8, margin_end=8, margin_bottom=8)
        box.pack_start(actions, False, False, 0)
        self.all_check = Gtk.CheckButton(label="Выделить все файлы")
        self.all_check.connect("toggled", lambda c: self._all_toggled())
        actions.pack_start(self.all_check, False, False, 0)
        self.download_button = text_button("Скачать", self.download_selected)
        self.download_button.get_style_context().add_class("suggested-action")
        actions.pack_start(self.download_button, False, False, 0)
        self.delete_button = text_button("Удалить", self.delete_selected)
        actions.pack_start(self.delete_button, False, False, 0)
        self.add_button = menu_button("Добавить на диск", (
            ("Файлы…", lambda: self.choose_upload(False)), ("Папку…", lambda: self.choose_upload(True)),
            ("Новая папка…", self.new_folder)))
        actions.pack_start(self.add_button, False, False, 0)
        self.actions = actions

        panes = Gtk.Paned()
        box.pack_start(panes, True, True, 0)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.tree = FolderTree(self)
        tree_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        tree_scroll.add(self.tree)
        side.pack_start(tree_scroll, True, True, 0)
        self.space_bar = Gtk.LevelBar(margin=8, margin_bottom=2)
        for name in (Gtk.LEVEL_BAR_OFFSET_LOW, Gtk.LEVEL_BAR_OFFSET_HIGH, Gtk.LEVEL_BAR_OFFSET_FULL):
            self.space_bar.remove_offset_value(name)  # иначе полоса меняет цвет не по смыслу
        self.space_label = Gtk.Label(xalign=0, wrap=True, margin=8, margin_top=2)
        side.pack_start(self.space_bar, False, False, 0)
        side.pack_start(self.space_label, False, False, 0)
        panes.pack1(side, False, False)
        panes.set_position(210)
        self.side = side

        self.stack = Gtk.Stack()
        panes.pack2(self.stack, True, False)
        self.stack.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.stack.drag_dest_add_uri_targets()
        self.stack.connect("drag-data-received", self._dropped)
        self.drop_folder = None
        self.store = Gtk.ListStore(GdkPixbuf.Pixbuf, str, str, int, bool, GdkPixbuf.Pixbuf, str, str, str)
        self.view = Gtk.IconView(model=self.store)
        self.view.get_style_context().add_class("files")
        self.view.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        self.view.set_tooltip_column(COL_TIP)
        self.view.set_item_width(TILE + 10)
        self.view.set_item_padding(6)
        self.tile_check = Gtk.CellRendererToggle(xalign=0, indicator_size=CHECK_SIZE)
        self.view.pack_start(self.tile_check, False)
        self.view.set_cell_data_func(
            self.tile_check, lambda l, cell, m, i, *a: cell.set_active(self.view.path_is_selected(m.get_path(i))))
        self.view.connect("button-press-event", self._tile_pressed)
        self._accept_drops(self.view, self._view_folder_at)
        picture = Gtk.CellRendererPixbuf()
        picture.set_fixed_size(TILE, TILE)
        self.view.pack_start(picture, False)
        self.view.add_attribute(picture, "pixbuf", COL_PIXBUF)
        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.MIDDLE, xalign=0.5)
        name.set_fixed_size(TILE, -1)
        self.view.pack_start(name, False)
        self.view.add_attribute(name, "text", COL_NAME)
        self.view.connect("item-activated", lambda v, path: self.activate_item(path.get_indices()[0]))
        self.view.connect("selection-changed", lambda v: self._update_selection())
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.add(self.view)
        self.scroll.get_vadjustment().connect("value-changed", lambda a: self._want_thumbs())
        self.view.connect("size-allocate", lambda w, a: self._want_thumbs())
        self.stack.add_named(self.scroll, "tiles")
        self._build_list()

        loading = Gtk.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        loading.start()
        self.stack.add_named(loading, "loading")

        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.message = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=56)
        center.pack_start(self.message, False, False, 0)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.action_button = Gtk.Button(no_show_all=True)
        self.action = None
        self.action_button.connect("clicked", lambda b: self.action and self.action())
        self.cancel_button = Gtk.Button(label="Отмена", no_show_all=True)
        self.cancel_button.connect("clicked", lambda b: self.cancel_login())
        row.pack_start(self.action_button, False, False, 0)
        row.pack_start(self.cancel_button, False, False, 0)
        center.pack_start(row, False, False, 0)
        self.key_button = Gtk.LinkButton(uri="", no_show_all=True, halign=Gtk.Align.CENTER,
                                         tooltip_text="Вход через своё приложение Google, если общий ключ rclone упёрся в лимит")
        self.key_button.connect("activate-link", lambda b: (self.google_key_dialog(), True)[1])
        center.pack_start(self.key_button, False, False, 0)
        self.stack.add_named(center, "message")

        bottom = Gtk.Box(spacing=8, margin=8)
        box.pack_start(bottom, False, False, 0)
        self.status = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        bottom.pack_start(self.status, True, True, 0)
        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER, no_show_all=True)
        bottom.pack_start(self.progress, False, False, 0)
        self.stop_button = Gtk.Button(label="Остановить", no_show_all=True)
        self.stop_button.connect("clicked", lambda b: self.stop_job())
        bottom.pack_start(self.stop_button, False, False, 0)
        self.open_button = Gtk.Button(label="Показать скачанное", no_show_all=True)
        self.open_button.connect("clicked", lambda b: self.open_target())
        bottom.pack_start(self.open_button, False, False, 0)

    def _build_list(self):
        self.list = Gtk.TreeView(model=self.store, rubber_banding=True, search_column=COL_NAME,
                                 tooltip_column=COL_TIP)
        self.list.get_style_context().add_class("files")
        self.list.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        check = Gtk.CellRendererToggle(indicator_size=CHECK_SIZE)
        self.check_column = Gtk.TreeViewColumn("", check)
        self.check_column.set_cell_data_func(
            check, lambda c, cell, m, i, *a: cell.set_active(self.list.get_selection().iter_is_selected(i)))
        self.list.append_column(self.check_column)
        column = Gtk.TreeViewColumn("Имя")
        column.set_expand(True)
        column.set_resizable(True)
        icon = Gtk.CellRendererPixbuf()
        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.MIDDLE)
        column.pack_start(icon, False)
        column.pack_start(name, True)
        column.add_attribute(icon, "pixbuf", COL_SMALL)
        column.add_attribute(name, "text", COL_NAME)
        size = Gtk.TreeViewColumn("Размер", Gtk.CellRendererText(xalign=1), text=COL_SIZE)
        size.set_alignment(1)
        date = Gtk.TreeViewColumn("Дата", Gtk.CellRendererText(), text=COL_DATE)
        for col, order in ((column, lambda: SORT_NAME), (size, lambda: SORT_BIG),
                           (date, lambda: SORT_OLD if self.sort.get_active() == SORT_NEW else SORT_NEW)):
            col.set_clickable(True)
            col.connect("clicked", lambda c, o=order: self.sort.set_active(o()))
            self.list.append_column(col)
        self.folder_column = Gtk.TreeViewColumn(
            "Папка", Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.START, width_chars=30), text=COL_FOLDER)
        self.folder_column.set_resizable(True)
        self.folder_column.set_visible(False)
        self.list.insert_column(self.folder_column, 2)
        self.list.connect("row-activated", lambda v, path, c: self.activate_item(path.get_indices()[0]))
        self.list.get_selection().connect("changed", lambda s: self._update_selection())
        self.list.connect("button-press-event", self._row_pressed)
        self._accept_drops(self.list, self._list_folder_at)
        self._accept_drops(self.tree, self._tree_folder_at)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.list)
        self.stack.add_named(scroll, "list")

    # Щелчок по галочке добавляет или убирает один файл и не трогает остальные.
    def _tile_pressed(self, view, event):
        if event.button == 3:
            return self._right_pressed(view.get_path_at_pos(int(event.x), int(event.y)), event)
        hit = view.get_item_at_pos(int(event.x), int(event.y)) if event.button == 1 else None
        if not hit or hit[1] is not self.tile_check:
            return False
        if event.type == Gdk.EventType.BUTTON_PRESS:
            self._toggle(hit[0])
        return True

    def _row_pressed(self, view, event):
        if event.button not in (1, 3) or event.window != view.get_bin_window():
            return False
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if event.button == 3:
            return self._right_pressed(hit and hit[0], event)
        if not hit or hit[1] is not self.check_column:
            return False
        if event.type == Gdk.EventType.BUTTON_PRESS:
            self._toggle(hit[0])
        return True

    def _right_pressed(self, path, event):
        """Меню для выделенного, а если щёлкнули мимо него, для одного этого файла."""
        if path and event.type == Gdk.EventType.BUTTON_PRESS:
            index = path.get_indices()[0]
            if index not in self._chosen():
                self._choose([index])
            self.show_menu(self.selected(), event)
        return True

    def show_menu(self, items, event):
        entries = []
        if len(items) == 1:
            item = items[0]
            if item["type"] == "dir":
                entries.append(("Открыть", lambda: self.open(core.clean_path(item["path"]))))
            elif core.view_kind(item):
                entries.append(("Посмотреть", lambda: self.view_file(item)))
            if self.searching() and item in self.items:
                entries.append(("Показать в папке", lambda: self.open(core.folder_of(item), select=item["name"])))
        entries.append(("Скачать в", self._places(items)))
        entries.append((self._delete_label(items) + "…", lambda: self.ask_delete(items)))
        self.menu = make_menu(entries)  # ссылка нужна, пока меню открыто
        self.menu.attach_to_widget(self)
        self.menu.popup_at_pointer(event)

    @staticmethod
    def _delete_label(items):
        if len(items) == 1:
            return "Удалить папку" if items[0]["type"] == "dir" else "Удалить файл"
        return f"Удалить ({len(items)})" if items else "Удалить"

    def _toggle(self, path):
        chooser = self._selection()
        (chooser.unselect_path if path.get_indices()[0] in self._chosen() else chooser.select_path)(path)

    def _list_mode(self):
        return self.list_button.get_active()

    def _selection(self):
        return self.list.get_selection() if self._list_mode() else self.view

    def _chosen(self):
        paths = self.list.get_selection().get_selected_rows()[1] if self._list_mode() else self.view.get_selected_items()
        return {p.get_indices()[0] for p in paths}

    def _choose(self, indices):
        """Выделяет ровно эти файлы."""
        self.bulk = True
        self._selection().unselect_all()
        for index in indices:
            self._selection().select_path(Gtk.TreePath.new_from_indices([index]))
        self.bulk = False
        self._update_selection()

    def _switch_view(self):
        other = self.view.get_selected_items() if self._list_mode() else self.list.get_selection().get_selected_rows()[1]
        self._choose([p.get_indices()[0] for p in other])
        self.cfg.view = "list" if self._list_mode() else "tiles"
        core.save_config(self.cfg)
        if self.stack.get_visible_child_name() in ("tiles", "list"):
            self.stack.set_visible_child_name(self.cfg.view)
            GLib.timeout_add(150, self._want_thumbs)

    def _all_toggled(self):
        if not self.bulk:
            self._choose([n for n, i in enumerate(self.items) if i["type"] == "file"]
                         if self.all_check.get_active() else [])

    def _key(self, widget, event):
        if not self.bar.get_sensitive():
            return False
        if event.keyval == Gdk.KEY_F5:
            self.reload()
        elif event.state & Gdk.ModifierType.CONTROL_MASK and event.hardware_keycode == self.find_key:
            self.entry.grab_focus()
        elif isinstance(self.get_focus(), Gtk.Editable):
            return False  # в поле поиска эти клавиши правят текст
        elif event.keyval == Gdk.KEY_BackSpace:
            self.go_up()
        elif event.keyval == Gdk.KEY_Delete:
            if self.tree.has_focus():
                item = self.tree.folder(self.tree.get_cursor()[0])
                self.ask_delete([item] if item else [])
            else:
                self.delete_selected()
        else:
            return False
        return True

    def _quit(self, widget):
        # Иначе незавершённый вход оставил бы rclone работать в фоне.
        if self.login:
            self.login.cancel()
        if self.job:
            self.job.cancelled.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        Gtk.main_quit()

    def _say(self, text, button=None, action=None, cancel=False):
        self.message.set_text(text)
        self.action = action
        self.action_button.set_visible(bool(button))
        if button:
            self.action_button.set_label(button)
        self.cancel_button.set_visible(cancel)
        self.key_button.hide()
        self.stack.set_visible_child_name("message")

    # --- вход ---------------------------------------------------------------

    @property
    def provider(self):
        return core.PROVIDERS[self.cfg.provider]

    @property
    def account(self):
        return self.accounts[self.cfg.provider]

    def client(self, key=None):
        """Своё соединение для каждого потока и аккаунта."""
        if not hasattr(self.local, "clients"):
            self.local.clients = {}
        account = self.accounts[key or self.cfg.provider]
        client = self.local.clients.get(account.id)
        if client is None or client.account is not account:
            client = self.local.clients[account.id] = core.make_client(account)
        return client

    def _chosen_account(self, key):
        """Аккаунт диска, выбранный в прошлый раз; если из него вышли — первый из оставшихся."""
        slot = self.cfg.accounts.get(key, 0)
        found = core.accounts(key)
        for account in found:
            if account.slot == slot:
                return account
        return found[0] if found else core.Account(key, slot if isinstance(slot, int) else 0)

    def _use_account(self, account):
        self.accounts[account.provider.key] = account
        self.cfg.accounts[account.provider.key] = account.slot
        core.save_config(self.cfg)

    def _fill_account_menu(self):
        """Обновлять при каждой смене аккаунта, его имени или диска."""
        entries = []
        found = core.accounts(self.cfg.provider)
        for account in found:
            mark = "✓ " if account.id == self.account.id else "    "
            entries.append((mark + account.label, lambda a=account: self.switch_account(a)))
        if found:
            entries.append(("", None))
        entries.append(("Добавить аккаунт…", self.add_account))
        if self.cfg.provider == "yandex":
            entries.append(("Автоскачивание…", lambda: self.auto.present()))
        entries.append(("Выйти из аккаунта", self.sign_out_clicked))
        self.account_button.set_popup(make_menu(entries))

    def _account_busy(self):
        if self.job or (self.cfg.provider == "yandex" and self.auto.syncing):
            self.status.set_text("Дождитесь окончания работы или остановите её")
            return True
        return False

    def switch_account(self, account):
        if account.id == self.account.id or self._account_busy():
            return
        self._use_account(account)
        self._show_provider()

    def add_account(self):
        if self._account_busy():
            return
        self.adding = self.account
        self.accounts[self.cfg.provider] = core.Account(self.cfg.provider, core.free_slot(self.cfg.provider))
        self._show_provider()  # новый аккаунт без входа — окно сразу покажет вход
        self.start_login()

    def signed_in(self):
        return self.account.signed_in()

    def _provider_changed(self):
        key = self.disk.get_active_id()
        if key == self.cfg.provider:
            return
        if self.job:
            self.disk.set_active_id(self.cfg.provider)
            self.status.set_text("Дождитесь окончания работы или остановите её")
            return
        if self.login:
            self.login.cancel()
            self.login = None
        self.cfg.provider = key
        core.save_config(self.cfg)
        self._show_provider()

    def _send_menu(self):
        """Пункты «Отправить на диск» в проводнике — для дисков, в которые выполнен вход."""
        try:
            sendto.update_menu(sendto.signed_accounts())
        except OSError:
            pass  # без пунктов в проводнике программа работает как прежде

    def _show_provider(self):
        self.set_title(f"{self.provider.name} — {core.APP_NAME}")
        self.thumbs.clear()
        self._drop_index()
        self._reset_search()
        if self.account.signed_in():
            self._signed_in()
        else:
            self._signed_out()

    def start_login(self):
        self.login_url = None
        self._say(f"Открываю страницу {self.provider.company}…", cancel=True)
        self.login = login = core.RcloneLogin(self.cfg.provider)
        run_async(lambda: login.run(lambda url: GLib.idle_add(self._login_opened, login, url)),
                  lambda ok: self._login_done(login) if ok else None,
                  lambda error: self._login_failed(login, error))

    def _login_active(self, login):
        return login is self.login and not login.cancelled

    def _login_opened(self, login, url):
        if self._login_active(login):
            self.login_url = url
            self._say(("Выберите в браузере другой аккаунт, не тот, что уже добавлен. Если его нет в списке, "
                       "войдите в него там же.\n" if self.adding else "Войдите в аккаунт в браузере.\n") +
                      "Потом разрешите доступ, дальше программа всё сделает сама.", "Открыть страницу ещё раз",
                      lambda: webbrowser.open(url), cancel=True)
        return False

    def _login_done(self, login):
        if not self._login_active(login):
            return
        if self.account.adopt(login.config):
            self.login = None
            self.fresh = self.account if self.adding else None
            self.adding = None
            self._use_account(self.account)
            self._send_menu()
            self._signed_in()
        else:
            self._login_failed(login, RuntimeError("rclone не получил доступ"))

    def _login_failed(self, login, error):
        if self._login_active(login):
            self.login = None
            self._say(f"Ошибка входа: {error}", f"Войти через {self.provider.company}", self.start_login,
                      cancel=bool(self.adding))

    def cancel_login(self):
        if self.login:
            self.login.cancel()
            self.login = None
        if self.adding:  # передумали добавлять: возвращаемся к прежнему аккаунту
            previous, self.adding = self.adding, None
            self.accounts[previous.provider.key] = previous
            self._show_provider()
            return
        self._signed_out()

    def _signed_in(self):
        self.session += 1
        session = self.session
        self._enable(True)
        self.account_button.set_label("Аккаунт")
        self._fill_account_menu()
        self.tree.reset()
        self._load_info()
        self.history.clear()
        self.open("/", remember=False)

    def _enable(self, on):
        for part in (self.bar, self.find, self.actions, self.side):
            part.set_sensitive(on)

    def _load_info(self):
        session, account = self.session, self.account

        def load():
            info = self.client().info()
            return info, core.twin_of(account, info) if account is self.fresh else None

        def done(result):
            info, twin = result
            if session != self.session:
                return
            self.fresh = None
            if twin:  # тот же аккаунт вошёл второй раз — оставляем прежний
                account.forget()
                self._use_account(twin)
                self._send_menu()
                self._show_provider()
                self._tell("Этот аккаунт уже добавлен",
                           f"В браузере выбран тот же аккаунт: {info.get('login') or info['name']}. Открыт он.\n\n"
                           "Чтобы добавить другой, снова нажмите «Добавить аккаунт…» и выберите в браузере "
                           "другой аккаунт или войдите в него.")
                return
            label = core.label_for(account, info)
            short = label if len(label) <= 24 else label[:23] + "…"  # длинная почта не должна растягивать окно
            self.account_button.set_label(f"Аккаунт: {short}")
            self.account_button.set_tooltip_text(f"{label}\nАккаунты этого диска, добавить ещё один, выйти")
            if label != self.provider.name and account.label != label:
                account.remember_name(label)
                self._fill_account_menu()
                self._send_menu()
            used, total = info.get("used"), info.get("total")
            if used is None or not total:
                self.space_label.set_text("")
                return
            self.space_bar.set_value(min(1, used / total))
            text = f"Занято {core.format_size(used)} из {core.format_size(total)}"
            if info.get("trash"):
                text += f"\nВ Корзине {core.format_size(info['trash'])}"
            self.space_label.set_text(text)

        run_async(load, done, lambda error: None)  # ту же ошибку покажет открытие папки

    def _signed_out(self, reason=""):
        self.session += 1
        self.request += 1
        self.all_items, self.items = [], []
        self._drop_index()
        self._reset_search()
        self.store.clear()
        self.thumbs.clear()
        self._enable(False)
        self.tree.reset()
        self.space_bar.set_value(0)
        self.space_label.set_text("")
        self.open_button.hide()
        self.account_button.set_label("Аккаунт")
        self.status.set_text("")
        self._say((reason + "\n\n" if reason else "") + f"Войдите, чтобы увидеть файлы и фото {self.provider.where}.",
                  f"Войти через {self.provider.company}", self.start_login)
        if self.cfg.provider == "google":
            self.key_button.set_label("Свой ключ Google: задан — изменить…" if core.google_key()
                                      else "Свой ключ Google…")
            self.key_button.show()

    def _tell(self, title, text):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK, text=title,
                                   secondary_text=text)
        dialog.connect("response", lambda d, _: d.destroy())
        dialog.show()

    def google_key_dialog(self):
        key = core.google_key()
        dialog = Gtk.Dialog(title="Свой ключ Google", transient_for=self, modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        if key:
            dialog.add_button("Убрать свой ключ", Gtk.ResponseType.REJECT)
        dialog.add_button("Сохранить", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.add(Gtk.Label(wrap=True, max_width_chars=60, xalign=0, label=(
            "Ключ OAuth из Google Cloud Console (тип «Приложение для компьютера»). "
            "С ним вход идёт через ваше приложение, а не через общее приложение rclone. "
            "Ключ хранится только на этом компьютере.")))
        grid = Gtk.Grid(row_spacing=6, column_spacing=8)
        cid = Gtk.Entry(hexpand=True, width_chars=50, placeholder_text="…" + core.GOOGLE_ID_END)
        secret = Gtk.Entry(hexpand=True, visibility=False, placeholder_text="GOCSPX-…")
        if key:
            cid.set_text(key[0])
            secret.set_text(key[1])
        grid.attach(Gtk.Label(label="Идентификатор клиента", xalign=0), 0, 0, 1, 1)
        grid.attach(cid, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Секрет клиента", xalign=0), 0, 1, 1, 1)
        grid.attach(secret, 1, 1, 1, 1)
        box.add(grid)
        error = Gtk.Label(xalign=0, wrap=True)
        box.add(error)
        box.show_all()
        while True:
            answer = dialog.run()
            if answer == Gtk.ResponseType.OK:
                try:
                    core.save_google_key(cid.get_text(), secret.get_text())
                except (ValueError, OSError) as e:
                    error.set_markup(f'<span foreground="#c01c28">{GLib.markup_escape_text(str(e))}</span>')
                    continue
            elif answer == Gtk.ResponseType.REJECT:
                core.forget_google_key()
            break
        dialog.destroy()
        if self.cfg.provider == "google" and not self.account.signed_in() and not self.login:
            self._signed_out()

    def sign_out_clicked(self):
        if self.job or self.auto.syncing:
            self.status.set_text("Дождитесь окончания работы или остановите её")
            return
        if self._confirm_sign_out():
            self.sign_out()

    def _confirm_sign_out(self):
        """Два действия, галочка и кнопка: случайное нажатие тачпада не должно закрыть доступ к диску."""
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                                   text=f"Выйти из аккаунта «{self.account.label}»?",
                                   secondary_text=f"{self.provider.name}. Файлы на диске останутся, но чтобы открыть "
                                                  "их здесь, придётся войти заново.")
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        leave = dialog.add_button("Выйти", Gtk.ResponseType.OK)
        leave.get_style_context().add_class("destructive-action")
        sure = Gtk.CheckButton(label="Да, выйти из этого аккаунта", halign=Gtk.Align.START)
        sure.connect("toggled", lambda c: leave.set_sensitive(c.get_active()))
        leave.set_sensitive(False)
        dialog.get_message_area().add(sure)
        dialog.get_message_area().show_all()
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.get_widget_for_response(Gtk.ResponseType.CANCEL).grab_focus()
        answer = dialog.run()
        agreed = sure.get_active()
        dialog.destroy()
        return answer == Gtk.ResponseType.OK and agreed

    def sign_out(self, reason=""):
        gone = self.account
        name = gone.label
        gone.forget()
        self._send_menu()
        if self.cfg.provider == "yandex":
            self.auto.stop()
        rest = core.accounts(self.cfg.provider)
        if rest:  # на диске есть другие аккаунты — переходим к первому из них
            self._use_account(rest[0])
            self._show_provider()
            self.status.set_text((reason + " " if reason else "") + f"Выход из «{name}» выполнен")
            return
        self._signed_out(reason)

    def on_error(self, error):
        """True, если вход больше не действует и окно уже показывает вход."""
        if isinstance(error, core.AuthError):
            if self.signed_in() or self.login is None:
                self.sign_out(str(error))
            return True
        return False

    # --- папки --------------------------------------------------------------

    def open(self, path, remember=True, select=None):
        self._reset_search()
        self.stale = False
        self.request += 1
        request, previous = self.request, self.path
        self.stack.set_visible_child_name("loading")
        self.status.set_text("")

        def done(items):
            if request != self.request:
                return
            if remember and previous != path:
                self.history.append(previous)
            self.path = path
            self.all_items = items
            self.tree.show_path(path, items)
            self._fill(select)
            if self.note and self.job is None:
                self.status.set_text(self.note)
            self.note = ""

        def failed(error):
            if request != self.request or self.on_error(error):
                return
            self._say(f"Не удалось открыть папку: {error}", "Повторить", lambda: self.open(path, remember, select))

        run_async(lambda: self.client().list_remote(path), done, failed)

    def reload(self):
        self._drop_index()
        if self.searching():
            self._search_changed()
        else:
            self.open(self.path, remember=False)

    def go_up(self):
        if self.searching():
            self.leave_search()
        elif self.path != "/":
            parent, name = self.path.rsplit("/", 1)
            self.open(parent or "/", select=name)

    def go_back(self):
        if self.searching():
            self.leave_search()
        elif self.history:
            self.open(self.history.pop(), remember=False)

    def _show_crumbs(self):
        for child in self.crumbs.get_children():
            child.destroy()
        parts = [p for p in self.path.split("/") if p]
        targets = [("Диск", "/")] + [(p, "/" + "/".join(parts[:i + 1])) for i, p in enumerate(parts)]
        for i, (text, target) in enumerate(targets):
            if i:
                self.crumbs.pack_start(Gtk.Label(label="›"), False, False, 0)
            button = text_button(text if len(text) <= 28 else text[:27] + "…", lambda t=target: self.open(t))
            button.set_relief(Gtk.ReliefStyle.NONE)
            self.crumbs.pack_start(button, False, False, 0)
        searching = self.searching()
        if searching:
            self.crumbs.pack_start(Gtk.Label(label="›  Поиск на всём Диске"), False, False, 0)
        self.crumbs.show_all()
        self.up_button.set_sensitive(searching or self.path != "/")
        self.back_button.set_sensitive(searching or bool(self.history))

    # --- поиск --------------------------------------------------------------

    def _filtered(self):
        return bool(self.entry.get_text().strip()) or self.kind.get_active_id() != core.KIND_ALL

    def searching(self):
        """Показаны файлы из всех папок, а не открытая папка."""
        return self.scope.get_active() == 0 and self._filtered()

    def _reset_search(self):
        """Убирает поиск, ничего не перерисовывая. Выбор типа внутри папок остаётся."""
        self.quiet = True
        if self.scope.get_active() == 0:
            self.kind.set_active_id(core.KIND_ALL)
        self.entry.set_text("")
        self.quiet = False

    def leave_search(self):
        self.quiet = True
        self.entry.set_text("")
        self.kind.set_active_id(core.KIND_ALL)
        self.quiet = False
        self._search_changed()

    def _drop_index(self):
        self.index = self.index_load = None

    def _search_changed(self):
        if self.quiet or not self.signed_in() or self.login:
            return
        if self.searching() and self.index is None:
            self._load_index()
        elif self.stale and not self.searching():
            self.open(self.path, remember=False)
        else:
            self._fill()

    def _load_index(self):
        self.stack.set_visible_child_name("loading")
        self._show_crumbs()
        if self.index_load:
            return
        self.index_load = mark = object()

        def progress(count):
            if mark is self.index_load and self.searching() and self.job is None:
                self.status.set_text(f"Читаю список файлов Диска: {count}")
            return False

        def done(files):
            if mark is self.index_load:
                self.index, self.index_load = files, None
                if self.searching():
                    self._fill()

        def failed(error):
            if mark is self.index_load:
                self.index_load = None
                if not self.on_error(error) and self.searching():
                    self._say(f"Не удалось прочитать список файлов: {error}", "Повторить", self._search_changed)

        run_async(lambda: self.client().list_all(lambda n: GLib.idle_add(progress, n)), done, failed)

    def _matching(self):
        text, kind = self.entry.get_text(), self.kind.get_active_id()
        if self.searching():
            return core.search(self.index, text, kind)
        folders = [i for i in self.all_items if i["type"] == "dir"]
        files = [i for i in self.all_items if i["type"] != "dir"]
        # Папки видны при любом типе, иначе в них не зайти.
        return core.matching(folders, text, core.KIND_ALL) + core.matching(files, text, kind)

    def _icon(self, item, size=96):
        mime = item.get("mime_type") or "application/octet-stream"
        kind = "dir" if item["type"] == "dir" else mime
        key = (kind, size)
        if key not in self.icons:
            icon = Gio.ThemedIcon.new("folder") if kind == "dir" else Gio.content_type_get_icon(mime)
            theme = Gtk.IconTheme.get_default()
            info = theme.lookup_by_gicon(icon, size, Gtk.IconLookupFlags.FORCE_SIZE) or \
                theme.lookup_icon("text-x-generic", size, Gtk.IconLookupFlags.FORCE_SIZE)
            try:
                self.icons[key] = info.load_icon() if info else None
            except GLib.Error:
                self.icons[key] = None
        return self.icons[key]

    def _fill(self, select=None):
        self._show_crumbs()
        searching = self.searching()
        if searching and self.index is None:
            return  # список ещё читается, по готовности сюда вернёмся
        self.folder_column.set_visible(searching)
        self.clear_button.set_sensitive(self._filtered())
        items = self._matching()
        items.sort(key=lambda i: i["name"].lower())
        order = self.sort.get_active()
        if order in (SORT_NEW, SORT_OLD):
            items.sort(key=core.taken, reverse=order == SORT_NEW)
        elif order == SORT_BIG:
            items.sort(key=lambda i: i.get("size") or 0, reverse=True)
        items.sort(key=lambda i: i["type"] != "dir")
        self.items = items
        self.wanted.clear()
        self.bulk = True  # старое выделение указывает на прежний список
        self.view.set_model(None)  # так большие папки заполняются намного быстрее
        self.list.set_model(None)
        self.store.clear()
        for index, item in enumerate(items):
            if item["type"] == "dir":
                tip = item["name"]
            else:
                tip = f"{item['name']}\n{core.format_size(item.get('size'))}, {core.format_date(core.taken(item))}"
            folder = core.folder_of(item)
            if searching:
                tip += f"\nПапка: {folder}"
            thumb = self.thumbs.get(self._thumb_key(item))
            self.store.append((thumb or self._icon(item), item["name"], GLib.markup_escape_text(tip),
                               index, bool(thumb) or not item.get("preview"), self._icon(item, 24),
                               core.format_size(item.get("size")), core.format_date(core.taken(item)), folder))
        self.view.set_model(self.store)
        self.list.set_model(self.store)
        self.list.set_search_column(COL_NAME)
        self.bulk = False
        self._update_selection()
        if self.signed_in() and self.login is None:
            if items:
                self.stack.set_visible_child_name("list" if self._list_mode() else "tiles")
                position = next((n for n, i in enumerate(items) if i["name"] == select), 0)
                path = Gtk.TreePath.new_from_indices([position])
                if select:
                    self._choose([position])
                typing = self.entry.has_focus()
                if self._list_mode():
                    self.list.scroll_to_cell(path, None, False, 0, 0)
                else:
                    self.view.scroll_to_path(path, False, 0, 0)
                if not typing:
                    (self.list if self._list_mode() else self.view).grab_focus()
            elif self._filtered():
                self._say("Ничего не найдено")
            else:
                self._say("Папка пуста")
        GLib.timeout_add(150, self._want_thumbs)

    # --- миниатюры ----------------------------------------------------------

    @staticmethod
    def _thumb_key(item):
        return item["path"], item.get("md5") or item.get("modified")

    def _want_thumbs(self):
        """Просит миниатюры только для видимых плиток и пары рядов ниже."""
        visible = None if self._list_mode() else self.view.get_visible_range()
        if visible:
            first, last = (p.get_indices()[0] for p in visible)
            for index in range(first, min(last + 13, len(self.items))):
                if index not in self.wanted and not self.store[index][COL_READY]:
                    self.wanted.add(index)
                    self.pool.submit(self._load_thumb, self.request, self.items, index)
        return False

    def _load_thumb(self, request, items, index):
        # Пока очередь дошла, человек мог уйти в другую папку или прокрутить дальше.
        if request != self.request or items is not self.items:
            return
        try:
            pixbuf = decode(self.client().picture(items[index]["preview"]), TILE)
        except Exception:
            return  # останется обычный значок
        GLib.idle_add(self._show_thumb, items, index, pixbuf)

    def _show_thumb(self, items, index, pixbuf):
        self.thumbs[self._thumb_key(items[index])] = pixbuf
        while len(self.thumbs) > 1000:
            self.thumbs.popitem(last=False)
        if items is self.items:
            self.store[index][COL_PIXBUF] = pixbuf
            self.store[index][COL_READY] = True
        return False

    # --- выбор и просмотр ---------------------------------------------------

    def selected(self):
        return [self.items[i] for i in sorted(self._chosen())]

    def _update_selection(self):
        if self.bulk:
            return
        chosen = self.selected()
        free = self.job is None
        self.download_button.set_sensitive(bool(chosen) and free)
        self.download_button.set_label(f"Скачать ({len(chosen)})" if chosen else "Скачать")
        self.delete_button.set_sensitive(bool(chosen) and free)
        self.delete_button.set_label(self._delete_label(chosen))
        self.add_button.set_sensitive(free and not self.searching())  # в поиске неясно, в какую папку
        files = [i for i in self.items if i["type"] == "file"]
        picked = sum(i["type"] == "file" for i in chosen)
        self.bulk = True
        self.all_check.set_sensitive(bool(files))
        self.all_check.set_active(bool(files) and picked == len(files))
        self.all_check.set_inconsistent(0 < picked < len(files))
        self.bulk = False
        if not free:
            return
        if chosen:
            size = sum(i.get("size") or 0 for i in chosen)
            self.status.set_text(f"Выбрано: {len(chosen)}" + (f", {core.format_size(size)}" if size else ""))
        else:
            size = sum(i.get("size") or 0 for i in files)
            found = "Найдено. " if self._filtered() else ""
            self.status.set_text(f"{found}Папок: {len(self.items) - len(files)}, файлов: {len(files)}"
                                 + (f", {core.format_size(size)}" if size else ""))

    def activate_item(self, index):
        item = self.items[index]
        if item["type"] == "dir":
            self.open(core.clean_path(item["path"]))
        elif core.view_kind(item):
            self.view_file(item)
        else:
            self.status.set_text("Такой файл здесь не открыть. Нажмите «Скачать»")

    def view_file(self, item):
        files = [i for i in self.items if core.view_kind(i)]
        self.viewer = Viewer(self, files, files.index(item))

    # --- скачивание ---------------------------------------------------------

    def target(self) -> Path:
        """Папка автоскачивания."""
        folder = self.cfg.download_folder
        if folder and Path(folder).is_dir():
            return Path(folder)
        return Path(GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or Path.home())

    def _places(self, items, parent=None, started=None):
        """Куда скачать: последняя папка, обычные папки, прежние и «Другая папка…»."""
        kinds = GLib.UserDirectory
        usual = [GLib.get_user_special_dir(k) for k in (
            kinds.DIRECTORY_DOWNLOAD, kinds.DIRECTORY_DESKTOP, kinds.DIRECTORY_DOCUMENTS,
            kinds.DIRECTORY_PICTURES, kinds.DIRECTORY_VIDEOS, kinds.DIRECTORY_MUSIC)]
        recent = self.cfg.recent_folders or [str(self.target())]
        home, entries, seen = str(Path.home()), [], set()
        for folder in (recent[0], *usual, *recent[1:]):
            if not folder or folder in seen or folder == home and folder in usual or not Path(folder).is_dir():
                continue
            seen.add(folder)
            name = Path(folder).name if folder in usual else "Домашняя папка" if folder == home else \
                folder.replace(home + "/", "~/", 1)
            entries.append((name, lambda f=folder: self.download(items, f, started)))
            if folder == recent[0]:
                entries.append(("", None))
        return entries + [("", None), ("Другая папка…", lambda: self._other_place(items, parent or self, started))]

    def ask_target(self, button, items, parent=None, started=None):
        if items and not self._busy():
            self.menu = make_menu(self._places(items, parent, started))  # ссылка нужна, пока меню открыто
            self.menu.attach_to_widget(button)
            self.menu.popup_at_widget(button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def _other_place(self, items, parent, started):
        dialog = Gtk.FileChooserDialog(title="Куда скачать", transient_for=parent, modal=True,
                                       action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Скачать сюда", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_current_folder((self.cfg.recent_folders or [str(self.target())])[0])

        def answered(d, response):
            folder = d.get_filename() if response == Gtk.ResponseType.OK else None
            d.destroy()
            if folder:
                self.download(items, folder, started)

        dialog.connect("response", answered)
        dialog.show()

    def open_target(self):
        Gio.AppInfo.launch_default_for_uri(self.saved_to.as_uri(), None)

    def download_selected(self):
        self.ask_target(self.download_button, self.selected())

    def download(self, items, folder, started=None):
        if not items or self._busy():
            return
        self.cfg.recent_folders = [folder, *(f for f in self.cfg.recent_folders if f != folder)][:RECENT]
        core.save_config(self.cfg)
        self.saved_to = Path(folder)
        self._start(lambda progress: core.Downloader(None, items, self.saved_to, progress),
                    "Скачиваю", f"Скачано в «{self.saved_to.name or folder}»", "Уже были", lambda job: self.open_button.show())
        if started:
            started()

    def _busy(self):
        if self.job:
            self.status.set_text("Дождитесь окончания текущей работы")
        return self.job is not None

    def _start(self, make, verb, done_word, skipped_word="", after=None):
        """Одна работа за раз: скачивание, загрузка или удаление."""
        def progress(*args):
            GLib.idle_add(self._show_progress, job, verb, *args)

        self.job = job = make(progress)
        self.progress.set_fraction(0)
        self.progress.show()
        self.stop_button.set_sensitive(True)
        self.stop_button.show()
        self.open_button.hide()
        self._update_selection()
        self.status.set_text("Считаю файлы…")

        def work():
            job.client = self.client()
            return job.run()

        def done(result):
            parts = ["Остановлено." if result["cancelled"] else "Готово."]
            if result["done"] or not (result["skipped"] or result["errors"]):
                parts.append(f"{done_word}: {result['done']}.")
            if result["skipped"]:
                parts.append(f"{skipped_word}: {result['skipped']}.")
            if result["errors"]:
                parts.append(f"Не вышло: {len(result['errors'])}.")
            self._finish(" ".join(parts))
            if after:
                after(job)
            if result["errors"]:
                self._show_errors(result["errors"])

        def failed(error):
            self._finish(f"Ошибка: {error}")
            if not self.on_error(error) and after:
                after(job)

        run_async(work, done, failed)
        return True

    def _show_progress(self, job, verb, number, count, ready, total, name):
        if job is self.job:
            self.progress.set_fraction(min(1, ready / total) if total else number / count)
            self.status.set_text(f"{verb} {number + 1} из {count}: {name}")
        return False

    def stop_job(self):
        if self.job:
            self.job.cancelled.set()
            self.stop_button.set_sensitive(False)

    def _finish(self, text):
        self.job = None
        self.progress.hide()
        self.stop_button.hide()
        self._update_selection()
        self.status.set_text(text)
        viewer = getattr(self, "viewer", None)
        if viewer and viewer.get_visible():
            viewer.status.set_text(text)

    def _show_errors(self, errors):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                                   buttons=Gtk.ButtonsType.CLOSE, text="Получилось не всё")
        more = len(errors) - 10
        # адреса из сообщений requests убираем: одна длинная ссылка растягивала окно шире экрана
        lines = [re.sub(r"\s*(for url:\s*)?https?://\S+", "", e).strip() for e in errors[:10]]
        dialog.format_secondary_text("\n".join(lines) + (f"\n…и ещё {more}" if more > 0 else ""))
        for label in dialog.get_message_area().get_children():
            if isinstance(label, Gtk.Label):  # переносим и по словам, и внутри длинных имён
                label.set_line_wrap(True)
                label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                label.set_max_width_chars(60)
        dialog.connect("response", lambda d, r: d.destroy())
        dialog.show()

    # --- изменения на Диске -------------------------------------------------

    def _uploaded(self, folder):
        """Показывает папку заново, если человек всё ещё в ней."""
        self._load_info()
        note = self.status.get_text()
        self._drop_index()
        if self.searching():
            self._search_changed()
        elif self.path == folder:
            self.note = note
            self.reload()

    def _deleted(self, removed):
        """Убирает удалённое отовсюду: из дерева, поиска и открытой папки."""
        self._load_info()
        note = self.status.get_text()
        here = [p for p in map(core.clean_path, removed) if core.folder_of({"path": p}) == self.path]
        lost = [p for p in map(core.clean_path, removed) if (self.path + "/").startswith(p + "/")]
        for path in map(core.clean_path, removed):
            self.tree.forget(path)
            self.history = [p for p in self.history if not (p + "/").startswith(path + "/")]
        self.all_items = core.without(self.all_items, removed)
        if self.index is not None:
            self.index = core.without(self.index, removed)
        elif self.index_load:
            self._drop_index()  # список читался во время удаления, прочитаем заново
        if lost:  # удалили папку, в которой находимся
            parent = core.folder_of({"path": min(lost, key=len)})
            if self.searching():
                self.path, self.all_items = parent, []
                self.stale = True
            else:
                self.note = note
                self.open(parent, remember=False)
                return
        if self.searching():
            self._search_changed()
            if self.index is not None:
                self.status.set_text(note)
        elif here:
            self.note = note
            self.open(self.path, remember=False)

    def delete_selected(self):
        self.ask_delete(self.selected())

    def ask_delete(self, items):
        if not items or self._busy():
            return
        dirs = sum(i["type"] == "dir" for i in items)
        what = f"«{items[0]['name']}»" if len(items) == 1 else f"выбранное ({len(items)})"
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                   text=f"Удалить {what}: {self.provider.name}?")
        dialog.format_secondary_text(
            ("Папки удалятся вместе со всем содержимым. " if dirs else "")
            + f"Всё попадёт в корзину диска, оттуда его можно вернуть на сайте {self.provider.company}, "
              "пока она не очищена. "
              "Скачанные на компьютер копии останутся.")
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Удалить", Gtk.ResponseType.OK).get_style_context().add_class("destructive-action")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def answered(d, response):
            d.destroy()
            if response == Gtk.ResponseType.OK:
                self.delete(items)

        dialog.connect("response", answered)
        dialog.show()

    def delete(self, items):
        if not self._busy():
            self._start(lambda progress: core.Deleter(None, items, progress),
                        "Удаляю", "Перенесено в Корзину", after=lambda job: self._deleted(job.removed))

    def upload(self, paths, folder=None):
        folder = folder or self.path
        if not paths or self._busy():
            return False
        return self._start(lambda progress: core.Uploader(None, paths, folder, progress),
                           "Загружаю", "Загружено", "Уже есть на Диске", lambda job: self._uploaded(folder))

    def choose_upload(self, folders):
        dialog = Gtk.FileChooserDialog(
            title="Какую папку добавить" if folders else "Какие файлы добавить", transient_for=self, modal=True,
            action=Gtk.FileChooserAction.SELECT_FOLDER if folders else Gtk.FileChooserAction.OPEN,
            select_multiple=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Добавить", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)

        def answered(d, response):
            paths = d.get_filenames() if response == Gtk.ResponseType.OK else []
            d.destroy()
            self.upload(paths)

        dialog.connect("response", answered)
        dialog.show()

    # --- перетаскивание файлов с компьютера ---------------------------------

    def _accept_drops(self, widget, folder_at):
        """Файлы, брошенные на папку, уходят в неё; брошенные мимо папок — в открытую папку."""
        widget.drag_dest_set(0, [], Gdk.DragAction.COPY)
        widget.drag_dest_add_uri_targets()
        widget.connect("drag-motion", lambda w, c, x, y, t: self._drag_motion(w, c, x, y, t, folder_at))
        widget.connect("drag-leave", lambda w, c, t: self._drag_leave(w))
        widget.connect("drag-drop", self._drag_drop)
        widget.connect("drag-data-received", self._drag_received)

    def _can_drop(self):
        return self.signed_in() and self.login is None and not self.job and not self.searching()

    def _drag_motion(self, widget, context, x, y, time, folder_at):
        if not self._can_drop():
            Gdk.drag_status(context, 0, time)
            if self.searching():
                self.status.set_text("Чтобы добавить файлы, выйдите из поиска и откройте нужную папку")
            return True
        folder, mark = folder_at(widget, x, y)
        self._mark_drop(widget, mark)
        self.drop_folder = folder or self.path
        name = "корень диска" if self.drop_folder == "/" else f"«{self.drop_folder.rpartition('/')[2]}»"
        self.status.set_text(f"Отпустите, чтобы добавить в {name}")
        Gdk.drag_status(context, Gdk.DragAction.COPY, time)
        return True

    def _mark_drop(self, widget, path):
        if widget is self.view:
            widget.set_drag_dest_item(path, Gtk.IconViewDropPosition.DROP_INTO)
        else:
            widget.set_drag_dest_row(path, Gtk.TreeViewDropPosition.INTO_OR_BEFORE)

    def _drag_leave(self, widget):
        self._mark_drop(widget, None)
        if self.status.get_text().startswith("Отпустите"):
            self.status.set_text("")

    def _drag_drop(self, widget, context, x, y, time):
        target = widget.drag_dest_find_target(context, None)
        if target is None or not self._can_drop():
            return False
        widget.drag_get_data(context, target, time)
        return True

    def _drag_received(self, widget, context, x, y, data, info, time):
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in data.get_uris() or []]
        paths = [p for p in paths if p]
        self._mark_drop(widget, None)
        Gtk.drag_finish(context, bool(paths), False, time)
        if paths and self._can_drop():
            self.upload(paths, self.drop_folder or self.path)

    def _item_folder(self, index):
        item = self.items[index] if 0 <= index < len(self.items) else None
        return core.clean_path(item["path"]) if item and item["type"] == "dir" else None

    def _view_folder_at(self, view, x, y):
        hit = view.get_dest_item_at_pos(x, y)  # PyGObject отдаёт None, (путь, место) или (да, путь, место)
        path = next((h for h in hit if isinstance(h, Gtk.TreePath)), None) if hit else None
        folder = self._item_folder(self.store[path][COL_INDEX]) if path else None
        return folder, path if folder else None

    def _list_folder_at(self, view, x, y):
        hit = view.get_dest_row_at_pos(x, y)
        folder = self._item_folder(self.store[hit[0]][COL_INDEX]) if hit else None
        return folder, hit[0] if folder else None

    def _tree_folder_at(self, tree, x, y):
        hit = tree.get_dest_row_at_pos(x, y)
        folder = tree.model[hit[0]][1] if hit else ""
        return (folder, hit[0]) if folder else (None, None)

    def _dropped(self, widget, context, x, y, data, info, when):
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in data.get_uris() or []]
        if self.searching():
            self.status.set_text("Чтобы добавить файлы, выйдите из поиска и откройте нужную папку")
        elif self.signed_in() and self.login is None:
            self.upload([p for p in paths if p])

    def new_folder(self):
        folder = self.path
        dialog = Gtk.Dialog(title="Новая папка", transient_for=self, modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Создать", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        entry = Gtk.Entry(activates_default=True, width_chars=36, margin=14, placeholder_text="Имя папки")
        dialog.get_content_area().add(entry)

        def answered(d, response):
            name = entry.get_text().strip()
            d.destroy()
            if response == Gtk.ResponseType.OK and name:
                self.create_folder(folder, name)

        dialog.connect("response", answered)
        dialog.show_all()

    def create_folder(self, folder, name):
        if "/" in name or name in (".", ".."):
            self.status.set_text("В имени папки нельзя использовать «/»")
            return

        def done(_):
            if self.path == folder:
                self.open(folder, remember=False, select=name)

        def failed(error):
            if not self.on_error(error):
                self.status.set_text(f"Не удалось создать папку: {error}")

        run_async(lambda: self.client().make_folder(folder.rstrip("/") + "/" + name), done, failed)


def main():
    GLib.set_prgname(PRG)
    Gdk.set_program_class(WM_CLASS)
    Gtk.init([])
    Gtk.Window.set_default_icon_name(PRG)
    style = Gtk.CssProvider()
    style.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    App()
    Gtk.main()


if __name__ == "__main__":
    main()
