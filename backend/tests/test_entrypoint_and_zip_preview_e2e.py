"""End-to-end tests for entrypoint LF hardening (#290) and ZIP file preview symlink filtering (#282/#289)."""

from __future__ import annotations

import io
import stat
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest
from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.project import Project
from app.models.user import User
from app.services import zip_storage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[2]


def _add_unix_entry(zf: zipfile.ZipFile, filename: str, data: bytes | str, mode: int) -> None:
    info = zipfile.ZipInfo(filename)
    info.create_system = 3
    info.external_attr = mode << 16
    zf.writestr(info, data)


async def test_e2e_zip_project_file_preview_filters_symlinks_and_special_files(
    tmp_path, monkeypatch
):
    """End-to-end HTTP test: GET /api/v1/projects/{id}/files excludes ZIP symlinks and special files."""
    db_file = tmp_path / "zip_preview_e2e.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(settings, "ZIP_STORAGE_PATH", str(tmp_path / "zip_store"))
    user = User(
        id="user-zip-preview",
        email="preview@example.com",
        hashed_password="x",
        role="member",
        is_active=True,
    )
    project = Project(
        id="proj-zip-preview",
        name="Zip Preview Project",
        owner_id=user.id,
        source_type="zip",
    )
    async with factory() as db:
        db.add_all([user, project])
        await db.commit()

    # Build a real ZIP with regular files, text-extension symlinks, .venv symlinks, and a FIFO
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("src/app.py", "print('hello')\n")
        zf.writestr("src/utils.ts", "export const ok = true;\n")
        _add_unix_entry(zf, "src/link.py", "../outside.py", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, ".venv/bin/python", "python3.12", stat.S_IFLNK | 0o777)
        _add_unix_entry(zf, "pipes/queue.py", b"", stat.S_IFIFO | 0o644)
    archive_path = tmp_path / "upload.zip"
    archive_path.write_bytes(buf.getvalue())
    await zip_storage.save_project_zip(
        project.id, str(archive_path), "upload.zip", owner_id=user.id
    )

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/api/v1/projects/{project.id}/files")
        assert resp.status_code == 200
        paths = [item["path"] for item in resp.json()]
        assert sorted(paths) == ["src/app.py", "src/utils.ts"]
        assert "src/link.py" not in paths
        assert ".venv/bin/python" not in paths
        assert "pipes/queue.py" not in paths
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()


def test_gitattributes_and_shell_scripts_enforce_lf():
    """All tracked shell scripts use LF and .gitattributes enforces *.sh text eol=lf."""
    gitattributes = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in gitattributes

    shell_scripts = [
        p
        for p in sorted(REPO_ROOT.rglob("*.sh"))
        if ".git" not in p.parts and ".venv" not in p.parts and "node_modules" not in p.parts
    ]
    assert shell_scripts
    for script in shell_scripts:
        assert b"\r" not in script.read_bytes(), f"CRLF detected in {script}"


@pytest.mark.parametrize(
    ("dockerfile_rel", "entrypoint_rel", "shell_bin"),
    [
        ("frontend/Dockerfile", "frontend/docker-entrypoint.sh", "sh"),
        ("backend/Dockerfile", "backend/docker-entrypoint.sh", "bash"),
    ],
)
def test_e2e_dockerfiles_strip_crlf_and_entrypoint_recovers_cleanly(
    tmp_path, dockerfile_rel, entrypoint_rel, shell_bin
):
    """Both Dockerfiles normalize CRLF on entrypoints, and applying that sed rule restores valid LF execution."""
    dockerfile_text = (REPO_ROOT / dockerfile_rel).read_text(encoding="utf-8")
    assert r"sed -i 's/\r$//'" in dockerfile_text

    # Simulate a CRLF-corrupted copy (e.g. Windows ZIP download), then apply the exact Dockerfile sed command
    orig = (REPO_ROOT / entrypoint_rel).read_bytes()
    crlf_copy = tmp_path / Path(entrypoint_rel).name
    crlf_copy.write_bytes(orig.replace(b"\n", b"\r\n"))
    assert b"\r\n" in crlf_copy.read_bytes()

    subprocess.run(["sed", "-i", r"s/\r$//", str(crlf_copy)], check=True)
    assert b"\r" not in crlf_copy.read_bytes()
    assert crlf_copy.read_bytes() == orig

    # End-to-end syntax verification with the script's target shell
    syntax = subprocess.run([shell_bin, "-n", str(crlf_copy)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr
