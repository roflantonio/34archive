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
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk
from telethon import errors

import comics
import desktop_import
import duplicates
import media_library
import media_tools
from comics_view import ComicsView
import telegram_archive as telegram
from appearance import (
    ACCENT, BG, FONT, INK, MUTED, SIDEBAR, SURFACE, Navigation, Sounds, apply_theme, nav_icon, pill,
)
from storage import (
    FILES_EXPORT_SUFFIX, INDEX, archive_lock, atomic_text, channel_folders, purge_files, put_in_trash, refresh_indexes,
    restore_files, trash_entries,
)

DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "34archive"
CONFIG = DATA / "settings.json"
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
        self.window.geometry("1230x790")
        self.window.minsize(1000, 650)
        apply_theme(self.window)

        self.navigation = Navigation(self.window, self.show_page)
        self.navigation.frame.pack(side="left", fill="y")
        sound_toggle = tk.Button(
            self.navigation.frame, textvariable=self.sound_label, command=self.toggle_sound,
            bg=SIDEBAR, fg=MUTED, activebackground=SURFACE, activeforeground=INK,
            anchor="w", padx=11, pady=7, bd=0, relief="flat", cursor="hand2",
            highlightthickness=1, highlightbackground=SIDEBAR,
        )
        sound_toggle.pack(side="bottom", fill="x", padx=13, pady=15)

        layout = ttk.Frame(self.window, padding=(25, 19))
        layout.pack(side="left", fill="both", expand=True)

        ttk.Label(layout, textvariable=self.page_title, font=(FONT, 26, "bold")).pack(
            anchor="w", pady=(0, 12)
        )
        self.archive_toolbar = ttk.Frame(layout, style="Panel.TFrame", padding=(12, 7))
        directory = self.archive_toolbar
        directory.pack(fill="x", pady=(0, 14))
        ttk.Label(directory, text="Папка архива", style="Muted.Panel.TLabel").pack(side="left", padx=(0, 11))
        entry = ttk.Entry(directory, textvariable=self.directory)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _: self.refresh_archive_view())
        self.button(directory, "Сменить…", self.choose_folder).pack(side="left", padx=6)
        self.button(directory, "Открыть папку", self.open_root).pack(side="left")

        body = ttk.Frame(layout)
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

        footer = ttk.Frame(layout)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel", wraplength=550).pack(side="left")
        self.stop_button = ttk.Button(footer, text="Остановить", command=self.stop, state="disabled")
        self.progress = ttk.Progressbar(footer, mode="determinate", length=110, maximum=100)

        try:
            has_archive = next(channel_folders(self.root()), None) is not None
        except (OSError, ValueError):
            has_archive = False
        self.show_page("import")
        if has_archive:
            self.window.after_idle(self.show_page, "gallery")

    def gallery_tab(self, page):
        self.gallery = media_library.Gallery(
            page, self.button, self.refresh_gallery, lambda: self.show_page("import"),
            self.open_media, lambda item: self.comics.choose_for_image(item), self.sounds,
        )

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

        def done(items):
            self.gallery.set_media(items)
            self.status.set("Медиатека обновлена")

        self.start("Чтение медиатеки…", lambda: media_library.collect_media(root, self.check), done)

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
        player.transient(self.window)
        bar = ttk.Frame(player, padding=(12, 8))
        bar.pack(fill="x")
        ttk.Button(bar, text="Закрыть", command=player.destroy).pack(side="right")
        def fullscreen(_=None):
            player.attributes("-fullscreen", not player.attributes("-fullscreen"))

        ttk.Button(bar, text="⛶ Во весь экран", command=fullscreen).pack(side="right", padx=5)
        player.bind("<F11>", fullscreen)
        player.bind("<Escape>", lambda _: player.attributes("-fullscreen", False))
        ttk.Label(bar, text=item.name, width=1, anchor="w").pack(side="left", fill="x", expand=True)
        surface = tk.Frame(player, bg=BG, bd=0, highlightthickness=0)
        surface.pack(fill="both", expand=True)
        surface.update_idletasks()
        args = [str(binary), "--player", str(item.path), "--parent", str(surface.winfo_id())]
        ffmpeg = media_tools.ffmpeg_path()
        if ffmpeg:
            args.extend(("--ffmpeg", ffmpeg))
        if item.category == "GIF":
            args.append("--loop")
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
        return "Звук включён" if self.sounds.enabled else "Звук выключен"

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
        pill(mark, 1, 1, 49, 49, 14, fill="#352b58")
        nav_icon(mark, "import", ACCENT, 16, 16)
        headings = tk.Frame(title, bg=SURFACE)
        headings.pack(side="left", anchor="w")
        ttk.Label(headings, text="Импорт из Telegram Desktop", style="PanelTitle.TLabel").pack(anchor="w")
        ttk.Label(headings, text="История публикаций, подписи и вложения", style="Muted.Panel.TLabel").pack(anchor="w")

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
        page.columnconfigure(1, weight=1)
        for row, label, variable in (
            (0, "Канал", self.channel), (2, "API ID", self.api_id), (3, "API Hash", self.api_hash)
        ):
            ttk.Label(page, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)
            ttk.Entry(page, textvariable=variable, show="•" if row == 3 else "").grid(
                row=row, column=1, sticky="ew", pady=5
            )
        self.button(page, "Мои каналы…", self.list_channels).grid(row=0, column=2, sticky="ew", padx=(8, 0))
        ttk.Label(page, text="Имя @канала, ссылка t.me или ID", style="Muted.TLabel").grid(
            row=1, column=1, sticky="w", pady=(0, 12)
        )
        self.button(page, "Получить API ID и Hash", lambda: webbrowser.open("https://my.telegram.org/apps")).grid(
            row=2, column=2, rowspan=2, sticky="ew", padx=(8, 0)
        )
        controls = ttk.Frame(page)
        controls.grid(row=4, column=0, columnspan=3, sticky="ew", pady=16)
        self.button(controls, "Скачать / обновить", self.download, accent=True).pack(side="left")
        self.button(controls, "Открыть публикации", self.open_publications).pack(side="left", padx=8)
        ttk.Checkbutton(controls, text="Искать дубликаты после выгрузки", variable=self.auto_scan).pack(side="left", padx=8)

        self.log = tk.Text(page, state="disabled", height=8, wrap="word", bg=SURFACE,
                           fg=INK, relief="flat", padx=10, pady=9)
        self.log.grid(row=5, column=0, columnspan=3, sticky="nsew")
        page.rowconfigure(5, weight=1)
        self.log_event("После первого входа текущий сеанс Telegram сохраняется на этом компьютере.")

    def duplicates_tab(self, page):
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 8))
        self.button(controls, "Найти дубликаты", self.scan, accent=True).pack(side="left")
        self.button(controls, "Отметить / снять", self.toggle_marks).pack(side="left", padx=6)
        self.button(controls, "Отметить точные копии", self.mark_exact).pack(side="left")
        self.button(controls, "В корзину", self.send_to_trash).pack(side="right")
        ttk.Label(page, textvariable=self.summary, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

        split = ttk.Panedwindow(page, orient="horizontal")
        split.pack(fill="both", expand=True)
        left = ttk.Frame(split)
        right = ttk.Frame(split, padding=(12, 2))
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
            ttk.Label(right, text=label).pack(anchor="w", pady=(4, 0))
            caption = ttk.Label(right, text="—", style="Muted.TLabel", wraplength=310)
            caption.pack(anchor="w")
            picture = ttk.Label(right, text="", anchor="center")
            picture.pack(fill="both", expand=True)
            self.preview_labels.append(picture)
            self.preview_names.append(caption)

    def trash_tab(self, page):
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 8))
        self.button(controls, "Обновить", self.load_trash).pack(side="left")
        self.button(controls, "Восстановить выбранное", self.restore, accent=True).pack(side="left", padx=6)
        self.button(controls, "Удалить навсегда…", self.purge).pack(side="right")
        ttk.Label(page, textvariable=self.trash_summary, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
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
            box, exportselection=False, bg=SURFACE, fg=INK, selectbackground="#334f6b", selectforeground=INK,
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
                groups, moved, failures = duplicates.remove_exact(root, groups, self.report, self.check)
                return root, groups, errors_found + failures, len(moved)

        def done(result):
            self.scanned(result)
            if self.duplicates_moved:
                self.gallery_dirty = True
                self.display_trash((root, trash_entries(root)))
                if self.active_page == "comics":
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
        self.status.set(f"Точных копий в корзине · {self.duplicates_moved}" if self.duplicates_moved else "Поиск завершён")
        self.update_summary()
        if errors_found:
            self.log_event(f"При поиске пропущено файлов · {len(errors_found)}")
            for entry in errors_found[:12]:
                self.log_event(entry)

    def update_summary(self):
        exact = sum(group.exact for group in self.groups)
        self.summary.set(
            f"Автоматически в корзине · {self.duplicates_moved}    Осталось точных групп · {exact}    "
            f"Похожие группы · {len(self.groups) - exact}    "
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
        self.gallery_dirty = True
        self.scanned((root, [], [], 0))
        self.summary.set("Запустите поиск ещё раз, чтобы обновить результаты.")
        self.status.set(f"В корзину перемещено файлов · {len(moved)}")
        self.display_trash((root, trash_entries(root)))
        self.show_failures(failures)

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

    def change_trash(self, permanent):
        selected = [self.trash_rows[row] for row in self.trash_tree.selection()]
        if not selected:
            return
        try:
            root = self.root()
            if root != self.trash_root:
                raise ValueError("Папка архива изменилась. Обновите список корзины.")
        except (OSError, ValueError) as error:
            messagebox.showerror("Корзина", explain(error), parent=self.window)
            return

        if permanent and not messagebox.askyesno(
            "Удалить навсегда",
            f"Удалить {len(selected)} выбранных файлов из локальной корзины? Восстановить их через приложение будет невозможно.",
            parent=self.window,
        ):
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
            self.gallery_dirty = True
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
