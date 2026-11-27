import json
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from duplicates import media_paths
from media_library import CARD_GAP, NO_DATE, collect_media, date_in_name, shelf_layout
from picture_viewer import AUTO, FRAMED, WHOLE, fitted_size, uses_frame, viewport_size
from storage import open_database, register_media, removed_media, save_removed_media


class MediaLibraryTests(unittest.TestCase):
    def test_larger_viewport_displays_more_complete_rows_and_columns(self):
        small = shelf_layout(680, 414)
        large = shelf_layout(1600, 820)
        self.assertGreater(large[0], small[0])
        self.assertGreater(large[2], small[2])
        for width, height in ((680, 414), (680, 800), (1600, 820), (3500, 1800)):
            columns, (card_width, card_height), count = shelf_layout(width, height)
            self.assertLessEqual(columns * (card_width + CARD_GAP) + CARD_GAP, width)
            self.assertEqual(count % columns, 0)
            self.assertLessEqual(count // columns * (card_height + CARD_GAP) + CARD_GAP, height)

    def test_cleared_files_stay_on_disk_and_can_be_added_individually(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / "Канал Тест" / "Изображения"
            folder.mkdir(parents=True)
            first, second, new = (folder / name for name in ("a.jpg", "b.jpg", "new.jpg"))
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            save_removed_media(root, {path.relative_to(root).as_posix() for path in (first, second)})
            self.assertEqual(collect_media(root, lambda: None), [])
            self.assertEqual(set(media_paths(root, include_removed=True)), {first, second})
            self.assertEqual(list(media_paths(root)), [])
            self.assertEqual(first.read_bytes(), b"first")
            self.assertEqual(second.read_bytes(), b"second")
            new.write_bytes(b"new")
            self.assertEqual([item.path for item in collect_media(root, lambda: None)], [new])
            with register_media(root) as register:
                register((first,))
            self.assertEqual({item.path for item in collect_media(root, lambda: None)}, {first, new})
            self.assertEqual(removed_media(root), {second.relative_to(root).as_posix()})

    def test_dates_in_telegram_filenames(self):
        self.assertEqual(date_in_name("00001234_2_video_2@19-01-2026_04-43-49.mp4"),
                         datetime(2026, 1, 19, 4, 43, 49))
        self.assertEqual(date_in_name("photo_2025-08-07.jpg"), datetime(2025, 8, 7))
        self.assertIsNone(date_in_name("photo_12@31-02-2026.jpg"))
        self.assertIsNone(date_in_name("photo_2020601.jpg"))

    def test_archive_dates_order_and_legacy_thumbnails(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / "Канал 1234567890 (экспорт)"
            images = folder / "Изображения"
            images.mkdir(parents=True)
            named = images / "00000001_1_photo_1@19-01-2026_04-43-49.jpg"
            dated = images / "00000002_1_фото.jpg"
            unknown = images / "00000003_1_другое фото.jpg"
            cover = images / "00000002_4_video_2@19-01-2026_04-43-49.mp4_thumb.jpg"
            for path in (named, dated, unknown, cover):
                path.touch()
            with closing(open_database(folder)) as db, db:
                for post_id, date, path in (
                    (1, "2025-11-22T18:30:00+00:00", named),
                    (2, "2024-05-11T10:20:00", dated),
                ):
                    db.execute("INSERT INTO posts VALUES (?, ?, '', NULL, ?, '', NULL)",
                               (post_id, date, json.dumps([path.relative_to(folder).as_posix()])))
            media = collect_media(root, lambda: None)
            self.assertEqual([item.path for item in media], [named, dated, unknown])
            self.assertEqual([item.day for item in media], ["19.01.2026", "11.05.2024", NO_DATE])
            self.assertTrue(cover.is_file())

    def test_long_image_uses_scrollable_four_by_three_frame(self):
        tall = (1170, 8000)
        framed = uses_frame(AUTO, tall)
        self.assertTrue(framed)
        self.assertFalse(uses_frame(AUTO, (1170, 1600)))
        self.assertFalse(uses_frame(WHOLE, tall))
        self.assertTrue(uses_frame(FRAMED, (1170, 1600)))
        for available in ((901, 595), (403, 700), (1200, 500)):
            width, height = viewport_size(available, framed)
            self.assertEqual(width * 3, height * 4)
            self.assertLessEqual(width, available[0])
            self.assertLessEqual(height, available[1])
            picture_width, picture_height = fitted_size(tall, (width, height), framed)
            self.assertEqual(picture_width, width)
            self.assertGreater(picture_height, height)
            self.assertLessEqual(fitted_size(tall, (width, height), False)[1], height)
