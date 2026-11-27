"""Read Telegram channel history with a local account session."""

import json
import mimetypes
import re
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from urllib.parse import urlsplit

from telethon import TelegramClient, errors, functions, types, utils
from telethon.tl.custom.file import File

from storage import archive_lock, contained, export_index, open_database, save_setting, setting

PUBLIC_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,31}")
BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')


def parse_channel(value):
    value = value.strip()
    if value.startswith("@"):
        value = value[1:]
    elif value.startswith(("t.me/", "telegram.me/")):
        value = "https://" + value
    if "://" in value:
        url = urlsplit(value)
        if url.scheme not in ("https", "http") or url.netloc.lower() not in ("t.me", "telegram.me"):
            raise ValueError("Введите ссылку t.me, имя @канала или ID канала.")
        parts = url.path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "c" and parts[1].isdecimal():
            return "id", int(parts[1])
        if len(parts) >= 2 and parts[0] == "joinchat" and re.fullmatch(r"[\w-]+", parts[1]):
            return "invite", parts[1]
        if parts[0].startswith("+") and re.fullmatch(r"[\w-]+", parts[0][1:]):
            return "invite", parts[0][1:]
        if parts[0] == "s":
            parts.pop(0)
        value = parts[0] if parts else ""
    if re.fullmatch(r"-100[0-9]+", value):
        return "id", int(value[4:])
    if value.isascii() and value.isdecimal():
        return "id", int(value)
    if PUBLIC_NAME.fullmatch(value):
        return "name", "@" + value
    raise ValueError("Введите ссылку t.me, имя @канала или ID канала.")


def is_channel(entity):
    return isinstance(entity, types.Channel) and entity.broadcast


async def channels(client, check):
    result = []
    async for dialog in client.iter_dialogs():
        check()
        if is_channel(dialog.entity):
            result.append((dialog.entity.id, dialog.name, dialog.entity.username))
    return sorted(result, key=lambda channel: channel[1].casefold())


async def resolve_channel(client, value):
    kind, key = parse_channel(value)
    if kind == "invite":
        invite = await client(functions.messages.CheckChatInviteRequest(key))
        if not isinstance(invite, types.ChatInviteAlready):
            raise ValueError("Откройте канал в Telegram и вступите в него перед выгрузкой.")
        entity = invite.chat
    elif kind == "name":
        entity = await client.get_entity(key)
    else:
        try:
            entity = await client.get_entity(types.PeerChannel(key))
        except ValueError:
            async for dialog in client.iter_dialogs():
                if is_channel(dialog.entity) and dialog.entity.id == key:
                    return dialog.entity
            raise ValueError("Канал с таким ID не найден в ваших чатах.") from None
    if not is_channel(entity):
        raise ValueError("Укажите канал Telegram. Группы и личные чаты здесь не выгружаются.")
    return entity


async def sign_in(client, ask):
    phone = utils.parse_phone(ask("Вход в Telegram", "Телефон в международном формате, например +7…"))
    if not phone:
        raise ValueError("Введите телефон в международном формате.")
    response = await client.send_code_request(phone)
    for attempt in range(3):
        prompt = "Введите код, который прислал Telegram."
        if attempt:
            prompt = "Код не подошёл. Введите его ещё раз."
        code = ask("Код Telegram", prompt, secret=True).replace(" ", "").replace("-", "")
        if not code.isdecimal():
            continue
        try:
            await client.sign_in(phone, code, phone_code_hash=response.phone_code_hash)
            return
        except errors.PhoneCodeInvalidError:
            continue
        except errors.SessionPasswordNeededError:
            for attempt in range(3):
                prompt = "Введите пароль двухэтапной аутентификации."
                if attempt:
                    prompt = "Пароль не подошёл. Введите его ещё раз."
                try:
                    await client.sign_in(password=ask("Пароль Telegram", prompt, secret=True))
                    return
                except errors.PasswordHashInvalidError:
                    continue
            raise ValueError("Telegram отклонил пароль.")
    raise ValueError("Telegram отклонил код входа.")


