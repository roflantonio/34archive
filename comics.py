"""Ordered comics stored as references to images in the archive."""

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from desktop_import import copy_attachment
from duplicates import STILL_EXTENSIONS
from media_library import Media, date_in_name
from picture_viewer import load_picture
from storage import atomic_text, contained, safe_name

FILE = ".34archive-comics.json"
PAGES_FOLDER = Path("Канал Комиксы") / "Изображения"


@dataclass
class Comic:
    id: str
    name: str
    pages: list[str] = field(default_factory=list)


def load(root):
    path = contained(root, FILE)
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError("Expected a list")
        comics = [Comic(**row) for row in rows]
        for comic in comics:
            if (not isinstance(comic.id, str) or not isinstance(comic.name, str)
                    or not isinstance(comic.pages, list)
                    or any(not isinstance(page, str) for page in comic.pages)):
                raise ValueError("Invalid comic")
        return comics
    except (TypeError, ValueError, AttributeError) as error:
        raise ValueError("Не удалось прочитать сохранённые комиксы.") from error


def save(root, comics):
    atomic_text(contained(root, FILE), json.dumps([vars(comic) for comic in comics], ensure_ascii=False, indent=2))


def create(comics, name):
    name = name.strip()
    if not name:
        raise ValueError("Укажите название комикса.")
    comic = Comic(uuid.uuid4().hex, name)
    comics.append(comic)
    return comic


def media_for_page(root, relative):
    try:
        path = contained(root, relative)
        if path.is_file():
            return Media(path, date_in_name(path.name))
    except (OSError, ValueError):
        pass
    return None


def add_pages(root, comics, comic, sources, report, check):
    original = list(comic.pages)
    created = []
    try:
        for source in sources:
            check()
            if source.suffix.lower() not in STILL_EXTENSIONS - {".gif"}:
                raise ValueError(f"Для страниц нужны статичные изображения · {source.name}")
            path = source.resolve(strict=True)
            if path.is_relative_to(root):
                path = contained(root, path.relative_to(root))
            else:
                if load_picture(path) is None:
                    raise ValueError(f"Не удалось открыть изображение · {source.name}")
                destination = contained(root, PAGES_FOLDER)
                destination.mkdir(parents=True, exist_ok=True)
                name = uuid.uuid4().hex[:12] + "_" + safe_name(path.name, path.suffix)
                target = contained(root, PAGES_FOLDER / name)
                copy_attachment(path, target, report, check)
                created.append(target)
                path = target
            comic.pages.append(path.relative_to(root).as_posix())
        check()
        save(root, comics)
    except Exception:
        comic.pages[:] = original
        for path in created:
            path.unlink(missing_ok=True)
        raise


def relink(root, replacements):
    """Preserve every comic page slot when one identical archive copy supersedes another."""
    if not replacements:
        return
    comics = load(root)
    changed = False
    for comic in comics:
        updated = [replacements.get(page, page) for page in comic.pages]
        if updated != comic.pages:
            comic.pages = updated
            changed = True
    if changed:
        save(root, comics)
