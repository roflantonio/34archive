import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_import import import_channel, source_file
from duplicates import scan
from storage import INDEX, open_database, put_in_trash


def do_nothing(*_args):
    pass


class DesktopImportTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        base = Path(workspace.name).resolve()
        self.export = base / "Telegram"
        self.export.mkdir()
        self.root = base / "archive"
        self.root.mkdir()
        self.source = self.export / "result.json"

    def write_export(self, messages):
        data = {
            "name": "Мой канал",
            "id": 1234567890,
            "type": "private_channel",
            "messages": messages,
        }
        self.source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def media(self, name, content=b"media"):
        path = self.export / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        return path

    def run_import(self, check=do_nothing):
        return import_channel(self.source, self.root, do_nothing, check)

    def test_import_categories_text_and_missing_files(self):
        self.media("photos/пейзаж.jpg", b"photo")
        self.media("video_files/clip.mp4", b"video")
        cover = self.media("video_files/clip.mp4_thumb.jpg", b"auto-generated thumbnail")
        self.media("video_files/loop.mp4", b"animation")
        self.media("voice_messages/sound.ogg", b"voice")
        self.media("files/readme.zip", b"document")
        self.media("stickers/dog.webp", b"sticker")
        self.write_export([
            {"id": 1, "photo": "photos/пейзаж.jpg",
             "text": ["Подпись ", {"type": "bold", "text": "<фото>"}]},
            {"id": 2, "file": "video_files/clip.mp4", "media_type": "video_file",
             "thumbnail": "video_files/clip.mp4_thumb.jpg"},
            {"id": 3, "file": "video_files/loop.mp4", "media_type": "animation"},
            {"id": 4, "file": "voice_messages/sound.ogg", "media_type": "voice_message"},
            {"id": 5, "file": "files/readme.zip"},
            {"id": 6, "file": "stickers/dog.webp", "media_type": "sticker"},
            {"id": 7, "file": "(File exceeds maximum size. Change data exporting settings to download.)"},
        ])

        folder, posts, copied, skipped = self.run_import()
        self.assertEqual((posts, copied, skipped), (7, 6, 1))
        expected = {
            "Изображения": b"photo", "Видео": b"video", "GIF": b"animation",
            "Голосовые": b"voice", "Документы": b"document", "Стикеры": b"sticker",
        }
        for category, content in expected.items():
            saved = list((folder / category).iterdir())
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].read_bytes(), content)
        index = (folder / INDEX).read_text(encoding="utf-8")
        self.assertIn("Подпись &lt;фото&gt;", index)
        self.assertIn("Telegram Desktop пропустил при экспорте", index)
        self.assertTrue((self.export / "photos/пейзаж.jpg").exists())
        self.assertTrue(cover.is_file())
        self.assertNotIn("clip.mp4_thumb.jpg", index)

    def test_reimport_keeps_trash_and_can_fill_previously_missing_files(self):
        first = self.media("video_files/clip.mp4", b"identical content")
        self.media("video_files/copy.mp4", first.read_bytes())
        missing = {"id": 3, "file": "video_files/later.mp4", "media_type": "video_file"}
        self.write_export([
            {"id": 1, "file": "video_files/clip.mp4", "media_type": "video_file"},
            {"id": 2, "file": "video_files/copy.mp4", "media_type": "video_file"},
            missing,
        ])
        folder, _, _, skipped = self.run_import()
        self.assertEqual(skipped, 1)
        groups, errors = scan(self.root, do_nothing, do_nothing)
        self.assertFalse(errors)
        self.assertEqual(len(groups), 1)
        self.assertTrue(groups[0].exact)
        candidate = groups[0].files[1].path
        put_in_trash(self.root, [candidate])

        self.media("video_files/renamed.mp4", first.read_bytes())
        self.media("video_files/later.mp4", b"new file")
        self.write_export([
            {"id": 1, "file": "video_files/renamed.mp4", "media_type": "video_file"},
            {"id": 2, "file": "video_files/renamed.mp4", "media_type": "video_file"},
            missing,
        ])
        _, _, copied, skipped = self.run_import()
        self.assertEqual((copied, skipped), (1, 0))
        self.assertFalse(candidate.exists())
        self.assertEqual(len(list((folder / "Видео").iterdir())), 2)
        with closing(open_database(folder)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 3)

    def test_rejects_paths_outside_export_and_wrong_export_format(self):
        secret = self.export.parent / "external.txt"
        secret.write_text("outside", encoding="utf-8")
        for reference in ("../external.txt", r"..\external.txt", r"C:\external.txt",
                          r"\\server\share\file", "local.txt:stream", str(secret)):
            with self.subTest(reference=reference):
                with self.assertRaises(ValueError):
                    source_file(self.export, reference)
        self.source.write_text('{"chats": {"list": []}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "откройте нужный канал"):
            self.run_import()

    def test_interrupted_copy_can_be_retried(self):
        self.media("files/large.zip", b"z" * (1024 * 1024 + 17))
        self.write_export([{"id": 1, "file": "files/large.zip"}])
        attempts = 0

        def stop_after_first_chunk():
            nonlocal attempts
            attempts += 1
            if attempts == 5:
                raise InterruptedError("cancelled during copy")

        with self.assertRaises(InterruptedError):
            self.run_import(stop_after_first_chunk)
        folder = self.root / "Канал 1234567890 (экспорт)"
        self.assertEqual(list((folder / "Документы").iterdir()), [])
        self.assertEqual(self.run_import()[2:], (1, 0))
        self.assertEqual(next((folder / "Документы").iterdir()).stat().st_size, 1024 * 1024 + 17)
