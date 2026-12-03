import json
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.query_worker import HostStopUnconfirmed, QueryWorker, build_acp_command
from engineer_wiki_web.reader import load_snapshot_data
from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import RunStore


def _setup(tmp_path):
    kb = KnowledgeBase(knowledge_base_id="demo", display_name="Demo", path="knowledge/wiki")
    root = tmp_path / kb.path
    root.mkdir(parents=True)
    (root / "index.md").write_text("---\nid: overview\n---\n# Overview\n\nVisible", encoding="utf-8")
    (root / "log.md").write_text("# Maintenance log", encoding="utf-8")
    (root / "draft.md").write_text("---\ncontent_status: candidate\n---\nHidden", encoding="utf-8")
    (root / "_meta").mkdir()
    (root / "_meta" / "private.md").write_text("Hidden metadata", encoding="utf-8")
    config = tmp_path / "runtime/config/knowledge-bases.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"schema_version": 1, "knowledge_bases": [kb.model_dump()]}), encoding="utf-8")
    return kb, RunStore.for_workspace(tmp_path)


def _enqueue(store, kb, key="query", snapshot_id=None):
    snapshot_id = snapshot_id or load_snapshot_data(kb, store.database_path.parents[2])["snapshot_id"]
    chat = store.create_chat(kb.knowledge_base_id, snapshot_id)
    request = RunCreateRequest.model_validate({
        "contract_version": "1", "idempotency_key": key, "knowledge_base_id": kb.knowledge_base_id,
        "operation": "query", "input": {"question": "介绍模块", "snapshot_id": snapshot_id, "chat_id": chat["chat_id"]},
    })
    return store.create_run(request, kb.model_dump(mode="json"))[0]


class Host:
    def __init__(self, answer=None, action=None):
        self.answer = answer or {"outcome": "PASS", "answer": "测试答案", "citations": [{"page_id": "overview"}]}
        self.action = action
        self.views = []
        self.prompts = []

    def execute_chat(self, workspace, prompt, checkpoint, expected_session, on_preview):
        self.views.append(workspace)
        self.prompts.append(prompt)
        assert (workspace / "index.md").read_text(encoding="utf-8").endswith("Visible")
        assert not (workspace / "draft.md").exists()
        assert not (workspace / "log.md").exists()
        assert not (workspace / "_meta").exists()
        assert not (workspace / ".git").exists()
        index = json.loads((workspace / ".wiki-query-index.json").read_text(encoding="utf-8"))
        assert index[0]["page_id"] == "overview"
        assert "Visible" not in prompt
        if self.action:
            self.action()
        checkpoint()
        return self.answer, "acp-test-session"


def test_directory_query_uses_only_reader_visible_view_and_binds_answer(tmp_path):
    kb, store = _setup(tmp_path)
    snap = load_snapshot_data(kb, tmp_path)
    run = _enqueue(store, kb, snapshot_id=snap["snapshot_id"])
    host = Host()
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "completed"
    assert result["query_result"]["answer"] == "测试答案"
    assert result["query_result"]["snapshot_id"] == snap["snapshot_id"]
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
    snap = load_snapshot_data(kb, tmp_path)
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


def test_unconfirmed_stop_does_not_ack_cancel(tmp_path):
    import shutil

    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    view = store.database_path.parent / "chat-views" / run["request"]["input"]["chat_id"]

    class UncertainHost:
        def execute_chat(self, workspace, prompt, checkpoint, expected_session, on_preview):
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


