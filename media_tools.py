"""FFmpeg location and in-memory video poster extraction."""

import io
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image


@lru_cache(maxsize=1)
def ffmpeg_path():
    for directory in (Path(sys.executable).resolve().parent, Path(__file__).resolve().parent):
        packaged = directory / "media" / "ffmpeg.exe"
        if packaged.is_file():
            return str(packaged)
    return shutil.which("ffmpeg")


def video_poster(path, size):
    ffmpeg = ffmpeg_path()
    if ffmpeg is None:
        return None
    width, height = size
    for seek in ("0.8", "0"):
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                 "-protocol_whitelist", "file", "-ss", seek, "-i", str(path),
                 "-an", "-sn", "-frames:v", "1",
                 "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                 "-c:v", "mjpeg", "-threads", "1", "-f", "image2pipe", "pipe:1"],
                capture_output=True, timeout=7,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0 and result.stdout:
                with Image.open(io.BytesIO(result.stdout)) as image:
                    return image.convert("RGBA")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
    return None


def browser_binary():
    if getattr(sys, "frozen", False):
        directory = Path(sys.executable).resolve().parent / "browser"
    else:
        directory = Path(__file__).resolve().parent / "browser" / "bin" / "Release" / "net48"
    binary = directory / "34archive.Browser.exe"
    if not binary.is_file():
        raise FileNotFoundError("Распакуйте ZIP целиком, включая папку browser.")
    return binary
