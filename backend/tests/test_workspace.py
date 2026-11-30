import os
import stat
import subprocess
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.workspace import WorkspaceError, WorkspaceManager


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
    _git(path, "config", "user.name", "Workspace Test")
    _git(path, "config", "user.email", "workspace-test@example.invalid")
    (path / filename).write_text("initial\n", encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


def _knowledge_base(root: Path) -> tuple[KnowledgeBase, dict[str, str]]:
    skill = _make_repo(root / "skills" / "wiki-skills")
    source = _make_repo(root / "sources" / "demo-source", "source.txt")
    wiki = _make_repo(root / "knowledge" / "wiki")
    registry = _make_repo(root / "knowledge" / "records")
    config = KnowledgeBase.model_validate(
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
    return config, {
        "demo-source": source,
        "wiki": wiki,
        "registry": registry,
    }


def test_prepare_creates_pinned_isolated_worktrees_and_cleanup(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    run_id = "run_" + "a" * 32

    prepared = manager.prepare(
        run_id=run_id,
        knowledge_base=kb,
        operation="ingest",
        source_revisions={"demo-source": commits["demo-source"]},
        wiki_base_commit=commits["wiki"],
        registry_base_commit=commits["registry"],
    )

    roles = {item.role: item for item in prepared.repositories}
    assert roles["skill"].commit_sha == kb.skill.commit_sha
    assert roles["source:demo-source"].commit_sha == commits["demo-source"]
    assert roles["wiki"].commit_sha == commits["wiki"]
    assert roles["wiki"].access == "candidate"
    assert roles["registry"].access == "candidate"
    assert (prepared.manifest_path).is_file()
    assert _git(tmp_path / "knowledge/wiki", "status", "--porcelain") == ""

    manager.cleanup(run_id)

    assert not prepared.root.exists()
    assert _git(tmp_path / "knowledge/wiki", "worktree", "list", "--porcelain").count("worktree ") == 1


def test_source_and_skill_worktrees_are_marked_read_only_on_posix(tmp_path: Path):
    if os.name != "posix":
        pytest.skip("POSIX permission assertion")
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    prepared = manager.prepare(
        run_id="run_" + "b" * 32,
        knowledge_base=kb,
        operation="ingest",
        source_revisions={"demo-source": commits["demo-source"]},
        wiki_base_commit=commits["wiki"],
        registry_base_commit=commits["registry"],
    )

    roles = {item.role: item for item in prepared.repositories}
    assert stat.S_IMODE(roles["skill"].path.stat().st_mode) == 0o555
    assert stat.S_IMODE(roles["source:demo-source"].path.stat().st_mode) == 0o555
    manager.cleanup(prepared.run_id)


def test_prepare_rejects_unpinned_or_unknown_source_revisions(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)

    with pytest.raises(WorkspaceError, match="Source Revision"):
        manager.prepare(
            run_id="run_" + "c" * 32,
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"unknown-source": commits["demo-source"]},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )

    with pytest.raises(WorkspaceError, match="完整 40 位 SHA"):
        manager.prepare(
            run_id="run_" + "d" * 32,
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"demo-source": "main"},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )


def test_prepare_rejects_invalid_run_id_and_unsupported_operation(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)

    with pytest.raises(WorkspaceError, match="run_id"):
        manager.prepare(
            run_id="../escape",
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"demo-source": commits["demo-source"]},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )

    with pytest.raises(WorkspaceError, match="不支持"):
        manager.prepare(
            run_id="run_" + "e" * 32,
            knowledge_base=kb,
            operation="lint",
            source_revisions={},
            wiki_base_commit=commits["wiki"],
        )


