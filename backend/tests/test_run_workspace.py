from datetime import datetime, timedelta, timezone
import subprocess
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import RunStore
from engineer_wiki_web.run_workspace import RunWorkspaceCoordinator


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _make_repo(path: Path, filename: str = "README.md") -> str:
    path.mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Coordinator Test")
    _git(path, "config", "user.email", "coordinator-test@example.invalid")
    (path / filename).write_text("initial\n", encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


def _knowledge_base(root: Path) -> KnowledgeBase:
    skill = _make_repo(root / "skills" / "wiki-skills")
    _make_repo(root / "sources" / "demo-source", "source.txt")
    _make_repo(root / "knowledge" / "wiki")
    _make_repo(root / "knowledge" / "records")
    return KnowledgeBase.model_validate(
        {
            "knowledge_base_id": "demo",
            "display_name": "Demo",
            "wiki": {
                "repository": "knowledge/wiki",
                "target_branch": "main",
                "registry": "knowledge/records",
            },
            "skill": {
                "repository": "skills/wiki-skills",
                "commit_sha": skill,
            },
            "sources": [
                {
                    "source_binding_id": "demo-source",
                    "adapter": "git",
                    "repository": "sources/demo-source",
                    "revision_selector": "refs/heads/main",
                    "source_id": "demo",
                    "access": "read_only",
                }
            ],
        }
    )


def _request(*, key: str = "ingest-001") -> RunCreateRequest:
    return RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": key,
            "knowledge_base_id": "demo",
            "operation": "ingest",
            "input": {
                "goal": "梳理模块启动主流程",
                "source_scope": [
                    {"source_binding_id": "demo-source", "paths": ["src/runtime/"]}
                ],
            },
        }
    )


def _create_run(root: Path, store: RunStore, kb: KnowledgeBase, key: str = "ingest-001") -> dict:
    run, created = store.create_run(
        _request(key=key),
        config_snapshot=kb.model_dump(mode="json"),
    )
    assert created is True
    return run


def test_claim_prepares_one_workspace_and_completion_cleans_it(tmp_path: Path):
    kb = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _create_run(tmp_path, store, kb)
    coordinator = RunWorkspaceCoordinator(tmp_path, store=store)

    claimed = coordinator.claim_next_run("worker-1")

    assert claimed is not None
    assert claimed.run["run_id"] == run["run_id"]
    assert claimed.run["execution_status"] == "running"
    assert claimed.run["workspace"]["status"] == "ready"
    assert claimed.run["workspace"]["relative_path"] == f"runtime/workspaces/{run['run_id']}"
    assert claimed.workspace.root.is_dir()
    assert len(claimed.workspace.repositories) == 4

    # A second poll cannot claim the same Run or create a duplicate Worktree.
    assert coordinator.claim_next_run("worker-2") is None
    assert _git(tmp_path / "sources/demo-source", "worktree", "list", "--porcelain").count("worktree ") == 2

    completed = coordinator.complete_run(run["run_id"], "worker-1", outcome="PASS")

    assert completed["execution_status"] == "completed"
    assert completed["workspace"]["status"] == "cleaned"
    assert not claimed.workspace.root.exists()
    assert _git(tmp_path / "sources/demo-source", "worktree", "list", "--porcelain").count("worktree ") == 1


def test_recovery_reuses_the_same_workspace_and_pinned_source_revision(tmp_path: Path):
    kb = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _create_run(tmp_path, store, kb)
    coordinator = RunWorkspaceCoordinator(tmp_path, store=store)

    first = coordinator.claim_next_run("worker-1")
    assert first is not None
    original_source = next(
        item.commit_sha for item in first.workspace.repositories
        if item.role == "source:demo-source"
    )

    source_repo = tmp_path / "sources/demo-source"
    (source_repo / "source.txt").write_text("advanced branch\n", encoding="utf-8")
    _git(source_repo, "add", "source.txt")
    _git(source_repo, "commit", "-m", "advance source branch")
    assert _git(source_repo, "rev-parse", "HEAD") != original_source

    future = datetime.now(timezone.utc) + timedelta(seconds=600)
    assert store.interrupt_expired_leases(now=future) == 1
    assert store.get_run(run["run_id"])["workspace"]["status"] == "ready"

    recovered = coordinator.recover_interrupted_run(run["run_id"], "worker-2")

    assert recovered.run["execution_status"] == "running"
    assert recovered.workspace.root == first.workspace.root
    recovered_source = next(
        item.commit_sha for item in recovered.workspace.repositories
        if item.role == "source:demo-source"
    )
    assert recovered_source == original_source

    store.request_cancel(run["run_id"])
    cancelled = coordinator.acknowledge_cancel(run["run_id"], "worker-2")
    assert cancelled["execution_status"] == "cancelled"
    assert cancelled["workspace"]["status"] == "cleaned"


def test_coordinator_skips_lint_until_frozen_candidate_workspace_is_supported(tmp_path: Path):
    kb = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    lint = RunCreateRequest.model_validate(
        {
            "contract_version": "1",
            "idempotency_key": "lint-001",
            "knowledge_base_id": "demo",
            "operation": "lint",
            "input": {"change_id": "change-001"},
        }
    )
    lint_run, _ = store.create_run(lint, config_snapshot=kb.model_dump(mode="json"))
    ingest_run = _create_run(tmp_path, store, kb, key="ingest-002")
    coordinator = RunWorkspaceCoordinator(tmp_path, store=store)

    claimed = coordinator.claim_next_run("worker-1")

    assert claimed is not None
    assert claimed.run["run_id"] == ingest_run["run_id"]
    assert store.get_run(lint_run["run_id"])["execution_status"] == "queued"
    coordinator.fail_run(ingest_run["run_id"], "worker-1", message="test cleanup")


def test_pending_workspace_cleanup_is_recovered_by_a_new_coordinator(tmp_path: Path):
    kb = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _create_run(tmp_path, store, kb)
    first_coordinator = RunWorkspaceCoordinator(tmp_path, store=store)

    claimed = first_coordinator.claim_next_run("worker-1")
    assert claimed is not None
    # Simulate a process stopping after the terminal state is durable but before
    # it runs the cleanup queue.
    store.complete_run(run["run_id"], "worker-1", outcome="PASS")
    assert store.get_run(run["run_id"])["workspace"]["status"] == "cleanup_pending"

    restarted_coordinator = RunWorkspaceCoordinator(tmp_path, store=store)
    assert restarted_coordinator.cleanup_pending_workspaces("cleanup-worker") == 1

    final = store.get_run(run["run_id"])
    assert final["workspace"]["status"] == "cleaned"
    assert not claimed.workspace.root.exists()


def test_cancel_during_workspace_preparation_cleans_before_acknowledging(tmp_path: Path, monkeypatch):
    from engineer_wiki_web.run_workspace import RunCancelled

    kb = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _create_run(tmp_path, store, kb)
    coordinator = RunWorkspaceCoordinator(tmp_path, store=store)
    original_prepare = coordinator.manager.prepare

    def prepare_then_cancel(**kwargs):
        prepared = original_prepare(**kwargs)
        store.request_cancel(run["run_id"])
        return prepared

    monkeypatch.setattr(coordinator.manager, "prepare", prepare_then_cancel)

    with pytest.raises(RunCancelled):
        coordinator.claim_next_run("worker-1")

    final = store.get_run(run["run_id"])
    assert final["execution_status"] == "cancelled"
    assert final["workspace"]["status"] == "cleaned"
    assert not (tmp_path / "runtime/workspaces" / run["run_id"]).exists()
