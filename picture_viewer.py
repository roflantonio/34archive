"""Photo viewer and slideshow with a scrollable 4:3 frame for long images."""

import struct
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk

from appearance import BG, MUTED, OUTLINE, SIDEBAR

AUTO = "Авто"
WHOLE = "Целиком"
FRAMED = "Кадр 4:3"
DURATIONS = ("3 с", "5 с", "8 с", "12 с")
SCROLLBAR_WIDTH = 15


def uses_frame(mode, image_size):
    width, height = image_size
    return mode == FRAMED or (mode == AUTO and height >= 2.2 * width)


def viewport_size(space, framed):
    width, height = space
    if framed:
        unit = max(1, min(width // 4, height // 3))
        return 4 * unit, 3 * unit
    return max(1, width), max(1, height)


def fitted_size(image_size, viewport, framed):
    width, height = image_size
    view_width, view_height = viewport
    scale = min(view_width / width, 2)
    if not framed or width >= height:
        scale = min(scale, view_height / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def load_picture(path):
    try:
        with Image.open(path) as source:
            return ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, ValueError, SyntaxError, EOFError, struct.error, Image.DecompressionBombError):
        return None


class PictureViewer:
    def __init__(self, parent, pictures, index, playing, pool, open_file, sounds):
        self.window = tk.Toplevel(parent, bg=BG)
        self.window.title("34archive — просмотр фото")
        self.window.geometry("980x700")
        self.window.minsize(640, 460)
        self.window.transient(parent.winfo_toplevel())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.pictures = pictures
        self.index = index
        self.pool = pool
        self.open_file = open_file
        self.sounds = sounds
        self.playing = playing and len(pictures) > 1
        self.pending = None
        self.poll_timer = None
        self.slide_timer = None
        self.paint_timer = None
        self.picture = None
        self.photo_image = None
        self.viewport = (1, 1)
        self.image_size = (1, 1)
        self.zoom = tk.StringVar(value=AUTO)
        self.interval = tk.StringVar(value=DURATIONS[1])
        self.caption = tk.StringVar()
        self.hint = tk.StringVar()
        self.build()
        self.load()
        self.window.grab_set()
        self.window.focus_set()

    def build(self):
        toolbar = ttk.Frame(self.window, padding=(14, 10, 14, 5))
        toolbar.pack(fill="x")
        controls_state = "normal" if len(self.pictures) > 1 else "disabled"
        ttk.Button(toolbar, text="‹ Назад", state=controls_state,
                   command=lambda: self.advance(-1, manual=True)).pack(side="left")
        ttk.Button(toolbar, text="Вперёд ›", state=controls_state,
                   command=lambda: self.advance(1, manual=True)).pack(side="left", padx=5)
        self.play_button = ttk.Button(toolbar, command=self.toggle_play, state=controls_state)
        self.play_button.pack(side="left", padx=(4, 5))
        interval = ttk.Combobox(
            toolbar, values=DURATIONS, state="readonly" if len(self.pictures) > 1 else "disabled",
            textvariable=self.interval, width=5,
        )
        interval.pack(side="left")
        interval.bind("<<ComboboxSelected>>", lambda _: self.schedule_slide())
        ttk.Button(toolbar, text="Закрыть", command=self.close).pack(side="right")
        zoom = ttk.Combobox(
            toolbar, values=(AUTO, WHOLE, FRAMED), state="readonly", textvariable=self.zoom, width=12,
        )
        zoom.pack(side="right", padx=5)
        zoom.bind("<<ComboboxSelected>>", lambda _: self.zoom_changed())
        ttk.Label(toolbar, text="Масштаб", style="Muted.TLabel").pack(side="right")

        self.stage = tk.Frame(self.window, bg=SIDEBAR)
        self.stage.pack(fill="both", expand=True, padx=14, pady=6)
        self.stage.bind("<Configure>", lambda _: self.layout_picture())
        self.frame = tk.Frame(self.stage, bg=OUTLINE)
        self.canvas = tk.Canvas(self.frame, bg=SIDEBAR, bd=0, highlightthickness=0, yscrollincrement=28)
        self.scrollbar = ttk.Scrollbar(self.frame, orient="vertical", command=self.scrollbar_action)
        self.canvas.configure(yscrollcommand=self.offset_changed)
        self.tile = self.canvas.create_image(0, 0, anchor="nw")
        self.message = self.canvas.create_text(0, 0, fill=MUTED, text="", justify="center")
        self.canvas.bind("<MouseWheel>", lambda event: self.scroll_by(-3 if event.delta > 0 else 3))
        self.canvas.bind("<Button-4>", lambda _: self.scroll_by(-3))
        self.canvas.bind("<Button-5>", lambda _: self.scroll_by(3))
        self.canvas.bind("<ButtonPress-1>", lambda event: self.canvas.scan_mark(event.x, event.y))
        self.canvas.bind("<B1-Motion>", self.drag)

        footer = ttk.Frame(self.window, padding=(14, 4, 14, 10))
        footer.pack(fill="x")
        ttk.Button(footer, text="Открыть оригинал", command=self.reveal_current).pack(side="right")
        ttk.Label(footer, textvariable=self.caption, wraplength=590).pack(anchor="w")
        ttk.Label(footer, textvariable=self.hint, style="Muted.TLabel").pack(anchor="w")

        self.window.bind("<Left>", lambda _: self.advance(-1, manual=True))
        self.window.bind("<Right>", lambda _: self.advance(1, manual=True))
        self.window.bind("<Up>", lambda _: self.scroll_by(-3))
        self.window.bind("<Down>", lambda _: self.scroll_by(3))
        self.window.bind("<Home>", lambda _: self.scrollbar_action("moveto", 0))
        self.window.bind("<End>", lambda _: self.scrollbar_action("moveto", 1))
        self.window.bind("<space>", lambda _: self.toggle_play())
        self.window.bind("<Escape>", lambda _: self.close())

    def load(self):
        if self.pending is not None:
            self.pending.cancel()
        if self.poll_timer is not None:
            self.window.after_cancel(self.poll_timer)
        item = self.pictures[self.index]
        self.caption.set(f"{self.index + 1} / {len(self.pictures)}   ·   {item.day}   ·   {item.name}")
        self.hint.set("")
        self.picture = None
        self.canvas.itemconfigure(self.tile, image="")
        self.photo_image = None
        self.canvas.itemconfigure(self.message, text="Открытие изображения…")
        self.layout_picture(reset=True)
        self.pending = self.pool.submit(load_picture, item.path)
        self.poll_timer = self.window.after(24, self.read_picture)
        self.schedule_slide()

    def read_picture(self):
        self.poll_timer = None
        if not self.pending.done():
            self.poll_timer = self.window.after(24, self.read_picture)
            return
        self.picture = self.pending.result()
        self.pending = None
        message = "" if self.picture is not None else "Предпросмотр недоступен. Откройте оригинал."
        self.canvas.itemconfigure(self.message, text=message)
        self.layout_picture(reset=True)
        self.schedule_slide()

    def layout_picture(self, reset=False):
        mode = self.zoom.get()
        framed = self.picture is not None and uses_frame(mode, self.picture.size)
        stage_width = max(100, self.stage.winfo_width())
        stage_height = max(100, self.stage.winfo_height())
        width, height = viewport_size((stage_width - 20 - SCROLLBAR_WIDTH, stage_height - 16), framed)
        self.viewport = width, height
        self.frame.place(
            relx=0.5, rely=0.5, anchor="center",
            width=width + SCROLLBAR_WIDTH + 2, height=height + 2,
        )
        self.canvas.place(x=1, y=1, width=width, height=height)
        self.scrollbar.place(x=width + 1, y=1, width=SCROLLBAR_WIDTH, height=height)
        if self.picture is not None:
            self.image_size = fitted_size(self.picture.size, self.viewport, framed)
            if framed:
                self.hint.set("Кадр 4:3   ·   Прокрутка колесом, стрелками или перетаскиванием")
            else:
                self.hint.set("← →  Перелистывание   ·   Пробел  Пауза / запуск")
        else:
            self.image_size = 1, 1
        self.canvas.configure(scrollregion=(0, 0, width, max(height, self.image_size[1])))
        self.canvas.coords(self.message, width / 2, height / 2)
        if reset:
            self.canvas.yview_moveto(0)
        self.queue_paint()

    def offset_changed(self, first, last):
        self.scrollbar.set(first, last)
        self.queue_paint()

    def queue_paint(self):
        if self.paint_timer is None:
            self.paint_timer = self.window.after_idle(self.paint)

    def paint(self):
        self.paint_timer = None
        if self.picture is None:
            return
        view_width, view_height = self.viewport
        width, height = self.image_size
        top = min(height, max(0, int(self.canvas.canvasy(0))))
        end = min(height, top + view_height + 2)
        if end <= top:
            return
        full_width, full_height = self.picture.size
        scale = full_height / height
        tile = self.picture.resize(
            (width, end - top), Image.Resampling.LANCZOS,
            box=(0, top * scale, full_width, min(full_height, end * scale)),
        )
        self.photo_image = ImageTk.PhotoImage(tile, master=self.window)
        self.canvas.coords(self.tile, (view_width - width) // 2, top + max(0, (view_height - height) // 2))
        self.canvas.itemconfigure(self.tile, image=self.photo_image)

    def pause_for_inspection(self):
        if self.playing and self.image_size[1] > self.viewport[1]:
            self.playing = False
            self.schedule_slide()

    def scroll_by(self, units):
        self.pause_for_inspection()
        self.canvas.yview_scroll(units, "units")
        return "break"

    def scrollbar_action(self, *args):
        self.pause_for_inspection()
        self.canvas.yview(*args)
        return "break"

    def drag(self, event):
        self.pause_for_inspection()
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def zoom_changed(self):
        self.layout_picture(reset=True)
        self.pause_for_inspection()

    def toggle_play(self):
        self.playing = len(self.pictures) > 1 and not self.playing
        self.schedule_slide()
        return "break"

    def schedule_slide(self):
        if self.slide_timer is not None:
            self.window.after_cancel(self.slide_timer)
            self.slide_timer = None
        self.play_button.configure(text="Пауза" if self.playing else "Слайд-шоу")
        if self.pending is None and len(self.pictures) > 1 and self.playing:
            seconds = int(self.interval.get().split()[0])
            self.slide_timer = self.window.after(seconds * 1000, self.advance, 1)

    def advance(self, delta, manual=False):
        if len(self.pictures) == 1:
            return "break"
        if manual:
            self.sounds.play("select")
        self.index = (self.index + delta) % len(self.pictures)
        self.load()
        return "break"

    def reveal_current(self):
        self.open_file(self.pictures[self.index])

    def close(self):
        for timer in (self.slide_timer, self.poll_timer, self.paint_timer):
            if timer is not None:
                self.window.after_cancel(timer)
        if self.pending is not None:
            self.pending.cancel()
        self.window.destroy()