@asynccontextmanager
async def connection(data_dir, api_id, api_hash, ask, check):
    with archive_lock(data_dir):
        client = TelegramClient(
            str(data_dir / "telegram"), api_id, api_hash, timeout=12,
            connection_retries=2, request_retries=2, flood_sleep_threshold=30,
            receive_updates=False, device_model="34archive",
        )
        try:
            await client.connect()
            check()
            if not await client.is_user_authorized():
                await sign_in(client, ask)
            yield client
        finally:
            await client.disconnect()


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


def document_kind(document):
    attributes = document.attributes
    mime = (document.mime_type or "").lower()
    doc = File(document)
    preferred = {
        "video/mp4": ".mp4", "audio/ogg": ".ogg", "application/x-tgsticker": ".tgs",
    }
    suffix = Path(doc.name or "").suffix
    extension = (suffix or preferred.get(mime) or mimetypes.guess_extension(mime) or ".bin").lower()
    if any(isinstance(item, (types.DocumentAttributeSticker, types.DocumentAttributeCustomEmoji)) for item in attributes):
        category = "Стикеры"
    elif mime == "image/gif" or extension == ".gif" or any(
        isinstance(item, types.DocumentAttributeAnimated) for item in attributes
    ):
        category = "GIF"
    elif any(isinstance(item, types.DocumentAttributeVideo) and item.round_message for item in attributes):
        category = "Видеокружки"
    elif mime.startswith("video/") or any(isinstance(item, types.DocumentAttributeVideo) for item in attributes):
        category = "Видео"
    elif any(isinstance(item, types.DocumentAttributeAudio) and item.voice for item in attributes):
        category = "Голосовые"
    elif mime.startswith("audio/") or any(isinstance(item, types.DocumentAttributeAudio) for item in attributes):
        category = "Аудио"
    elif mime.startswith("image/") or extension in {".jpg", ".jpeg", ".png", ".webp", ".avif", ".heic", ".bmp", ".tiff"}:
        category = "Изображения"
    else:
        category = "Документы"
    return category, safe_name(doc.name, extension)


def attachments(message, media=None):
    media = message.media if media is None else media
    if isinstance(media, types.MessageMediaPhoto) and isinstance(media.photo, types.Photo):
        yield "Изображения", "фото.jpg", message if media is message.media else media
    elif isinstance(media, types.MessageMediaDocument) and isinstance(media.document, types.Document):
        category, name = document_kind(media.document)
        yield category, name, message if media is message.media else media
    elif isinstance(media, types.MessageMediaContact):
        yield "Документы", "контакт.vcf", message
    elif isinstance(media, types.MessageMediaWebPage) and isinstance(media.webpage, types.WebPage):
        if isinstance(media.webpage.document, types.Document):
            category, name = document_kind(media.webpage.document)
            yield category, name, media.webpage.document
        if isinstance(media.webpage.photo, types.Photo):
            yield "Изображения", "превью.jpg", media.webpage.photo
    elif isinstance(media, types.MessageMediaPaidMedia):
        for item in media.extended_media:
            if isinstance(item, types.MessageExtendedMedia):
                yield from attachments(message, item.media)


def post_details(media):
    if media is None or isinstance(media, (types.MessageMediaPhoto, types.MessageMediaDocument)):
        return ""
    if isinstance(media, types.MessageMediaPoll):
        poll = media.poll
        return "\n".join([poll.question.text, *(f"• {item.text.text}" for item in poll.answers)])
    if isinstance(media, types.MessageMediaWebPage):
        return getattr(media.webpage, "url", "")
    if isinstance(media, types.MessageMediaContact):
        return f"Контакт · {media.first_name} {media.last_name} · {media.phone_number}"
    if isinstance(media, (types.MessageMediaGeo, types.MessageMediaGeoLive, types.MessageMediaVenue)):
        return f"Место · {getattr(media.geo, 'lat', '')}, {getattr(media.geo, 'long', '')}"
    if isinstance(media, types.MessageMediaPaidMedia):
        return "Платная публикация · сохранены вложения, доступные аккаунту."
    if isinstance(media, types.MessageMediaDice):
        return f"{media.emoticon} · {media.value}"
    return ""


