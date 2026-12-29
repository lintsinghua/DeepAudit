"""Bounded ZIP ingestion shared by uploads, repository downloads and workers."""

import asyncio
import logging
import os
import stat
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_ARCHIVE_BYTES = 500 * 1024 * 1024
_MIN_RATIO_CHECK_BYTES = 1024 * 1024  # 1 MB; smaller repetitive files can legitimately exceed 200x
_IGNORED_DIR_PARTS = frozenset({"__macosx", ".git", "node_modules", "__pycache__", ".venv", "venv"})
_SKIP_OVERSIZED_BINARY_SUFFIXES = frozenset(
    {
        ".jar",
        ".war",
        ".ear",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".bin",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".mp3",
        ".wav",
        ".pack",
        ".idx",
        ".iso",
        ".dmg",
        ".apk",
        ".ipa",
        ".wasm",
        ".class",
        ".pyc",
        ".pyo",
        ".o",
        ".a",
        ".obj",
        ".lib",
        ".sqlite",
        ".db",
    }
)


class ArchiveError(ValueError):
    pass


def _format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


def _is_ignored_dir_entry(path: PurePosixPath) -> bool:
    return any(part.casefold() in _IGNORED_DIR_PARTS for part in path.parts)


def is_link_or_special_entry(entry: zipfile.ZipInfo) -> bool:
    mode = entry.external_attr >> 16
    return stat.S_ISLNK(mode) or bool(
        stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))
    )


_is_link_or_special_entry = is_link_or_special_entry


def validate_zip(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    entries = archive.infolist()
    raw_entry_cap = max(settings.ZIP_MAX_ENTRIES * 4, 200_000)
    if len(entries) > raw_entry_cap:
        raise ArchiveError(
            f"ZIP contains too many raw entries ({len(entries)} > {raw_entry_cap}). "
            "Exclude dependency/build directories (e.g. node_modules) or increase ZIP_MAX_ENTRIES."
        )
    total = 0
    names: set[str] = set()
    selected: list[zipfile.ZipInfo] = []
    skipped_dirs = 0
    skipped_special_count = 0
    skipped_special_preview: list[str] = []
    skipped_binaries: list[tuple[str, int]] = []

    for entry in entries:
        name = entry.filename.replace("\\", "/")
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or ":" in name
            or "\x00" in name
            or not path.parts
        ):
            raise ArchiveError(f"ZIP contains an unsafe path: '{name}'")
        canonical = str(path).casefold()
        if canonical in names:
            raise ArchiveError(f"ZIP contains duplicate paths: '{name}'")
        names.add(canonical)
        if entry.flag_bits & 1:
            raise ArchiveError(f"Encrypted ZIP files are not supported: '{name}'")

        if _is_link_or_special_entry(entry):
            skipped_special_count += 1
            if len(skipped_special_preview) < 5:
                skipped_special_preview.append(name)
            continue

        if _is_ignored_dir_entry(path):
            skipped_dirs += 1
            continue

        if (
            not entry.is_dir()
            and entry.file_size > settings.ZIP_MAX_FILE_BYTES
            and path.suffix.lower() in _SKIP_OVERSIZED_BINARY_SUFFIXES
        ):
            skipped_binaries.append((name, entry.file_size))
            continue

        if len(selected) >= settings.ZIP_MAX_ENTRIES:
            raise ArchiveError(
                f"ZIP contains too many extractable entries (> {settings.ZIP_MAX_ENTRIES}). "
                "Exclude build/vendor directories or increase ZIP_MAX_ENTRIES in .env."
            )
        if entry.file_size > settings.ZIP_MAX_FILE_BYTES:
            raise ArchiveError(
                f"ZIP entry '{name}' ({_format_size(entry.file_size)}) exceeds the per-file quota "
                f"({_format_size(settings.ZIP_MAX_FILE_BYTES)}). "
                "Increase ZIP_MAX_FILE_BYTES in .env or exclude large files before archiving."
            )
        total += entry.file_size
        if total > settings.ZIP_MAX_EXTRACTED_BYTES:
            raise ArchiveError(
                f"ZIP exceeds the total extraction quota "
                f"({_format_size(total)} > {_format_size(settings.ZIP_MAX_EXTRACTED_BYTES)}) "
                f"at '{name}'. Increase ZIP_MAX_EXTRACTED_BYTES in .env or exclude large artifacts."
            )
        if (
            entry.file_size > _MIN_RATIO_CHECK_BYTES
            and entry.file_size > max(entry.compress_size, 1) * settings.ZIP_MAX_COMPRESSION_RATIO
        ):
            ratio = entry.file_size / max(entry.compress_size, 1)
            raise ArchiveError(
                f"ZIP entry '{name}' compression ratio ({ratio:.0f}x) exceeds the quota "
                f"({settings.ZIP_MAX_COMPRESSION_RATIO}x). Increase ZIP_MAX_COMPRESSION_RATIO in .env if this archive is trusted."
            )
        selected.append(entry)

    if skipped_dirs or skipped_special_count or skipped_binaries:
        special_preview = ", ".join(skipped_special_preview)
        binary_preview = ", ".join(
            f"{item_name} ({_format_size(item_size)})"
            for item_name, item_size in skipped_binaries[:5]
        )
        logger.warning(
            "Skipped non-auditable ZIP entries during extraction: "
            "%d ignored-dir entries, %d symlinks/special files%s, %d oversized binaries%s",
            skipped_dirs,
            skipped_special_count,
            f" [{special_preview}]" if special_preview else "",
            len(skipped_binaries),
            f" [{binary_preview}]" if binary_preview else "",
        )
    return selected


def extract_zip(
    archive: zipfile.ZipFile,
    destination: str,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> None:
    entries = validate_zip(archive)
    root = Path(destination).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ArchiveError("ZIP destination must be empty")
    # Stage writes so a corrupt archive, quota violation or cancellation leaves no partial tree.
    with tempfile.TemporaryDirectory(prefix=".extract-", dir=root.parent) as staging:
        stage = Path(staging)
        total = 0
        for entry in entries:
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("ZIP extraction cancelled")
            name = entry.filename.replace("\\", "/")
            path = PurePosixPath(name)
            target = stage.joinpath(*path.parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(entry) as source, target.open("xb") as output:
                while chunk := source.read(64 * 1024):
                    if cancel_check and cancel_check():
                        raise asyncio.CancelledError("ZIP extraction cancelled")
                    written += len(chunk)
                    total += len(chunk)
                    if written > settings.ZIP_MAX_FILE_BYTES:
                        raise ArchiveError(
                            f"ZIP entry '{name}' exceeded the per-file extraction quota "
                            f"({_format_size(settings.ZIP_MAX_FILE_BYTES)}). "
                            "Increase ZIP_MAX_FILE_BYTES in .env if needed."
                        )
                    if total > settings.ZIP_MAX_EXTRACTED_BYTES:
                        raise ArchiveError(
                            f"ZIP exceeded the total extraction quota "
                            f"({_format_size(settings.ZIP_MAX_EXTRACTED_BYTES)}) at '{name}'. "
                            "Increase ZIP_MAX_EXTRACTED_BYTES in .env if needed."
                        )
                    output.write(chunk)
        for child in stage.iterdir():
            os.replace(child, root / child.name)
