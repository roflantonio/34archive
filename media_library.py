"""Date indexing and paged browsing for local media files."""

import json
import math
import re
import sqlite3
import struct
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import font, ttk

from PIL import Image, ImageOps, ImageTk

from appearance import ACCENT, BG, FONT, INK, MUTED, OUTLINE, SIDEBAR, SURFACE
from duplicates import STILL_EXTENSIONS, media_paths
from media_tools import video_poster
from picture_viewer import PictureViewer
from storage import FILES_EXPORT_SUFFIX, LIBRARY_TYPES, channel_folders

PAGE_SIZE = 12
ALL_CATEGORIES = "Всё"
ALL_DATES = "Все даты"
NO_DATE = "Без даты"
ALL_ALBUMS = "Все альбомы"
RECOVERED_ALBUM = "Файлы экспорта"
BROWSER_ALBUMS = {
    "Канал Комиксы": "Страницы комиксов",
    "Канал Rule34": "Коллекция браузера",
    "Канал Rule34 — Нету в ТГК": "Нету в ТГК",
}

TELEGRAM_DATE = re.compile(
    r"(?:^|[@_ ])(?P<day>\d{2})[-.](?P<month>\d{2})[-.](?P<year>\d{4})(?!\d)"
    r"(?:[_ ](?P<hour>\d{2})[-.](?P<minute>\d{2})[-.](?P<second>\d{2})(?!\d))?"
)
ISO_DATE = re.compile(
    r"(?:^|[@_ ])(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})(?!\d)"
    r"(?:[_ T](?P<hour>\d{2})[-.:](?P<minute>\d{2})[-.:](?P<second>\d{2})(?!\d))?"
)


@dataclass(frozen=True)
class Media:
    path: Path
    date: datetime | None

    @property
    def category(self):
        folder = self.path.parent.name
        if self.path.suffix.lower() == ".gif":
            return "GIF"
        return "Видео" if folder == "Видеокружки" else folder

    @property
    def album(self):
        folder = self.path.parent.parent.name
        return RECOVERED_ALBUM if folder.endswith(FILES_EXPORT_SUFFIX) else BROWSER_ALBUMS.get(folder)

    @property
    def name(self):
        return re.sub(r"^\d{8,}_\d+_", "", self.path.name)

    @property
    def tile_name(self):
        name = self.name
        date = TELEGRAM_DATE.search(name)
        if date and name[date.start()] == "@":
            return name[:date.start()] + name[date.end():]
        return name

    @property
    def day(self):
        return self.date.strftime("%d.%m.%Y") if self.date else NO_DATE

    @property
    def is_photo(self):
        return self.category == "Изображения" and self.path.suffix.lower() in STILL_EXTENSIONS

    @property
    def is_playable(self):
        return self.category in ("GIF", "Видео")


def date_in_name(name):
    for pattern in (TELEGRAM_DATE, ISO_DATE):
        match = pattern.search(name)
        if match:
            parts = {key: int(value or 0) for key, value in match.groupdict().items()}
            try:
                return datetime(**parts)
            except ValueError:
                continue
    return None


def publication_dates(root, check):
    for folder in channel_folders(root):
        check()
        data = folder / ".34archive.sqlite3"
        if not data.is_file() or data.resolve() != data:
            continue
        try:
            with closing(sqlite3.connect(f"{data.as_uri()}?mode=ro", uri=True)) as db:
                for stamp, files in db.execute("SELECT date, files FROM posts"):
                    check()
                    try:
                        date = datetime.fromisoformat(stamp).replace(tzinfo=None)
                        paths = json.loads(files)
                    except ValueError:
                        continue
                    for path in paths:
                        yield folder / path, date
        except sqlite3.Error:
            continue


def collect_media(root, check):
    dates = dict(publication_dates(root, check))
    media = []
    for path in media_paths(root):
        check()
        media.append(Media(path, date_in_name(path.name) or dates.get(path)))
    return sorted(media, key=lambda item: (item.date or datetime.min, item.path.name.casefold()), reverse=True)