async def save_post(client, folder, db, message, report, check):
    previous = db.execute("SELECT files FROM posts WHERE id = ?", (message.id,)).fetchone()
    downloaded = set(json.loads(previous[0])) if previous else set()
    files = []
    failed = []
    for index, (category, name, source) in enumerate(attachments(message), 1):
        check()
        directory = contained(folder, category)
        directory.mkdir(exist_ok=True)
        relative = f"{category}/{message.id:08d}_{index}_{name}"
        if relative in downloaded:
            files.append(relative)
            continue
        path = contained(folder, relative)
        part = contained(directory, f".{message.id}_{index}.part")
        last_update = 0.0

        def progress(current, total):
            nonlocal last_update
            check()
            now = time.monotonic()
            if now - last_update >= 0.18 or current == total:
                report(f"Пост {message.id} · {category} · {current / 1048576:.1f} МиБ", current, total)
                last_update = now

        try:
            if not path.is_file():
                report(f"Пост {message.id} · {category}", 0, 0)
                with part.open("wb") as out:
                    result = await client.download_media(source, file=out, progress_callback=progress)
                if result is None:
                    failed.append(f"{name} недоступен")
                    continue
                part.replace(path)
            files.append(relative)
        except errors.FloodWaitError:
            raise
        except (errors.RPCError, TimeoutError, ConnectionError) as error:
            failed.append(f"{name} · {type(error).__name__}")
        finally:
            part.unlink(missing_ok=True)

    db.execute(
        "INSERT OR REPLACE INTO posts VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            message.id, message.date.isoformat(), message.message or "", message.grouped_id,
            json.dumps(files, ensure_ascii=False), post_details(message.media),
            "\n".join(failed) or None,
        ),
    )
    return len(files)


async def download(client, channel, root, report, check):
    folder = contained(root, f"Канал {channel.id}")
    folder.mkdir(parents=True, exist_ok=True)
    posts = files = 0
    with closing(open_database(folder)) as db:
        cursor = int(setting(db, "last_id", "0"))
        save_setting(db, "title", channel.title)
        save_setting(db, "username", channel.username or "")
        save_setting(db, "channel_id", channel.id)
        db.commit()
        try:
            pending = [row[0] for row in db.execute("SELECT id FROM posts WHERE error IS NOT NULL ORDER BY id")]
            for start in range(0, len(pending), 100):
                check()
                ids = pending[start:start + 100]
                for post_id, message in zip(ids, await client.get_messages(channel, ids=ids)):
                    check()
                    if isinstance(message, types.Message):
                        files += await save_post(client, folder, db, message, report, check)
                    else:
                        db.execute("UPDATE posts SET error = NULL, details = ? WHERE id = ?",
                                   ("Вложение больше недоступно в Telegram.", post_id))
                    db.commit()
            async for message in client.iter_messages(channel, reverse=True, min_id=cursor):
                check()
                if isinstance(message, types.Message):
                    files += await save_post(client, folder, db, message, report, check)
                    posts += 1
                save_setting(db, "last_id", message.id)
                db.commit()
                if posts % 50 == 0:
                    report(f"Сохранено публикаций за этот запуск · {posts}", 0, 0)
        finally:
            report("Обновление списка публикаций…", 0, 0)
            export_index(folder, db)
        failures = db.execute("SELECT count(*) FROM posts WHERE error IS NOT NULL").fetchone()[0]
    return folder, posts, files, failures
