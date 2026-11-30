from datetime import datetime, timedelta, timezone
import os
import stat

import pytest

from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import (
    IdempotencyConflict,
    RunStateConflict,
    RunStore,
    RunStoreError,
)


def _request(
    *,
    idempotency_key: str = "request-001",
    question: str = "启动主流程是什么？",
) -> RunCreateRequest:
    return RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": idempotency_key,
            "knowledge_base_id": "demo",
            "operation": "query",
            "input": {"question": question},
        }
    )


def _create(store: RunStore, request: RunCreateRequest | None = None) -> dict:
    run, created = store.create_run(
        request or _request(),
        config_snapshot={"wiki": {"repository": "knowledge/wiki"}},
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


def test_same_idempotency_key_and_payload_returns_existing_run(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    first = _create(store)
    second, created = store.create_run(
        _request(),
        config_snapshot={"wiki": {"repository": "knowledge/wiki"}},
    )

    assert created is False
    assert second["run_id"] == first["run_id"]
    assert len(store.list_events(first["run_id"])["events"]) == 1


def test_same_idempotency_key_with_different_payload_conflicts(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    _create(store)

    with pytest.raises(IdempotencyConflict):
        store.create_run(
            _request(question="另一个问题"),
            config_snapshot={"wiki": {"repository": "knowledge/wiki"}},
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
    (workspace / "runtime").symlink_to(outside, target_is_directory=True)

    with pytest.raises(RunStoreError):
        RunStore.for_workspace(workspace)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file mode assertion")
def test_run_store_database_permissions_are_private(tmp_path):
    database = tmp_path / "runs.sqlite3"
    RunStore(database)

    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_query_run_has_no_ai_review_phase(tmp_path):
    request = RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": "query-request-001",
            "knowledge_base_id": "demo",
            "operation": "query",
            "input": {"question": "启动流程是什么？"},
        }
    )
    store = RunStore(tmp_path / "runs.sqlite3")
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
    query = _create(store, _request(idempotency_key="query-002"))

    claimed = store.claim_next_run("query-worker")

    assert claimed["run_id"] == query["run_id"]
    assert store.get_run(legacy["run_id"])["execution_status"] == "queued"
