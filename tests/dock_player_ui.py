"""Check decoding, seeking and playback in WebView2 docked in a Tk window."""

import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image


def play(window, frame, browser, movie, ffmpeg=None, loop=False):
    arguments = [str(browser), "--self-test", "--player", str(movie), "--parent", str(frame.winfo_id())]
    if ffmpeg:
        arguments.extend(("--ffmpeg", str(ffmpeg)))
    if loop:
        arguments.append("--loop")
    process = subprocess.Popen(arguments)
    try:
        deadline = time.monotonic() + 42
        while process.poll() is None and time.monotonic() < deadline:
            window.update()
            time.sleep(0.02)
        if process.poll() != 0:
            raise RuntimeError(f"Playback or seeking failed · {movie.name}")
        print(f"Played and sought · {movie.name}")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()


def main():
    browser, ffmpeg = [Path(arg).resolve(strict=True) for arg in sys.argv[1:]]
    window = tk.Tk()
    window.geometry("980x670")
    window.attributes("-fullscreen", True)
    frame = tk.Frame(window)
    frame.pack(fill="both", expand=True)
    window.update()
    try:
        with TemporaryDirectory() as sandbox:
            folder = Path(sandbox)
            video = folder / "Видео #1.webm"
            gif = folder / "Анимация #2.gif"
            legacy = folder / "Видео #3.avi"
            subprocess.run(
                [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc2=size=320x240:rate=12:duration=3",
                 "-c:v", "libvpx", "-threads", "2", str(video)], check=True,
            )
            subprocess.run(
                [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc2=size=320x240:rate=12:duration=3",
                 "-c:v", "mpeg4", "-threads", "2", str(legacy)], check=True,
            )
            colors = ["#0051cb", "#5482de", "#7750e0", "#26bdca", "#062b72", "#49c6ff"]
            frames = [Image.new("RGB", (114, 160), color) for color in colors]
            frames[0].save(gif, save_all=True, append_images=frames[1:], duration=350, loop=0)
            play(window, frame, browser, video)
            play(window, frame, browser, gif, ffmpeg, loop=True)
            play(window, frame, browser, legacy, ffmpeg)
    finally:
        window.destroy()


if __name__ == "__main__":
    main()
