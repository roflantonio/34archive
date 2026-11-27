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
from tkinter import ttk

try:
    import winsound
except ImportError:
    winsound = None


BG = "#111827"
SIDEBAR = "#0d1320"
SURFACE = "#192438"
CARD = "#202e45"
OUTLINE = "#2c3b55"
INK = "#eef3fb"
MUTED = "#9aabc4"
ACCENT = "#82c9ff"
ON_ACCENT = "#10273d"
FOCUS = "#334f6b"
FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"


def apply_theme(window):
    window.configure(background=BG)
    window.option_add("*Font", (FONT, 10))
    window.option_add("*TCombobox*Listbox*Background", SURFACE)
    window.option_add("*TCombobox*Listbox*Foreground", INK)
    window.option_add("*TCombobox*Listbox*selectBackground", FOCUS)
    window.option_add("*TCombobox*Listbox*selectForeground", INK)
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(
        ".", background=BG, foreground=INK, bordercolor=OUTLINE,
        lightcolor=BG, darkcolor=BG, troughcolor=SIDEBAR,
    )
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("TButton", padding=(12, 8), background=CARD, focuscolor=ACCENT)
    style.map(
        "TButton", background=[("disabled", SURFACE), ("pressed", OUTLINE), ("active", FOCUS)],
        foreground=[("disabled", MUTED)],
    )
    style.configure("Accent.TButton", background=ACCENT, foreground=ON_ACCENT, bordercolor=ACCENT)
    style.map(
        "Accent.TButton", foreground=[("disabled", MUTED), ("!disabled", ON_ACCENT)],
        background=[("disabled", CARD), ("pressed", "#65a9df"), ("active", "#a0d8ff")],
        bordercolor=[("disabled", OUTLINE), ("!disabled", ACCENT)],
    )
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=SURFACE, padding=7, insertcolor=INK, arrowsize=15)
        style.map(name, fieldbackground=[("readonly", SURFACE)], foreground=[("readonly", INK)])
    style.configure("TCheckbutton", indicatorbackground=SURFACE, indicatorforeground=ACCENT, padding=4)
    style.map("TCheckbutton", indicatorbackground=[("selected", FOCUS), ("!selected", SURFACE)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, rowheight=29)
    style.configure("Treeview.Heading", background=CARD, foreground=INK, padding=(7, 6))
    style.map("Treeview", background=[("selected", FOCUS)], foreground=[("selected", INK)])
    style.map("Treeview.Heading", background=[("active", FOCUS)])
    style.configure("Vertical.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TScrollbar", background=CARD, arrowcolor=MUTED)
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=SURFACE)


def blend(start, end, value):
    channels = (
        round(int(start[index:index+2], 16) * (1 - value) + int(end[index:index+2], 16) * value)
        for index in (1, 3, 5)
    )
    return "#{:02x}{:02x}{:02x}".format(*channels)


class Navigation:
    def __init__(self, parent, activate):
        self.frame = tk.Frame(parent, bg=SIDEBAR, width=205)
        self.frame.pack_propagate(False)
        self.activate = activate
        self.active = None
        self.items = {}
        self.animations = {}
        self.hovering = set()

        tk.Label(
            self.frame, text="34archive", font=(FONT, 21, "bold"), bg=SIDEBAR, fg=INK,
            anchor="w", padx=16, pady=1,
        ).pack(fill="x", pady=(23, 0))
        tk.Label(
            self.frame, text="Архив Telegram", font=(FONT, 9), bg=SIDEBAR, fg=MUTED,
            anchor="w", padx=17,
        ).pack(fill="x", pady=(0, 20))

    def add(self, key, title, icon):
        row = tk.Frame(self.frame, bg=SIDEBAR)
        row.pack(fill="x", padx=11, pady=3)
        bar = tk.Frame(row, bg=SIDEBAR, width=3)
        bar.pack(side="left", fill="y")
        button = tk.Button(
            row, text=f"{icon}   {title}", anchor="w", padx=10, pady=9, bg=SIDEBAR, fg=MUTED,
            highlightthickness=1, highlightbackground=SIDEBAR, highlightcolor=ACCENT,
            activebackground=CARD, activeforeground=INK, bd=0, cursor="hand2",
            command=lambda: self.activate(key),
        )
        button.pack(side="left", fill="x", expand=True)
        button.bind("<Enter>", lambda _: self.hover(key, True))
        button.bind("<Leave>", lambda _: self.hover(key, False))
        button.bind("<Return>", lambda _: button.invoke())
        self.items[key] = (button, bar)

    def select(self, key):
        old = self.active
        self.active = key
        if old in self.items and old != key:
            self.animate(old)
        self.animate(key)

    def hover(self, key, inside):
        if inside:
            self.hovering.add(key)
        else:
            self.hovering.discard(key)
        self.animate(key)

    def animate(self, key):
        button, bar = self.items[key]
        pending = self.animations.pop(key, None)
        if pending is not None:
            button.after_cancel(pending)
        selected = key == self.active
        target = CARD if selected else SURFACE if key in self.hovering else SIDEBAR
        initial = button.cget("bg")
        button.configure(fg=INK if selected or key in self.hovering else MUTED)
        bar.configure(bg=ACCENT if selected else SIDEBAR)
        if initial == target:
            return

        def frame(step):
            position = 1 - (1 - step / 7) ** 3
            color = blend(initial, target, position)
            button.configure(bg=color, highlightbackground=color)
            if step < 7:
                self.animations[key] = button.after(16, frame, step + 1)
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
