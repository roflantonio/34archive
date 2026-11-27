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

from PIL import Image, ImageColor, ImageOps, ImageTk

from appearance import ACCENT, BG, FOCUS, FONT, INK, MEDIA_INK, MEDIA_MUTED, MUTED, OUTLINE, SIDEBAR, STAGE, SURFACE
from duplicates import STILL_EXTENSIONS, media_paths
from media_tools import video_poster
from picture_viewer import PictureViewer
from storage import FILES_EXPORT_SUFFIX, LIBRARY_TYPES, channel_folders

CARD_GAP = 12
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


def cover_image(item, size):
    loader = video_poster if item.is_playable and item.path.suffix.lower() != ".gif" else preview_image
    image = loader(item.path, (size[0] * 2, size[1] * 2))
    if image is None:
        return None
    image = ImageOps.fit(image, size, Image.Resampling.LANCZOS, centering=(0.5, 0.37))
    cover = Image.new("RGBA", size, STAGE)
    cover.alpha_composite(image)
    width, height = size
    shade_height = min(88, height)
    shade = Image.new("RGBA", (width, shade_height), STAGE)
    values = bytes(round(248 * (row / max(1, shade_height - 29)) ** 0.9) if row < shade_height - 29 else 248
                   for row in range(shade_height))
    shade.putalpha(Image.frombytes("L", (1, shade_height), values).resize(shade.size))
    cover.alpha_composite(shade, (0, height - shade_height))
    return cover


def shelf_background():
    """A small gradient scaled to the viewport, independent of the scrolled cards."""
    width, height = 100, 72
    base = ImageColor.getrgb(BG)
    highlight = ImageColor.getrgb(SURFACE)
    pixels = []
    for y in range(height):
        for x in range(width):
            distance = ((x / width - 0.19) ** 2 * 0.82 + (y / height - 0.05) ** 2 * 0.64)
            light = 0.56 * math.exp(-3.4 * distance)
            pixels.append(tuple(round(channel + (target - channel) * light) for channel, target in zip(base, highlight)))
    return Image.frombytes("RGB", (width, height), bytes(channel for pixel in pixels for channel in pixel))