def test_cleanup_refuses_symlinked_workspace_root(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    prepared = manager.prepare(
        run_id="run_" + "f" * 32,
        knowledge_base=kb,
        operation="query",
        source_revisions={},
        wiki_base_commit=commits["wiki"],
    )
    (prepared.root / "tampered").symlink_to(tmp_path.parent, target_is_directory=True)

    with pytest.raises(WorkspaceError, match="符号链接"):
        manager.cleanup(prepared.run_id)


def test_manager_rejects_runtime_symlink_escape(tmp_path: Path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (workspace / "runtime").symlink_to(outside, target_is_directory=True)

    with pytest.raises(WorkspaceError, match="runtime"):
        WorkspaceManager(workspace)

    assert list(outside.iterdir()) == []


def _enqueue(store, kb, operation="ingest"):
    from engineer_wiki_web.run_models import RunCreateRequest
    payload = {"goal": "梳理模块", "source_scope": [
        {"source_binding_id": "demo-source", "paths": ["source.txt"]}
    ]} if operation == "ingest" else {"question": "模块是什么"}
    request = RunCreateRequest.model_validate({
        "contract_version": "1", "idempotency_key": "workspace-test",
        "knowledge_base_id": kb.knowledge_base_id,
        "operation": operation, "input": payload,
    })
    return store.create_run(request, kb.model_dump(mode="json"))[0]


def test_lifecycle_persists_plan_and_recovers_metadata(tmp_path):
    from engineer_wiki_web.run_store import RunStore
    from engineer_wiki_web.workspace_lifecycle import WorkspaceLifecycle
    kb, commits = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _enqueue(store, kb)
    lifecycle = WorkspaceLifecycle(tmp_path, store)
    result = lifecycle.claim_and_prepare("worker-1")
    assert result["execution_status"] == "starting"
    assert result["workspace"]["state"] == "ready"
    assert lifecycle.claim_and_prepare("worker-2") is None
    reopened = WorkspaceLifecycle(tmp_path, RunStore.for_workspace(tmp_path))
    record = reopened.inspect(run["run_id"])
    assert record["plan"]["wiki_base_commit"] == commits["wiki"]
    assert record["plan"]["source_revisions"] == {"demo-source": commits["demo-source"]}
    store.request_cancel(run["run_id"])
    store.acknowledge_cancel(run["run_id"], "worker-1")
    from engineer_wiki_web.run_store import RunStateConflict
    with pytest.raises(RunStateConflict):
        reopened.cleanup_read_only(run["run_id"])
    assert (tmp_path / record["ref"]).exists()
    lifecycle.manager.cleanup(run["run_id"])


def test_query_cleanup_is_terminal_and_idempotent(tmp_path, monkeypatch):
    from engineer_wiki_web.run_store import RunStore, RunStateConflict
    from engineer_wiki_web.workspace_lifecycle import WorkspaceLifecycle
    kb, commits = _knowledge_base(tmp_path)
    monkeypatch.setattr("engineer_wiki_web.workspace_lifecycle.read_published_snapshot",
                        lambda *args: {"wiki_commit_sha": commits["wiki"], "snapshot_id": "a" * 64})
    store = RunStore.for_workspace(tmp_path)
    run = _enqueue(store, kb, "query")
    lifecycle = WorkspaceLifecycle(tmp_path, store)
    result = lifecycle.claim_and_prepare("worker-1")
    assert result["workspace"]["state"] == "ready"
    with pytest.raises(RunStateConflict):
        lifecycle.cleanup_read_only(run["run_id"])
    store.request_cancel(run["run_id"])
    store.acknowledge_cancel(run["run_id"], "worker-1")
    lifecycle.cleanup_read_only(run["run_id"])
    lifecycle.cleanup_read_only(run["run_id"])
    assert store.workspace_record(run["run_id"])["state"] == "cleaned"
    assert not (tmp_path / result["workspace"]["ref"]).exists()


def test_lifecycle_rejects_unverified_query(tmp_path, monkeypatch):
    from engineer_wiki_web.run_store import RunStore
    from engineer_wiki_web.workspace_lifecycle import WorkspaceLifecycle
    kb, _ = _knowledge_base(tmp_path)
    store = RunStore.for_workspace(tmp_path)
    run = _enqueue(store, kb, "query")
    def reject(*args):
        raise ValueError("invalid snapshot")
    monkeypatch.setattr("engineer_wiki_web.workspace_lifecycle.read_published_snapshot", reject)
    result = WorkspaceLifecycle(tmp_path, store).claim_and_prepare("worker-1")
    assert result["execution_status"] == "failed"
    assert result["workspace"]["state"] is None
    assert not (tmp_path / "runtime/workspaces" / run["run_id"]).exists()


def test_workspace_schema_migration_preserves_existing_run(tmp_path):
    import sqlite3
    from engineer_wiki_web.run_store import RunStore
    kb, _ = _knowledge_base(tmp_path)
    database = tmp_path / "runs.sqlite3"
    store = RunStore(database)
    run = _enqueue(store, kb)
    with sqlite3.connect(database) as connection:
        for column in ("workspace_state", "workspace_ref", "workspace_plan_json"):
            connection.execute("ALTER TABLE runs DROP COLUMN " + column)
        connection.execute("ALTER TABLE runs DROP COLUMN query_result_json")
        connection.execute("DROP TABLE query_workers")
        connection.execute("PRAGMA user_version = 1")
    reopened = RunStore(database)
    assert reopened.get_run(run["run_id"])["workspace"]["state"] is None
    assert reopened.get_run(run["run_id"])["execution_status"] == "queued"
