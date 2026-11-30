import os
import stat
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path
from typing import BinaryIO

_SKIP = {".git", ".venv", "node_modules", "__pycache__", ".audit_artifacts"}
_BINARY_SUFFIXES = {".bin", ".zip", ".jar", ".gz", ".so", ".dll", ".exe", ".pdf"}


@contextmanager
def project_archive(root: Path, exclude_patterns: Sequence[str]) -> Iterator[BinaryIO]:
    """Build a disk-backed tar of regular files, with daemon-owned source permissions."""

    def include(path: Path) -> bool:
        return path.name not in _SKIP and not any(
            fnmatchcase(path.as_posix(), pattern) or fnmatchcase(path.name, pattern)
            for pattern in exclude_patterns
        )

    def raise_walk_error(error: OSError) -> None:
        raise error

    with tempfile.TemporaryFile() as file:
        with tarfile.open(fileobj=file, mode="w") as archive:
            for folder, dirs, files, dir_fd in os.fwalk(root, onerror=raise_walk_error):
                relative = Path(folder).relative_to(root)
                info = tarfile.TarInfo(relative.as_posix())
                info.type = tarfile.DIRTYPE
                info.mode = 0o555
                archive.addfile(info)
                dirs[:] = [name for name in dirs if include(relative / name)]
                for name in files:
                    path = relative / name
                    meta = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                    if not include(path) or not stat.S_ISREG(meta.st_mode):
                        continue
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
                    with os.fdopen(fd, "rb") as source:
                        meta = os.fstat(fd)
                        if not stat.S_ISREG(meta.st_mode):
                            continue
                        if meta.st_size > 8 * 1024 * 1024:
                            if path.suffix.lower() in _BINARY_SUFFIXES or b"\0" in source.read(
                                8192
                            ):
                                continue
                            source.seek(0)
                        info = tarfile.TarInfo(path.as_posix())
                        info.size = meta.st_size
                        info.mode = 0o555 if meta.st_mode & 0o111 else 0o444
                        archive.addfile(info, source)
        file.seek(0)
        yield file
