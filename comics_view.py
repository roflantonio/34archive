"""Comic editor and entry point into the existing picture reader."""

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import comics
from duplicates import STILL_EXTENSIONS
from picture_viewer import PictureViewer
from storage import archive_lock


class ComicsView:
    def __init__(self, page, app):
        self.page = page
        self.app = app
        self.records = []
        self.current = None
        self.listed = []
        self.root = None
        self.title = tk.StringVar(value="Выберите комикс")

        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 12))
        create = app.button(bar, "Создать комикс", self.create, accent=True)
        add = app.button(bar, "Добавить страницы…", self.add_from_disk)
        read = app.button(bar, "Читать", self.read)
        delete = app.button(bar, "Удалить комикс…", self.delete_comic)
        create.grid(row=0, column=0, sticky="w")
        add.grid(row=0, column=1, sticky="w", padx=(8, 0))
        bar.columnconfigure(2, weight=1)

        def position_actions(event):
            needed = sum(widget.winfo_reqwidth() for widget in (create, add, read, delete)) + 24
            if event.width >= needed:
                read.grid(row=0, column=2, sticky="e", padx=8, pady=0)
                delete.grid(row=0, column=3, sticky="e", padx=0, pady=0)
            else:
                read.grid(row=1, column=0, sticky="w", padx=0, pady=(6, 0))
                delete.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

        bar.bind("<Configure>", position_actions)

        panes = ttk.Panedwindow(page, orient="horizontal")
        panes.pack(fill="both", expand=True)
        library = ttk.Frame(panes)
        editor = ttk.Frame(panes, style="Panel.TFrame", padding=(14, 10))
        panes.add(library, weight=1)
        panes.add(editor, weight=3)
        self.catalog = ttk.Treeview(library, columns=("count",), selectmode="browse")
        self.catalog.heading("#0", text="Комикс")
        self.catalog.heading("count", text="Страниц")
        self.catalog.column("count", anchor="center", width=70, stretch=False)
        self.tree_in(library, self.catalog)
        self.catalog.bind("<<TreeviewSelect>>", self.select)
        self.catalog.bind("<Delete>", self.delete_comic)

        ttk.Label(editor, textvariable=self.title, style="PanelTitle.TLabel").pack(anchor="w", pady=(0, 10))
        list_frame = ttk.Frame(editor)
        list_frame.pack(fill="both", expand=True)
        self.pages = ttk.Treeview(list_frame, columns=("file",), selectmode="browse")
        self.pages.heading("#0", text="№")
        self.pages.column("#0", width=52, stretch=False, anchor="center")
        self.pages.heading("file", text="Файл")
        self.tree_in(list_frame, self.pages)
        self.pages.bind("<Double-1>", lambda _: self.read())

        actions = ttk.Frame(editor)
        actions.pack(fill="x", pady=(8, 0))
        app.button(actions, "↑ Выше", lambda: self.edit_page(-1)).pack(side="left")
        app.button(actions, "↓ Ниже", lambda: self.edit_page(1)).pack(side="left", padx=5)
        app.button(actions, "Убрать страницу", lambda: self.edit_page(None)).pack(side="right")

    @staticmethod
    def tree_in(parent, tree):
        scroll = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

    def report_error(self, error):
        messagebox.showerror("Комиксы", str(error), parent=self.page)

    def refresh(self, selected=None, index=None):
        try:
            root = self.app.root()
            self.records = comics.load(root)
            if root != self.root:
                self.current = None
                self.root = root
        except (OSError, ValueError) as error:
            self.report_error(error)
            return
        selected = selected or self.current
        self.catalog.delete(*self.catalog.get_children())
        for comic in self.records:
            self.catalog.insert("", "end", iid=comic.id, text=comic.name, values=(len(comic.pages),))
        if selected and self.catalog.exists(selected):
            self.catalog.selection_set(selected)
        elif self.records:
            self.catalog.selection_set(self.records[0].id)
        self.select()
        if index is not None and self.pages.exists(str(index)):
            self.pages.selection_set(str(index))
            self.pages.see(str(index))

    def selected(self):
        selection = self.catalog.selection()
        return next((comic for comic in self.records if comic.id in selection), None)

    def select(self, _=None):
        comic = self.selected()
        if comic and comic.id == self.current and self.listed == comic.pages and _ is not None:
            # Keep the page selection when a delayed tree selection event arrives.
            return
        self.current = comic.id if comic else None
        self.title.set(comic.name if comic else "Выберите комикс")
        self.pages.delete(*self.pages.get_children())
        self.listed = list(comic.pages) if comic else []
        for index, relative in enumerate(self.listed):
            item = comics.media_for_page(self.root, relative)
            label = item.name if item else f"{Path(relative).name} · файл отсутствует"
            self.pages.insert("", "end", iid=str(index), text=str(index + 1), values=(label,))

    def create(self):
        name = simpledialog.askstring("Новый комикс", "Название", parent=self.page)
        if name is None:
            return
        try:
            root = self.app.root()
            with archive_lock(root):
                records = comics.load(root)
                comic = comics.create(records, name)
                comics.save(root, records)
            self.refresh(comic.id)
        except (OSError, ValueError, RuntimeError) as error:
            self.report_error(error)

    def add_from_disk(self):
        comic = self.selected()
        if comic is None:
            messagebox.showinfo("Комиксы", "Сначала создайте комикс.", parent=self.page)
            return
        suffixes = sorted(STILL_EXTENSIONS - {".gif"})
        sources = filedialog.askopenfilenames(
            parent=self.page, title="Выберите страницы",
            filetypes=[("Изображения", tuple("*" + ext for ext in suffixes))],
        )
        if sources:
            self.add(comic.id, tuple(map(Path, sources)))

    def delete_comic(self, _=None):
        comic = self.selected()
        if comic is None or self.app.busy:
            return "break"
        try:
            root = self.app.root()
            if root != self.root:
                raise ValueError("Папка архива изменилась. Обновите список комиксов.")
            if not messagebox.askyesno(
                "Удалить комикс", f"Удалить «{comic.name}»? Изображения останутся в архиве.",
                parent=self.page, default="no",
            ):
                return "break"
            with archive_lock(root):
                records = comics.load(root)
                records.remove(self.find(records, comic.id))
                comics.save(root, records)
            self.refresh()
            self.app.status.set(f"Комикс «{comic.name}» удалён")
        except (OSError, ValueError, RuntimeError) as error:
            self.report_error(error)
        return "break"

    def choose_for_image(self, item):
        if self.app.busy:
            self.app.status.set("Дождитесь завершения текущей операции.")
            return
        try:
            root = self.app.root()
            if not item.path.is_relative_to(root):
                raise ValueError("Обновите медиатеку после смены папки архива.")
            records = comics.load(root)
        except (OSError, ValueError) as error:
            self.report_error(error)
            return

        dialog = tk.Toplevel(self.page)
        dialog.title("Добавить в комикс")
        dialog.resizable(False, False)
        dialog.transient(self.page.winfo_toplevel())
        panel = ttk.Frame(dialog, padding=18)
        panel.pack(fill="both", expand=True)
        name = tk.StringVar()
        if records:
            ttk.Label(panel, text="Комикс").pack(anchor="w")
            choices = ttk.Combobox(panel, values=[comic.name for comic in records], state="readonly", width=38)
            choices.current(0)
            choices.pack(fill="x", pady=(3, 10))
        ttk.Label(panel, text="Название нового комикса").pack(anchor="w")
        entry = ttk.Entry(panel, textvariable=name, width=41)
        entry.pack(fill="x", pady=(3, 12))

        def confirm():
            new = name.get().strip()
            if not new and not records:
                entry.focus_set()
                return
            selected = records[choices.current()].id if not new else None
            dialog.destroy()
            self.add(selected, (item.path,), new, expected_root=root)

        ttk.Button(panel, text="Добавить страницу", style="Accent.TButton", command=confirm).pack(anchor="e")
        dialog.bind("<Return>", lambda _: confirm())
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        entry.focus_set()

    def add(self, comic_id, sources, new_name="", expected_root=None):
        try:
            root = self.app.root()
            if expected_root is not None and root != expected_root:
                raise ValueError("Папка архива изменилась.")
        except (OSError, ValueError) as error:
            self.report_error(error)
            return

        def run():
            with archive_lock(root):
                records = comics.load(root)
                comic = comics.create(records, new_name) if new_name else self.find(records, comic_id)
                comics.add_pages(root, records, comic, sources, self.app.report, self.app.check)
                return comic.id, len(comic.pages) - 1

        def done(result):
            self.app.gallery_dirty = True
            self.app.status.set(f"Добавлено страниц · {len(sources)}")
            self.refresh(*result)

        self.app.start("Добавление страниц…", run, done, self.add_error)

    def add_error(self, message, error=False):
        self.report_error(message)

    @staticmethod
    def find(records, comic_id):
        for comic in records:
            if comic.id == comic_id:
                return comic
        raise ValueError("Комикс больше не найден.")

    def edit_page(self, direction):
        selection = self.pages.selection()
        if self.current is None or not selection:
            return
        index = int(selection[0])
        try:
            root = self.app.root()
            if root != self.root:
                raise ValueError("Обновите список после смены папки архива.")
            with archive_lock(root):
                records = comics.load(root)
                comic = self.find(records, self.current)
                if comic.pages != self.listed:
                    raise ValueError("Страницы изменились. Откройте раздел «Комиксы» ещё раз.")
                if direction is None:
                    comic.pages.pop(index)
                    target = min(index, len(comic.pages) - 1)
                else:
                    target = index + direction
                    if not 0 <= target < len(comic.pages):
                        return
                    comic.pages[index], comic.pages[target] = comic.pages[target], comic.pages[index]
                comics.save(root, records)
            self.refresh(comic.id, target)
        except (OSError, ValueError, RuntimeError) as error:
            self.report_error(error)

    def read(self):
        comic = self.selected()
        if comic is None:
            return
        selected = self.pages.selection()
        number = int(selected[0]) if selected else 0
        pages = [(index, item) for index, relative in enumerate(comic.pages)
                 if (item := comics.media_for_page(self.root, relative)) is not None]
        if not pages:
            messagebox.showinfo("Комиксы", "Добавьте страницы для чтения.", parent=self.page)
            return
        index = next((i for i, (position, _) in enumerate(pages) if position >= number), len(pages) - 1)
        viewer = PictureViewer(self.page, [item for _, item in pages], index, False, self.app.gallery.pool,
                               self.app.open_media, self.app.sounds)
        viewer.window.title(comic.name + " — 34archive")
