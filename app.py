"""34archive desktop application."""

import asyncio
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk
from telethon import errors

import comics
import desktop_import
import desktop_shortcut
import duplicates
import media_library
import media_tools
from comics_view import ComicsView
import telegram_archive as telegram
from appearance import (
    ACCENT, BG, FOCUS, FONT, HEADER, INK, MEDIA_INK, MUTED, OUTLINE, SIDEBAR, STAGE, SURFACE,
    Navigation, Sounds, apply_theme, nav_icon, set_fullscreen, viewer_chrome,
)
from storage import (
    FILES_EXPORT_SUFFIX, INDEX, archive_lock, atomic_text, channel_folders, purge_files, put_in_trash, refresh_indexes,
    register_media, removed_media, restore_files, save_removed_media, trash_entries,
)

DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "34archive"
CONFIG = DATA / "settings.json"
APP_ICON = Path(__file__).resolve().parent / "assets" / "34archive.ico"
PLAYABLE = {
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpeg", ".mpg", ".wmv", ".3gp",
    ".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac", ".wma",
}


class Stopped(Exception):
    pass


def read_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def reveal(path):
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def human_size(size):
    if size >= 1073741824:
        return f"{size / 1073741824:.2f} ГиБ"
    if size >= 1048576:
        return f"{size / 1048576:.1f} МиБ"
    return f"{size / 1024:.1f} КиБ"


def explain(error):
    if isinstance(error, errors.FloodWaitError):
        return f"Telegram попросил подождать {error.seconds} с. После паузы запустите выгрузку снова."
    if isinstance(error, errors.ApiIdInvalidError):
        return "Telegram отклонил API ID или API Hash. Проверьте данные на my.telegram.org."
    if isinstance(error, errors.PhoneCodeExpiredError):
        return "Код Telegram истёк. Запустите вход ещё раз."
    if isinstance(error, (errors.ChannelPrivateError, errors.InviteHashExpiredError, errors.InviteHashInvalidError)):
        return "Аккаунт не может открыть этот канал. Проверьте ссылку и доступ в Telegram."
    return str(error) or type(error).__name__


