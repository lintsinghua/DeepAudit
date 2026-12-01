import asyncio
import json
import logging
import tempfile
from collections import defaultdict
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs
from zipfile import ZipFile

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException, UploadFile

from app.api import deps
from app.api.v1.endpoints import agent_tasks, scan
from app.core.security import create_access_token
from app.db.session import get_db
from app.models.agent_task import AgentEvent, AgentTask
from app.models.audit import AuditTask
from app.services import zip_storage
from app.services.audit_engine import persistence
from app.services.llm import LLMConfig, LLMError, LLMMessage, LLMProvider, LLMRequest, LLMResponse, LLMService
from app.services.llm.adapters import BaiduAdapter
from app.services.llm.factory import LLMFactory
from audit_engine.test_api_v2 import api_env


async def test_baidu_form_credentials_and_httpx_log_redaction(caplog):
    config = LLMConfig(LLMProvider.BAIDU, "form-client:form-secret&+", "ERNIE-4.0",
                       custom_headers={"X-Relay": "relay", "Content-Type": "application/json"})
    adapter = BaiduAdapter(config)
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "issued-token&+"})
        return httpx.Response(200, json={"result": "ok"})

    with caplog.at_level(logging.INFO, logger="httpx"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            adapter._client = client
            request = LLMRequest([LLMMessage("user", "hello")])
            assert (await adapter.complete(request)).content == "ok"
            assert await adapter._get_access_token() == "issued-token&+"
        logger = logging.getLogger("httpx")
        url = "https://example.test/?CLIENT_SECRET=log-secret&api_key=log-api&key=log-key&keep=visible"
        logger.info(url)
        logger.info("relay %(url)s", {"url": httpx.URL(url)})
        logger.info("query %s", "access_token=log-fragment&api%5Fkey=log-encoded")

    oauth, chat = requests
    assert oauth.method == "POST" and not oauth.url.query
    assert oauth.headers["content-type"] == "application/x-www-form-urlencoded"
    assert oauth.headers["x-relay"] == "relay"
    assert parse_qs(oauth.content.decode()) == {
        "grant_type": ["client_credentials"], "client_id": ["form-client"], "client_secret": ["form-secret&+"],
    }
    assert chat.url.params["access_token"] == "issued-token&+"
    assert "access_token=[REDACTED]" in caplog.text and "keep=visible" in caplog.text
    for record in caplog.records:
        for secret in ("form-client", "form-secret", "issued-token", "log-secret", "log-api", "log-key",
                       "log-fragment", "log-encoded"):
            assert secret not in record.getMessage() and secret not in repr(record.args)


@pytest.mark.parametrize("status", [400, 200])
async def test_baidu_token_errors_omit_echoed_credentials(status):
    adapter = BaiduAdapter(LLMConfig(LLMProvider.BAIDU, "echoed-id:echoed-secret", "ERNIE-4.0"))
    response = httpx.Response(status, json={"error_description": "echoed-id echoed-secret access_token=other-token"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        adapter._client = client
        with pytest.raises(LLMError) as exc:
            await adapter._get_access_token()
    for secret in ("echoed-id", "echoed-secret", "other-token"):
        assert secret not in str(exc.value)


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(staging))
    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "stored"))
    return staging


async def upload(api_env, file, background):
    async with api_env["session_factory"]() as db:
        return await scan.scan_zip(background, api_env["project"].id, file, None, db, api_env["owner"])


async def test_oversize_zip_stops_reading_and_removes_partial_copy(api_env, upload_dir, monkeypatch):
    chunk = 64 * 1024
    monkeypatch.setattr(scan, "MAX_ARCHIVE_BYTES", chunk)
    save = AsyncMock()
    monkeypatch.setattr(scan, "save_project_zip", save)
    source = BytesIO(b"x" * (3 * chunk))
    file = UploadFile(source, filename="upload.zip")
    file.read = AsyncMock(wraps=file.read)
    background = BackgroundTasks()
    with pytest.raises(HTTPException) as exc:
        await upload(api_env, file, background)
    assert exc.value.status_code in {400, 413}
    assert [call.args for call in file.read.await_args_list] == [(chunk,), (chunk,)]
    assert source.tell() == 2 * chunk
    save.assert_not_awaited()
    assert not list(upload_dir.iterdir()) and not background.tasks


@pytest.mark.parametrize("error", [OSError, asyncio.CancelledError])
async def test_zip_staging_cleanup_on_persistence_failure(api_env, upload_dir, monkeypatch, error):
    async def fail_save(project_id, path, filename, **kwargs):
        assert Path(path).read_bytes() == b"upload"
        raise error()

    monkeypatch.setattr(scan, "save_project_zip", fail_save)
    background = BackgroundTasks()
    with pytest.raises(error):
        await upload(api_env, UploadFile(BytesIO(b"upload"), filename="upload.zip"), background)
    assert not list(upload_dir.iterdir()) and not background.tasks


async def test_zip_at_limit_scans_persisted_copy_and_removes_staging(api_env, upload_dir, monkeypatch):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("hello.py", "#" + "x" * (64 * 1024))
    data.seek(0)
    monkeypatch.setattr(scan, "MAX_ARCHIVE_BYTES", len(data.getvalue()))
    monkeypatch.setattr(scan, "AsyncSessionLocal", api_env["session_factory"])
    monkeypatch.setattr(scan, "get_analysis_config", lambda _: {"max_analyze_files": 1, "llm_gap_ms": 0})
    monkeypatch.setattr(scan, "analyze_scan_file", AsyncMock(return_value={"issues": []}))
    background = BackgroundTasks()
    result = await upload(api_env, UploadFile(data, filename="upload.zip"), background)
    assert result["status"] == "queued" and not list(upload_dir.iterdir())
    await background()
    async with api_env["session_factory"]() as db:
        task = await db.get(AuditTask, result["task_id"])
        assert (task.status, task.scanned_files) == ("completed", 1)
    assert zip_storage.get_project_zip_path(api_env["project"].id).read_bytes() == data.getvalue()
    assert not list(upload_dir.iterdir())


