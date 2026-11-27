"""Create or refresh the Windows desktop shortcut for the packaged app."""

import hashlib
import subprocess
import tempfile
from pathlib import Path


def create(helper, executable, icon, settings_dir):
    data = icon.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:12]
    settings_dir.mkdir(parents=True, exist_ok=True)
    desktop_icon = settings_dir / f"desktop-{digest}.ico"
    if not desktop_icon.is_file() or desktop_icon.read_bytes() != data:
        with tempfile.NamedTemporaryFile(dir=settings_dir, delete=False) as pending:
            pending.write(data)
        partial = Path(pending.name)
        try:
            partial.replace(desktop_icon)
        finally:
            partial.unlink(missing_ok=True)
    try:
        result = subprocess.run(
            [str(helper), "--desktop-shortcut", str(executable.resolve(strict=True)), str(desktop_icon.resolve())],
            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as error:
        raise OSError("Windows не ответила при создании ярлыка.") from error
    if result.returncode == 2:
        raise OSError("На рабочем столе уже есть ярлык «34archive» для другой программы.")
    if result.returncode:
        raise OSError("Не удалось сохранить ярлык 34archive на рабочем столе.")
