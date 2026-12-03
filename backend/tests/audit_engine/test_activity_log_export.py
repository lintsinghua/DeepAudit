import json
from datetime import UTC, datetime

import pytest
from app.models.agent_task import AgentEvent, AgentTask, AgentTreeNode
from app.services.audit_engine import persistence
from audit_engine.test_api_v2 import api_env  # noqa: F401 - pytest fixture
from sqlalchemy import insert

TASK_ID = "abcdef01-2345-6789-abcd-0123456789ab"
URL = f"/api/v1/agent-tasks/{TASK_ID}/events/export"
TIMESTAMP = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TOOL_OUTPUT = "读取完成\n`````\n# Still tool output\n" + "a" * 250
REDACTED = "[REDACTED]"


@pytest.fixture
async def audit(api_env):  # noqa: F811
    async with api_env["session_factory"]() as db:
        for task_id in (TASK_ID, "another-task"):
            db.add(
                AgentTask(
                    id=task_id,
                    project_id=api_env["project"].id,
                    created_by=api_env["owner"].id,
                    status="running",
                )
            )
        await db.commit()
    return api_env


@pytest.fixture
async def recorded(audit, monkeypatch):
    monkeypatch.setattr(persistence, "_EVENT_EXPORT_BATCH_SIZE", 2)
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nprivate-material\n-----END OPENSSH PRIVATE KEY-----"
    async with audit["session_factory"]() as db:
        for agent_id, name in (("hunter-1", "Hunter"), ("a", "Shared"), ("b", "Shared")):
            db.add(
                AgentTreeNode(
                    task_id=TASK_ID, agent_id=agent_id, agent_name=name, agent_type="hunter"
                )
            )
        db.add_all(
            [
                AgentEvent(
                    id="last",
                    task_id=TASK_ID,
                    sequence=20,
                    event_type="info",
                    message="ambiguous",
                    event_metadata={"agent_name": "Shared"},
                ),
                AgentEvent(
                    id="b",
                    task_id=TASK_ID,
                    sequence=4,
                    event_type="info",
                    message="legacy name",
                    event_metadata={"agent_name": "Hunter"},
                ),
                AgentEvent(
                    id="a",
                    task_id=TASK_ID,
                    sequence=4,
                    event_type="tool_result",
                    phase="hunting",
                    created_at=TIMESTAMP,
                    agent_id="hunter-1",
                    tool_name="read_code",
                    tool_duration_ms=0,
                    tokens_used=12,
                    message="read with Bearer sample-token and sk-samplekey",
                    tool_input={
                        "headers": {
                            "Authorization": "Custom sensitive-header",
                            "X-API-Key": "opaque-key",
                        },
                        "body": [{"openaiApiKey": "nested-value"}, False],
                    },
                    tool_output=TOOL_OUTPUT + "\n" + pem,
                    event_metadata={
                        "detail": 'request header: Authorization: Digest username="sensitive-name", nonce="opaque"',
                        "config": [{"private_key": "private-value"}],
                        "usage": {"total_tokens": 12},
                        "arguments": json.dumps(
                            {
                                "headers": [
                                    ["X-API-Key", "pair-value"],
                                    {"name": "Authorization", "value": "named-value"},
                                ]
                            }
                        ),
                    },
                ),
                AgentEvent(
                    id="start", task_id=TASK_ID, sequence=0, event_type="start", message="started"
                ),
                AgentEvent(
                    id="c",
                    task_id=TASK_ID,
                    sequence=4,
                    event_type="info",
                    message="metadata ID",
                    event_metadata={"agent_id": "hunter-1"},
                ),
                AgentEvent(
                    task_id=TASK_ID,
                    sequence=7,
                    event_type="info",
                    message="payload ID",
                    payload={"agent_id": "hunter-1"},
                    event_metadata={"agent_id": "other"},
                ),
                AgentEvent(
                    task_id=TASK_ID,
                    sequence=8,
                    event_type="info",
                    message="different ID",
                    agent_id="other",
                    event_metadata={"agent_name": "Hunter"},
                ),
                AgentEvent(
                    task_id="another-task",
                    sequence=3,
                    event_type="info",
                    message="another task's event",
                    agent_id="hunter-1",
                ),
            ]
        )
        await db.commit()
    return audit["client"]


def assert_attachment(response, extension, media_type):
    assert response.status_code == 200
    assert response.headers["content-type"] == f"{media_type}; charset=utf-8"
    assert (
        response.headers["content-disposition"]
        == f'attachment; filename="deepaudit-activity-log-abcdef01.{extension}"'
    )
    for secret in (
        "sample-token",
        "sk-samplekey",
        "sensitive-header",
        "opaque-key",
        "nested-value",
        "private-material",
        "PRIVATE KEY-----",
        "sensitive-name",
        "private-value",
        "pair-value",
        "named-value",
        "another task's event",
    ):
        assert secret not in response.text