class App:
    def __init__(self, window):
        self.window = window
        self.config = read_config()
        self.events = queue.Queue()
        self.cancelled = threading.Event()
        self.buttons = []
        self.busy = False
        self.closing = False
        self.result_root = None
        self.trash_root = None
        self.scan_after_task = False
        self.gallery_root = None
        self.gallery_dirty = True
        self.active_page = None
        self.browser_process = None
        self.player_window = None
        self.sounds = Sounds(self.config.get("sounds", True))
        self.last_folder = self.config.get("last_folder", "")
        self.groups = []
        self.rows = {}
        self.group_rows = {}
        self.marked = set()
        self.duplicates_moved = 0
        self.trash_rows = {}
        self.thumbnails = [None, None]

        self.directory = tk.StringVar(value=self.config.get("directory", str(Path.home() / "Telegram Archive")))
        self.export_path = tk.StringVar()
        self.channel = tk.StringVar(value=self.config.get("channel", ""))
        self.api_id = tk.StringVar(value=self.config.get("api_id", ""))
        self.api_hash = tk.StringVar(value=self.config.get("api_hash", ""))
        self.auto_scan = tk.BooleanVar(value=self.config.get("auto_scan", True))
        self.status = tk.StringVar(value="Готово")
        self.page_title = tk.StringVar()
        self.sound_label = tk.StringVar(value=self.sound_text())
        self.fullscreen_label = tk.StringVar()
        self.clock_label = tk.StringVar()
        self.search = tk.StringVar()
        self.search_timer = None
        self.summary = tk.StringVar(value="Запустите поиск в папке архива.")
        self.import_summary = tk.StringVar()
        self.trash_summary = tk.StringVar(value="Обновите список файлов в корзине.")
        self.build()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.after(65, self.poll)

    def button(self, parent, label, command, accent=False):
        button = ttk.Button(parent, text=label, command=command, style="Accent.TButton" if accent else "TButton")
        self.buttons.append(button)
        return button

    def build(self):
        self.window.title("34archive — архив Telegram")
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        self.window.geometry(f"{min(1390, screen_width - 55)}x{min(880, screen_height - 75)}")
        self.window.minsize(min(960, screen_width), min(620, screen_height))
        apply_theme(self.window)
        self.set_display_mode(self.config.get("fullscreen", True), remember=False)
        self.window.bind("<F11>", lambda _: self.toggle_fullscreen())
        self.window.bind("<Escape>", self.exit_fullscreen)
        self.window.bind("<Control-f>", self.focus_search)
        self.build_header()

        workspace = ttk.Frame(self.window)
        workspace.pack(side="top", fill="both", expand=True)
        workspace.columnconfigure(1, weight=1)
        workspace.rowconfigure(0, weight=1)

        sidebar = tk.Frame(workspace, bg=SIDEBAR, padx=16, pady=17)
        sidebar.grid(row=0, column=0, sticky="nsew")
        self.build_sidebar(sidebar)
        self.navigation = Navigation(sidebar, self.show_page)
        self.navigation.frame.pack(fill="x", pady=(6, 0))

        layout = ttk.Frame(workspace, padding=(25, 17, 25, 11))
        layout.grid(row=0, column=1, sticky="nsew")

        self.archive_toolbar = ttk.Frame(layout, style="Panel.TFrame", padding=(12, 7))
        directory = self.archive_toolbar
        ttk.Label(directory, text="Папка архива", style="Muted.Panel.TLabel").pack(side="left", padx=(0, 11))
        entry = ttk.Entry(directory, textvariable=self.directory)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _: self.refresh_archive_view())
        self.button(directory, "Сменить…", self.choose_folder).pack(side="left", padx=6)
        self.button(directory, "Открыть папку", self.open_root).pack(side="left")

        body = self.body = ttk.Frame(layout)
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self.pages = {}
        for key, label, method in (
            ("gallery", "Медиатека", self.gallery_tab),
            ("comics", "Комиксы", self.comics_tab),
            ("browser", "Браузер", self.browser_tab),
            ("import", "Импорт", self.import_tab),
            ("download", "Выгрузка", self.download_tab),
            ("duplicates", "Дубликаты", self.duplicates_tab),
            ("trash", "Корзина", self.trash_tab),
        ):
            self.navigation.add(key, label)
            page = ttk.Frame(body)
            page.grid(row=0, column=0, sticky="nsew")
            page.grid_remove()
            self.pages[key] = (page, label)
            method(page)

        footer = tk.Frame(self.window, bg=HEADER, padx=20, pady=7, highlightthickness=1,
                          highlightbackground=OUTLINE)
        footer.pack(fill="x")
        tk.Label(footer, textvariable=self.status, bg=HEADER, fg=MUTED, anchor="w", width=1).pack(
            side="left", fill="x", expand=True,
        )
        self.stop_button = ttk.Button(footer, text="Остановить", command=self.stop, state="disabled")
        self.progress = ttk.Progressbar(footer, mode="determinate", length=130, maximum=100)

        try:
            has_archive = next(channel_folders(self.root()), None) is not None
        except (OSError, ValueError):
            has_archive = False
        self.show_page("gallery" if has_archive else "import")
        self.tick_clock()

    def build_header(self):
        header = tk.Frame(self.window, bg=HEADER, padx=20, pady=11)
        header.pack(fill="x")
        with Image.open(APP_ICON) as icon:
            small_icon = ImageTk.PhotoImage(icon.ico.getimage((16, 16)), master=self.window)
            self.brand_icon = ImageTk.PhotoImage(icon.ico.getimage((32, 32)), master=self.window)
        self.window.iconphoto(True, self.brand_icon, small_icon)
        tk.Label(header, image=self.brand_icon, bg=HEADER, bd=0).pack(side="left", padx=(0, 10))
        tk.Label(header, text="34archive", bg=HEADER, fg=INK, font=(FONT, 20, "bold")).pack(side="left")
        tk.Frame(header, width=1, height=31, bg=OUTLINE).pack(side="left", padx=21)
        tk.Label(header, textvariable=self.page_title, bg=HEADER, fg=ACCENT, font=(FONT, 17),
                 anchor="w", width=1).pack(side="left", fill="x", expand=True)
        ttk.Button(header, textvariable=self.fullscreen_label, command=self.toggle_fullscreen).pack(side="right")
        tk.Label(header, textvariable=self.clock_label, bg=HEADER, fg=MUTED, font=(FONT, 11),
                 padx=15).pack(side="right")
        tk.Frame(self.window, bg=OUTLINE, height=1).pack(fill="x")

    def build_sidebar(self, parent):
        tk.Label(parent, text="Поиск по имени  ·  Ctrl+F", bg=SIDEBAR, fg=MUTED, anchor="w",
                 font=(FONT, 9)).pack(fill="x", pady=(0, 4))
        self.search_entry = ttk.Entry(parent, textvariable=self.search, width=17)
        self.search_entry.pack(fill="x")
        self.search_entry.bind("<Return>", self.run_search)
        self.search.trace_add("write", self.schedule_search)

        actions = tk.Frame(parent, bg=SIDEBAR)
        actions.pack(side="bottom", fill="x")
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            self.button(actions, "Ярлык на рабочем столе", self.create_desktop_shortcut).pack(fill="x", pady=(0, 6))
        self.button(actions, "Папка архива…", self.choose_folder).pack(fill="x", pady=(0, 6))
        controls = tk.Frame(actions, bg=SIDEBAR)
        controls.pack(fill="x")
        ttk.Button(controls, textvariable=self.sound_label, command=self.toggle_sound,
                   style="Compact.TButton").pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(controls, text="Выход", command=self.close, style="Compact.TButton").pack(side="right")

    def create_desktop_shortcut(self):
        self.start(
            "Обновление ярлыка…",
            lambda: desktop_shortcut.create(media_tools.browser_binary(), Path(sys.executable), APP_ICON, DATA),
            lambda _: self.status.set("Ярлык 34archive с новым значком готов на рабочем столе."),
        )

    def tick_clock(self):
        self.clock_label.set(datetime.now().strftime("%d.%m   %H:%M"))
        self.window.after(15000, self.tick_clock)

    def set_display_mode(self, enabled, remember=True):
        set_fullscreen(self.window, enabled)
        self.fullscreen_label.set("В окно  F11" if enabled else "На весь экран  F11")
        if remember:
            try:
                self.save_config()
            except OSError as error:
                self.status.set(explain(error))

    def toggle_fullscreen(self):
        self.set_display_mode(not self.window.archive_fullscreen)
        return "break"

    def exit_fullscreen(self, _=None):
        if self.window.archive_fullscreen:
            self.set_display_mode(False)
            return "break"

    def focus_search(self, _=None):
        self.show_page("gallery")
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def schedule_search(self, *_):
        if self.search_timer is not None:
            self.window.after_cancel(self.search_timer)
        self.search_timer = self.window.after(150, self.apply_search)

    def apply_search(self):
        self.search_timer = None
        self.gallery.find(self.search.get())

    def run_search(self, _=None):
        self.show_page("gallery")
        if self.search_timer is not None:
            self.window.after_cancel(self.search_timer)
        self.apply_search()
        return self.gallery.focus_card(0)

    def gallery_tab(self, page):
        self.gallery = media_library.Gallery(page, self)

    def comics_tab(self, page):
        self.comics = ComicsView(page, self)

    def browser_tab(self, page):
        self.browser_surface = tk.Frame(page, bg=BG, bd=0, highlightthickness=0)
        self.browser_surface.pack(fill="both", expand=True)
        self.browser_placeholder = ttk.Frame(self.browser_surface, style="Panel.TFrame", padding=22)
        self.browser_placeholder.pack(fill="x", pady=(4, 0))
        self.browser_message = tk.StringVar(value="Подключение браузера…")
        ttk.Label(self.browser_placeholder, textvariable=self.browser_message, style="Panel.TLabel").pack(
            anchor="w", pady=(0, 8)
        )
        self.button(self.browser_placeholder, "Запустить", self.open_browser, accent=True).pack(anchor="w")

    def open_browser(self):
        if self.closing or self.active_page != "browser":
            return
        if sys.platform != "win32":
            self.browser_message.set("Встроенный браузер доступен в сборке для Windows.")
            return
        if self.browser_process is not None and self.browser_process.poll() is None:
            return
        try:
            root = self.root()
            binary = media_tools.browser_binary()
            self.browser_surface.update_idletasks()
            parent = str(self.browser_surface.winfo_id())
            self.browser_placeholder.pack_forget()
            self.browser_process = subprocess.Popen([str(binary), "--archive", str(root), "--parent", parent])
        except (OSError, ValueError) as error:
            self.browser_message.set(explain(error))
            self.browser_placeholder.pack(fill="x", pady=(4, 0))
            return
        self.status.set("Браузер подключён к выбранному архиву")
        self.window.after(1200, self.watch_browser)

    def watch_browser(self):
        if self.browser_process.poll() is None:
            self.window.after(1200, self.watch_browser)
            return
        self.browser_process = None
        self.browser_message.set("Браузер закрыт. Его можно открыть снова.")
        self.browser_placeholder.pack(fill="x", pady=(4, 0))
        self.gallery_dirty = True
        if self.active_page == "gallery" and not self.closing:
            self.refresh_gallery()

    def show_page(self, key):
        previous = self.active_page
        if previous != key:
            if previous is not None:
                self.pages[previous][0].grid_remove()
                if previous == "browser":
                    self.gallery_dirty = True
                self.sounds.play("select")
            page, title = self.pages[key]
            page.grid()
            self.page_title.set(title)
            self.navigation.select(key)
            self.active_page = key
            if key in ("import", "download"):
                self.archive_toolbar.pack(fill="x", pady=(0, 13), before=self.body)
            else:
                self.archive_toolbar.pack_forget()
            if key == "browser":
                self.window.after_idle(self.open_browser)
        if key == "comics":
            self.comics.refresh()
        if key == "gallery":
            try:
                if self.gallery_dirty or self.gallery_root != self.root():
                    self.refresh_gallery()
            except (OSError, ValueError) as error:
                self.status.set(explain(error))

    def refresh_gallery(self):
        if self.busy:
            self.gallery_dirty = True
            return
        try:
            root = self.root()
        except (OSError, ValueError) as error:
            self.status.set(explain(error))
            return

        self.gallery_dirty = False
        self.gallery_root = root

        def run():
            return media_library.collect_media(root, self.check), bool(removed_media(root))

        def done(result):
            items, cleared = result
            self.gallery.set_media(items, cleared=cleared)
            self.status.set("Медиатека обновлена")

        self.start("Чтение медиатеки…", run, done)

    def trash_media(self, item):
        if self.busy:
            self.status.set("Дождитесь завершения текущей операции.")
            return "break"
        try:
            root = self.root()
            if root != self.gallery_root or not item.path.is_relative_to(root) or item not in self.gallery.items:
                raise ValueError("Папка архива изменилась. Обновите медиатеку.")
            candidate = duplicates.File.read(item.path)
        except (OSError, ValueError) as error:
            messagebox.showerror("Медиатека", explain(error), parent=self.window)
            return "break"
        if not messagebox.askyesno(
            "В корзину", f"Переместить «{item.name}» в корзину архива?", parent=self.window, default="no",
        ):
            return "break"

        def run():
            with archive_lock(root):
                self.check()
                if not candidate.unchanged() or not candidate.path.is_file():
                    raise ValueError("Файл изменился. Обновите медиатеку.")
                moved, failures = put_in_trash(root, (candidate.path,))
                failures.extend(refresh_indexes(root / path.parts[0] for path in moved))
                return root, moved, failures

        self.start("Перемещение в корзину…", run, self.trashed)
        return "break"

    def clear_library(self):
        if self.busy or not self.gallery.items:
            return
        try:
            root = self.root()
            if root != self.gallery_root:
                raise ValueError("Папка архива изменилась. Обновите медиатеку.")
        except (OSError, ValueError) as error:
            messagebox.showerror("Медиатека", explain(error), parent=self.window)
            return
        if not messagebox.askyesno(
            "Очистить медиатеку",
            "Убрать все файлы из медиатеки? Файлы останутся в папке архива. Их можно будет загрузить заново.",
            parent=self.window, default="no",
        ):
            return

        def run():
            with archive_lock(root):
                removed = removed_media(root)
                for path in duplicates.media_paths(root, include_removed=True):
                    self.check()
                    removed.add(path.relative_to(root).as_posix())
                self.check()
                save_removed_media(root, removed)

        def done(_):
            if root == self.gallery_root:
                self.gallery.set_media([], cleared=True)
                self.gallery.reset_filters()
            self.invalidate_duplicate_results(root)
            self.status.set("Медиатека очищена")

        self.start("Очистка медиатеки…", run, done)

    def add_archive_files(self):
        if self.busy:
            return
        try:
            root = self.root()
        except (OSError, ValueError) as error:
            messagebox.showerror("Медиатека", explain(error), parent=self.window)
            return
        selected = filedialog.askopenfilenames(
            parent=self.window, initialdir=str(root), title="Выберите файлы из папки архива",
        )
        if not selected:
            return
        requested = set(map(Path, selected))

        def run():
            with archive_lock(root):
                available = []
                for path in duplicates.media_paths(root, include_removed=True):
                    self.check()
                    if path in requested:
                        available.append(path)
                        if len(available) == len(requested):
                            break
                if len(available) != len(requested):
                    raise ValueError("Выберите изображения, GIF или видео из папок канала в текущем архиве.")
                self.check()
                with register_media(root) as register:
                    register(available)
                return len(available)

        def done(count):
            self.gallery_dirty = True
            self.status.set(f"Файлов добавлено в медиатеку · {count}")

        self.start("Добавление файлов в медиатеку…", run, done)

    def open_media(self, item):
        try:
            path = item.path
            if path.resolve() != path or not path.is_file():
                raise FileNotFoundError("Файл больше не находится в архиве.")
            if item.is_playable:
                self.play_media(item)
            else:
                supported = path.suffix.lower() in PLAYABLE | duplicates.STILL_EXTENSIONS
                reveal(path if supported else path.parent)
        except (OSError, ValueError) as error:
            messagebox.showerror("Медиатека", explain(error), parent=self.window)

    def play_media(self, item):
        if sys.platform != "win32":
            raise OSError("Встроенный плеер доступен в сборке для Windows.")
        binary = media_tools.browser_binary()
        if self.player_window is not None:
            self.player_window.destroy()
        player = self.player_window = tk.Toplevel(self.window, bg=BG)
        player.title(f"{item.name} — 34archive")
        player.geometry("980x670")
        player.minsize(620, 420)
        viewer_chrome(player, self.window, player.destroy, tk.StringVar(master=player, value=item.name))
        surface = tk.Frame(player, bg=STAGE, bd=0, highlightthickness=0)
        surface.pack(fill="both", expand=True)
        surface.update_idletasks()
        args = [str(binary), "--player", str(item.path), "--parent", str(surface.winfo_id())]
        ffmpeg = media_tools.ffmpeg_path()
        if ffmpeg:
            args.extend(("--ffmpeg", ffmpeg))
        try:
            process = subprocess.Popen(args)
        except OSError:
            player.destroy()
            raise

        def closed(event):
            if event.widget == player:
                # The child exits when DockedWindow notices that its host was closed.
                self.player_window = None

        def watch():
            if process.poll() is None:
                player.after(500, watch)
            elif process.returncode:
                ttk.Label(surface, text="Плеер не запустился. Проверьте установку Microsoft Edge WebView2.",
                          wraplength=470).pack(pady=20)

        player.bind("<Destroy>", closed)
        player.after(500, watch)

    def sound_text(self):
        return "Звук " + ("вкл" if self.sounds.enabled else "выкл")

    def toggle_sound(self):
        self.sounds.enabled = not self.sounds.enabled
        self.sound_label.set(self.sound_text())
        self.sounds.play("select")
        try:
            self.save_config()
        except OSError as error:
            messagebox.showerror("Настройки", explain(error), parent=self.window)

    def import_tab(self, page):
        panel = ttk.Frame(page, style="Panel.TFrame", padding=(22, 21))
        panel.pack(fill="x", pady=(0, 14))
        panel.columnconfigure(0, weight=1)
        title = tk.Frame(panel, bg=SURFACE)
        title.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        mark = tk.Canvas(title, width=50, height=50, bg=SURFACE, highlightthickness=0, bd=0)
        mark.pack(side="left", padx=(0, 13))
        mark.create_rectangle(1, 1, 48, 48, fill=SIDEBAR, outline=OUTLINE)
        nav_icon(mark, "import", ACCENT, 16, 16)
        headings = tk.Frame(title, bg=SURFACE)
        headings.pack(side="left", anchor="w")
        ttk.Label(headings, text="Импорт из Telegram Desktop", style="PanelTitle.TLabel").pack(anchor="w")

        ttk.Label(
            panel,
            text="Откройте канал в Telegram Desktop → Экспорт истории чата → JSON. Затем выберите result.json.",
            style="Muted.Panel.TLabel", wraplength=760, justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 17))
        ttk.Label(panel, text="Файл экспорта", style="Panel.TLabel").grid(
            row=2, column=0, sticky="w", pady=(0, 6)
        )
        ttk.Entry(panel, textvariable=self.export_path).grid(row=3, column=0, sticky="ew", padx=(0, 8))
        self.button(panel, "Обзор…", self.choose_export).grid(row=3, column=1, sticky="e")
        controls = tk.Frame(panel, bg=SURFACE)
        controls.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.button(controls, "Импортировать", self.import_export, accent=True).pack(side="left")
        self.button(controls, "Открыть публикации", self.open_publications).pack(side="left", padx=8)

        recovery = ttk.Frame(page, style="Panel.TFrame", padding=(22, 16))
        recovery.pack(fill="x", pady=(0, 12))
        recovery.columnconfigure(0, weight=1)
        ttk.Label(recovery, text="Медиа из папки экспорта", style="Panel.TLabel",
                  font=(FONT, 12, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(
            recovery, text="Если JSON не читается, можно сохранить файлы без подписей.",
            style="Muted.Panel.TLabel", wraplength=440, justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.button(recovery, "Только файлы", self.import_files).grid(
            row=0, column=1, rowspan=2, sticky="e", padx=(10, 0)
        )

        feedback = ttk.Frame(page, style="Panel.TFrame", padding=(17, 10))
        feedback.pack(fill="x")
        self.import_feedback_label = ttk.Label(
            feedback, textvariable=self.import_summary, style="Muted.Panel.TLabel",
            wraplength=730, justify="left",
        )
        self.import_feedback_label.pack(anchor="w")
        self.import_feedback_label.pack_forget()
        ttk.Checkbutton(
            page, text="Искать дубликаты после импорта", variable=self.auto_scan
        ).pack(anchor="w", pady=(7, 0))
        self.import_status_card = feedback
        feedback.pack_forget()

    def download_tab(self, page):
        panel = ttk.Frame(page, style="Panel.TFrame", padding=(20, 15))
        panel.pack(fill="x", pady=(0, 12))
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="Канал Telegram", style="PanelTitle.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10),
        )
        for row, label, variable in (
            (1, "Канал", self.channel), (3, "API ID", self.api_id), (4, "API Hash", self.api_hash),
        ):
            ttk.Label(panel, text=label, style="Panel.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 16), pady=4,
            )
            ttk.Entry(panel, textvariable=variable, show="•" if row == 4 else "").grid(
                row=row, column=1, sticky="ew", pady=4,
            )
        self.button(panel, "Мои каналы…", self.list_channels).grid(row=1, column=2, sticky="ew", padx=(8, 0))
        ttk.Label(panel, text="@имя, ссылка t.me или ID", style="Muted.Panel.TLabel").grid(
            row=2, column=1, sticky="w", pady=(0, 8),
        )
        self.button(panel, "Получить API ID и Hash", lambda: webbrowser.open("https://my.telegram.org/apps")).grid(
            row=3, column=2, rowspan=2, sticky="ew", padx=(8, 0),
        )
        controls = tk.Frame(panel, bg=SURFACE)
        controls.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(11, 0))
        self.button(controls, "Скачать / обновить", self.download, accent=True).pack(side="left")
        self.button(controls, "Публикации", self.open_publications).pack(side="left", padx=8)
        ttk.Checkbutton(
            panel, text="Искать дубликаты после выгрузки", variable=self.auto_scan,
        ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))

        log_panel = ttk.Frame(page, style="Panel.TFrame", padding=(12, 8))
        log_panel.pack(fill="both", expand=True)
        ttk.Label(log_panel, text="Журнал", style="Muted.Panel.TLabel").pack(anchor="w", pady=(0, 7))
        scrollbar = ttk.Scrollbar(log_panel, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.log = tk.Text(log_panel, state="disabled", height=6, wrap="word", bg=SIDEBAR,
                           fg=INK, relief="flat", padx=10, pady=9, yscrollcommand=scrollbar.set)
        self.log.pack(fill="both", expand=True, side="left")
        scrollbar.configure(command=self.log.yview)
        self.log_event("После первого входа текущий сеанс Telegram сохраняется на этом компьютере.")

    def duplicates_tab(self, page):
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 8))
        self.button(controls, "Найти дубликаты", self.scan, accent=True).pack(side="left")
        self.button(controls, "Отметить / снять", self.toggle_marks).pack(side="left", padx=6)
        self.button(controls, "Отметить точные", self.mark_exact).pack(side="left")
        self.button(controls, "В корзину", self.send_to_trash).pack(side="right")
        ttk.Label(page, textvariable=self.summary, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

        split = ttk.Panedwindow(page, orient="horizontal")
        split.pack(fill="both", expand=True)
        left = ttk.Frame(split)
        right = ttk.Frame(split, style="Panel.TFrame", padding=(14, 10))
        split.add(left, weight=3)
        split.add(right, weight=2)

        self.tree = ttk.Treeview(left, columns=("mark", "size"))
        self.tree.heading("#0", text="Группы и файлы")
        self.tree.heading("mark", text="Выбор")
        self.tree.heading("size", text="Размер")
        self.tree.column("#0", width=265, minwidth=130)
        self.tree.column("mark", width=65, stretch=False, anchor="center")
        self.tree.column("size", width=80, stretch=False, anchor="e")
        scrollbar = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.preview_selection)
        self.tree.bind("<space>", self.toggle_marks)
        self.tree.bind("<Double-1>", self.double_click)
        self.preview_labels = []
        self.preview_names = []
        for label in ("Для сравнения", "Выбранный файл"):
            ttk.Label(right, text=label, style="Panel.TLabel").pack(anchor="w", pady=(4, 1))
            caption = ttk.Label(right, text="—", style="Muted.Panel.TLabel", wraplength=310)
            caption.pack(anchor="w")
            picture = ttk.Label(right, text="", anchor="center", background=STAGE, foreground=MEDIA_INK)
            picture.pack(fill="both", expand=True)
            self.preview_labels.append(picture)
            self.preview_names.append(caption)

    def trash_tab(self, page):
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 8))
        self.button(controls, "Обновить", self.load_trash).pack(side="left")
        self.button(controls, "Восстановить выбранное", self.restore, accent=True).pack(side="left", padx=6)
        self.button(controls, "Удалить навсегда…", self.purge).pack(side="right")
        summary = ttk.Frame(page)
        summary.pack(fill="x", pady=(0, 8))
        ttk.Label(summary, textvariable=self.trash_summary, style="Muted.TLabel").pack(side="left")
        self.button(summary, "Очистить корзину…", self.empty_trash).pack(side="right")
        self.trash_tree = ttk.Treeview(page, columns=("path",), show="headings", selectmode="extended")
        self.trash_tree.heading("path", text="Исходный путь файла")
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=self.trash_tree.yview)
        self.trash_tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.trash_tree.pack(side="left", fill="both", expand=True)

    def root(self):
        value = self.directory.get().strip()
        if not value:
            raise ValueError("Выберите папку архива.")
        return Path(value).expanduser().resolve()

    def save_config(self):
        DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_text(CONFIG, json.dumps({
            "directory": self.directory.get(), "channel": self.channel.get(),
            "api_id": self.api_id.get(), "api_hash": self.api_hash.get(), "last_folder": self.last_folder,
            "auto_scan": self.auto_scan.get(), "sounds": self.sounds.enabled,
            "fullscreen": self.window.archive_fullscreen,
        }, ensure_ascii=False, indent=2))
        if os.name != "nt":
            CONFIG.chmod(0o600)

    def choose_folder(self):
        path = filedialog.askdirectory(parent=self.window, title="Папка архива Telegram")
        if path:
            self.directory.set(path)
            self.refresh_archive_view()
            try:
                self.save_config()
            except OSError as error:
                messagebox.showerror("Папка архива", explain(error), parent=self.window)

    def refresh_archive_view(self):
        if self.active_page == "gallery":
            self.refresh_gallery()
        elif self.active_page == "comics":
            self.comics.refresh()

    def open_root(self):
        try:
            directory = self.root()
            if not directory.is_dir():
                raise ValueError("Эта папка ещё не создана. Сначала скачайте канал или выберите существующую папку.")
            reveal(directory)
        except (OSError, ValueError) as error:
            messagebox.showerror("Папка архива", explain(error), parent=self.window)

    def open_publications(self):
        try:
            folder = Path(self.last_folder)
            index = folder / INDEX
            if folder.parent == self.root() and folder.name.endswith(FILES_EXPORT_SUFFIX):
                raise ValueError("Для списка публикаций нужен читаемый result.json. Вложения доступны в медиатеке.")
            if not index.is_file() or folder.parent != self.root():
                raise ValueError("Сначала импортируйте архив или скачайте канал в выбранную папку.")
            reveal(index)
        except (OSError, ValueError) as error:
            messagebox.showerror("Публикации", explain(error), parent=self.window)

    def log_event(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def check(self):
        if self.cancelled.is_set():
            raise Stopped()

    def report(self, text, received=0, total=0):
        self.events.put(("progress", (text, received, total)))

    def ask(self, title, text, secret=False):
        reply = queue.Queue()
        self.events.put(("ask", (title, text, secret, reply)))
        while True:
            self.check()
            try:
                answer = reply.get(timeout=0.2)
                if answer is None:
                    raise Stopped()
                return answer
            except queue.Empty:
                continue

    def start(self, text, run, done, on_error=None):
        if self.busy:
            return
        self.busy = True
        self.cancelled.clear()
        self.status.set(text)
        for button in self.buttons:
            button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        self.stop_button.pack(side="right")
        self.progress.pack(side="right", padx=(12, 8))

        def worker():
            try:
                result = run()
            except Stopped:
                self.events.put(("stopped", None))
            except Exception as error:
                self.events.put(("error", (explain(error), on_error)))
            else:
                self.events.put(("result", (done, result)))
            finally:
                self.events.put(("finish", None))

        threading.Thread(target=worker, daemon=True).start()

    def stop(self):
        self.cancelled.set()
        self.status.set("Остановка…")
        self.stop_button.state(["disabled"])

    def close(self):
        if self.busy:
            self.closing = True
            self.stop()
        else:
            self.destroy()

    def destroy(self):
        self.gallery.close()
        self.window.destroy()

    def poll(self):
        try:
            for _ in range(80):
                kind, value = self.events.get_nowait()
                if kind == "progress" and not self.cancelled.is_set():
                    text, received, total = value
                    self.status.set(text)
                    self.progress["value"] = received * 100 / total if total else 0
                elif kind == "ask":
                    title, text, secret, reply = value
                    reply.put(None if self.cancelled.is_set() else simpledialog.askstring(
                        title, text, show="•" if secret else "", parent=self.window
                    ))
                elif kind == "error":
                    self.status.set("Операция прервана")
                    if not self.closing:
                        message, handler = value
                        self.log_event(message)
                        if handler is None:
                            messagebox.showerror("34archive", message, parent=self.window)
                        else:
                            handler(message, error=True)
                elif kind == "stopped":
                    self.status.set("Операция остановлена")
                    self.log_event("Операция остановлена. Сохранённые файлы остались в архиве.")
                elif kind == "result" and not self.closing:
                    callback, result = value
                    try:
                        callback(result)
                    except (OSError, ValueError) as error:
                        messagebox.showerror("34archive", explain(error), parent=self.window)
                elif kind == "finish":
                    self.busy = False
                    if self.closing:
                        self.destroy()
                        return
                    for button in self.buttons:
                        button.state(["!disabled"])
                    self.stop_button.state(["disabled"])
                    self.progress["value"] = 0
                    self.stop_button.pack_forget()
                    self.progress.pack_forget()
                    if self.scan_after_task:
                        self.scan_after_task = False
                        self.window.after_idle(self.scan_automatically)
                    elif self.active_page == "gallery" and self.gallery_dirty:
                        self.window.after_idle(self.refresh_gallery)
        except queue.Empty:
            pass
        self.window.after(65, self.poll)

    def credentials(self):
        api_id, api_hash = self.api_id.get().strip(), self.api_hash.get().strip()
        if not api_id.isascii() or not api_id.isdecimal() or not 0 < int(api_id) < 2**31:
            raise ValueError("Укажите числовой API ID с my.telegram.org/apps.")
        if not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            raise ValueError("Укажите API Hash с my.telegram.org/apps.")
        self.save_config()
        return int(api_id), api_hash

    def list_channels(self):
        try:
            credentials = self.credentials()
        except (OSError, ValueError) as error:
            messagebox.showerror("Вход в Telegram", explain(error), parent=self.window)
            return

        async def run():
            async with telegram.connection(DATA.resolve(), *credentials, self.ask, self.check) as client:
                return await telegram.channels(client, self.check)

        self.start("Подключение к Telegram…", lambda: asyncio.run(run()), self.channel_picker)

    def channel_picker(self, channels):
        self.status.set(f"Доступные каналы · {len(channels)}")
        if not channels:
            messagebox.showinfo("Мои каналы", "В аккаунте не найдено каналов.", parent=self.window)
            return
        popup = tk.Toplevel(self.window)
        popup.title("Мои каналы Telegram")
        popup.geometry("480x370")
        popup.transient(self.window)
        popup.grab_set()
        box = ttk.Frame(popup, padding=12)
        box.pack(fill="both", expand=True)
        names = tk.Listbox(
            box, exportselection=False, bg=SURFACE, fg=INK, selectbackground=FOCUS, selectforeground=INK,
        )
        scrollbar = ttk.Scrollbar(box, orient="vertical", command=names.yview)
        names.configure(yscrollcommand=scrollbar.set)
        for channel_id, title, username in channels:
            names.insert("end", f"{title} · @{username}" if username else f"{title} · {channel_id}")
        names.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)

        def pick(_=None):
            selected = names.curselection()
            if selected:
                channel_id, _, username = channels[selected[0]]
                self.channel.set(f"@{username}" if username else str(channel_id))
                popup.destroy()

        ttk.Button(box, text="Выбрать", command=pick).grid(row=1, column=0, sticky="e", pady=(8, 0))
        names.selection_set(0)
        names.focus_set()
        names.bind("<Double-1>", pick)
        names.bind("<Return>", pick)
        popup.bind("<Escape>", lambda _: popup.destroy())

    def choose_export(self):
        path = filedialog.askopenfilename(
            parent=self.window, title="Выберите result.json",
            filetypes=[("Файл экспорта Telegram", "*.json")],
        )
        if path:
            self.export_path.set(path)

    def import_export(self):
        try:
            root = self.root()
            source = Path(self.export_path.get().strip()).expanduser()
            if not source.is_file() or source.suffix.lower() != ".json":
                raise ValueError("Выберите result.json в папке экспорта Telegram Desktop.")
        except (OSError, ValueError) as error:
            self.import_feedback(explain(error), error=True)
            return

        def run():
            with archive_lock(root):
                return desktop_import.import_channel(source, root, self.report, self.check)

        self.import_feedback("")
        self.start("Чтение экспорта Telegram Desktop…", run, self.imported, self.import_feedback)

    def import_files(self):
        try:
            root = self.root()
            chosen = self.export_path.get().strip()
            source = Path(chosen).expanduser() if chosen else None
            if source and (source.is_file() or source.suffix.lower() == ".json"):
                source = source.parent
            if source is None or not source.is_dir():
                directory = filedialog.askdirectory(parent=self.window, title="Папка экспорта Telegram Desktop")
                if not directory:
                    return
                source = Path(directory)
        except (OSError, ValueError) as error:
            self.import_feedback(explain(error), error=True)
            return

        def run():
            with archive_lock(root):
                return desktop_import.import_export_files(source, root, self.report, self.check)

        self.import_feedback("")
        self.start("Поиск скачанных вложений…", run, self.imported_files, self.import_feedback)

    def import_feedback(self, message, error=False):
        self.import_summary.set(message)
        self.import_feedback_label.configure(style="Attention.Panel.TLabel" if error else "Muted.Panel.TLabel")
        if message:
            self.import_status_card.pack(fill="x", pady=(8, 0))
            self.import_feedback_label.pack(anchor="w")
        else:
            self.import_status_card.pack_forget()

    def imported_files(self, result):
        folder, count, copied = result
        summary = f"Файлов найдено · {count}     Скопировано · {copied}\nОткройте альбом «Файлы экспорта» в медиатеке."
        self.import_feedback(summary)
        self.archive_ready(folder, summary)

    def imported(self, result):
        folder, posts, files, skipped = result
        summary = f"Публикаций обработано · {posts}   Файлов скопировано · {files}"
        if skipped:
            summary += f"\nПостов с пропущенными вложениями · {skipped}. Причины указаны в списке публикаций."
        self.import_feedback(summary)
        self.archive_ready(folder, summary)

    def download(self):
        try:
            root = self.root()
            name = self.channel.get().strip()
            telegram.parse_channel(name)
            credentials = self.credentials()
        except (OSError, ValueError) as error:
            messagebox.showerror("Выгрузка", explain(error), parent=self.window)
            return

        async def run():
            async with telegram.connection(DATA.resolve(), *credentials, self.ask, self.check) as client:
                self.report("Чтение истории канала…")
                channel = await telegram.resolve_channel(client, name)
                with archive_lock(root):
                    return await telegram.download(client, channel, root, self.report, self.check)

        self.start("Подключение к Telegram…", lambda: asyncio.run(run()), self.downloaded)

    def downloaded(self, result):
        folder, posts, files, failures = result
        summary = f"Новых публикаций · {posts}   Файлов обработано · {files}   Постов с ошибками · {failures}"
        self.archive_ready(folder, summary)
        if failures:
            self.log_event("Ошибки указаны в списке публикаций. Повторная выгрузка попробует скачать эти вложения снова.")

    def archive_ready(self, folder, summary):
        self.last_folder = str(folder)
        self.save_config()
        self.status.set(summary)
        self.log_event(summary)
        self.log_event(str(folder))
        self.gallery_dirty = True
        self.sounds.play("done")
        self.scan_after_task = self.auto_scan.get() and self.root() == folder.parent

    def scan_automatically(self):
        if not self.closing:
            self.scan(automatic=True)

    def scan(self, automatic=False):
        try:
            root = self.root()
            if not root.is_dir():
                raise ValueError("Сначала выберите папку со скачанным архивом.")
        except (OSError, ValueError) as error:
            messagebox.showerror("Дубликаты", explain(error), parent=self.window)
            return

        def run():
            with archive_lock(root):
                groups, errors_found = duplicates.scan(root, self.report, self.check)
                groups, moved, failures = duplicates.move_duplicates_to_trash(root, groups, self.report, self.check)
                entries = trash_entries(root) if moved else None
                return (root, groups, errors_found + failures, len(moved)), entries

        def done(result):
            scan, entries = result
            self.scanned(scan)
            if entries is not None:
                self.gallery_dirty = True
                self.display_trash((root, entries))
                if self.active_page == "comics" and self.comics.root == root:
                    self.comics.refresh()
            if automatic and self.groups:
                self.show_page("duplicates")

        self.start("Поиск файлов архива…", run, done)

    def scanned(self, result):
        self.result_root, self.groups, errors_found, self.duplicates_moved = result
        self.marked.clear()
        self.rows.clear()
        self.group_rows.clear()
        self.tree.delete(*self.tree.get_children())
        for index, group in enumerate(self.groups):
            title = "Точные копии" if group.exact else "Похожие изображения"
            row = self.tree.insert("", "end", text=f"{title} · {len(group.files)}", open=index == 0)
            self.group_rows[row] = group
            for file in group.files:
                child = self.tree.insert(row, "end", text=file.path.name, values=("", human_size(file.size)))
                self.rows[child] = (group, file)
        if self.rows:
            first = self.tree.get_children(self.tree.get_children()[0])[1]
            self.tree.selection_set(first)
            self.tree.focus(first)
        else:
            self.show_preview(0, None)
            self.show_preview(1, None)
        self.status.set(f"Перемещено в корзину · {self.duplicates_moved}" if self.duplicates_moved else "Поиск завершён")
        self.update_summary()
        if errors_found:
            self.log_event(f"При поиске пропущено файлов · {len(errors_found)}")
            for entry in errors_found[:12]:
                self.log_event(entry)

    def update_summary(self):
        exact = sum(group.exact for group in self.groups)
        self.summary.set(
            f"Автоматически в корзине · {self.duplicates_moved}    Осталось точных групп · {exact}    "
            f"Осталось похожих групп · {len(self.groups) - exact}    "
            f"Отмечено файлов · {len(self.marked)}"
        )

    def show_preview(self, slot, file):
        picture = self.preview_labels[slot]
        caption = self.preview_names[slot]
        self.thumbnails[slot] = None
        if file is None:
            picture.configure(image="", text="")
            caption.configure(text="—")
            return
        caption.configure(text=f"{file.path.name} · {human_size(file.size)}")
        try:
            if not file.unchanged():
                raise OSError()
            with Image.open(file.path) as original:
                original.draft("RGB", (320, 142))
                original.thumbnail((310, 143), Image.Resampling.LANCZOS)
                thumbnail = ImageOps.exif_transpose(original).convert("RGBA")
                self.thumbnails[slot] = ImageTk.PhotoImage(thumbnail, master=self.window)
        except (OSError, ValueError, Image.DecompressionBombError):
            picture.configure(image="", text="Предпросмотр недоступен")
        else:
            picture.configure(image=self.thumbnails[slot], text="")

    def preview_selection(self, _=None):
        row = self.tree.focus()
        if row in self.rows:
            group, selected = self.rows[row]
            peer = next(file for file in group.files if file != selected)
            self.show_preview(0, peer)
            self.show_preview(1, selected)
        elif row in self.group_rows:
            first, second, *_ = self.group_rows[row].files
            self.show_preview(0, first)
            self.show_preview(1, second)

    def double_click(self, event):
        row = self.tree.identify_row(event.y)
        if row in self.rows:
            self.toggle_marks()
            return "break"
        return None

    def toggle_marks(self, _=None):
        if self.busy:
            return "break"
        selected = {self.rows[row][1].path for row in self.tree.selection() if row in self.rows}
        self.marked.symmetric_difference_update(selected)
        self.show_marks()
        return "break"

    def mark_exact(self):
        self.marked = {file.path for group in self.groups if group.exact for file in group.files[1:]}
        self.show_marks()

    def show_marks(self):
        for row, (_, file) in self.rows.items():
            self.tree.set(row, "mark", "✓" if file.path in self.marked else "")
        self.update_summary()

    def send_to_trash(self):
        if not self.marked:
            messagebox.showinfo("Дубликаты", "Выберите файлы и нажмите «Отметить / снять».", parent=self.window)
            return
        try:
            root = self.root()
            if root != self.result_root:
                raise ValueError("Папка архива изменилась. Запустите поиск ещё раз.")
            selected = set(self.marked)
            affected = [group for group in self.groups if any(file.path in selected for file in group.files)]
            if any(all(file.path in selected for file in group.files) for group in affected):
                raise ValueError("Оставьте хотя бы один файл в каждой группе.")
        except (OSError, ValueError) as error:
            messagebox.showerror("Дубликаты", explain(error), parent=self.window)
            return
        if not messagebox.askyesno("В корзину", f"Переместить отмеченные файлы в корзину архива · {len(selected)}?",
                                   parent=self.window):
            return

        def run():
            with archive_lock(root):
                self.check()
                if any(not file.unchanged() for group in affected for file in group.files):
                    raise ValueError("Файлы изменились после поиска. Запустите поиск ещё раз.")
                replacements = {}
                for group in affected:
                    if group.exact:
                        keep = next(file.path for file in group.files if file.path not in selected)
                        for file in group.files:
                            if file.path in selected:
                                replacements[file.path.relative_to(root).as_posix()] = keep.relative_to(root).as_posix()
                comics.relink(root, replacements)
                moved, failures = put_in_trash(root, sorted(selected))
                failures.extend(refresh_indexes(root / path.parts[0] for path in moved))
                return root, moved, failures

        self.start("Перемещение в корзину…", run, self.trashed)

    def trashed(self, result):
        root, moved, failures = result
        if moved:
            if self.gallery_root == root:
                self.gallery.remove_paths({root / path for path in moved})
            if self.active_page == "comics" and self.comics.root == root:
                self.comics.refresh()
            self.invalidate_duplicate_results(root)
        self.status.set(f"В корзину перемещено файлов · {len(moved)}" if moved else "Файлы не удалось переместить")
        self.display_trash((root, trash_entries(root)))
        self.show_failures(failures)

    def invalidate_duplicate_results(self, root):
        if self.result_root == root:
            self.scanned((root, [], [], 0))
            self.summary.set("Запустите поиск ещё раз, чтобы обновить результаты.")

    def load_trash(self):
        try:
            root = self.root()
            self.display_trash((root, trash_entries(root)))
        except (OSError, ValueError) as error:
            messagebox.showerror("Корзина", explain(error), parent=self.window)

    def display_trash(self, result):
        self.trash_root, entries = result
        self.trash_tree.delete(*self.trash_tree.get_children())
        self.trash_rows.clear()
        for entry, relative in entries:
            row = self.trash_tree.insert("", "end", values=(str(relative),))
            self.trash_rows[row] = (entry, relative)
        self.trash_summary.set(f"Файлов в корзине · {len(entries)}")

    def restore(self):
        self.change_trash(permanent=False)

    def purge(self):
        self.change_trash(permanent=True)

    def empty_trash(self):
        self.change_trash(permanent=True, all_items=True)

    def change_trash(self, permanent, *, all_items=False):
        if self.busy:
            return
        selected = None if all_items else [self.trash_rows[row] for row in self.trash_tree.selection()]
        if not all_items and not selected:
            return

        try:
            root = self.root()
            if not all_items and root != self.trash_root:
                raise ValueError("Папка архива изменилась. Обновите список корзины.")
        except (OSError, ValueError) as error:
            messagebox.showerror("Корзина", explain(error), parent=self.window)
            return

        if permanent:
            title = "Очистить корзину" if all_items else "Удалить навсегда"
            prompt = (
                f"Удалить с диска все файлы из корзины этого архива?\n{root}"
                if all_items else f"Удалить с диска {len(selected)} выбранных файлов из корзины?"
            )
            if not messagebox.askyesno(title, prompt, parent=self.window, default="no"):
                return

        def run():
            with archive_lock(root):
                self.check()
                if permanent:
                    changed, failures = purge_files(root, selected)
                else:
                    changed, failures = restore_files(root, selected)
                    failures.extend(refresh_indexes(root / path.parts[0] for path in changed))
                return (root, trash_entries(root)), changed, failures

        def done(result):
            remaining, changed, failures = result
            if not permanent and changed:
                self.gallery_dirty = True
                if self.active_page == "comics" and self.comics.root == root:
                    self.comics.refresh()
            self.display_trash(remaining)
            verb = "Удалено" if permanent else "Восстановлено"
            self.status.set(f"{verb} файлов · {len(changed)}")
            self.show_failures(failures)

        self.start("Обновление корзины…", run, done)

    def show_failures(self, failures):
        if failures:
            self.log_event("\n".join(failures))
            messagebox.showwarning("34archive", "\n".join(failures[:5]), parent=self.window)


def main():
    window = tk.Tk()
    application = App(window)
    if "--smoke-test" in sys.argv:
        window.update()
        for key in ("comics", "import", "download", "duplicates", "trash"):
            application.show_page(key)
            window.update()
            if not application.pages[key][0].winfo_ismapped():
                raise RuntimeError(f"Не удалось показать раздел {key}.")
        application.destroy()
    else:
        window.mainloop()


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        try:
            main()
        except Exception:
            if sys.stderr is not None:
                import traceback

                traceback.print_exc()
            sys.exit(1)
    else:
        main()
