"""Tests for ZIP archive validation, extraction, and symlink/special-file handling (#282)."""

import io
import logging
import os
import stat
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.services.archive import ArchiveError, extract_zip, validate_zip


def _add_unix_entry(
    zf: zipfile.ZipFile,
    filename: str,
    data: bytes | str,
    mode: int,
) -> None:
    info = zipfile.ZipInfo(filename)
    info.create_system = 3  # Unix
    info.external_attr = mode << 16
    zf.writestr(info, data)


def _build_zip(writer) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        writer(zf)
    buf.seek(0)
    return buf


def test_issue_282_venv_symlinks_are_skipped_while_source_files_extract(tmp_path):
    """Exact issue #282 scenario: normal project files alongside .venv/bin/python* symlinks."""

    def populate(zf: zipfile.ZipFile) -> None:
        zf.writestr("app.py", "print('hello')\n")
        zf.writestr("src/service.py", "def run():\n    return 1\n")
        _add_unix_entry(zf, ".venv/bin/python", "python3.9", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, ".venv/bin/python3", "python", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, ".venv/bin/python3.9", "/usr/bin/python3.9", stat.S_IFLNK | 0o777)
        zf.writestr(".venv/lib/python3.9/site.py", "# venv file\n")

    buf = _build_zip(populate)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(buf, "r") as zf:
        selected = validate_zip(zf)
        assert [entry.filename for entry in selected] == ["app.py", "src/service.py"]
        extract_zip(zf, str(dest))

    assert (dest / "app.py").read_text() == "print('hello')\n"
    assert (dest / "src/service.py").read_text() == "def run():\n    return 1\n"
    assert not os.path.lexists(dest / ".venv")
    assert not any(p.is_symlink() for p in dest.rglob("*"))


def test_non_ignored_symlink_is_skipped_and_never_written_to_disk(tmp_path):
    """Non-ignored symlinks (including trailing-slash dir symlinks) are skipped safely."""

    def populate(zf: zipfile.ZipFile) -> None:
        zf.writestr("src/main.py", "VALUE = 42\n")
        _add_unix_entry(zf, "src/link.py", "../outside.py", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, "docs/dir_link/", "/etc", stat.S_IFLNK | 0o777)

    buf = _build_zip(populate)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(buf, "r") as zf:
        selected = validate_zip(zf)
        assert [entry.filename for entry in selected] == ["src/main.py"]
        extract_zip(zf, str(dest))

    assert (dest / "src/main.py").read_text() == "VALUE = 42\n"
    assert not os.path.lexists(dest / "src/link.py")
    assert not os.path.lexists(dest / "docs/dir_link")
    assert not any(p.is_symlink() for p in dest.rglob("*"))


def test_special_files_are_skipped_and_never_written_to_disk(tmp_path):
    """FIFOs, device nodes, and sockets are skipped while normal files extract intact."""

    def populate(zf: zipfile.ZipFile) -> None:
        zf.writestr("src/app.py", "ok = True\n")
        _add_unix_entry(zf, "pipes/my.fifo", b"", stat.S_IFIFO | 0o644)
        _add_unix_entry(zf, "dev/null_node", b"", stat.S_IFCHR | 0o600)
        _add_unix_entry(zf, "dev/blk_node", b"", stat.S_IFBLK | 0o600)
        _add_unix_entry(zf, "run/app.sock", b"", stat.S_IFSOCK | 0o755)

    buf = _build_zip(populate)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(buf, "r") as zf:
        selected = validate_zip(zf)
        assert [entry.filename for entry in selected] == ["src/app.py"]
        extract_zip(zf, str(dest))

    assert (dest / "src/app.py").read_text() == "ok = True\n"
    for skipped in ("pipes/my.fifo", "dev/null_node", "dev/blk_node", "run/app.sock"):
        assert not os.path.lexists(dest / skipped)


def test_archive_with_only_symlinks_and_special_files_extracts_empty(tmp_path):
    """An archive containing only symlinks/special files extracts cleanly to an empty directory."""

    def populate(zf: zipfile.ZipFile) -> None:
        _add_unix_entry(zf, "only_link.py", "/etc/passwd", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, "only.fifo", b"", stat.S_IFIFO | 0o644)

    buf = _build_zip(populate)
    dest = tmp_path / "empty_out"
    with zipfile.ZipFile(buf, "r") as zf:
        assert validate_zip(zf) == []
        extract_zip(zf, str(dest))

    assert dest.is_dir()
    assert list(dest.rglob("*")) == []