async def test_json_activity_log(recorded):
    response = await recorded.get(URL)
    assert_attachment(response, "json", "application/json")
    metadata, events = response.json()["metadata"], response.json()["events"]
    assert datetime.fromisoformat(metadata["exported_at"]).utcoffset().total_seconds() == 0
    assert metadata == {
        "task_id": TASK_ID,
        "task_status": "running",
        "filter_agent_id": None,
        "exported_at": metadata["exported_at"],
        "total_events": len(events),
    }
    assert [(e["sequence"], e["message"]) for e in events] == [
        (0, "started"),
        (4, "read with [REDACTED] and [REDACTED]"),
        (4, "legacy name"),
        (4, "metadata ID"),
        (7, "payload ID"),
        (8, "different ID"),
        (20, "ambiguous"),
    ]
    assert events[1] == {
        "sequence": 4,
        "timestamp": TIMESTAMP.isoformat(),
        "event_type": "tool_result",
        "phase": "hunting",
        "agent_id": "hunter-1",
        "agent_name": "Hunter",
        "message": "read with [REDACTED] and [REDACTED]",
        "tool_name": "read_code",
        "tool_input": {
            "headers": {"Authorization": REDACTED, "X-API-Key": REDACTED},
            "body": [{"openaiApiKey": REDACTED}, False],
        },
        "tool_output": TOOL_OUTPUT + "\n" + REDACTED,
        "tool_duration_ms": 0,
        "tokens_used": 12,
        "metadata": {
            "detail": "request header: Authorization: [REDACTED]",
            "config": [{"private_key": REDACTED}],
            "usage": {"total_tokens": 12},
            "arguments": json.dumps(
                {"headers": [["X-API-Key", REDACTED], {"name": "Authorization", "value": REDACTED}]}
            ),
        },
    }
    assert events[2]["agent_id"] == "hunter-1"
    assert events[-1]["agent_id"] is None


async def test_markdown_activity_log(recorded):
    response = await recorded.get(URL, params={"format": "markdown", "agent_id": "hunter-1"})
    assert_attachment(response, "md", "text/markdown")
    text = response.text
    for part in (
        "# DeepAudit Activity Log",
        TASK_ID,
        "running",
        "Exported at:",
        "Agent filter: `hunter-1`",
        "Total events: 4",
        TIMESTAMP.isoformat(),
        "hunting",
        "Hunter",
        "tool_result",
        "read_code",
        "Duration: 0 ms",
        "```json\n{",
        "read with [REDACTED] and [REDACTED]",
    ):
        assert part in text
    assert f"``````text\n{TOOL_OUTPUT}\n{REDACTED}\n``````\n" in text
    assert (
        text.index("read with")
        < text.index("legacy name")
        < text.index("metadata ID")
        < text.index("payload ID")
    )
    assert "different ID" not in text


@pytest.mark.parametrize(
    ("agent_id", "expected"),
    [
        (
            "hunter-1",
            ["read with [REDACTED] and [REDACTED]", "legacy name", "metadata ID", "payload ID"],
        ),
        ("Shared", ["ambiguous"]),
        ("a", []),
        ("missing", []),
    ],
)
async def test_activity_log_agent_filter(recorded, agent_id, expected):
    body = (await recorded.get(URL, params={"agent_id": agent_id})).json()
    assert body["metadata"]["filter_agent_id"] == agent_id
    assert body["metadata"]["total_events"] == len(expected)
    assert [event["message"] for event in body["events"]] == expected


async def test_activity_log_exports_past_the_history_page_limit(audit):
    sequences = list(range(1001))
    async with audit["session_factory"]() as db:
        await db.execute(
            insert(AgentEvent),
            [
                {"task_id": TASK_ID, "sequence": number, "event_type": "info"}
                for number in reversed(sequences)
            ],
        )
        await db.commit()
    body = (await audit["client"].get(URL)).json()
    assert body["metadata"]["total_events"] == len(sequences)
    assert [event["sequence"] for event in body["events"]] == sequences


async def test_empty_activity_log_and_access_control(audit):
    client = audit["client"]
    empty = (await client.get(URL)).json()
    assert empty["events"] == [] and empty["metadata"]["total_events"] == 0
    markdown = (await client.get(URL, params={"format": "markdown"})).text
    assert "Total events: 0" in markdown and "## Event" not in markdown
    assert (await client.get(URL, params={"format": "pdf"})).status_code == 422
    audit["set_user"](audit["other"])
    for format in ("json", "markdown"):
        assert (await client.get(URL, params={"format": format})).status_code == 403
        assert (
            await client.get(URL.replace(TASK_ID, "missing"), params={"format": format})
        ).status_code == 404
