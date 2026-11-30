"""Work-file I/O, also executed verbatim by the sandbox image's isolated Python."""

import errno
import os
import shutil
import stat
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import BinaryIO
from uuid import uuid4


def relative_parts(path: str) -> tuple[str, ...]:
    parsed = PurePosixPath(path)
    if (
        not parsed.parts
        or parsed.is_absolute()
        or PureWindowsPath(path).drive
        or ".." in parsed.parts
        or "\\" in path
        or "\0" in path
    ):
        raise ValueError("Expected a relative path under /work")
    return parsed.parts


def transfer(
    root: str, path: str, stream: BinaryIO, *, write: bool, expected_size: int | None = None
) -> None:
    *parents, name = relative_parts(path)
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root, directory)
    try:
        for part in parents:
            if write:
                try:
                    os.mkdir(part, 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            child = os.open(part, directory, dir_fd=parent)
            os.close(parent)
            parent = child

        if write:
            try:
                existing = os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISREG(existing.st_mode):
                    raise ValueError("Expected a regular work file")
            # Replacing the directory entry also avoids modifying a hard link's target.
            temp = f".audit-write-{uuid4().hex}"
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as target:
                    shutil.copyfileobj(stream, target)
                    if expected_size is not None and target.tell() != expected_size:
                        raise ValueError("Incomplete work file transfer")
                os.replace(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                try:
                    os.unlink(temp, dir_fd=parent)
                except FileNotFoundError:
                    pass
        else:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Expected a regular work file with a single link")
                shutil.copyfileobj(source, stream)
    except OSError as exc:
        if exc.errno in (errno.ENOTDIR, errno.ELOOP):
            raise ValueError("Work file paths cannot follow symlinks") from exc
        raise
    finally:
        os.close(parent)


if __name__ == "__main__":
    writing = sys.argv[1] == "write"
    try:
        transfer(
            "/work",
            sys.argv[2],
            sys.stdin.buffer if writing else sys.stdout.buffer,
            write=writing,
            expected_size=int(sys.argv[3]),
        )
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(3 if isinstance(exc, FileNotFoundError) else 2)