def test_windows_dos_entries_without_unix_file_type_extract_normally(tmp_path):
    """Windows/DOS-created ZIP entries (external_attr == 0 or DOS bits only) extract normally."""

    def populate(zf: zipfile.ZipFile) -> None:
        dos_file = zipfile.ZipInfo("win/zero_attr.py")
        dos_file.create_system = 0
        dos_file.external_attr = 0
        zf.writestr(dos_file, "a = 1\n")

        dos_archive = zipfile.ZipInfo("win/dos_archive.py")
        dos_archive.create_system = 0
        dos_archive.external_attr = 0x20  # DOS archive attribute, upper 16 bits == 0
        zf.writestr(dos_archive, "b = 2\n")

        dos_dir = zipfile.ZipInfo("win/subdir/")
        dos_dir.create_system = 0
        dos_dir.external_attr = 0x10  # DOS directory attribute, upper 16 bits == 0
        zf.writestr(dos_dir, b"")

        unix_reg = zipfile.ZipInfo("unix/regular.py")
        unix_reg.create_system = 3
        unix_reg.external_attr = (stat.S_IFREG | 0o644) << 16
        zf.writestr(unix_reg, "c = 3\n")

        unix_dir = zipfile.ZipInfo("unix/dir/")
        unix_dir.create_system = 3
        unix_dir.external_attr = (stat.S_IFDIR | 0o755) << 16
        zf.writestr(unix_dir, b"")

    buf = _build_zip(populate)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(buf, "r") as zf:
        selected = validate_zip(zf)
        assert len(selected) == 5
        extract_zip(zf, str(dest))

    assert (dest / "win/zero_attr.py").read_text() == "a = 1\n"
    assert (dest / "win/dos_archive.py").read_text() == "b = 2\n"
    assert (dest / "win/subdir").is_dir()
    assert (dest / "unix/regular.py").read_text() == "c = 3\n"
    assert (dest / "unix/dir").is_dir()


@pytest.mark.parametrize(
    "bad_path",
    [
        "../evil.py",
        "src/../../escape.py",
        "/etc/passwd",
        "\\\\server\\share\\file.py",
        "C:/Windows/win.ini",
        "src/bad\x00name.py",
    ],
)
@pytest.mark.parametrize("is_symlink", [False, True])
def test_unsafe_paths_still_rejected_for_regular_files_and_symlinks(bad_path, is_symlink):
    if "\x00" in bad_path:
        # zipfile.ZipInfo.__init__ strips from the first NUL byte, so test raw entry filename
        entry = zipfile.ZipInfo("placeholder")
        entry.filename = bad_path
        if is_symlink:
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        fake_archive = SimpleNamespace(infolist=lambda: [entry])
        with pytest.raises(ArchiveError, match="unsafe path"):
            validate_zip(fake_archive)  # type: ignore[arg-type]
        return

    def populate(zf: zipfile.ZipFile) -> None:
        if is_symlink:
            _add_unix_entry(zf, bad_path, "target", stat.S_IFLNK | 0o777)
        else:
            zf.writestr(bad_path, "bad")

    buf = _build_zip(populate)
    with zipfile.ZipFile(buf, "r") as zf, pytest.raises(ArchiveError, match="unsafe path"):
        validate_zip(zf)


def test_duplicate_paths_still_rejected_including_symlink_collisions():
    # Regular + regular case-insensitive duplicate
    dup_reg = _build_zip(
        lambda zf: (zf.writestr("src/App.py", "1"), zf.writestr("src/app.py", "2"))
    )
    with zipfile.ZipFile(dup_reg, "r") as zf, pytest.raises(ArchiveError, match="duplicate paths"):
        validate_zip(zf)

    # Symlink colliding with regular file
    dup_link = _build_zip(
        lambda zf: (
            _add_unix_entry(zf, "src/app.py", "../outside.py", stat.S_IFLNK | 0o777),
            zf.writestr("src/App.py", "print(1)\n"),
        )
    )
    with zipfile.ZipFile(dup_link, "r") as zf, pytest.raises(ArchiveError, match="duplicate paths"):
        validate_zip(zf)


@pytest.mark.parametrize("is_symlink", [False, True])
def test_encrypted_entries_still_rejected_for_regular_files_and_symlinks(is_symlink):
    mode = (stat.S_IFLNK | 0o777) if is_symlink else (stat.S_IFREG | 0o644)
    buf = _build_zip(lambda zf: _add_unix_entry(zf, "secret.py", "data", mode))
    with zipfile.ZipFile(buf, "r") as zf:
        # zipfile.writestr resets flag_bits to 0; mark the parsed entry as encrypted.
        zf.filelist[0].flag_bits |= 0x1
        with pytest.raises(ArchiveError, match="Encrypted ZIP"):
            validate_zip(zf)


