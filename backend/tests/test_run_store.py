from datetime import datetime, timedelta, timezone
import os
import sqlite3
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
    goal: str = "梳理启动主流程",
) -> RunCreateRequest:
    return RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": idempotency_key,
            "knowledge_base_id": "demo",
            "operation": "ingest",
            "input": {
                "goal": goal,
                "source_scope": [
                    {"source_binding_id": "demo-source", "paths": ["src/runtime/"]}
                ],
            },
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
    assert loaded["request"]["operation"] == "ingest"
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
            _request(goal="另一个任务"),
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
    assert run["review"]["execution_status"] is None


def test_workspace_reference_is_persisted_and_cleanup_is_retryable(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    claimed = store.claim_next_run("worker-1")
    assert claimed["run_id"] == run["run_id"]

    plan = {
        "plan_version": 1,
        "skill_commit_sha": "a" * 40,
        "source_revisions": {"demo-source": "b" * 40},
        "wiki_base_commit": "c" * 40,
        "registry_base_commit": "d" * 40,
    }
    store.begin_workspace_preparation(
        run["run_id"],
        "worker-1",
        execution_context=plan,
        relative_path=f"runtime/workspaces/{run['run_id']}",
    )
    ready = store.mark_workspace_ready(
        run["run_id"],
        "worker-1",
        relative_path=f"runtime/workspaces/{run['run_id']}",
        manifest_sha256="e" * 64,
    )
    assert ready["workspace"]["status"] == "ready"

    reopened = RunStore(tmp_path / "runs.sqlite3")
    context = reopened.get_execution_context(run["run_id"], "worker-1")
    assert context["execution_context"] == plan
    assert context["run"]["workspace"]["manifest_sha256"] == "e" * 64

    reopened.mark_running(run["run_id"], "worker-1")
    completed = reopened.complete_run(run["run_id"], "worker-1", outcome="PASS")
    assert completed["workspace"]["status"] == "cleanup_pending"

    cleanup = reopened.claim_next_workspace_cleanup("cleanup-worker")
    assert cleanup == {
        "run_id": run["run_id"],
        "relative_path": f"runtime/workspaces/{run['run_id']}",
        "manifest_sha256": "e" * 64,
    }
    cleaned = reopened.mark_workspace_cleaned(run["run_id"], "cleanup-worker")
    assert cleaned["workspace"]["status"] == "cleaned"
    assert reopened.claim_next_workspace_cleanup("cleanup-worker") is None


def test_workspace_cleanup_lease_can_be_reclaimed_after_expiry(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    store.claim_next_run("worker-1")
    store.begin_workspace_preparation(
        run["run_id"],
        "worker-1",
        execution_context={
            "plan_version": 1,
            "skill_commit_sha": "a" * 40,
            "source_revisions": {},
            "wiki_base_commit": "b" * 40,
            "registry_base_commit": "c" * 40,
        },
        relative_path=f"runtime/workspaces/{run['run_id']}",
    )
    store.mark_workspace_ready(
        run["run_id"],
        "worker-1",
        relative_path=f"runtime/workspaces/{run['run_id']}",
        manifest_sha256="d" * 64,
    )
    store.complete_run(run["run_id"], "worker-1", outcome="PASS")

    first = store.claim_next_workspace_cleanup("cleanup-1", lease_seconds=5)
    assert first is not None

    future = datetime.now(timezone.utc) + timedelta(seconds=10)
    second = store.claim_next_workspace_cleanup("cleanup-2", lease_seconds=30)
    # A live cleanup lease cannot be stolen.
    assert second is None

    with store._transaction() as connection:
        connection.execute(
            "UPDATE runs SET workspace_cleanup_expires_at = ? WHERE run_id = ?",
            ((future - timedelta(seconds=20)).isoformat().replace("+00:00", "Z"), run["run_id"]),
        )

    reclaimed = store.claim_next_workspace_cleanup("cleanup-2", lease_seconds=30)
    assert reclaimed is not None
    assert reclaimed["run_id"] == run["run_id"]


def test_claim_filters_operations_without_blocking_supported_runs(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    lint = RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": "lint-001",
            "knowledge_base_id": "demo",
            "operation": "lint",
            "input": {"change_id": "change-001"},
        }
    )
    lint_run, _ = store.create_run(lint, config_snapshot={})
    ingest_run = _create(store, _request(idempotency_key="ingest-002"))

    claimed = store.claim_next_run(
        "worker-1",
        supported_operations={"init", "query", "ingest", "update"},
    )

    assert claimed["run_id"] == ingest_run["run_id"]
    assert store.get_run(lint_run["run_id"])["execution_status"] == "queued"


def test_interrupted_run_can_only_be_reclaimed_with_a_ready_workspace(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = _create(store)
    store.claim_next_run("worker-1", lease_seconds=5)

    with pytest.raises(RunStateConflict) as error:
        store.claim_interrupted_run(run["run_id"], "worker-2")
    assert error.value.code == "RUN_NOT_RECOVERABLE"

    store.begin_workspace_preparation(
        run["run_id"],
        "worker-1",
        execution_context={
            "plan_version": 1,
            "skill_commit_sha": "a" * 40,
            "source_revisions": {},
            "wiki_base_commit": "b" * 40,
            "registry_base_commit": "c" * 40,
        },
        relative_path=f"runtime/workspaces/{run['run_id']}",
    )
    store.mark_workspace_ready(
        run["run_id"],
        "worker-1",
        relative_path=f"runtime/workspaces/{run['run_id']}",
        manifest_sha256="d" * 64,
    )
    future = datetime.now(timezone.utc) + timedelta(seconds=10)
    assert store.interrupt_expired_leases(now=future) == 1

    recovered = store.claim_interrupted_run(run["run_id"], "worker-2")
    assert recovered["execution_status"] == "starting"
    assert recovered["workspace"]["status"] == "ready"
    assert recovered["outcome"] is None


def test_schema_v1_is_migrated_without_losing_run_rows(tmp_path):
    database = tmp_path / "runs.sqlite3"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            execution_status TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE run_events (
            event_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            cursor INTEGER NOT NULL
        );
        INSERT INTO runs (run_id, execution_status, updated_at)
        VALUES ('run_existing', 'queued', '2026-01-01T00:00:00Z');
        PRAGMA user_version = 1;
        """
    )
    connection.close()

    RunStore(database)

    connection = sqlite3.connect(database)
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    columns = {row[1] for row in connection.execute("PRAGMA table_info(runs)")}
    existing = connection.execute(
        "SELECT run_id, execution_status, workspace_status FROM runs"
    ).fetchone()
    connection.close()

    assert version == 2
    assert "execution_context_json" in columns
    assert existing == ("run_existing", "queued", "not_created")
