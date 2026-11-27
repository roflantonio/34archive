"""Create or refresh the Windows desktop shortcut for the packaged app."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path


CREATE_SHORTCUT = r"""
$ErrorActionPreference = 'Stop'
$desktop = $env:ARCHIVE_SHORTCUT_DESKTOP
if (!$desktop) {
    $desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
}
if (!$desktop -or !(Test-Path -LiteralPath $desktop -PathType Container)) { exit 3 }
$path = Join-Path $desktop '34archive.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
if ((Test-Path -LiteralPath $path) -and
    [IO.Path]::GetFileName($link.TargetPath) -ine '34archive.exe' -and
    $link.TargetPath -ine $env:ARCHIVE_SHORTCUT_EXE) { exit 2 }
$link.TargetPath = $env:ARCHIVE_SHORTCUT_EXE
$link.WorkingDirectory = [IO.Path]::GetDirectoryName($env:ARCHIVE_SHORTCUT_EXE)
$link.IconLocation = $env:ARCHIVE_SHORTCUT_ICON + ',0'
$link.Description = '34archive'
$link.Save()
"""


def powershell(script, env):
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.run(
        [str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )


def create(executable, icon, settings_dir, *, desktop=None):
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
    env = os.environ.copy()
    env["ARCHIVE_SHORTCUT_EXE"] = str(executable.resolve(strict=True))
    env["ARCHIVE_SHORTCUT_ICON"] = str(desktop_icon.resolve())
    env["ARCHIVE_SHORTCUT_DESKTOP"] = str(desktop.resolve()) if desktop is not None else ""
    try:
        result = powershell(CREATE_SHORTCUT, env)
    except subprocess.TimeoutExpired as error:
        raise OSError("Windows не ответила при создании ярлыка.") from error
    if result.returncode == 2:
        raise OSError("На рабочем столе уже есть ярлык «34archive» для другой программы.")
    if result.returncode:
        raise OSError("Не удалось сохранить ярлык 34archive на рабочем столе.")