def test_entry_count_dos_limits_enforced_for_regular_files_and_symlinks(monkeypatch):
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_ENTRIES", 5)

    # 5 regular files + 3 symlinks stays within ZIP_MAX_ENTRIES for extractable entries
    ok_buf = _build_zip(
        lambda zf: (
            [zf.writestr(f"file_{i}.py", "x = 1\n") for i in range(5)],
            [_add_unix_entry(zf, f"link_{i}.py", "target", stat.S_IFLNK | 0o777) for i in range(3)],
        )
    )
    with zipfile.ZipFile(ok_buf, "r") as zf:
        assert len(validate_zip(zf)) == 5

    # 6 regular files exceeds ZIP_MAX_ENTRIES
    too_many_buf = _build_zip(lambda zf: [zf.writestr(f"file_{i}.py", "x = 1\n") for i in range(6)])
    with (
        zipfile.ZipFile(too_many_buf, "r") as zf,
        pytest.raises(ArchiveError, match="too many extractable entries"),
    ):
        validate_zip(zf)

    # Raw entry cap (max(ZIP_MAX_ENTRIES * 4, 200_000)) still rejects symlink floods
    symlink_entry = zipfile.ZipInfo("link")
    symlink_entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    flood_archive = SimpleNamespace(infolist=lambda: [symlink_entry] * 200_001)
    with pytest.raises(ArchiveError, match="too many raw entries"):
        validate_zip(flood_archive)  # type: ignore[arg-type]


def test_size_and_compression_ratio_limits_still_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_FILE_BYTES", 1024)
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_EXTRACTED_BYTES", 1500)

    # Single-file size limit still triggers when symlinks are also present
    big_file_buf = _build_zip(
        lambda zf: (
            _add_unix_entry(zf, ".venv/bin/python", "python3", stat.S_IFLNK | 0o777),
            zf.writestr("src/large.py", "x = 1\n" * 300),
        )
    )
    with zipfile.ZipFile(big_file_buf, "r") as zf, pytest.raises(ArchiveError, match="per-file"):
        validate_zip(zf)

    # Total extracted size limit still triggers
    total_buf = _build_zip(
        lambda zf: (
            zf.writestr("a.py", "a" * 900),
            zf.writestr("b.py", "b" * 900),
        )
    )
    with (
        zipfile.ZipFile(total_buf, "r") as zf,
        pytest.raises(ArchiveError, match="total extraction quota"),
    ):
        extract_zip(zf, str(tmp_path / "total_out"))

    # Compression ratio limit still blocks large bombs
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_FILE_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_EXTRACTED_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_COMPRESSION_RATIO", 50)
    bomb_buf = _build_zip(lambda zf: zf.writestr("bomb.txt", "0" * (2 * 1024 * 1024)))
    with (
        zipfile.ZipFile(bomb_buf, "r") as zf,
        pytest.raises(ArchiveError, match="compression ratio"),
    ):
        validate_zip(zf)


def test_validate_zip_logs_warning_when_skipping_symlinks_and_special_files(caplog):
    buf = _build_zip(
        lambda zf: (
            zf.writestr("app.py", "pass\n"),
            _add_unix_entry(zf, ".venv/bin/python", "python3.9", stat.S_IFLNK | 0o777),
            _add_unix_entry(zf, "pipes/fifo", b"", stat.S_IFIFO | 0o644),
        )
    )
    with caplog.at_level(logging.WARNING, logger="app.services.archive"):
        with zipfile.ZipFile(buf, "r") as zf:
            validate_zip(zf)
    assert any(
        "2 symlinks/special files" in rec.message and ".venv/bin/python" in rec.message
        for rec in caplog.records
    )


def test_validate_zip_bounds_skipped_special_preview_to_five_names(caplog):
    buf = _build_zip(
        lambda zf: (
            zf.writestr("app.py", "pass\n"),
            [
                _add_unix_entry(zf, f"links/link_{i}", f"target_{i}", stat.S_IFLNK | 0o777)
                for i in range(8)
            ],
        )
    )
    with caplog.at_level(logging.WARNING, logger="app.services.archive"):
        with zipfile.ZipFile(buf, "r") as zf:
            validate_zip(zf)

    warnings = [rec.message for rec in caplog.records if "symlinks/special files" in rec.message]
    assert len(warnings) == 1
    msg = warnings[0]
    assert (
        "8 symlinks/special files [links/link_0, links/link_1, links/link_2, links/link_3, links/link_4]"
        in msg
    )
    for hidden in ("links/link_5", "links/link_6", "links/link_7"):
        assert hidden not in msg


