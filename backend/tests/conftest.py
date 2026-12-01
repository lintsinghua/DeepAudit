"""
Shared test fixtures for all backend tests.
"""

import os
import secrets
import socket
import pytest
import tempfile
import shutil
from unittest.mock import patch, MagicMock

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
