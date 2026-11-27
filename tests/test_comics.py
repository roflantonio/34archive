import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

import comics
import duplicates
from media_library import collect_media
from storage import archive_lock, restore_files, trash_entries


def ignore(*_):
    pass


class ComicTests(unittest.TestCase):
    def test_add_order_and_rollback(self):
        with TemporaryDirectory() as tmp:
            sandbox = Path(tmp).resolve()
            root = sandbox / "archive"
            first = sandbox / "Страница 1.png"
            second = sandbox / "Страница 2.png"
            for path in first, second:
                Image.new("RGB", (32, 60), "navy").save(path)
            with archive_lock(root):
                books = []
                book = comics.create(books, "История")
                comics.add_pages(root, books, book, (second, first), ignore, ignore)
                self.assertTrue(book.pages[0].endswith(second.name))
                self.assertTrue(book.pages[1].endswith(first.name))
                comics.add_pages(root, books, book, (root / book.pages[1],), ignore, ignore)
                self.assertEqual(book.pages[1], book.pages[2])
                before = list(book.pages)
                with self.assertRaises(ValueError):
                    comics.add_pages(root, books, book, (first, sandbox / "notes.txt"), ignore, ignore)
                self.assertEqual(book.pages, before)
                self.assertEqual(len(list((root / comics.PAGES_FOLDER).iterdir())), 2)
                self.assertEqual(comics.load(root)[0].pages, before)

    def test_automatic_duplicates_keep_exact_comic_references_and_allow_restoring_similar_pages(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            images = root / "Канал Тест" / "Изображения"
            images.mkdir(parents=True)
            keeper = images / "a.png"
            copied = images / "b.png"
            similar = images / "c.png"
            Image.new("RGB", (64, 64), (10, 9, 30)).save(keeper)
            copied.write_bytes(keeper.read_bytes())
            Image.new("RGB", (48, 48), (10, 9, 33)).save(similar)
            with archive_lock(root):
                groups, errors = duplicates.scan(root, ignore, ignore)
                self.assertEqual(errors, [])
                exact = next(group for group in groups if group.exact)
                keep, copy = [file.path.relative_to(root) for file in exact.files]
                books = []
                book = comics.create(books, "История")
                comics.add_pages(root, books, book, (root / copy, similar, root / copy), ignore, ignore)
                remaining, moved, errors = duplicates.move_duplicates_to_trash(root, groups, ignore, ignore)
                self.assertEqual(errors, [])
                self.assertEqual(set(moved), {copy, similar.relative_to(root)})
                self.assertFalse(remaining)
                self.assertEqual(comics.load(root)[0].pages, [
                    keep.as_posix(), similar.relative_to(root).as_posix(), keep.as_posix()
                ])
                self.assertTrue((root / keep).is_file())
                self.assertFalse((root / copy).exists())
                self.assertFalse(similar.exists())
                restored, errors = restore_files(root, trash_entries(root))
                self.assertFalse(errors)
                self.assertEqual(set(restored), set(moved))
                self.assertTrue(similar.is_file())

    def test_media_types_hide_non_media_and_sidecars(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = {
                "Изображения/photo.jpg": "Изображения",
                "Изображения/exported.gif": "GIF",
                "GIF/telegram.mp4": "GIF",
                "Видео/movie.mp4": "Видео",
                "Видеокружки/round.mp4": "Видео",
                "Изображения/movie.mp4_thumb.jpg": None,
                "Стикеры/sticker.webp": None,
                "Документы/manual.pdf": None,
                "Аудио/song.mp3": None,
            }
            for relative in paths:
                path = root / "Канал Тест" / relative
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
            self.assertEqual(
                {f"{item.path.parent.name}/{item.path.name}": item.category for item in collect_media(root, ignore)},
                {name: category for name, category in paths.items() if category},
            )