def test_directory_symlink_shadowing_and_no_open_of_skipped_entries(tmp_path):
    """Directory symlinks preceding child files cannot redirect writes, and skipped entries are never opened."""
    outside = tmp_path / "outside"

    def populate(zf: zipfile.ZipFile) -> None:
        _add_unix_entry(zf, "a", str(outside), stat.S_IFLNK | 0o777)
        zf.writestr("a/safe.py", "a = 1\n")
        _add_unix_entry(zf, "b/", str(outside), stat.S_IFLNK | 0o777)
        zf.writestr("b/safe.py", "b = 2\n")
        _add_unix_entry(zf, "pipes/skip.fifo", b"", stat.S_IFIFO | 0o644)

    buf = _build_zip(populate)
    dest = tmp_path / "extracted"
    opened: list[str] = []

    with zipfile.ZipFile(buf, "r") as zf:
        real_open = zf.open

        def tracking_open(name, *args, **kwargs):
            entry_name = name.filename if isinstance(name, zipfile.ZipInfo) else str(name)
            opened.append(entry_name)
            return real_open(name, *args, **kwargs)

        zf.open = tracking_open  # type: ignore[method-assign]
        assert [entry.filename for entry in validate_zip(zf)] == ["a/safe.py", "b/safe.py"]
        extract_zip(zf, str(dest))

    assert opened == ["a/safe.py", "b/safe.py"]
    assert (dest / "a").is_dir() and not (dest / "a").is_symlink()
    assert (dest / "b").is_dir() and not (dest / "b").is_symlink()
    assert (dest / "a/safe.py").read_text() == "a = 1\n"
    assert (dest / "b/safe.py").read_text() == "b = 2\n"
    assert not os.path.lexists(dest / "pipes/skip.fifo")
    assert not outside.exists()
    assert not any(p.is_symlink() for p in dest.rglob("*"))


async def test_workspace_loader_handles_symlink_only_archive_cleanly(tmp_path, monkeypatch):
    """Caller check: load_project_workspace fails cleanly when an archive yields zero regular files."""
    from pathlib import Path

    from app.services import zip_storage
    from app.services.audit_engine import workspace_loader

    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "zips"))
    monkeypatch.setattr(workspace_loader, "_WORKSPACE_ROOT", tmp_path / "workspaces")

    # 1) Root-level symlink only -> empty outer dir rejected
    archive_file = tmp_path / "only_links.zip"
    archive_file.write_bytes(
        _build_zip(
            lambda zf: _add_unix_entry(zf, ".venv/bin/python", "python3.9", stat.S_IFLNK | 0o777)
        ).getvalue()
    )
    await zip_storage.save_project_zip("proj-1", str(archive_file), "only_links.zip", owner_id="u1")

    project = SimpleNamespace(id="proj-1", owner_id="u1", source_type="zip")
    with pytest.raises(RuntimeError, match="项目目录为空"):
        await workspace_loader.load_project_workspace(project, "task-empty")

    # 2) Directory entry + skipped symlink child (single-dir collapse yields empty workspace)
    dir_and_link = tmp_path / "dir_and_link.zip"
    dir_and_link.write_bytes(
        _build_zip(
            lambda zf: (
                _add_unix_entry(zf, "project/", b"", stat.S_IFDIR | 0o755),
                _add_unix_entry(zf, "project/link", "/etc/passwd", stat.S_IFLNK | 0o777),
            )
        ).getvalue()
    )
    await zip_storage.save_project_zip(
        "proj-2", str(dir_and_link), "dir_and_link.zip", owner_id="u1"
    )
    project_2 = SimpleNamespace(id="proj-2", owner_id="u1", source_type="zip")
    with pytest.raises(RuntimeError, match="项目目录为空"):
        await workspace_loader.load_project_workspace(project_2, "task-dir-only")

    # 3) Nested empty directories + skipped symlinks -> rejected as empty workspace
    nested_empty = tmp_path / "nested_empty.zip"
    nested_empty.write_bytes(
        _build_zip(
            lambda zf: (
                _add_unix_entry(zf, "project/", b"", stat.S_IFDIR | 0o755),
                _add_unix_entry(zf, "project/a/", b"", stat.S_IFDIR | 0o755),
                _add_unix_entry(zf, "project/a/b/", b"", stat.S_IFDIR | 0o755),
                _add_unix_entry(zf, "project/a/b/link", "/etc/passwd", stat.S_IFLNK | 0o777),
                _add_unix_entry(zf, "project/.venv/bin/python", "python3.9", stat.S_IFLNK | 0o777),
            )
        ).getvalue()
    )
    await zip_storage.save_project_zip(
        "proj-3", str(nested_empty), "nested_empty.zip", owner_id="u1"
    )
    project_3 = SimpleNamespace(id="proj-3", owner_id="u1", source_type="zip")
    with pytest.raises(RuntimeError, match="项目目录为空"):
        await workspace_loader.load_project_workspace(project_3, "task-nested-empty")

    # 4) Positive control: collapsed directory with a real file + skipped symlink succeeds
    valid_wrapped = tmp_path / "valid_wrapped.zip"
    valid_wrapped.write_bytes(
        _build_zip(
            lambda zf: (
                _add_unix_entry(zf, "project/", b"", stat.S_IFDIR | 0o755),
                zf.writestr("project/app.py", "print('ok')\n"),
                _add_unix_entry(zf, "project/.venv/bin/python", "python3.9", stat.S_IFLNK | 0o777),
            )
        ).getvalue()
    )
    await zip_storage.save_project_zip(
        "proj-4", str(valid_wrapped), "valid_wrapped.zip", owner_id="u1"
    )
    project_4 = SimpleNamespace(id="proj-4", owner_id="u1", source_type="zip")
    workspace = await workspace_loader.load_project_workspace(project_4, "task-valid-wrapped")
    assert Path(workspace).name == "project"
    assert (Path(workspace) / "app.py").read_text() == "print('ok')\n"
    assert not os.path.lexists(Path(workspace) / ".venv")


