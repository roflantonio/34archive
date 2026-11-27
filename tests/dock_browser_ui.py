"""Exercise the packaged browser with an actual Tk parent HWND on Windows."""
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    browser = Path(sys.argv[1]).resolve(strict=True)
    window = tk.Tk()
    window.geometry("1000x700")
    window.attributes("-fullscreen", True)
    frame = tk.Frame(window)
    frame.pack(fill="both", expand=True)
    window.update()
    with TemporaryDirectory() as sandbox:
        process = subprocess.Popen([
            str(browser), "--self-test", "--archive", sandbox, "--parent", str(frame.winfo_id())
        ])
        try:
            deadline = time.monotonic() + 48
            while process.poll() is None and time.monotonic() < deadline:
                window.update()
                time.sleep(0.02)
            if process.poll() != 0:
                raise RuntimeError("The browser did not render inside the archive window.")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()
            window.destroy()


if __name__ == "__main__":
    main()
