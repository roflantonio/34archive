import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import desktop_shortcut


@unittest.skipUnless(sys.platform == "win32", "Windows desktop shortcuts require the Windows shell")
class DesktopShortcutTests(unittest.TestCase):
    def test_refreshes_target_and_sets_the_rule34_icon(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            desktop = root / "Рабочий стол (тест)"
            desktop.mkdir()
            old_exe = root / "v1.8.6" / "34archive.exe"
            new_exe = root / "v1.8.7" / "34archive.exe"
            for target in (old_exe, new_exe):
                target.parent.mkdir()
                target.touch()
            icon = Path(__file__).resolve().parents[1] / "assets" / "34archive.ico"
            settings = root / "settings"
            desktop_shortcut.create(old_exe, icon, settings, desktop=desktop)
            desktop_shortcut.create(new_exe, icon, settings, desktop=desktop)
            env = os.environ.copy()
            env["ARCHIVE_TEST_LINK"] = str(desktop / "34archive.lnk")
            completed = desktop_shortcut.powershell(
                r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($env:ARCHIVE_TEST_LINK)
@{ Target = $link.TargetPath; Icon = $link.IconLocation } | ConvertTo-Json -Compress
""",
                env,
            )
            completed.check_returncode()
            data = json.loads(completed.stdout.decode("utf-8-sig"))
            self.assertEqual(Path(data["Target"]), new_exe)
            icon_path, index = data["Icon"].rsplit(",", 1)
            self.assertEqual(index.strip(), "0")
            self.assertEqual(Path(icon_path).read_bytes(), icon.read_bytes())
