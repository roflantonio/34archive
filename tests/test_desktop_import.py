import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_import import import_channel, import_export_files, source_file
from duplicates import media_paths, scan
from storage import INDEX, open_database, put_in_trash, refresh_indexes, removed_media, save_removed_media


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

    def test_import_registers_its_attachments_again_after_clearing(self):
        self.media("photos/первый.jpg", b"first")
        self.media("photos/второй.jpg", b"second")
        first_post = {"id": 1, "photo": "photos/первый.jpg"}
        self.write_export([first_post, {"id": 2, "photo": "photos/второй.jpg"}])
        folder, *_ = self.run_import()
        raw, *_ = import_export_files(self.export, self.root, do_nothing, do_nothing)
        all_files = set(media_paths(self.root))
        self.assertEqual(len(all_files), 4)
        save_removed_media(self.root, {path.relative_to(self.root).as_posix() for path in all_files})
        self.write_export([first_post])
        self.assertEqual(self.run_import()[2], 0)
        self.assertEqual(list(media_paths(self.root)), [folder / "Изображения" / "00000001_1_первый.jpg"])
        self.assertEqual(import_export_files(self.export, self.root, do_nothing, do_nothing)[2], 0)
        visible = set(media_paths(self.root))
        self.assertEqual(len(visible), 3)
        self.assertTrue(all(path in visible for path in all_files if path.is_relative_to(raw)))
        self.assertEqual(len(removed_media(self.root)), 1)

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


    def test_accepts_telegram_hex_escapes_without_changing_literal_backslashes(self):
        content = r"""{"name":"Channel","id":1234567890,"type":"private_channel",
            "messages":[{"id":1,"text":"\x3Ccaption> \\x3c"}]}"""
        self.source.write_text(content, encoding="utf-8")
        folder, posts, _, _ = self.run_import()
        self.assertEqual(posts, 1)
        self.assertIn(r"&lt;caption&gt; \x3c", (folder / INDEX).read_text(encoding="utf-8"))
        self.assertEqual(self.source.read_text(encoding="utf-8"), content)

    def test_import_utf16_export(self):
        self.write_export([{"id":1,"text":"Канал"}])
        text = self.source.read_text(encoding="utf-8")
        self.source.write_text(text, encoding="utf-16")
        folder, posts, _, _ = self.run_import()
        self.assertEqual(posts, 1)
        self.assertIn("Канал", (folder / INDEX).read_text(encoding="utf-8"))

    def test_media_recovery_keeps_originals_and_avoids_telegram_thumbnails(self):
        broken = '{"type":"private_channel","id":1234567890,"messages":[{"id":'
        self.source.write_text(broken, encoding="utf-8")
        photo = self.media("photos/photo_1@19-01-2026_05-10-00.jpg", b"image")
        self.media("video_files/video.mp4", b"video")
        thumbnail = self.media("video_files/video.mp4_thumb.jpg", b"cover")
        self.media("photos/real_thumb.jpg", b"real image")
        self.media("animations/loop.mp4", b"animation")
        self.media("files/part.tmp", b"incomplete")

        with self.assertRaisesRegex(ValueError, "неполный.*строка.*Только файлы"):
            self.run_import()
        folder, found, copied = import_export_files(self.export, self.root, do_nothing, do_nothing)
        self.assertEqual((found, copied), (4, 4))
        self.assertEqual((folder / "Изображения" / photo.name).read_bytes(), b"image")
        self.assertEqual((folder / "Видео" / "video.mp4").read_bytes(), b"video")
        self.assertEqual((folder / "GIF" / "loop.mp4").read_bytes(), b"animation")
        self.assertFalse((folder / "Видео" / thumbnail.name).exists())
        self.assertTrue(thumbnail.is_file())
        self.assertEqual(self.source.read_text(encoding="utf-8"), broken)
        self.assertEqual(import_export_files(self.export, self.root, do_nothing, do_nothing)[1:], (4, 0))

        put_in_trash(self.root, [folder / "Изображения" / photo.name])
        self.assertEqual(import_export_files(self.export, self.root, do_nothing, do_nothing)[2], 0)
        self.assertFalse((folder / "Изображения" / photo.name).exists())
        self.assertEqual(refresh_indexes([folder]), [])
        self.assertFalse((folder / INDEX).exists())