def test_read_only_launch_command_and_check_for_missing_cli(monkeypatch, capsys):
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
    assert "--external-isolation-confirmed" not in help_text
    monkeypatch.setattr("engineer_wiki_web.query_worker.shutil.which", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["query_worker"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "找不到 traecli" in capsys.readouterr().err


def test_session_persistence_failure_does_not_stop_worker(tmp_path):
    from engineer_wiki_web.acp_process import SessionPersistenceError

    kb, store = _setup(tmp_path)
    first = _enqueue(store, kb, key="first")

    class FailingOnce(Host):
        def execute_chat(self, workspace, prompt, checkpoint, expected_session, on_preview):
            if not self.views:
                self.views.append(workspace)
                raise SessionPersistenceError("会话持久化无法保证")
            return super().execute_chat(workspace, prompt, checkpoint, expected_session, on_preview)

    host = FailingOnce()
    worker = QueryWorker(tmp_path, store, host, "worker")
    assert worker.run_once()["execution_status"] == "failed"
    assert not host.views[0].exists()
    chat = store.get_chat(first["request"]["input"]["chat_id"])
    assert not chat["can_continue"]
    assert "持久化" in chat["turns"][0]["failure_message"]
    _enqueue(store, kb, key="second")
    assert worker.run_once()["execution_status"] == "completed"
    assert store.query_worker_available()


@pytest.mark.parametrize("change", ["deleted", "moved", "invalid"])
def test_queued_turn_revalidates_current_config(tmp_path, change):
    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    config = tmp_path / "runtime/config/knowledge-bases.yaml"
    if change == "deleted":
        config.write_text('{"schema_version":1,"knowledge_bases":[]}', encoding="utf-8")
    elif change == "moved":
        config.write_text(json.dumps({"schema_version": 1, "knowledge_bases": [
            {**kb.model_dump(), "path": "knowledge/other"}]}), encoding="utf-8")
    else:
        config.write_text("invalid: [", encoding="utf-8")
    host = Host()
    assert QueryWorker(tmp_path, store, host, "worker").run_once()["execution_status"] == "failed"
    assert not host.views
    assert "知识库" in store.get_chat(run["request"]["input"]["chat_id"])["turns"][0]["failure_message"]


def test_config_revoked_during_turn_does_not_publish_answer(tmp_path):
    kb, store = _setup(tmp_path)
    run = _enqueue(store, kb)
    config = tmp_path / "runtime/config/knowledge-bases.yaml"
    host = Host(action=lambda: config.unlink())
    result = QueryWorker(tmp_path, store, host, "worker").run_once()
    assert result["execution_status"] == "failed"
    assert result["query_result"] is None
    assert not host.views[0].exists()


def test_config_override_is_respected(tmp_path):
    from engineer_wiki_web.settings import Settings

    kb, store = _setup(tmp_path)
    _enqueue(store, kb)
    default = tmp_path / "runtime/config/knowledge-bases.yaml"
    override = tmp_path / "override.yaml"
    default.rename(override)
    worker = QueryWorker(tmp_path, store, Host(), "worker",
                         settings=Settings(tmp_path, override, "override.yaml"))
    assert worker.run_once()["execution_status"] == "completed"


def test_cleanup_failure_does_not_stop_worker(tmp_path, monkeypatch):
    import engineer_wiki_web.query_worker as module

    kb, store = _setup(tmp_path)
    _enqueue(store, kb, key="first")
    real_cleanup = module.cleanup_view
    host = Host()
    worker = QueryWorker(tmp_path, store, host, "worker")

    def fail_cleanup(view):
        raise PermissionError("locked")

    monkeypatch.setattr(module, "cleanup_view", fail_cleanup)
    assert worker.run_once()["execution_status"] == "failed"
    assert host.views[0].exists()
    monkeypatch.setattr(module, "cleanup_view", real_cleanup)
    real_cleanup(host.views[0])
    _enqueue(store, kb, key="second")
    assert worker.run_once()["execution_status"] == "completed"


def test_keyboard_interrupt_retains_view_until_process_stop_can_be_checked(tmp_path):
    from engineer_wiki_web.query_worker import cleanup_view

    kb, store = _setup(tmp_path)
    _enqueue(store, kb)

    def interrupt():
        raise KeyboardInterrupt()

    host = Host(action=interrupt)
    worker = QueryWorker(tmp_path, store, host, "worker")
    try:
        with pytest.raises(KeyboardInterrupt):
            worker.run_once()
        assert host.views[0].exists()
        assert not store.query_worker_available()
    finally:
        if host.views:
            cleanup_view(host.views[0])
