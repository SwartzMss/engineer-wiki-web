from datetime import datetime, timedelta, timezone
import os
import stat

import pytest

from engineer_wiki_web.run_models import DeepQueryRunCreateRequest, RunCreateRequest
from engineer_wiki_web.run_store import (
    IdempotencyConflict,
    RunStateConflict,
    RunStore,
    RunStoreError,
)


def _request(
    store: RunStore,
    *,
    chat_id: str | None = None,
    idempotency_key: str = "request-001",
    question: str = "启动主流程是什么？",
) -> RunCreateRequest:
    chat_id = chat_id or store.create_chat("demo", "a" * 64)["chat_id"]
    return RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": idempotency_key,
            "knowledge_base_id": "demo",
            "operation": "query",
            "input": {"question": question, "chat_id": chat_id, "snapshot_id": "a" * 64},
        }
    )


def _create(store: RunStore, request: RunCreateRequest | None = None) -> dict:
    run, created = store.create_run(
        request or _request(store),
        config_snapshot={"path": "knowledge/wiki"},
    )
    assert created is True
    return run


def test_run_is_persisted_and_initial_event_is_created(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    created = _create(store)
    reopened = RunStore(tmp_path / "runs.sqlite3")

    loaded = reopened.get_run(created["run_id"])
    events = reopened.list_events(created["run_id"])

    assert loaded["execution_status"] == "queued"
    assert loaded["stage"] == "awaiting_runner"
    assert loaded["request"]["operation"] == "query"
    assert events["next_cursor"] == 1
    assert events["events"][0]["event_type"] == "run.queued"


def test_chat_history_applies_limit_after_sorting_by_latest_question(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "runs.sqlite3")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("engineer_wiki_web.run_store._now", lambda: now)
    old = store.create_chat("demo", "a" * 64)
    now += timedelta(days=1)
    for _ in range(100):
        store.create_chat("demo", "a" * 64)
    assert old["chat_id"] not in [item["chat_id"] for item in store.list_chats("demo")]

    now += timedelta(days=1)
    run = _create(store, _request(store, chat_id=old["chat_id"]))
    first = store.list_chats("demo")[0]
    assert first["chat_id"] == old["chat_id"]
    assert first["last_activity_at"] == run["created_at"]


def test_same_idempotency_key_and_payload_returns_existing_run(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    first = _create(store)
    second, created = store.create_run(
        _request(store, chat_id=first["request"]["input"]["chat_id"]),
        config_snapshot={"path": "knowledge/wiki"},
    )

    assert created is False
    assert second["run_id"] == first["run_id"]
    assert len(store.list_events(first["run_id"])["events"]) == 1


def test_same_idempotency_key_with_different_payload_conflicts(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    first = _create(store)

    with pytest.raises(IdempotencyConflict):
        store.create_run(
            _request(store, chat_id=first["request"]["input"]["chat_id"], question="另一个问题"),
            config_snapshot={"path": "knowledge/wiki"},
        )


def test_event_cursor_is_monotonic_and_paginated(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    claimed = store.claim_next_run("worker-1")
    assert claimed["run_id"] == run["run_id"]
    store.mark_running(run["run_id"], "worker-1")
    store.append_progress(
        run["run_id"],
        "worker-1",
        stage="querying_source",
        message="正在读取固定版本来源。",
    )

    first_page = store.list_events(run["run_id"], cursor=0, limit=2)
    second_page = store.list_events(
        run["run_id"], cursor=first_page["next_cursor"], limit=2
    )

    assert [event["cursor"] for event in first_page["events"]] == [1, 2]
    assert first_page["has_more"] is True
    assert [event["cursor"] for event in second_page["events"]] == [3, 4]
    assert second_page["has_more"] is False


def test_queued_run_can_be_cancelled_idempotently(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)

    cancelled = store.request_cancel(run["run_id"])
    repeated = store.request_cancel(run["run_id"])

    assert cancelled["execution_status"] == "cancelled"
    assert repeated["execution_status"] == "cancelled"
    assert len(store.list_events(run["run_id"])["events"]) == 2


def test_running_run_requires_worker_acknowledgement_to_cancel(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    store.claim_next_run("worker-1")
    store.mark_running(run["run_id"], "worker-1")

    requested = store.request_cancel(run["run_id"])
    assert requested["execution_status"] == "cancel_requested"

    cancelled = store.acknowledge_cancel(run["run_id"], "worker-1")
    assert cancelled["execution_status"] == "cancelled"


def test_worker_lease_is_required_and_expires(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    store.claim_next_run("worker-1", lease_seconds=5)

    with pytest.raises(RunStateConflict):
        store.mark_running(run["run_id"], "worker-2")

    future = datetime.now(timezone.utc) + timedelta(seconds=10)
    assert store.interrupt_expired_leases(now=future) == 1
    interrupted = store.get_run(run["run_id"])

    assert interrupted["execution_status"] == "interrupted"
    assert interrupted["outcome"] == "BLOCKED"


def test_run_store_rejects_workspace_symlink_escape(tmp_path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    try:
        (workspace / "runtime").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("host does not permit symlink creation")

    with pytest.raises(RunStoreError):
        RunStore.for_workspace(workspace)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file mode assertion")
def test_run_store_database_permissions_are_private(tmp_path):
    database = tmp_path / "runs.sqlite3"
    RunStore(database)

    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_query_run_has_no_ai_review_phase(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    request = _request(store)
    run, created = store.create_run(request, config_snapshot={})

    assert created is True
    assert "review" not in run
    assert "agent_host" not in run


def test_worker_never_claims_legacy_knowledge_production_runs(tmp_path):
    import sqlite3

    store = RunStore(tmp_path / "runs.sqlite3")
    legacy = _create(store)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "UPDATE runs SET operation = 'ingest' WHERE run_id = ?",
            (legacy["run_id"],),
        )
    query = _create(store, _request(store, idempotency_key="query-002"))

    claimed = store.claim_next_run("query-worker")

    assert claimed["run_id"] == query["run_id"]
    assert store.get_run(legacy["run_id"])["execution_status"] == "queued"


def test_v3_upgrade_preserves_chat_history_and_interrupts_old_runs(tmp_path):
    import json
    import sqlite3
    from pathlib import Path

    db = tmp_path / "runs.sqlite3"
    fixture = Path(__file__).parent / "fixtures" / "run_store_v3.sql"
    now = "2026-01-01T00:00:00.000Z"
    cid = "chat_" + "a" * 32
    snapshot = "a" * 64
    result = {"outcome": "PASS", "answer": "历史回答", "snapshot_id": snapshot,
              "wiki_commit_sha": None, "skill_commit_sha": None,
              "citations": [{"page_id": "overview", "evidence_id": None}]}
    with sqlite3.connect(db) as connection:
        connection.executescript(fixture.read_text(encoding="utf-8"))
        for rid, status, linked in (("old-completed", "completed", True),
                                    ("old-standalone", "queued", False),
                                    ("old-active", "running", True)):
            chat_id = cid if status == "completed" else "chat_" + "b" * 32
            payload = {"operation": "query", "input": {"question": rid,
                       "chat_id": chat_id, "snapshot_id": snapshot}}
            connection.execute("""INSERT INTO runs
                (run_id,knowledge_base_id,operation,idempotency_key,request_digest,
                 request_json,config_snapshot_json,execution_status,stage,
                 created_at,updated_at,query_result_json,workspace_state)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, "demo", "query", rid, rid, json.dumps(payload),
                 '{"path":"knowledge/wiki"}', status, status, now, now,
                 json.dumps(result, ensure_ascii=False) if status == "completed" else None, "ready"))
            connection.execute("INSERT INTO run_events VALUES (?,?,?,?,?,?,?,?)",
                               ("event-" + rid, rid, 1, "run.queued", "queued", "info", "historical", now))
            if linked:
                connection.execute("INSERT INTO chat_sessions VALUES (?,?,?,?)",
                                   (chat_id, "demo", snapshot, now))
                connection.execute("INSERT INTO chat_turns(run_id,chat_id,turn,acp_session_id,cwd) VALUES (?,?,?,?,?)",
                                   (rid, chat_id, 1, "acp-old" if status == "completed" else None, "/old/chat"))
        connection.execute("INSERT INTO query_workers VALUES (?,?)", ("old-worker", "2099-01-01T00:00:00.000Z"))

    reopened = RunStore(db)
    chat = reopened.get_chat(cid)
    assert chat["can_continue"]
    assert chat["turns"][0]["query_result"] == result
    assert reopened.get_run("old-standalone")["execution_status"] == "interrupted"
    assert reopened.get_run("old-active")["execution_status"] == "interrupted"
    assert reopened.claim_next_run("new-worker") is None
    assert not reopened.query_worker_available()
    assert reopened.list_events("old-completed")["events"][0]["message"] == "historical"
    assert len(reopened.list_events("old-active")["events"]) == 2
    with sqlite3.connect(db) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
        cols = {r[1] for r in connection.execute("PRAGMA table_info(runs)")}
        assert not {"workspace_state", "review_execution_status", "publication_ref"} & cols


def test_web_store_reuses_initialized_database_and_reopens_replacement(tmp_path, monkeypatch):
    from engineer_wiki_web.run_store import web_run_store

    calls = []
    initialize = RunStore._initialize

    def counted(self):
        calls.append(self.database_path)
        initialize(self)

    monkeypatch.setattr(RunStore, "_initialize", counted)
    first = web_run_store(tmp_path)
    assert web_run_store(tmp_path) is first
    first.create_chat("demo", "a" * 64)
    assert web_run_store(tmp_path) is first
    assert len(calls) == 1
    first.database_path.rename(first.database_path.with_suffix(".backup"))
    second = web_run_store(tmp_path)
    assert second is not first
    assert len(calls) == 2
    assert not second.list_chats("demo")


def _deepquery_request(key="deepquery-001", question="分析启动流程中的竞态"):
    return DeepQueryRunCreateRequest.model_validate({
        "contract_version": "1",
        "idempotency_key": key,
        "knowledge_base_id": "demo",
        "operation": "deepquery",
        "input": {"question": question, "snapshot_id": "a" * 64},
    })


def test_deepquery_run_is_standalone_and_idempotent(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    request = _deepquery_request()
    config = {
        "knowledge_base_id": "demo",
        "path": "knowledge/wiki",
        "raw_sources": [{"id": "code", "adapter": "git", "location": "code"}],
    }

    first, created = store.create_deepquery_run(request, config)
    repeated, repeated_created = store.create_deepquery_run(request, config)

    assert created is True
    assert repeated_created is False
    assert repeated["run_id"] == first["run_id"]
    assert first["operation"] == "deepquery"
    assert first["request"]["input"] == {"question": "分析启动流程中的竞态", "snapshot_id": "a" * 64}
    assert store.claim_next_run("deepquery-worker", operation="query") is None
    claimed = store.claim_next_run("deepquery-worker", operation="deepquery")
    assert claimed["run_id"] == first["run_id"]
    store.mark_running(first["run_id"], "deepquery-worker")

    completed = store.complete_deepquery(first["run_id"], "deepquery-worker", {
        "outcome": "PARTIAL",
        "answer": "找到部分实现证据。",
        "citations": [{
            "source_id": "code", "revision": "a" * 40,
            "path": "src/startup.c", "line_start": 10, "line_end": 20,
        }],
    })

    assert completed["execution_status"] == "completed"
    assert completed["query_result"]["citations"][0]["source_id"] == "code"


def test_deepquery_worker_heartbeat_is_separate_from_query_worker(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")

    store.announce_deepquery_worker("deepquery-worker")

    assert store.deepquery_worker_available() is True
    assert store.query_worker_available() is False
    store.withdraw_deepquery_worker("deepquery-worker")
    assert store.deepquery_worker_available() is False


def test_query_worker_never_claims_deepquery_runs(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    request = _deepquery_request()
    run, _ = store.create_deepquery_run(request, config_snapshot={})

    assert store.claim_next_run("query-worker", operation="query") is None
    assert store.get_run(run["run_id"])["execution_status"] == "queued"


def test_run_store_v4_adds_separate_deepquery_worker_registry(tmp_path):
    import sqlite3

    database = tmp_path / "runs.sqlite3"
    store = RunStore(database)
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DROP TABLE deepquery_workers")
        old_sql = connection.execute("SELECT sql FROM sqlite_master WHERE name='runs'").fetchone()[0]
        old_sql = old_sql.replace("owner_id TEXT NOT NULL REFERENCES browser_identities(owner_id),", "")
        old_sql = old_sql.replace("UNIQUE(owner_id,knowledge_base_id,idempotency_key)", "UNIQUE(knowledge_base_id,idempotency_key)")
        connection.execute("DROP TABLE runs")
        connection.execute(old_sql)
        connection.execute("DROP INDEX idx_chat_owner_kb")
        connection.execute("ALTER TABLE chat_sessions DROP COLUMN owner_id")
        connection.execute("DROP TABLE browser_identities")
        connection.execute("PRAGMA user_version=4")

    upgraded = RunStore(database)
    upgraded.announce_deepquery_worker("deepquery-worker")

    assert upgraded.deepquery_worker_available("deepquery-worker")
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
