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


BG = "#102733"
SIDEBAR = "#0a1d28"
SURFACE = "#153443"
CARD = "#193e4e"
OUTLINE = "#2b5363"
INK = "#eef7fa"
MUTED = "#a4bec9"
ACCENT = "#65dceb"
ON_ACCENT = "#08202a"
FOCUS = "#1c586a"
STAGE = "#071923"
HEADER = "#091b25"
WARNING = "#ffb9a9"
FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"


def apply_theme(window):
    window.configure(background=BG)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        font.nametofont(name).configure(family=FONT, size=11)
    for option, value in {
        "*TCombobox*Listbox*Background": SURFACE,
        "*TCombobox*Listbox*Foreground": INK,
        "*TCombobox*Listbox*selectBackground": FOCUS,
        "*TCombobox*Listbox*selectForeground": INK,
    }.items():
        window.option_add(option, value)
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(
        ".", font=(FONT, 11), background=BG, foreground=INK, bordercolor=OUTLINE,
        lightcolor=BG, darkcolor=BG, troughcolor=SIDEBAR, focuscolor=ACCENT,
    )

    def surface(name, variants, size=(20, 20), radius=4):
        images = []
        for state, color, border in variants:
            canvas = Image.new("RGBA", (size[0] * 3, size[1] * 3))
            ImageDraw.Draw(canvas).rounded_rectangle(
                (0, 0, canvas.width - 1, canvas.height - 1),
                radius=radius * 3, fill=color, outline=border, width=3,
            )
            images.append((state, ImageTk.PhotoImage(canvas.resize(size, Image.Resampling.LANCZOS), master=window)))
        elements.append(images)
        style.element_create(name, "image", images[0][1], *images[1:], border=7, sticky="nswe")

    elements = []
    surface("App.Quiet.button", [
        ("", CARD, OUTLINE), ("disabled", SIDEBAR, OUTLINE), ("pressed", "#245569", ACCENT),
        ("focus", CARD, ACCENT), ("active", "#245569", None),
    ])
    surface("App.Accent.button", [
        ("", ACCENT, None), ("disabled", SIDEBAR, OUTLINE), ("pressed", "#7fefef", None),
        ("focus", "#91edf6", "#f4ffff"), ("active", "#91edf6", None),
    ])
    surface("App.Input.field", [
        ("", SIDEBAR, OUTLINE), ("focus", STAGE, ACCENT),
    ])
    surface("App.Panel.border", [("", SURFACE, OUTLINE)])
    window._theme_images = elements

    for name, element, padding in (
        ("TButton", "App.Quiet.button", (13, 7)),
        ("Accent.TButton", "App.Accent.button", (13, 7)),
        ("Compact.TButton", "App.Quiet.button", (8, 4)),
    ):
        style.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})
        ]})])
        style.configure(name, padding=padding, anchor="center", width=0)
    style.map("TButton", foreground=[("disabled", MUTED)])
    style.configure("Compact.TButton", font=(FONT, 9, "bold"))
    style.configure("Accent.TButton", font=(FONT, 11, "bold"))
    style.map("Accent.TButton", foreground=[("disabled", MUTED), ("!disabled", ON_ACCENT)])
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
        style.configure(name, fieldbackground=SIDEBAR, padding=(10, 6), insertcolor=INK, arrowsize=14)
        style.map(name, fieldbackground=[("readonly", SIDEBAR)], foreground=[("readonly", INK)])
    style.configure("TCheckbutton", indicatorbackground=SURFACE, indicatorforeground=ACCENT, padding=4)
    style.map("TCheckbutton", indicatorbackground=[("selected", FOCUS), ("!selected", SURFACE)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, rowheight=36, borderwidth=0)
    style.configure("Treeview.Heading", background=CARD, foreground=INK, padding=(10, 11))
    style.map("Treeview", background=[("selected", FOCUS)], foreground=[("selected", INK)])
    style.map("Treeview.Heading", background=[("active", FOCUS)])
    style.configure("Vertical.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=SIDEBAR, thickness=6)
    style.configure("TPanedwindow", background=BG, sashrelief="flat")
    style.configure("TSeparator", background=OUTLINE)


def set_fullscreen(window, enabled):
    window.attributes("-fullscreen", enabled)
    # Property changes are asynchronous on some window managers.
    window.archive_fullscreen = enabled


def viewer_chrome(window, parent, close, title):
    """Match the fullscreen mode of the window that launched the viewer."""
    header = tk.Frame(window, bg=HEADER, padx=20, pady=10)
    header.pack(fill="x")
    ttk.Button(header, text="Закрыть", command=close).pack(side="right")
    mode = tk.StringVar(master=window)

    def switch(_=None):
        enabled = not window.archive_fullscreen
        set_fullscreen(window, enabled)
        mode.set("В окно  F11" if enabled else "На весь экран  F11")
        return "break"

    def escape(_):
        if window.archive_fullscreen:
            switch()
        else:
            close()
        return "break"

    owner = parent.winfo_toplevel()
    enabled = getattr(owner, "archive_fullscreen", False)
    if not enabled:
        window.transient(owner)
    set_fullscreen(window, enabled)
    mode.set("В окно  F11" if enabled else "На весь экран  F11")
    ttk.Button(header, textvariable=mode, command=switch).pack(side="right", padx=8)
    tk.Label(header, textvariable=title, bg=HEADER, fg=INK, width=1, font=(FONT, 15, "bold"),
             anchor="w").pack(side="left", fill="x", expand=True)
    window.bind("<F11>", switch)
    window.bind("<Escape>", escape)
    window.after_idle(window.focus_force)


def blend(start, end, value):
    channels = (
        round(int(start[index:index+2], 16) * (1 - value) + int(end[index:index+2], 16) * value)
        for index in (1, 3, 5)
    )
    return "#{:02x}{:02x}{:02x}".format(*channels)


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
        self.frame = tk.Frame(parent, bg=SIDEBAR)
        self.activate = activate
        self.active = None
        self.items = {}
        self.animations = {}
        self.hovering = set()
        self.focused = set()
        self.menu = tk.Frame(self.frame, bg=SIDEBAR)
        self.menu.pack(fill="x", pady=(4, 0))

    def add(self, key, title):
        canvas = tk.Canvas(self.menu, width=183, height=46, bg=SIDEBAR, highlightthickness=0,
                           bd=0, takefocus=True, cursor="hand2")
        canvas.pack(fill="x", pady=(9 if key == "import" else 0, 2))
        shape = canvas.create_rectangle(0, 0, 1, 46, width=1, fill=SIDEBAR, outline=SIDEBAR)
        stripe = canvas.create_rectangle(0, 0, 3, 46, width=0, fill=ACCENT, state="hidden")
        icon = nav_icon(canvas, key, MUTED, 14, 13)
        label = canvas.create_text(46, 23, text=title, fill=MUTED, anchor="w", font=(FONT, 13))
        canvas.bind("<Configure>", lambda event: canvas.coords(shape, 0, 0, event.width - 1, event.height - 1))
        canvas.bind("<Button-1>", lambda _: self.activate(key))
        canvas.bind("<Return>", lambda _: self.activate(key))
        canvas.bind("<space>", lambda _: self.activate(key))
        canvas.bind("<Up>", lambda _: self.move_focus(key, -1))
        canvas.bind("<Down>", lambda _: self.move_focus(key, 1))
        canvas.bind("<Enter>", lambda _: self.point(key, self.hovering, True))
        canvas.bind("<Leave>", lambda _: self.point(key, self.hovering, False))
        canvas.bind("<FocusIn>", lambda _: self.point(key, self.focused, True))
        canvas.bind("<FocusOut>", lambda _: self.point(key, self.focused, False))
        self.items[key] = (canvas, shape, stripe, icon, label)

    def move_focus(self, key, delta):
        order = tuple(self.items)
        self.items[order[(order.index(key) + delta) % len(order)]][0].focus_set()
        return "break"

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
        canvas, shape, stripe, icon, label = self.items[key]
        pending = self.animations.pop(key, None)
        if pending is not None:
            canvas.after_cancel(pending)
        selected = key == self.active
        canvas.itemconfigure(stripe, state="normal" if selected else "hidden")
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
