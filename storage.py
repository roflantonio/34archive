"""Local archive, publication index and recoverable file moves."""

import html
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

CATEGORIES = (
    "Изображения", "GIF", "Видео", "Видеокружки", "Аудио", "Голосовые",
    "Стикеры", "Документы",
)
LIBRARY_TYPES = ("Изображения", "GIF", "Видео")
LIBRARY_FOLDERS = (*LIBRARY_TYPES, "Видеокружки")
TRASH = ".34archive-trash"
REMOVED_MEDIA = ".34archive-removed-media.json"
INDEX = "Публикации.html"
IMPORTED_CHANNEL_SUFFIX = " (экспорт)"
FILES_EXPORT_SUFFIX = " (файлы экспорта)"
BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')


def safe_name(name, default_ext):
    name = BAD_FILENAME.sub("_", name or "").strip(" .")
    suffix = Path(name).suffix
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix):
        suffix = default_ext
        stem = name
    else:
        stem = name[:-len(suffix)]
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix or ""):
        suffix = ".bin"
    stem = stem.encode("utf-16-le", "ignore")[:144].decode("utf-16-le", "ignore").strip(" .")
    return (stem or "файл") + suffix


def channel_folders(root):
    if root.is_dir():
        for folder in sorted(root.glob("Канал *")):
            if folder.is_dir() and folder.resolve() == folder:
                yield folder


def is_export_thumbnail(folder, path):
    # Version 1.1 used slot four for Telegram Desktop's generated thumbnails.
    if path.name.lower().endswith(("_thumb.jpg", "_thumb.jpeg", "_thumb.png", "_thumb.webp")):
        stem = path.stem.rsplit("_", 1)[0]
        if Path(stem).suffix.lower() in {".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif"}:
            return True
    return (
        folder.name.endswith(IMPORTED_CHANNEL_SUFFIX)
        and path.parent.name == "Изображения"
        and re.match(r"^[0-9]{8,}_4_", path.name) is not None
    )


@contextmanager
def archive_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".34archive.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            if lock.seek(0, os.SEEK_END) == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise RuntimeError("С этой папкой уже работает другое окно 34archive.") from error
        else:
            import fcntl

            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError("С этой папкой уже работает другое окно 34archive.") from error
        yield


def contained(root, relative):
    path = root / relative
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError("Путь выходит за пределы папки архива или содержит ссылку.")
    return path


def atomic_text(path, content):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def removed_media(root):
    try:
        items = json.loads(contained(root, REMOVED_MEDIA).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
        raise ValueError("Не удалось прочитать состояние медиатеки.")
    return set(items)


def save_removed_media(root, paths):
    state = contained(root, REMOVED_MEDIA)
    if paths:
        atomic_text(state, json.dumps(sorted(paths), ensure_ascii=False))
    else:
        state.unlink(missing_ok=True)


@contextmanager
def register_media(root):
    """Add files back to the catalogue when the user explicitly loads them."""
    removed = removed_media(root)
    remaining = removed.copy()

    def add(paths):
        if not remaining:
            return
        for path in paths:
            if path.is_relative_to(root):
                key = path.relative_to(root).as_posix()
                if key in remaining and path.is_file():
                    remaining.remove(key)

    try:
        yield add
    finally:
        if remaining != removed:
            save_removed_media(root, remaining)


def open_database(folder):
    db = sqlite3.connect(contained(folder, ".34archive.sqlite3"))
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = NORMAL")
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    db.execute(
        """CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY,
            date TEXT NOT NULL,
            text TEXT NOT NULL,
            album INTEGER,
            files TEXT NOT NULL,
            details TEXT NOT NULL,
            error TEXT
        )"""
    )
    return db


def setting(db, key, default):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def save_setting(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))