def preview_image(path, size):
    try:
        with Image.open(path) as source:
            source.draft("RGB", size)
            rotated = ImageOps.exif_transpose(source)
            rotated.thumbnail(size, Image.Resampling.LANCZOS)
            return rotated.convert("RGBA")
    except (OSError, ValueError, SyntaxError, EOFError, struct.error, Image.DecompressionBombError):
        return None


class Gallery:
    def __init__(self, page, button, refresh, go_import, open_file, add_to_comic, sounds):
        self.page = page
        self.open_file = open_file
        self.add_to_comic = add_to_comic
        self.sounds = sounds
        self.items = []
        self.filtered = []
        self.photos = []
        self.page_index = 0
        self.columns = 0
        self.images = []
        self.queued = {}
        self.cache = OrderedDict()
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="thumbnail")
        self.caption_font = font.Font(page, family=FONT, size=10)
        self.category = tk.StringVar(value=ALL_CATEGORIES)
        self.date = tk.StringVar(value=ALL_DATES)
        self.album = tk.StringVar(value=ALL_ALBUMS)
        self.detail = tk.StringVar(value="")
        self.counter = tk.StringVar(value="")
        self.preview_timer = self.page.after(36, self.read_previews)

        categories = ttk.Frame(page)
        categories.pack(fill="x", pady=(0, 10))
        self.type_buttons = {}
        for name in (ALL_CATEGORIES, *LIBRARY_TYPES):
            tab = ttk.Button(categories, text=name, command=lambda choice=name: self.select_type(choice))
            tab.pack(side="left", padx=(0, 7))
            self.type_buttons[name] = tab
        button(categories, "Обновить", refresh).pack(side="right")

        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 12))
        self.album_box = ttk.Combobox(
            controls, state="readonly", textvariable=self.album, width=17,
        )
        self.album_box.bind("<<ComboboxSelected>>", self.filter_changed)
        self.date_box = ttk.Combobox(
            controls, values=(ALL_DATES,), state="readonly", textvariable=self.date, width=15, height=15,
        )
        self.date_box.pack(side="left")
        self.date_box.bind("<<ComboboxSelected>>", self.filter_changed)
        self.slideshow = ttk.Button(
            controls, text="Слайд-шоу", style="Accent.TButton", command=self.start_slideshow, state="disabled",
        )
        self.slideshow.pack(side="right")

        results = ttk.Frame(page)
        results.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(results, bg=BG, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(results, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y", padx=(5, 0))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.tiles = ttk.Frame(self.canvas)
        self.tile_window = self.canvas.create_window(0, 0, window=self.tiles, anchor="nw")
        self.tiles.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.resize)
        self.bind_wheel(self.canvas)
        self.bind_wheel(self.tiles)

        self.empty = tk.Frame(self.canvas, bg=SURFACE, highlightthickness=1, highlightbackground=OUTLINE)
        self.empty_message = tk.Label(
            self.empty, bg=SURFACE, fg=INK, font=(FONT, 14, "bold"), pady=12, padx=20, wraplength=430,
        )
        self.empty_message.pack(pady=(19, 0))
        self.empty_help = tk.Label(
            self.empty, text="Импортируйте JSON-экспорт Telegram Desktop.",
            bg=SURFACE, fg=MUTED, pady=5, padx=12, wraplength=430,
        )
        self.empty_action = ttk.Button(self.empty)
        self.go_import = go_import
        self.empty_help.pack()
        self.empty_action.pack(pady=(10, 22))

        footer = ttk.Frame(page)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Label(footer, textvariable=self.detail, style="Muted.TLabel").pack(side="left")
        self.next_page = ttk.Button(footer, text="Следующая ›", command=lambda: self.change_page(1))
        self.next_page.pack(side="right")
        ttk.Label(footer, textvariable=self.counter, width=13, anchor="center").pack(side="right")
        self.previous_page = ttk.Button(footer, text="‹ Предыдущая", command=lambda: self.change_page(-1))
        self.previous_page.pack(side="right")
        self.set_media([])

    def bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self.scroll)
        widget.bind("<Button-4>", lambda _: self.canvas.yview_scroll(-3, "units"))
        widget.bind("<Button-5>", lambda _: self.canvas.yview_scroll(3, "units"))

    def scroll(self, event):
        direction = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(direction * 3, "units")
        return "break"

    def set_media(self, items):
        self.items = items
        self.cache.clear()
        albums = {item.album for item in items if item.album is not None}
        if albums:
            choices = (*BROWSER_ALBUMS.values(), RECOVERED_ALBUM)
            self.album_box.configure(values=(ALL_ALBUMS, *(name for name in choices if name in albums)))
            self.album_box.pack(side="left", padx=(7, 0))
        else:
            self.album_box.pack_forget()
        if self.album.get() not in albums:
            self.album.set(ALL_ALBUMS)
        self.filter_changed()

    def reset_filters(self):
        self.category.set(ALL_CATEGORIES)
        self.date.set(ALL_DATES)
        self.album.set(ALL_ALBUMS)
        self.filter_changed()

    def select_type(self, category):
        self.sounds.play("select")
        self.category.set(category)
        self.filter_changed()

    def filter_changed(self, _=None):
        category = self.category.get()
        for name, button in self.type_buttons.items():
            button.configure(style="Accent.TButton" if category == name else "TButton")
        album = self.album.get()
        items = [item for item in self.items
                 if (category == ALL_CATEGORIES or item.category == category)
                 and (album == ALL_ALBUMS or item.album == album)]
        days = tuple(dict.fromkeys(item.day for item in items))
        selected = self.date.get()
        self.date_box.configure(values=(ALL_DATES, *days))
        if selected != ALL_DATES and selected not in days:
            self.date.set(ALL_DATES)
            selected = ALL_DATES
        self.filtered = items if selected == ALL_DATES else [item for item in items if item.day == selected]
        self.photos = [item for item in self.filtered if item.is_photo]
        self.slideshow.state(["!disabled"] if self.photos else ["disabled"])
        self.page_index = 0
        self.render()

    def resize(self, event):
        self.canvas.itemconfigure(self.tile_window, width=event.width)
        columns = 4 if event.width >= 1140 else 3 if event.width >= 660 else 2
        if columns != self.columns:
            self.columns = columns
            self.render()

    def cancel_previews(self):
        for future in self.queued:
            future.cancel()
        self.queued.clear()

    def change_page(self, delta):
        last = max(0, math.ceil(len(self.filtered) / PAGE_SIZE) - 1)
        self.page_index = min(last, max(0, self.page_index + delta))
        self.render()

    def render(self):
        self.cancel_previews()
        for child in self.tiles.winfo_children():
            child.destroy()
        self.images.clear()
        if not self.filtered:
            message = "В этой подборке нет файлов" if self.items else "Медиатека пока пуста"
            self.empty_message.configure(text=message)
            self.empty_help.configure(text="Попробуйте изменить дату или тип файлов." if self.items
                                      else "Импортируйте JSON-экспорт Telegram Desktop.")
            self.empty_action.configure(text="Сбросить фильтры" if self.items else "К импорту",
                                        command=self.reset_filters if self.items else self.go_import)
            self.empty.place(relx=0.5, rely=0.43, anchor="center")
        else:
            self.empty.place_forget()
            columns = self.columns or 3
            for column in range(4):
                self.tiles.columnconfigure(column, weight=int(column < columns), uniform="tiles" if column < columns else "")
            start = self.page_index * PAGE_SIZE
            for index, item in enumerate(self.filtered[start:start + PAGE_SIZE]):
                self.tile(item, index // columns, index % columns)
        count = len(self.filtered)
        page_count = math.ceil(count / PAGE_SIZE)
        self.detail.set(f"Файлов · {count:,}".replace(",", " "))
        self.counter.set(f"{self.page_index + 1} / {page_count}" if page_count else "0 / 0")
        self.previous_page.state(["!disabled"] if self.page_index else ["disabled"])
        self.next_page.state(["!disabled"] if self.page_index + 1 < page_count else ["disabled"])
        self.canvas.yview_moveto(0)

    def tile(self, item, row, column):
        frame = tk.Frame(
            self.tiles, bg=SURFACE, highlightbackground=OUTLINE, highlightcolor=ACCENT, highlightthickness=1,
            cursor="hand2", takefocus=True,
        )
        frame.grid(row=row, column=column, padx=(0, 9), pady=(0, 9), sticky="nsew")
        preview_box = tk.Frame(frame, height=153, bg=SIDEBAR)
        preview_box.pack(fill="x", padx=1, pady=1)
        preview_box.pack_propagate(False)
        suffix = item.path.suffix.upper().lstrip(".")
        preview = tk.Label(preview_box, text=suffix or item.category, font=(FONT, 15, "bold"),
                           bg=SIDEBAR, fg=MUTED, cursor="hand2")
        preview.pack(fill="both", expand=True)
        overlay = None
        if item.is_playable:
            overlay = tk.Label(preview_box, text="▶  GIF" if item.category == "GIF" else "▶  Видео",
                               bg=SIDEBAR, fg=INK, padx=8, pady=4, font=(FONT, 9, "bold"),
                               cursor="hand2")
            overlay.place(relx=0, rely=1, x=8, y=-8, anchor="sw")
        caption = tk.Label(
            frame, width=1, font=self.caption_font, bg=SURFACE, fg=INK, anchor="w", padx=9, pady=4,
        )
        caption.pack(fill="x")
        name = item.tile_name
        caption.bind("<Configure>", lambda event: self.fit_caption(caption, name, event.width - 18))
        details = tk.Frame(frame, bg=SURFACE)
        details.pack(fill="x", pady=(0, 7))
        meta = tk.Label(details, text=item.day, bg=SURFACE, fg=MUTED, font=(FONT, 9), anchor="w", padx=9)
        meta.pack(side="left")
        if item.is_photo:
            ttk.Button(details, text="+ В комикс", command=lambda: self.add_to_comic(item)).pack(
                side="right", padx=5,
            )
        widgets = (frame, preview, preview_box, caption, meta)
        if overlay is not None:
            widgets += (overlay,)
        for widget in widgets:
            widget.bind("<Button-1>", lambda _, file=item: self.open_tile(file))
            self.bind_wheel(widget)
        frame.bind("<Return>", lambda _: self.open_tile(item))
        if item.path.suffix.lower() in STILL_EXTENSIONS or item.is_playable:
            if item.path in self.cache:
                self.cache.move_to_end(item.path)
                self.show_preview(preview, self.cache[item.path])
            else:
                loader = video_poster if item.is_playable and item.path.suffix.lower() != ".gif" else preview_image
                future = self.pool.submit(loader, item.path, (320, 153))
                self.queued[future] = (item.path, preview)

    def fit_caption(self, label, text, width):
        if self.caption_font.measure(text) <= width:
            label.configure(text=text)
            return
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if self.caption_font.measure(text[:middle] + "…") <= width:
                low = middle
            else:
                high = middle - 1
        label.configure(text=text[:low] + "…")

    def read_previews(self):
        for future in tuple(self.queued):
            if not future.done():
                continue
            path, preview = self.queued.pop(future)
            if future.cancelled():
                continue
            image = future.result()
            self.cache[path] = image
            if len(self.cache) > 96:
                self.cache.popitem(last=False)
            self.show_preview(preview, image)
        self.preview_timer = self.page.after(36, self.read_previews)

    def show_preview(self, label, image):
        if image is not None:
            picture = ImageTk.PhotoImage(image, master=self.page)
            self.images.append(picture)
            label.configure(image=picture, text="")

    def open_tile(self, item):
        self.sounds.play("open")
        if item.is_photo and item in self.photos:
            PictureViewer(self.page, self.photos, self.photos.index(item), False, self.pool, self.open_file, self.sounds)
        else:
            self.open_file(item)

    def start_slideshow(self):
        if self.photos:
            self.sounds.play("open")
            PictureViewer(self.page, self.photos, 0, True, self.pool, self.open_file, self.sounds)

    def close(self):
        self.page.after_cancel(self.preview_timer)
        self.cancel_previews()
        self.pool.shutdown(wait=False, cancel_futures=True)
