"""Native desktop styles, menu transitions and short interface sounds."""

import io
import math
import os
import shutil
import struct
import subprocess
import threading
import time
import tkinter as tk
import wave
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageTk

try:
    import winsound
except ImportError:
    winsound = None


BG = "#101421"
SIDEBAR = "#0b101b"
SURFACE = "#192132"
CARD = "#232f45"
OUTLINE = "#2e3d57"
INK = "#f5f7ff"
MUTED = "#a6b4cd"
ACCENT = "#88aaff"
ON_ACCENT = "#10172c"
FOCUS = "#263c66"
WARNING = "#ffb7b6"
FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"


def rounded_image(window, background, outline=None):
    canvas = Image.new("RGB", (120, 120), BG)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, 119, 119), radius=28, fill=background, outline=outline, width=3)
    return ImageTk.PhotoImage(canvas.resize((32, 32), Image.Resampling.LANCZOS), master=window)


def apply_theme(window):
    window.configure(background=BG)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        font.nametofont(name).configure(family=FONT, size=10)
    window.option_add("*TCombobox*Listbox*Background", SURFACE)
    window.option_add("*TCombobox*Listbox*Foreground", INK)
    window.option_add("*TCombobox*Listbox*selectBackground", FOCUS)
    window.option_add("*TCombobox*Listbox*selectForeground", INK)
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(
        ".", font=(FONT, 10), background=BG, foreground=INK, bordercolor=OUTLINE,
        lightcolor=BG, darkcolor=BG, troughcolor=SIDEBAR,
    )
    images = {}

    def surface(name, colors):
        states = [(state, rounded_image(window, color, border)) for state, color, border in colors]
        images[name] = [picture for _, picture in states]
        normal = states[0][1]
        style.element_create(name, "image", normal, *states[1:], border=11, sticky="nswe")

    surface("App.Quiet.button", [
        ("", CARD, OUTLINE), ("disabled", SURFACE, None), ("pressed", "#253b62", None),
        ("focus", CARD, ACCENT), ("active", "#2b3b55", None),
    ])
    surface("App.Accent.button", [
        ("", ACCENT, None), ("disabled", "#25354d", None), ("pressed", "#6389df", None),
        ("focus", "#a8bfff", "#eaf0ff"), ("active", "#a5bcff", None),
    ])
    surface("App.Input.field", [
        ("", "#141c2b", OUTLINE), ("focus", "#192438", ACCENT),
    ])
    surface("App.Panel.border", [("", SURFACE, OUTLINE)])
    window._rounded_styles = images

    for name, element in (("TButton", "App.Quiet.button"), ("Accent.TButton", "App.Accent.button")):
        style.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})
        ]})])
        style.configure(name, padding=(14, 7), anchor="center")
    style.map("TButton", foreground=[("disabled", "#80849a")])
    style.configure("Accent.TButton", font=(FONT, 10, "bold"))
    style.map("Accent.TButton", foreground=[("disabled", "#8c9cb8"), ("!disabled", ON_ACCENT)])
    style.layout("TEntry", [("App.Input.field", {"sticky": "nswe", "children": [
        ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})
    ]})])
    style.layout("Panel.TFrame", [("App.Panel.border", {"sticky": "nswe"})])
    style.configure("Panel.TFrame", background=SURFACE)
    style.configure("Panel.TLabel", background=SURFACE)
    style.configure("PanelTitle.TLabel", background=SURFACE, font=(FONT, 18, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Muted.Panel.TLabel", background=SURFACE, foreground=MUTED)
    style.configure("Attention.Panel.TLabel", background=SURFACE, foreground=WARNING)
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=SURFACE, padding=(10, 5), insertcolor=INK, arrowsize=14)
        style.map(name, fieldbackground=[("readonly", SURFACE)], foreground=[("readonly", INK)])
    style.configure("TCheckbutton", indicatorbackground=SURFACE, indicatorforeground=ACCENT, padding=4)
    style.map("TCheckbutton", indicatorbackground=[("selected", FOCUS), ("!selected", SURFACE)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, rowheight=31, borderwidth=0)
    style.configure("Treeview.Heading", background=CARD, foreground=INK, padding=(9, 10))
    style.map("Treeview", background=[("selected", FOCUS)], foreground=[("selected", INK)])
    style.map("Treeview.Heading", background=[("active", FOCUS)])
    style.configure("Vertical.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=SURFACE, thickness=7)


def blend(start, end, value):
    channels = (
        round(int(start[index:index+2], 16) * (1 - value) + int(end[index:index+2], 16) * value)
        for index in (1, 3, 5)
    )
    return "#{:02x}{:02x}{:02x}".format(*channels)


def pill(canvas, left, top, right, bottom, radius, **options):
    points = [
        left + radius, top, right - radius, top, right, top, right, top + radius,
        right, bottom - radius, right, bottom, right - radius, bottom, left + radius, bottom,
        left, bottom, left, bottom - radius, left, top + radius, left, top,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=18, **options)


def nav_icon(canvas, key, color, x=16, y=14):
    def poly(points):
        return canvas.create_line(*(offset + value for pair in points for offset, value in zip((x, y), pair)),
                                  fill=color, width=1.7, capstyle="round", joinstyle="round")

    shapes = {
        "gallery": [[(1, 2), (7, 2), (7, 8), (1, 8), (1, 2)], [(11, 2), (17, 2), (17, 8), (11, 8), (11, 2)],
                    [(1, 12), (7, 12), (7, 18), (1, 18), (1, 12)], [(11, 12), (17, 12), (17, 18), (11, 18), (11, 12)]],
        "comics": [[(1, 3), (7, 3), (9, 5), (11, 3), (17, 3), (17, 16), (11, 16),
                    (9, 18), (7, 16), (1, 16), (1, 3)], [(9, 5), (9, 17)]],
        "browser": [[(1, 4), (17, 4), (17, 17), (1, 17), (1, 4)], [(1, 8), (17, 8)], [(4, 6), (6, 6)]],
        "import": [[(9, 1), (9, 12)], [(5, 8), (9, 12), (13, 8)], [(2, 10), (2, 17), (16, 17), (16, 10)]],
        "download": [[(3, 6), (6, 3), (13, 3), (16, 6), (16, 10)], [(12, 8), (16, 12), (18, 8)],
                     [(15, 15), (12, 17), (6, 17), (3, 13), (3, 9)], [(0, 11), (3, 7), (7, 11)]],
        "duplicates": [[(1, 6), (13, 6), (13, 18), (1, 18), (1, 6)], [(5, 3), (17, 3), (17, 15)]],
        "trash": [[(2, 5), (16, 5)], [(4, 6), (5, 17), (13, 17), (14, 6)], [(6, 4), (6, 2), (12, 2), (12, 4)]],
    }
    return [poly(points) for points in shapes[key]]


class Navigation:
    def __init__(self, parent, activate):
        self.frame = tk.Frame(parent, bg=SIDEBAR, width=211)
        self.frame.pack_propagate(False)
        self.activate = activate
        self.active = None
        self.items = {}
        self.animations = {}
        self.hovering = set()
        self.focused = set()

        brand = tk.Frame(self.frame, bg=SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(25, 25))
        mark = tk.Canvas(brand, width=40, height=40, bg=SIDEBAR, highlightthickness=0, bd=0)
        mark.pack(side="left", padx=(0, 11))
        pill(mark, 0, 0, 40, 40, 12, fill=ACCENT)
        nav_icon(mark, "gallery", ON_ACCENT, 11, 10)
        tk.Label(brand, text="34archive", font=(FONT, 17, "bold"), bg=SIDEBAR, fg=INK).pack(side="left")

    def add(self, key, title):
        canvas = tk.Canvas(self.frame, height=45, bg=SIDEBAR, highlightthickness=0, bd=0, takefocus=True)
        canvas.pack(fill="x", padx=12, pady=3)
        canvas.configure(cursor="hand2")
        shape = pill(canvas, 0, 0, 187, 45, 11, fill=SIDEBAR)
        icon = nav_icon(canvas, key, MUTED)
        label = canvas.create_text(46, 23, text=title, fill=MUTED, anchor="w", font=(FONT, 11))
        canvas.bind("<Button-1>", lambda _: self.activate(key))
        canvas.bind("<Return>", lambda _: self.activate(key))
        canvas.bind("<space>", lambda _: self.activate(key))
        canvas.bind("<Enter>", lambda _: self.point(key, self.hovering, True))
        canvas.bind("<Leave>", lambda _: self.point(key, self.hovering, False))
        canvas.bind("<FocusIn>", lambda _: self.point(key, self.focused, True))
        canvas.bind("<FocusOut>", lambda _: self.point(key, self.focused, False))
        self.items[key] = (canvas, shape, icon, label)

    def select(self, key):
        old = self.active
        self.active = key
        if old is not None and old != key:
            self.animate(old)
        self.animate(key)

    def point(self, key, state, inside):
        if inside:
            state.add(key)
        else:
            state.discard(key)
        self.animate(key)

    def animate(self, key):
        canvas, shape, icon, label = self.items[key]
        pending = self.animations.pop(key, None)
        if pending is not None:
            canvas.after_cancel(pending)
        selected = key == self.active
        target = FOCUS if selected else SURFACE if key in self.hovering else SIDEBAR
        initial = canvas.itemcget(shape, "fill")
        canvas.itemconfigure(shape, outline=ACCENT if key in self.focused else target, width=1)
        for item in icon:
            canvas.itemconfigure(item, fill=ACCENT if selected else MUTED)
        canvas.itemconfigure(label, fill=INK if selected or key in self.hovering else MUTED)
        if initial == target:
            return

        def frame(step):
            position = 1 - (1 - step / 7) ** 3
            color = blend(initial, target, position)
            canvas.itemconfigure(shape, fill=color, outline=ACCENT if key in self.focused else color)
            if step < 7:
                self.animations[key] = canvas.after(15, frame, step + 1)
            else:
                self.animations.pop(key, None)

        frame(1)


def tone(notes, duration):
    sample_rate = 22050
    total = int(sample_rate * duration)
    samples = []
    for index in range(total):
        t = index / sample_rate
        signal = 0.0
        for frequency, offset in notes:
            elapsed = t - offset
            if elapsed >= 0:
                frame_length = duration - offset
                envelope = min(elapsed / 0.006, 1) * (1 - elapsed / frame_length) ** 2
                phase = math.tau * frequency * elapsed
                signal += envelope * (math.sin(phase) + math.sin(2 * phase) * 0.16)
        samples.append(round(signal * 1550))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        stream.writeframes(struct.pack(f"<{total}h", *samples))
    return buffer.getvalue()


class Sounds:
    def __init__(self, enabled):
        self.enabled = enabled
        self.player = (shutil.which("paplay") or shutil.which("aplay")) if winsound is None else None
        self.lock = threading.Lock()
        self.last_play = 0.0
        self.samples = {
            "select": tone([(660, 0)], 0.047),
            "open": tone([(520, 0), (697, 0.038)], 0.13),
            "done": tone([(494, 0), (659, 0.042), (880, 0.085)], 0.19),
        }

    def play(self, key):
        if not self.enabled or (winsound is None and self.player is None):
            return
        now = time.monotonic()
        if now - self.last_play < 0.1 or not self.lock.acquire(blocking=False):
            return
        self.last_play = now
        threading.Thread(target=self.play_sample, args=(self.samples[key],), daemon=True).start()

    def play_sample(self, sample):
        try:
            if winsound is not None:
                winsound.PlaySound(sample, winsound.SND_MEMORY)
            else:
                subprocess.run(
                    [self.player], input=sample, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, check=False, timeout=2,
                )
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            pass
        finally:
            self.lock.release()