def export_index(folder, db):
    title = html.escape(setting(db, "title", folder.name))
    channel_id = setting(db, "channel_id", "")
    username = setting(db, "username", "")
    base_url = f"https://t.me/{username}" if username else f"https://t.me/c/{channel_id}"
    index = contained(folder, INDEX)
    temporary = contained(folder, INDEX + ".tmp")
    with temporary.open("w", encoding="utf-8") as out:
        out.write(
            '<!doctype html><html lang="ru"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{title} · Публикации</title>"
            '<style>body{font:16px system-ui;max-width:800px;margin:32px auto;padding:0 18px;'
            'color:#172433;background:#f4f7fb} article{background:white;border:1px solid #dce5ef;'
            'border-radius:12px;padding:16px;margin:12px 0} p{white-space:pre-wrap;'
            'overflow-wrap:anywhere} a{color:#205993} small, time{color:#526477}</style>'
            f"<h1>{title}</h1><p>Публикации в порядке от новых к старым.</p>"
        )
        rows = db.execute(
            "SELECT id, date, text, album, files, details, error FROM posts ORDER BY id DESC"
        )
        for post_id, date, text, album, files, details, error in rows:
            source = html.escape(f"{base_url}/{post_id}", quote=True)
            out.write(
                f'<article id="post-{post_id}"><time>{html.escape(date.replace("T", " "))}</time>'
                f' · <a href="{source}">Пост {post_id} в Telegram</a>'
            )
            if album:
                out.write(f" · <small>Альбом {album}</small>")
            if text:
                out.write(f"<p>{html.escape(text)}</p>")
            if details:
                out.write(f"<p>{html.escape(details)}</p>")
            for name in json.loads(files):
                if is_export_thumbnail(folder, Path(name)):
                    continue
                file = contained(folder, name)
                label = html.escape(file.name)
                if file.is_file():
                    out.write(f'<div><a href="{quote(name)}">{label}</a></div>')
                else:
                    out.write(f"<div>{label} <small>· файл перемещён или отсутствует</small></div>")
            if error:
                out.write(f"<p>Ошибка загрузки · {html.escape(error)}</p>")
            out.write("</article>")
        out.write("</html>")
    temporary.replace(index)


def refresh_indexes(folders):
    failures = []
    for folder in sorted(set(folders)):
        if folder.name.endswith(FILES_EXPORT_SUFFIX):
            continue
        if (folder / ".34archive.sqlite3").is_file():
            try:
                with closing(open_database(folder)) as db:
                    export_index(folder, db)
            except (OSError, ValueError, sqlite3.Error) as error:
                failures.append(f"{folder.name} · не обновился список публикаций · {error}")
    return failures


def put_in_trash(root, paths):
    trash = contained(root, TRASH)
    trash.mkdir(exist_ok=True)
    moved, errors = [], []
    for path in paths:
        relative = path.relative_to(root)
        try:
            source = contained(root, relative)
            entry = trash / uuid.uuid4().hex
            entry.mkdir()
            atomic_text(entry / "origin.json", json.dumps(relative.as_posix(), ensure_ascii=False))
            source.rename(entry / "file")
            moved.append(relative)
        except (OSError, ValueError) as error:
            errors.append(f"{relative} · {error}")
    return moved, errors


def trash_entries(root):
    trash = contained(root, TRASH)
    entries = []
    if trash.is_dir():
        for entry in trash.iterdir():
            if entry.resolve() != entry or not (entry / "file").is_file():
                continue
            try:
                relative = json.loads((entry / "origin.json").read_text(encoding="utf-8"))
                path = contained(root, relative)
                entries.append((entry, path.relative_to(root)))
            except (OSError, ValueError, TypeError):
                continue
    return sorted(entries, key=lambda record: str(record[1]).casefold())


def restore_files(root, entries):
    restored, errors = [], []
    for entry, relative in entries:
        try:
            path = contained(root, relative)
            if path.exists():
                raise FileExistsError("По исходному пути уже есть файл.")
            path.parent.mkdir(parents=True, exist_ok=True)
            contained(root, (entry / "file").relative_to(root)).rename(path)
            restored.append(relative)
            (entry / "origin.json").unlink()
            entry.rmdir()
        except (OSError, ValueError) as error:
            errors.append(f"{relative} · {error}")
    return restored, errors


def purge_files(root, entries=None):
    removed, errors = [], []
    current = trash_entries(root)
    available = set(current)
    if entries is None:
        entries = current
    for entry, relative in entries:
        if (entry, relative) not in available:
            errors.append(f"{relative} · файл уже покинул корзину.")
            continue
        try:
            contained(root, (entry / "file").relative_to(root)).unlink()
            removed.append(relative)
            (entry / "origin.json").unlink()
            entry.rmdir()
        except (OSError, ValueError) as error:
            errors.append(f"{relative} · {error}")
    return removed, errors
