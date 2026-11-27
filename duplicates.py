"""Content-based detection of exact copies and similar still images."""

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from storage import LIBRARY_FOLDERS, channel_folders, is_export_thumbnail, put_in_trash, refresh_indexes, removed_media

STILL_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".gif"}
DISTANCE = 6


@dataclass(frozen=True)
class File:
    path: Path
    size: int
    stamp: tuple

    @classmethod
    def read(cls, path):
        info = path.stat()
        return cls(path, info.st_size, (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino))

    def unchanged(self):
        try:
            return self.path.resolve() == self.path and self.stamp == File.read(self.path).stamp
        except OSError:
            return False


@dataclass(frozen=True)
class Group:
    exact: bool
    files: tuple[File, ...]


def media_paths(root, include_removed=False):
    removed = set() if include_removed else removed_media(root)
    for folder in channel_folders(root):
        for name in LIBRARY_FOLDERS:
            category = folder / name
            if not category.is_dir() or category.resolve() != category:
                continue
            for path in category.iterdir():
                if (
                    not path.name.startswith(".")
                    and (not removed or path.relative_to(root).as_posix() not in removed)
                    and not is_export_thumbnail(folder, path)
                    and path.is_file()
                    and path.resolve() == path
                ):
                    yield path


def fingerprint(path):
    with Image.open(path) as original:
        if getattr(original, "is_animated", False):
            return None
        picture = ImageOps.exif_transpose(original).convert("RGBA")
        canvas = Image.new("RGB", picture.size, "white")
        canvas.paste(picture, mask=picture.getchannel("A"))
        gray = canvas.convert("L").resize((9, 9), Image.Resampling.LANCZOS).tobytes()
        color = canvas.resize((4, 4), Image.Resampling.BOX).tobytes()
        bits = 0
        for y in range(8):
            for x in range(8):
                point = y * 9 + x
                bits = (bits << 1) | (gray[point] > gray[point + 1])
                bits = (bits << 1) | (gray[point] > gray[point + 9])
        return bits, color, canvas.width / canvas.height, canvas.width * canvas.height


def near_groups(images, check):
    # At distance <= 6, two 128-bit hashes must share at least one of these seven bands.
    images = sorted(images, key=lambda item: (-item[1][3], -item[0].size, str(item[0].path).casefold()))
    buckets = defaultdict(list)
    groups = {}
    for image_index, (file, (bits, color, ratio, _)) in enumerate(images):
        check()
        bands = [(shift, (bits >> shift) & 0x7FFFF) for shift in range(0, 128, 19)]
        candidates = {index for band in bands for index in buckets[band]}
        for index in sorted(candidates):
            original, (old_bits, old_color, old_ratio, _) = images[index]
            if (
                abs(ratio - old_ratio) <= min(ratio, old_ratio) * 0.025
                and (bits ^ old_bits).bit_count() <= DISTANCE
                and sum(abs(a - b) for a, b in zip(color, old_color)) <= 15 * len(color)
            ):
                groups.setdefault(index, [original]).append(file)
                break
        else:
            # Only anchors enter the buckets, so every candidate matches the best file directly.
            for band in bands:
                buckets[band].append(image_index)
    return [Group(False, tuple(files)) for files in groups.values()]


def move_duplicates_to_trash(root, groups, report, check):
    from comics import relink

    exact = {group.files[0].path: group.files for group in groups if group.exact}
    similar = [group for group in groups if not group.exact]
    clustered = {file.path for group in similar for file in group.files}
    plan = [
        Group(False, tuple(copy for file in group.files for copy in exact.get(file.path, (file,))))
        for group in similar
    ]
    plan.extend(Group(True, files) for path, files in exact.items() if path not in clustered)

    remaining = []
    moved = []
    failures = []
    report(f"В корзину · {sum(len(group.files) - 1 for group in plan)} файлов")
    replacements = {}
    candidates = []
    for group in plan:
        check()
        if any(not file.unchanged() for file in group.files):
            remaining.append(group)
            failures.append(f"{group.files[0].path.name} · файлы изменились, запустите поиск снова")
            continue
        keeper = group.files[0]
        keep = keeper.path.relative_to(root).as_posix()
        for file in exact.get(keeper.path, ())[1:]:
            replacements[file.path.relative_to(root).as_posix()] = keep
        candidates.append(group)

    # Save references first. If an individual move fails, the new reference still
    # points to a byte-for-byte copy of the page.
    check()
    relink(root, replacements)
    for group in candidates:
        keep, *copies = group.files
        if not keep.unchanged():
            remaining.append(group)
            continue
        stable = [file.path for file in copies if file.unchanged()]
        paths, errors = put_in_trash(root, stable)
        moved.extend(paths)
        failures.extend(errors)
        removed = set(paths)
        left = tuple(file for file in group.files if file.path.relative_to(root) not in removed)
        if len(left) > 1:
            remaining.append(Group(group.exact, left))
    failures.extend(refresh_indexes(root / path.parts[0] for path in moved))
    return remaining, moved, failures


def scan(root, report, check):
    by_size = defaultdict(list)
    errors = []
    for path in media_paths(root):
        check()
        try:
            file = File.read(path)
            if file.size:
                by_size[file.size].append(file)
        except OSError as error:
            errors.append(f"{path.name} · {error}")

    exact, representatives = [], []
    count = sum(map(len, by_size.values()))
    processed = 0
    for files in by_size.values():
        by_hash = defaultdict(list)
        for file in files:
            check()
            if len(files) == 1:
                representatives.append(file)
            else:
                try:
                    digest = hashlib.sha256()
                    with file.path.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            check()
                            digest.update(chunk)
                    if file.unchanged():
                        by_hash[digest.digest()].append(file)
                except OSError as error:
                    errors.append(f"{file.path.name} · {error}")
            processed += 1
            if processed % 40 == 0 or processed == count:
                report(f"Сравнение файлов · {processed} / {count}")

        for matches in by_hash.values():
            matches.sort(key=lambda file: (file.stamp[1], str(file.path).casefold()))
            representatives.append(matches[0])
            if len(matches) > 1:
                exact.append(Group(True, tuple(matches)))

    images = []
    for index, file in enumerate(sorted(representatives, key=lambda item: str(item.path).casefold()), 1):
        check()
        if file.path.suffix.lower() in STILL_EXTENSIONS:
            try:
                result = fingerprint(file.path)
                if result is not None and file.unchanged():
                    images.append((file, result))
            except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as error:
                errors.append(f"{file.path.name} · {error}")
        if index % 40 == 0 or index == len(representatives):
            report(f"Сравнение изображений · {index} / {len(representatives)}")

    return exact + near_groups(images, check), errors