async def test_process_zip_task_handles_venv_symlinks_and_symlink_only_archive(
    tmp_path, monkeypatch
):
    """Caller check: process_zip_task succeeds with .venv symlinks and fails cleanly on empty."""
    from contextlib import asynccontextmanager
    from unittest.mock import MagicMock

    from app.api.v1.endpoints import scan
    from app.models.audit import AuditTask
    from sqlalchemy.ext.asyncio import AsyncSession

    # 1) Archive with only symlinks -> clean ScanInputError ("压缩包中没有符合扫描条件的文件")
    only_links = tmp_path / "only_links.zip"
    only_links.write_bytes(
        _build_zip(
            lambda zf: _add_unix_entry(zf, "src/link.py", "../outside.py", stat.S_IFLNK | 0o777)
        ).getvalue()
    )
    task = AuditTask(
        id="t-empty", project_id="p", created_by="owner", status="pending", scan_config="{}"
    )
    db = MagicMock(spec=AsyncSession)
    creator = SimpleNamespace(id="owner", role="member", is_active=True)
    db.get.side_effect = [task, SimpleNamespace(id="p", owner_id="owner"), creator]
    monkeypatch.setattr(scan, "load_project_zip", AsyncMock(return_value=str(only_links)))

    @asynccontextmanager
    async def session():
        yield db

    await scan.process_zip_task("t-empty", str(only_links), session)
    assert task.status == "failed"
    assert "压缩包中没有符合扫描条件的文件" in task.scan_config

    # 2) Archive with app.py + .venv/bin/python symlink -> scans app.py and completes cleanly
    with_venv = tmp_path / "with_venv.zip"
    with_venv.write_bytes(
        _build_zip(
            lambda zf: (
                zf.writestr("app.py", "print('hello')\n"),
                _add_unix_entry(zf, ".venv/bin/python", "python3.9", stat.S_IFLNK | 0o777),
            )
        ).getvalue()
    )
    ok_task = AuditTask(
        id="t-ok", project_id="p", created_by="owner", status="pending", scan_config="{}"
    )
    ok_db = MagicMock(spec=AsyncSession)
    ok_db.get.side_effect = [ok_task, SimpleNamespace(id="p", owner_id="owner"), creator]
    monkeypatch.setattr(scan, "load_project_zip", AsyncMock(return_value=str(with_venv)))
    monkeypatch.setattr(
        scan, "get_analysis_config", lambda _: {"max_analyze_files": 0, "llm_gap_ms": 0}
    )
    monkeypatch.setattr(
        scan, "analyze_scan_file", AsyncMock(return_value={"issues": [], "quality_score": 100})
    )

    @asynccontextmanager
    async def ok_session():
        yield ok_db

    await scan.process_zip_task("t-ok", str(with_venv), ok_session)
    assert (ok_task.status, ok_task.total_files, ok_task.scanned_files) == ("completed", 1, 1)
