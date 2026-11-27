"""Import a single channel exported by Telegram Desktop as JSON."""

import json
import mimetypes
import time
from contextlib import closing
from pathlib import Path, PureWindowsPath

from storage import (
    IMPORTED_CHANNEL_SUFFIX, contained, export_index, is_export_thumbnail,
    open_database, safe_name, save_setting,
)

MEDIA_FIELDS = (
    ("photo", "Изображения", "Фото"),
    ("file", None, "Файл"),
    ("contact_vcard", "Документы", "Контакт"),
)
MEDIA_CATEGORIES = {
    "animation": "GIF",
    "sticker": "Стикеры",
    "video_message": "Видеокружки",
    "voice_message": "Голосовые",
    "video_file": "Видео",
    "audio_file": "Аудио",
}
SKIPPED_BY_DESKTOP = (
    "(File unavailable, please try again later)",
    "(File exceeds maximum size. Change data exporting settings to download.)",
    "(File not included. Change data exporting settings to download.)",
)


def read_channel(source):
    try:
        with source.open(encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("Выберите result.json из экспорта Telegram Desktop в формате JSON.") from error
    if (
        not isinstance(data, dict)
        or data.get("type") not in ("public_channel", "private_channel")
        or not positive_id(data.get("id"))
        or not isinstance(data.get("messages"), list)
    ):
        raise ValueError("В Telegram Desktop откройте нужный канал и экспортируйте его историю в формате JSON.")
    return data


def positive_id(value):
    return type(value) is int and 0 < value < 2**63


def text_content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(text_content(part.get("text")) if isinstance(part, dict) else text_content(part)
                       for part in value)
    return ""


def source_file(root, reference):
    if not isinstance(reference, str) or not reference:
        raise ValueError("путь к файлу отсутствует")
    if reference.endswith(SKIPPED_BY_DESKTOP):
        raise ValueError("Telegram Desktop пропустил при экспорте")
    candidate = PureWindowsPath(reference)
    if candidate.anchor or any(
        part == ".." or ":" in part or "\x00" in part for part in candidate.parts
    ):
        raise ValueError("путь вне папки экспорта")
    try:
        path = contained(root, Path(*candidate.parts))
    except (OSError, ValueError, RuntimeError) as error:
        raise ValueError("путь вне папки экспорта или содержит ссылку") from error
    if not path.is_file():
        raise ValueError("файл отсутствует в папке экспорта")
    return path


def file_category(post, path):
    media_type = post.get("media_type")
    if isinstance(media_type, str) and media_type in MEDIA_CATEGORIES:
        return MEDIA_CATEGORIES[media_type]
    if path.suffix.lower() == ".gif":
        return "GIF"
    mime = post.get("mime_type")
    if not isinstance(mime, str) or mime == "application/octet-stream":
        mime = mimetypes.guess_type(path.name)[0] or ""
    mime = mime.lower()
    if mime == "image/gif":
        return "GIF"
    for kind, category in (("video/", "Видео"), ("audio/", "Аудио"), ("image/", "Изображения")):
        if mime.startswith(kind):
            return category
    return "Документы"


def copy_attachment(source, target, report, check):
    part = contained(target.parent, f".{target.name}.part")
    total = source.stat().st_size
    received = 0
    last_update = time.monotonic()
    try:
        with source.open("rb") as incoming, part.open("wb") as outgoing:
            for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                check()
                outgoing.write(chunk)
                received += len(chunk)
                now = time.monotonic()
                if now - last_update >= 0.2:
                    report(f"Копирование · {source.name}", received, total)
                    last_update = now
        check()
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def import_post(folder, source_root, db, post, report, check):
    post_id = post["id"]
    previous = db.execute("SELECT files FROM posts WHERE id = ?", (post_id,)).fetchone()
    files = {} if previous is None else {
        Path(path).name.split("_", 2)[1]: path for path in json.loads(previous[0])
        if not is_export_thumbnail(folder, Path(path))
    }
    copied = 0
    skipped = []
    for index, (field, category, label) in enumerate(MEDIA_FIELDS, 1):
        key = str(index)
        if field not in post or key in files:
            continue
        try:
            source = source_file(source_root, post[field])
        except ValueError as error:
            skipped.append(f"{label} · {error}")
            continue

        group = category or file_category(post, source)
        name = safe_name(source.name, ".vcf" if field == "contact_vcard" else ".bin")
        relative = f"{group}/{post_id:08d}_{key}_{name}"
        target = contained(folder, relative)
        target.parent.mkdir(exist_ok=True)
        if not target.is_file():
            copy_attachment(source, target, report, check)
            copied += 1
        files[key] = relative

    text = text_content(post.get("text")) or text_content(post.get("text_entities"))
    details = "\n".join(skipped)
    if post.get("type") == "unsupported":
        details = "Telegram Desktop отметил эту публикацию как неподдерживаемую."
    date = post.get("date")
    db.execute(
        "INSERT OR REPLACE INTO posts VALUES (?, ?, ?, ?, ?, ?, ?)",
        (post_id, date if isinstance(date, str) else "", text, None,
         json.dumps(list(files.values()), ensure_ascii=False), details, None),
    )
    db.commit()
    return copied, bool(skipped)


def import_channel(source, root, report, check):
    source = source.resolve()
    check()
    data = read_channel(source)
    check()
    channel_id = data["id"]
    folder = contained(root, f"Канал {channel_id}{IMPORTED_CHANNEL_SUFFIX}")
    folder.mkdir(parents=True, exist_ok=True)
    posts = files = skipped_posts = 0
    messages = data["messages"]
    with closing(open_database(folder)) as db:
        name = data.get("name")
        save_setting(db, "title", name if isinstance(name, str) and name else f"Канал {channel_id}")
        save_setting(db, "channel_id", channel_id)
        db.commit()
        try:
            for index, post in enumerate(messages, 1):
                check()
                if not isinstance(post, dict) or not positive_id(post.get("id")):
                    raise ValueError(f"Некорректная публикация в result.json (запись {index}).")
                copied, skipped = import_post(folder, source.parent, db, post, report, check)
                posts += 1
                files += copied
                skipped_posts += skipped
                if index % 25 == 0 or index == len(messages):
                    report(f"Импорт публикаций · {index} / {len(messages)}", index, len(messages))
        finally:
            report("Обновление списка публикаций…")
            export_index(folder, db)
    return folder, posts, files, skipped_posts
