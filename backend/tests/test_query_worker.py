import json
import sqlite3
from pathlib import Path

import pytest

from engineer_wiki_web.models import DirectoryKnowledgeBase
from engineer_wiki_web.query_worker import HostStopUnconfirmed, QueryWorker, build_acp_command
from engineer_wiki_web.reader import load_published_snapshot_data
from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import RunStore


def _setup(tmp_path):
    kb = DirectoryKnowledgeBase(knowledge_base_id="demo", display_name="Demo", path="knowledge/wiki")
    root = tmp_path / kb.path
    root.mkdir(parents=True)
    (root / "index.md").write_text("---\nid: overview\n---\n# Overview\n\nVisible", encoding="utf-8")
    (root / "draft.md").write_text("---\ncontent_status: candidate\n---\nHidden", encoding="utf-8")
    (root / "_meta").mkdir()
    (root / "_meta" / "private.md").write_text("Hidden metadata", encoding="utf-8")
    return kb, RunStore.for_workspace(tmp_path)


def _enqueue(store, kb, key="query", snapshot_id=None):
    request = RunCreateRequest.model_validate({
        "contract_version": "1", "idempotency_key": key, "knowledge_base_id": kb.knowledge_base_id,
        "operation": "query", "input": {"question": "介绍模块", "snapshot_id": snapshot_id},
    })
    return store.create_run(request, kb.model_dump(mode="json"))[0]


class Host:
    def __init__(self, answer=None, action=None):
        self.answer = answer or {"outcome": "PASS", "answer": "测试答案", "citations": [{"page_id": "overview"}]}
        self.action = action
        self.views = []
        self.prompts = []

    def execute(self, workspace, prompt, checkpoint):
        self.views.append(workspace)
        self.prompts.append(prompt)
        assert (workspace / "index.md").read_text(encoding="utf-8").endswith("Visible")
        assert not (workspace / "draft.md").exists()
        assert not (workspace / "_meta").exists()
        assert not (workspace / ".git").exists()
        index = json.loads((workspace / ".wiki-query-index.json").read_text(encoding="utf-8"))
        assert index[0]["page_id"] == "overview"
        assert "Visible" not in prompt
        if self.action:
            self.action()
        checkpoint()
        return self.answer


def test_directory_query_uses_only_reader_visible_view_and_binds_answer(tmp_path):
    kb, store = _setup(tmp_path)
    snap = load_published_snapshot_data(kb, tmp_path)
    run = _enqueue(store, kb, snapshot_id=snap["snapshot_id"])
    host = Host()
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "completed"
    assert result["query_result"]["answer"] == "测试答案"
    assert result["query_result"]["snapshot_id"] == snap["snapshot_id"]
    assert result["query_result"]["wiki_commit_sha"] is None
    assert result["query_result"]["skill_commit_sha"] is None
    assert not host.views[0].exists()
    assert not (tmp_path / "runtime/workspaces").exists()
    assert (tmp_path / kb.path / "draft.md").is_file()
    assert "介绍模块" in host.prompts[0]
    assert RunStore.for_workspace(tmp_path).get_run(run["run_id"])["query_result"] == result["query_result"]


@pytest.mark.parametrize("citation", [{"page_id": "hidden"}, {"page_id": "overview", "evidence_id": "fake"}])
def test_query_rejects_unknown_citations(tmp_path, citation):
    kb, store = _setup(tmp_path)
    _enqueue(store, kb)
    host = Host({"outcome": "PASS", "answer": "invalid", "citations": [citation]})
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["execution_status"] == "failed"
    assert result["query_result"] is None
    assert not host.views[0].exists()


def test_cancel_does_not_publish_answer(tmp_path):
    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    host = Host(action=lambda: store.request_cancel(run["run_id"]))
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["execution_status"] == "cancelled"
    assert result["query_result"] is None
    assert not host.views[0].exists()


def test_changed_snapshot_fails_before_agent(tmp_path):
    kb, store = _setup(tmp_path)
    snap = load_published_snapshot_data(kb, tmp_path)
    _enqueue(store, kb, snapshot_id=snap["snapshot_id"])
    (tmp_path / kb.path / "index.md").write_text("changed", encoding="utf-8")
    host = Host()
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["execution_status"] == "failed"
    assert not host.views


def test_empty_view_blocks_without_agent(tmp_path):
    kb, store = _setup(tmp_path)
    (tmp_path / kb.path / "index.md").unlink()
    _enqueue(store, kb)
    host = Host()
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["execution_status"] == "completed"
    assert result["query_result"]["outcome"] == "BLOCKED"
    assert not host.views


def test_v2_query_migration_preserves_runs(tmp_path):
    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    with sqlite3.connect(store.database_path) as db:
        db.execute("ALTER TABLE runs DROP COLUMN query_result_json")
        db.execute("DROP TABLE query_workers")
        db.execute("PRAGMA user_version = 2")
    reopened = RunStore.for_workspace(tmp_path)
    assert reopened.get_run(run["run_id"])["query_result"] is None
    assert not reopened.query_worker_available()
    reopened.announce_query_worker("worker")
    assert reopened.query_worker_available()
    reopened.withdraw_query_worker("worker")
    assert not reopened.query_worker_available()


def test_unconfirmed_stop_does_not_ack_cancel(tmp_path, monkeypatch):
    import tempfile
    import shutil

    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    view = tmp_path / "isolated-view"
    view.mkdir()
    monkeypatch.setattr(tempfile, "mkdtemp", lambda **kwargs: str(view))

    class UncertainHost:
        def execute(self, workspace, prompt, checkpoint):
            store.request_cancel(run["run_id"])
            raise HostStopUnconfirmed("unknown")

    try:
        with pytest.raises(HostStopUnconfirmed):
            QueryWorker(tmp_path, store, UncertainHost(), "worker").run_once()
        assert store.get_run(run["run_id"])["execution_status"] == "cancel_requested"
        assert store.get_run(run["run_id"])["query_result"] is None
        assert view.exists()
    finally:
        for path in view.iterdir():
            if path.is_file():
                path.chmod(0o600)
        shutil.rmtree(view)


def test_launch_command_and_required_isolation(monkeypatch, capsys):
    import sys
    from engineer_wiki_web.query_worker import main

    assert build_acp_command("traecli") == [
        "traecli", "--sandbox", "read-only", "--permission-mode", "default", "acp", "serve",
    ]
    monkeypatch.setattr(sys, "argv", ["query_worker", "--help"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "--adapter" not in help_text
    assert "--external-isolation-confirmed" in help_text
    monkeypatch.setattr(sys, "argv", ["query_worker"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
