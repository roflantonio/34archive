from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import shutil
import unittest

from PIL import Image, ImageDraw, PngImagePlugin
from telethon import types

import duplicates
import telegram_archive as telegram
from storage import (
    INDEX, open_database, purge_files, put_in_trash, removed_media, restore_files, save_removed_media,
    setting, trash_entries,
)


def do_nothing(*_args):
    pass


def message(post_id, text, media=None):
    return types.Message(
        id=post_id,
        peer_id=types.PeerChannel(1234567890),
        date=datetime(2026, 11, 27, tzinfo=timezone.utc),
        message=text,
        media=media,
    )


def document(mime, *attributes):
    return types.Document(
        id=123, access_hash=456, file_reference=b"reference",
        date=datetime(2026, 11, 27, tzinfo=timezone.utc),
        mime_type=mime, size=4, dc_id=2, attributes=list(attributes),
    )


class OfflineClient:
    def __init__(self, posts):
        self.posts = posts
        self.downloads = 0
        self.fail_first = False

    async def iter_messages(self, channel, *, reverse, min_id):
        for post in self.posts:
            if post.id > min_id:
                yield post

    async def get_messages(self, channel, *, ids):
        return [next((post for post in self.posts if post.id == post_id), None) for post_id in ids]

    async def download_media(self, source, *, file, progress_callback):
        self.downloads += 1
        file.write(b"data")
        if self.fail_first:
            self.fail_first = False
            raise TimeoutError()
        progress_callback(4, 4)
        return file


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    def test_link_and_categories(self):
        self.assertEqual(telegram.parse_channel("t.me/s/example/42"), ("name", "@example"))
        self.assertEqual(telegram.parse_channel("https://t.me/c/1234567890/42"), ("id", 1234567890))
        self.assertEqual(telegram.parse_channel("-1001234567890"), ("id", 1234567890))
        self.assertEqual(telegram.parse_channel("https://t.me/+ABC-def"), ("invite", "ABC-def"))
        with self.assertRaises(ValueError):
            telegram.parse_channel("https://example.com/not-telegram")
        animated = document("video/mp4", types.DocumentAttributeAnimated())
        self.assertEqual(telegram.document_kind(animated), ("GIF", "файл.mp4"))
        voice = document("audio/ogg", types.DocumentAttributeAudio(duration=2, voice=True))
        self.assertEqual(telegram.document_kind(voice), ("Голосовые", "файл.ogg"))
        self.assertNotIn("/", telegram.safe_name("../file.jpg", ".bin"))

    async def test_resume_retry_and_keep_archived_posts(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            channel = SimpleNamespace(id=1234567890, title="Мой канал", username="example")
            media = types.MessageMediaDocument(document=document("video/mp4", types.DocumentAttributeAnimated()))
            client = OfflineClient([message(1, "<script>текст</script>"), message(2, "Подпись", media)])
            client.fail_first = True
            folder, posts, files, errors = await telegram.download(client, channel, root, do_nothing, do_nothing)
            self.assertEqual((posts, files, errors), (2, 0, 1))
            self.assertEqual(list((folder / "GIF").iterdir()), [])
            html = (folder / INDEX).read_text(encoding="utf-8")
            self.assertIn("&lt;script&gt;текст&lt;/script&gt;", html)

            client.posts.append(message(3, "Новый пост"))
            _, posts, files, errors = await telegram.download(client, channel, root, do_nothing, do_nothing)
            self.assertEqual((posts, files, errors), (1, 1, 0))
            self.assertEqual(client.downloads, 2)
            with closing(open_database(folder)) as db:
                self.assertEqual(setting(db, "last_id", "0"), "3")
                self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 3)
            media_path = next((folder / "GIF").iterdir())
            self.assertEqual(media_path.read_bytes(), b"data")
            save_removed_media(root, {media_path.relative_to(root).as_posix()})
            await telegram.download(client, channel, root, do_nothing, do_nothing)
            self.assertEqual(removed_media(root), set())
            self.assertEqual(media_path.read_bytes(), b"data")
            put_in_trash(root, [media_path])
            await telegram.download(client, channel, root, do_nothing, do_nothing)
            self.assertFalse(media_path.exists())
            self.assertEqual(client.downloads, 2)

    async def test_stop_mid_file_leaves_previous_checkpoint(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            channel = SimpleNamespace(id=1234567890, title="Мой канал", username=None)
            media = types.MessageMediaDocument(document=document("video/mp4"))
            client = OfflineClient([message(1, "Текст"), message(2, "", media)])

            def stop():
                if client.downloads:
                    raise InterruptedError()

            with self.assertRaises(InterruptedError):
                await telegram.download(client, channel, root, do_nothing, stop)
            folder = root / "Канал 1234567890"
            self.assertEqual(list((folder / "Видео").iterdir()), [])
            with closing(open_database(folder)) as db:
                self.assertEqual(setting(db, "last_id", "0"), "1")


class DuplicateTests(unittest.TestCase):
    def test_automatic_cleanup_prefers_resolution_then_file_size(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            photos = root / "Канал Тест" / "Изображения"
            photos.mkdir(parents=True)
            small = photos / "a-small.bmp"
            small_copy = photos / "a-copy.bmp"
            large = photos / "b-large.png"
            keeper = photos / "c-large-with-metadata.png"
            different = photos / "d-unrelated.png"
            image = Image.new("RGB", (96, 96), "navy")
            image.resize((48, 48)).save(small)
            shutil.copy2(small, small_copy)
            image.save(large)
            metadata = PngImagePlugin.PngInfo()
            metadata.add_text("Description", "Large matching image with more file bytes")
            image.save(keeper, pnginfo=metadata)
            Image.new("RGB", (96, 96), "lime").save(different)
            self.assertGreater(small.stat().st_size, keeper.stat().st_size)
            self.assertGreater(keeper.stat().st_size, large.stat().st_size)

            groups, errors = duplicates.scan(root, do_nothing, do_nothing)
            self.assertFalse(errors)
            self.assertEqual(next(group for group in groups if not group.exact).files[0].path, keeper)
            remaining, moved, errors = duplicates.move_duplicates_to_trash(root, groups, do_nothing, do_nothing)
            self.assertFalse(remaining or errors)
            self.assertEqual(set(moved), {file.relative_to(root) for file in (small, small_copy, large)})
            self.assertEqual(set(photos.iterdir()), {keeper, different})

            removed, errors = purge_files(root)
            self.assertEqual(set(removed), set(moved))
            self.assertFalse(errors or trash_entries(root))
            self.assertEqual(set(photos.iterdir()), {keeper, different})

    def test_exact_near_and_trash(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            photos = root / "Канал 123" / "Изображения"
            photos.mkdir(parents=True)
            first = photos / "a.png"
            copy = photos / "b.png"
            resized = photos / "c.jpg"
            different = photos / "d.png"

            image = Image.new("RGB", (360, 200), "#d6deec")
            draw = ImageDraw.Draw(image)
            draw.rectangle((15, 12, 182, 149), fill="#3b5580")
            draw.ellipse((114, 43, 288, 183), fill="#a24450")
            draw.line((3, 191, 295, 13), fill="#423865", width=14)
            image.save(first)
            shutil.copy2(first, copy)
            image.resize((270, 150)).save(resized, quality=89)
            Image.new("RGB", (360, 200), "green").save(different)

            groups, errors = duplicates.scan(root, do_nothing, do_nothing)
            self.assertFalse(errors)
            self.assertEqual([(group.exact, len(group.files)) for group in groups], [(True, 2), (False, 2)])
            self.assertEqual({file.path for file in groups[0].files}, {first, copy})
            self.assertEqual({file.path for file in groups[1].files}, {first, resized})

            moved, errors = put_in_trash(root, [copy])
            self.assertFalse(errors)
            self.assertEqual(moved, [copy.relative_to(root)])
            self.assertFalse(copy.exists())
            entries = trash_entries(root)
            copy.write_bytes(b"collision")
            restored, errors = restore_files(root, entries)
            self.assertFalse(restored)
            self.assertTrue(errors)
            self.assertEqual(copy.read_bytes(), b"collision")
            copy.unlink()
            restored, errors = restore_files(root, entries)
            self.assertFalse(errors)
            self.assertEqual(restored, moved)
            self.assertEqual(copy.read_bytes(), first.read_bytes())
            put_in_trash(root, [copy])
            self.assertEqual(purge_files(root, trash_entries(root)), (moved, []))
            self.assertFalse(trash_entries(root))
            self.assertTrue(first.is_file())