def shelf_layout(width, height):
    columns = max(1, (width - CARD_GAP) // (180 + CARD_GAP))
    card_width = max(1, (width - CARD_GAP * (columns + 1)) // columns)
    card_height = min(235, max(145, round(card_width * 0.75)))
    rows = max(1, (height - CARD_GAP) // (card_height + CARD_GAP))
    return columns, (card_width, card_height), columns * rows


class Gallery:
    def __init__(self, page, app):
        self.page = page
        self.app = app
        self.sounds = app.sounds
        self.items = []
        self.filtered = []
        self.photos = []
        self.cleared = False
        self.page_index = 0
        self.query = ()
        self.width = 900
        self.columns, self.card_size, self.page_size = shelf_layout(self.width, 580)
        self.cards = []
        self.queued = {}
        self.cache = OrderedDict()
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="thumbnail")
        self.caption_font = font.Font(page, family=FONT, size=11, weight="bold")
        self.category = tk.StringVar(value=ALL_CATEGORIES)
        self.date = tk.StringVar(value=ALL_DATES)
        self.album = tk.StringVar(value=ALL_ALBUMS)
        self.detail = tk.StringVar()
        self.counter = tk.StringVar()
        self.preview_timer = self.page.after(36, self.read_previews)
        self.resize_timer = None
        self.viewport_size = None
        self.file_menu = tk.Menu(page, tearoff=False, bg=SIDEBAR, fg=INK,
                                 activebackground=FOCUS, activeforeground=INK)
        self.file_menu.add_command(label="В корзину…")

        categories = ttk.Frame(page)
        categories.pack(fill="x", pady=(0, 9))
        self.type_buttons = {}
        for name in (ALL_CATEGORIES, *LIBRARY_TYPES):
            tab = ttk.Button(categories, text=name, command=lambda choice=name: self.select_type(choice))
            tab.pack(side="left", padx=(0, 7))
            self.type_buttons[name] = tab
        app.button(categories, "Обновить", app.refresh_gallery).pack(side="right")

        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 12))
        self.album_box = ttk.Combobox(controls, state="readonly", textvariable=self.album, width=17)
        self.album_box.bind("<<ComboboxSelected>>", self.filter_changed)
        self.date_box = ttk.Combobox(
            controls, values=(ALL_DATES,), state="readonly", textvariable=self.date, width=12, height=15,
        )
        self.date_box.pack(side="left")
        self.date_box.bind("<<ComboboxSelected>>", self.filter_changed)
        ttk.Label(controls, textvariable=self.detail, style="Muted.TLabel").pack(side="left", padx=11)
        self.slideshow = ttk.Button(controls, text="Слайд-шоу", command=self.start_slideshow, state="disabled")
        self.slideshow.pack(side="right")

        results = ttk.Frame(page)
        results.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(results, bg=BG, highlightthickness=1, highlightbackground=OUTLINE,
                                bd=0, yscrollincrement=26)
        self.backdrop = shelf_background()
        self.backdrop_image = None
        self.backdrop_id = self.canvas.create_image(0, 0, anchor="nw")
        self.scrollbar = ttk.Scrollbar(results, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll_position)
        self.scrollbar.pack(side="right", fill="y", padx=(5, 0))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Map>", lambda _: self.schedule_resize(
            self.canvas.winfo_width(), self.canvas.winfo_height(),
        ))
        self.bind_wheel(self.canvas)

        self.empty = tk.Frame(self.canvas, bg=SIDEBAR, highlightthickness=1, highlightbackground=OUTLINE)
        self.empty_message = tk.Label(
            self.empty, bg=SIDEBAR, fg=INK, font=(FONT, 15, "bold"), pady=12, padx=24, wraplength=420,
        )
        self.empty_message.pack(pady=(16, 0))
        self.empty_help = tk.Label(self.empty, bg=SIDEBAR, fg=MUTED, pady=5, padx=24, wraplength=420)
        self.empty_help.pack()
        self.empty_action = ttk.Button(self.empty, style="Accent.TButton")
        self.empty_action.pack(pady=(10, 20))

        footer = ttk.Frame(page)
        footer.pack(fill="x", pady=(10, 0))
        clear = app.button(footer, "Очистить медиатеку…", app.clear_library)
        clear.configure(style="Compact.TButton")
        clear.pack(side="left")
        ttk.Button(footer, text="Из архива…", style="Compact.TButton",
                   command=app.add_archive_files).pack(side="left", padx=6)
        self.next_page = ttk.Button(footer, text="›", style="Compact.TButton",
                                    command=lambda: self.change_page(1))
        self.next_page.pack(side="right")
        ttk.Label(footer, textvariable=self.counter, anchor="center", padding=(4, 0)).pack(side="right")
        self.previous_page = ttk.Button(footer, text="‹", style="Compact.TButton",
                                        command=lambda: self.change_page(-1))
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

    def scroll_position(self, first, last):
        self.scrollbar.set(first, last)
        self.canvas.coords(self.backdrop_id, self.canvas.canvasx(0), self.canvas.canvasy(0))

    def set_media(self, items, *, cleared=False, preserve_page=False):
        self.items = items
        self.cleared = cleared
        if not preserve_page:
            self.cache.clear()
        albums = {item.album for item in items if item.album is not None}
        if albums:
            choices = (*BROWSER_ALBUMS.values(), RECOVERED_ALBUM)
            self.album_box.configure(values=(ALL_ALBUMS, *(name for name in choices if name in albums)))
            self.album_box.pack(side="left", padx=(7, 0), before=self.slideshow)
        else:
            self.album_box.pack_forget()
        if self.album.get() not in albums:
            self.album.set(ALL_ALBUMS)
        self.filter_changed(preserve_page=preserve_page)

    def remove_paths(self, paths):
        items = [item for item in self.items if item.path not in paths]
        for key in tuple(self.cache):
            if key[0] in paths:
                self.cache.pop(key)
        self.set_media(items, cleared=self.cleared, preserve_page=True)

    def reset_filters(self):
        self.app.search.set("")
        self.query = ()
        self.category.set(ALL_CATEGORIES)
        self.date.set(ALL_DATES)
        self.album.set(ALL_ALBUMS)
        self.filter_changed()

    def select_type(self, category):
        self.sounds.play("select")
        self.category.set(category)
        self.filter_changed()

    def find(self, query):
        query = tuple(query.casefold().split())
        if self.query != query:
            self.query = query
            self.filter_changed()

    def filter_changed(self, _=None, *, preserve_page=False):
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
        if self.query:
            items = [item for item in items if all(word in item.path.name.casefold() for word in self.query)]
        self.filtered = items if selected == ALL_DATES else [item for item in items if item.day == selected]
        self.photos = [item for item in self.filtered if item.is_photo]
        self.slideshow.state(["!disabled"] if self.photos else ["disabled"])
        self.page_index = min(self.page_index, max(0, (len(self.filtered) - 1) // self.page_size)) if preserve_page else 0
        self.render()

    def resize(self, event):
        self.schedule_resize(event.width, event.height)

    def schedule_resize(self, width, height):
        if self.resize_timer is not None:
            self.page.after_cancel(self.resize_timer)
        self.resize_timer = self.page.after(75, self.resize_shelf, width, height)

    def resize_shelf(self, width, height):
        self.resize_timer = None
        size = (width, height)
        if size == self.viewport_size or not self.canvas.winfo_ismapped():
            return
        self.backdrop_image = ImageTk.PhotoImage(
            self.backdrop.resize((max(width, 1), max(height, 1)), Image.Resampling.BILINEAR), master=self.canvas,
        )
        self.canvas.itemconfigure(self.backdrop_id, image=self.backdrop_image)
        self.viewport_size = size
        layout = shelf_layout(max(1, width - 2), max(1, height - 2))
        self.width = width
        if layout != (self.columns, self.card_size, self.page_size):
            anchor = self.page_index * self.page_size + (self.focused_card_index() or 0)
            self.columns, self.card_size, self.page_size = layout
            self.page_index = min(anchor, max(0, len(self.filtered) - 1)) // self.page_size
            self.render()
        else:
            self.update_scrollregion()

    def update_scrollregion(self):
        end = len(self.cards)
        height = math.ceil(end / self.columns) * (self.card_size[1] + CARD_GAP) + CARD_GAP
        self.canvas.configure(scrollregion=(0, 0, self.width, max(height, self.canvas.winfo_height())))

    def cancel_previews(self):
        for future in self.queued:
            future.cancel()
        self.queued.clear()

    def change_page(self, delta, focus=False):
        target = self.page_index + delta
        if 0 <= target < math.ceil(len(self.filtered) / self.page_size):
            self.page_index = target
            self.render()
            if focus:
                self.focus_card(0)
        return "break"

    def render(self):
        self.cancel_previews()
        focus_index = self.focused_card_index()
        focused = self.cards[focus_index].item_path if focus_index is not None else None
        for card in self.cards:
            card.destroy()
        self.cards.clear()
        self.canvas.delete("card")
        count = len(self.filtered)
        if not count:
            if self.items:
                title, hint, action, command = (
                    "Ничего не найдено", "Измените запрос или фильтры.", "Сбросить фильтры", self.reset_filters,
                )
            elif self.cleared:
                title, hint, action, command = (
                    "Медиатека очищена", "Файлы можно загрузить заново из папки архива, экспорта или Telegram.",
                    "Открыть импорт", lambda: self.app.show_page("import"),
                )
            else:
                title, hint, action, command = (
                    "Медиатека пока пуста", "Импортируйте экспорт Telegram Desktop или выберите папку архива.",
                    "Открыть импорт", lambda: self.app.show_page("import"),
                )
            self.empty_message.configure(text=title)
            self.empty_help.configure(text=hint)
            self.empty_action.configure(text=action, command=command)
            self.empty.place(relx=0.5, rely=0.46, anchor="center")
        else:
            self.empty.place_forget()
            start = self.page_index * self.page_size
            for index, item in enumerate(self.filtered[start:start + self.page_size]):
                self.tile(item, index)
        page_count = math.ceil(count / self.page_size)
        self.detail.set(f"Файлов · {count:,}".replace(",", " "))
        self.counter.set(f"{self.page_index + 1} / {page_count}" if page_count else "0 / 0")
        self.previous_page.state(["!disabled"] if self.page_index else ["disabled"])
        self.next_page.state(["!disabled"] if self.page_index + 1 < page_count else ["disabled"])
        self.update_scrollregion()
        self.canvas.yview_moveto(0)
        for index, card in enumerate(self.cards):
            if card.item_path == focused:
                self.focus_card(index)
                break
        else:
            if focus_index is not None and self.cards:
                self.focus_card(min(focus_index, len(self.cards) - 1))

    def focused_card_index(self):
        focus = self.page.focus_get()
        return next((index for index, card in enumerate(self.cards) if card == focus), None)

    def tile(self, item, index):
        width, height = self.card_size
        card = tk.Canvas(self.canvas, width=width, height=height, bg=STAGE, bd=0,
                         highlightthickness=0, takefocus=True, cursor="hand2")
        card.item_path = item.path
        column, row = index % self.columns, index // self.columns
        self.canvas.create_window(CARD_GAP + column * (width + CARD_GAP), CARD_GAP + row * (height + CARD_GAP),
                                  window=card, anchor="nw", tags="card")
        self.cards.append(card)
        image_id = card.create_image(0, 0, anchor="nw")
        if item.is_playable:
            x, y = width // 2, (height - 46) // 2
            card.create_oval(x - 21, y - 21, x + 21, y + 21, fill=STAGE, outline=MEDIA_MUTED)
            card.create_polygon(x - 5, y - 9, x - 5, y + 9, x + 10, y, fill=MEDIA_INK)
        else:
            placeholder = card.create_text(width // 2, (height - 46) // 2,
                                           text=item.path.suffix[1:].upper(), fill=MEDIA_MUTED, font=(FONT, 13))
            card.itemconfigure(placeholder, tags="placeholder")
        badge = "ВИДЕО" if item.category == "Видео" else "GIF" if item.is_playable else ""
        if badge:
            card.create_rectangle(9, 9, 73 if badge == "ВИДЕО" else 46, 33, fill=STAGE, width=0)
            card.create_text(17, 21, text=badge, fill=BG, font=(FONT, 9, "bold"), anchor="w")
        card.create_text(12, height - 35, text=self.fit_caption(item.tile_name, width - 24),
                         fill=MEDIA_INK, font=self.caption_font, anchor="w")
        card.create_text(12, height - 15, text=item.day, fill=MEDIA_MUTED, font=(FONT, 9), anchor="w")
        actions = tk.Frame(card, bg=STAGE)
        card.create_window(width - 9, 9, window=actions, anchor="ne")
        if item.is_photo:
            add = ttk.Button(actions, text="+ В комикс", style="Compact.TButton",
                             command=lambda: self.app.comics.choose_for_image(item))
            add.pack(side="left", padx=(0, 3))
            self.bind_wheel(add)
        more = ttk.Button(actions, text="⋯", style="Compact.TButton")
        more.configure(command=lambda: self.show_file_menu(
            item, card, more.winfo_rootx(), more.winfo_rooty() + more.winfo_height(),
        ))
        more.pack(side="left")
        self.bind_wheel(more)
        border = card.create_rectangle(1, 1, width - 2, height - 2, outline=OUTLINE, width=2)
        for event, color in (
            ("<Enter>", ACCENT), ("<Leave>", OUTLINE), ("<FocusIn>", ACCENT), ("<FocusOut>", OUTLINE),
        ):
            card.bind(event, lambda e, stroke=color: card.itemconfigure(
                border, outline=ACCENT if self.page.focus_get() == card else stroke,
            ))
        card.bind("<Button-1>", lambda _: self.open_tile(item))
        card.bind("<Button-3>", lambda event: self.show_file_menu(item, card, event.x_root, event.y_root))
        card.bind("<Delete>", lambda _: self.app.trash_media(item))
        card.bind("<Return>", lambda _: self.open_tile(item))
        for key, delta in (
            ("<Left>", -1), ("<Right>", 1), ("<Up>", -self.columns), ("<Down>", self.columns),
        ):
            card.bind(key, lambda _, offset=delta: self.focus_card(index + offset))
        card.bind("<Prior>", lambda _: self.change_page(-1, True))
        card.bind("<Next>", lambda _: self.change_page(1, True))
        self.bind_wheel(card)
        key = item.path, self.card_size
        if key in self.cache:
            self.cache.move_to_end(key)
            self.show_preview(card, image_id, self.cache[key])
        else:
            self.queued[self.pool.submit(cover_image, item, self.card_size)] = (key, card, image_id)

    def show_file_menu(self, item, card, x, y):
        card.focus_set()
        self.file_menu.entryconfigure(0, command=lambda: self.app.trash_media(item))
        try:
            self.file_menu.tk_popup(x, y)
        finally:
            self.file_menu.grab_release()
        return "break"

    def focus_card(self, index):
        if 0 <= index < len(self.cards):
            self.cards[index].focus_set()
            _, height = self.card_size
            top = CARD_GAP + index // self.columns * (height + CARD_GAP)
            view_top = self.canvas.canvasy(0)
            view_bottom = view_top + self.canvas.winfo_height()
            region_height = int(self.canvas.cget("scrollregion").split()[-1])
            if top < view_top:
                self.canvas.yview_moveto(max(0, top - CARD_GAP) / region_height)
            elif top + height > view_bottom:
                self.canvas.yview_moveto((top + height + CARD_GAP - self.canvas.winfo_height()) / region_height)
        return "break"

    def fit_caption(self, text, width):
        if self.caption_font.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if self.caption_font.measure(text[:middle] + "…") <= width:
                low = middle
            else:
                high = middle - 1
        return text[:low] + "…"

    def read_previews(self):
        for future in tuple(self.queued):
            if not future.done():
                continue
            key, card, image_id = self.queued.pop(future)
            if future.cancelled():
                continue
            image = future.result()
            self.cache[key] = image
            if len(self.cache) > max(96, self.page_size * 2):
                self.cache.popitem(last=False)
            self.show_preview(card, image_id, image)
        self.preview_timer = self.page.after(36, self.read_previews)

    def show_preview(self, card, image_id, image):
        if image is not None:
            card.preview = ImageTk.PhotoImage(image, master=self.page)
            card.itemconfigure(image_id, image=card.preview)
            card.delete("placeholder")

    def open_tile(self, item):
        self.sounds.play("open")
        if item.is_photo and item in self.photos:
            PictureViewer(self.page, self.photos, self.photos.index(item), False, self.pool, self.app.open_media,
                          self.sounds)
        else:
            self.app.open_media(item)

    def start_slideshow(self):
        if self.photos:
            self.sounds.play("open")
            PictureViewer(self.page, self.photos, 0, True, self.pool, self.app.open_media, self.sounds)

    def close(self):
        self.page.after_cancel(self.preview_timer)
        if self.resize_timer is not None:
            self.page.after_cancel(self.resize_timer)
        self.cancel_previews()
        self.pool.shutdown(wait=False, cancel_futures=True)
