"""
Shared test fixtures for all backend tests.
"""

import os
import secrets
import shutil
import socket
import tempfile
from unittest.mock import patch

import pytest

# Settings is initialized during import, before pytest fixtures run.
with patch.dict(os.environ, {"SECRET_KEY": secrets.token_hex(32)}):
    from app.core.config import Settings


@pytest.fixture(autouse=True)
def mock_settings():
    """Patch settings with deterministic test values to avoid env dependency."""
    test_settings = Settings(
        SECRET_KEY="test_secret_key_for_testing_1234567890",
        ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
    )
    with patch("app.core.config.settings", test_settings):
        with patch("app.core.security.settings", test_settings):
            with patch("app.core.encryption.settings", test_settings):
                yield test_settings


@pytest.fixture
def temp_dir():
    """Provide a clean temporary directory (cleaned up after test)."""
    d = tempfile.mkdtemp(prefix="deepaudit_test_")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def public_git_dns(monkeypatch):
    """Deterministic DNS for tests which replace the outbound Git/HTTP connection."""

    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


@pytest.fixture
async def rbac_sessions(tmp_path, monkeypatch):
    """Use isolated users, real foreign keys, and a private ZIP directory for RBAC tests."""
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    # isort: split
    from app.db.base import Base
    from app.models import User
    from app.services import zip_storage

    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "zip"))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            for name in (
                "owner",
                "admin",
                "member",
                "viewer",
                "system_admin",
                "outsider",
                "inactive",
            ):
                db.add(
                    User(
                        id=name,
                        email=f"{name}@example.org",
                        full_name=name,
                        hashed_password="unused",
                        role="admin" if name == "system_admin" else "member",
                        is_superuser=name == "system_admin",
                        is_active=name != "inactive",
                    )
                )
            await db.commit()
        yield sessions
    finally:
        await engine.dispose()


@pytest.fixture
async def rbac_client(rbac_sessions, mock_settings, monkeypatch):
    import httpx
    from fastapi import FastAPI

    # isort: split
    from app.api import deps
    from app.api.v1.api import api_router
    from app.core.security import create_access_token
    from app.db.session import get_db

    async def test_db():
        async with rbac_sessions() as db:
            yield db

    monkeypatch.setattr(deps, "settings", mock_settings)
    app = FastAPI()
    app.include_router(api_router)
    app.dependency_overrides[get_db] = test_db
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {create_access_token('system_admin')}"},
    ) as client:
        yield client