@pytest.mark.parametrize("cancel_first", [False, True])
async def test_overlapping_workers_close_only_their_own_adapter(api_env, tmp_path, monkeypatch, cancel_first):
    bundle = {"llmConfig": {"llmProvider": "baidu", "llmApiKey": "test:key", "llmModel": "ERNIE-4.0"}}
    monkeypatch.setattr(persistence, "_load_user_config_bundle", AsyncMock(return_value=bundle))
    monkeypatch.setattr(LLMFactory, "_adapters", {})
    calls = defaultdict(list)

    def make_adapter(config):
        adapter = AsyncMock()

        async def complete(request):
            adapter.close.assert_not_awaited()
            calls[request.messages[0].content].append(adapter)
            return LLMResponse("ok")

        adapter.complete.side_effect = complete
        return adapter

    monkeypatch.setattr(LLMFactory, "_instantiate_adapter", make_adapter)
    config = LLMService(bundle).config
    cached = LLMFactory.create_adapter(config)
    factory = api_env["session_factory"]
    task_ids = []
    for _ in range(2):
        response = await api_env["client"].post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
        assert response.status_code == 200
        task_ids.append(response.json()["id"])
    first, second = task_ids
    second_ready, release_second = asyncio.Event(), asyncio.Event()

    async def run(pipeline, service, **kwargs):
        messages = [{"role": "user", "content": pipeline.task_id}]
        await asyncio.gather(service.chat_completion(messages), service.chat_completion_raw(messages))
        if pipeline.task_id == second:
            second_ready.set()
            await release_second.wait()
            events = [event async for event in service.chat_completion_stream(messages)]
            assert events[-1]["content"] == "ok"
        elif cancel_first:
            raise asyncio.CancelledError

    monkeypatch.setattr(persistence, "run_standalone_audit", run)
    loader = AsyncMock(return_value=tmp_path)
    second_worker = asyncio.create_task(persistence.run_v2_task_worker(second, factory, workspace_loader=loader))
    try:
        await asyncio.wait_for(second_ready.wait(), timeout=5)
        first_worker = persistence.run_v2_task_worker(first, factory, workspace_loader=loader)
        if cancel_first:
            with pytest.raises(asyncio.CancelledError):
                await first_worker
        else:
            await first_worker
        first_adapter, second_adapter = calls[first][0], calls[second][0]
        assert len({first_adapter, second_adapter, cached}) == 3
        assert calls[first] == [first_adapter] * 2
        first_adapter.close.assert_awaited_once_with()
        second_adapter.close.assert_not_awaited()
    finally:
        release_second.set()
        await asyncio.wait_for(second_worker, timeout=5)
    assert calls[second] == [second_adapter] * 3
    second_adapter.close.assert_awaited_once_with()
    assert LLMFactory.create_adapter(config) is cached
    cached.close.assert_not_awaited()


async def test_paginated_sse_releases_auth_and_replay_sessions(api_env, monkeypatch, mock_settings):
    factory = api_env["session_factory"]
    task_id = "replay"
    async with factory() as db:
        db.add(AgentTask(id=task_id, project_id=api_env["project"].id, created_by=api_env["owner"].id,
                         status="completed"))
        await db.flush()
        for key, seq, kind in [("a", 1, "info"), ("b", 3, "info"), ("c", 4, "task_error"),
                               ("d", 4, "info"), ("e", 8, "info"), ("f", 9, "task_complete")]:
            db.add(AgentEvent(id=key, task_id=task_id, sequence=seq, event_type=kind))
        await db.commit()

    frames, auth_sessions, reads_after_frames = [], [], []
    active_replays = 0

    async def auth_db():
        async with factory() as db:
            auth_sessions.append(db)
            yield db

    @asynccontextmanager
    async def replay_db():
        nonlocal active_replays
        reads_after_frames.append(len(frames))
        async with factory() as db:
            active_replays += 1
            try:
                yield db
            finally:
                active_replays -= 1

    monkeypatch.setattr(agent_tasks, "async_session_factory", replay_db)
    monkeypatch.setattr(agent_tasks, "_EVENT_REPLAY_BATCH_SIZE", 2)
    monkeypatch.setattr(deps, "settings", mock_settings)
    app = FastAPI()
    app.include_router(agent_tasks.router)
    app.dependency_overrides[get_db] = auth_db

    async def observe_stream(scope, receive, send):
        async def observe_send(message):
            if message.get("status") == 200 or message.get("body", b"").startswith(b"id: "):
                assert not any(db.in_transaction() for db in auth_sessions)
                assert active_replays == 0
            for line in message.get("body", b"").splitlines():
                if line.startswith(b"data: "):
                    frames.append(json.loads(line[6:]))
            await send(message)

        await app(scope, receive, observe_send)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=observe_stream), base_url="http://test") as client:
        url = f"/{task_id}/events?after_sequence=1"
        assert (await client.get(url)).status_code == 401
        for user, expected in [(api_env["other"], 403), (api_env["owner"], 200)]:
            token = create_access_token(user.id)
            response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == expected

    assert [(f["id"], f["sequence"]) for f in frames] == [("b", 3), ("d", 4), ("e", 8), ("f", 9)]
    assert frames[-1]["event_type"] == "task_complete"
    assert 1 in reads_after_frames and 3 in reads_after_frames
