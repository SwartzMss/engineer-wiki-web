import sqlite3
from pathlib import Path

import pytest

from engineer_wiki_web.query_worker import QueryWorker
from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import RunStore
from test_reader import _make_workspace, _git, _commit


def _setup(tmp_path: Path):
    root, kb, _ = _make_workspace(tmp_path)
    skill = root / "engineer-llm-wiki"
    skill.mkdir()
    _git(skill, "init", "-b", "main")
    _git(skill, "config", "user.name", "Query Test")
    _git(skill, "config", "user.email", "query@example.invalid")
    (skill / "skills/wiki-query").mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Root Skill", encoding="utf-8")
    (skill / "skills/wiki-query/SKILL.md").write_text("# Query Skill", encoding="utf-8")
    sha = _commit(skill, "skill")
    kb = kb.model_copy(update={"skill": kb.skill.model_copy(update={"commit_sha": sha})})
    store = RunStore.for_workspace(root)
    return root, kb, store


def _enqueue(store, kb, key, operation="query", source=False):
    data = {"question": "介绍模块"} if operation == "query" else {"goal": "理解模块", "source_scope": [
        {"source_binding_id": "demo-source", "paths": ["source.txt"]}
    ]}
    if source:
        data["source_binding_ids"] = ["demo-source"]
    request = RunCreateRequest.model_validate({
        "contract_version": "1", "idempotency_key": key,
        "knowledge_base_id": kb.knowledge_base_id, "operation": operation, "input": data,
    })
    return store.create_run(request, kb.model_dump(mode="json"))[0]


class Host:
    def __init__(self, answer=None, action=None):
        self.answer = answer or {"outcome": "PASS", "answer": "测试答案",
            "citations": [{"page_id": "knowledge.overview", "evidence_id": "evidence-001"}]}
        self.action = action
        self.requests = []

    def execute(self, request, checkpoint):
        self.requests.append(request)
        if self.action:
            self.action()
        checkpoint()
        return self.answer


def test_query_worker_persists_result_and_skips_other_operations(tmp_path):
    root, kb, store = _setup(tmp_path)
    other = _enqueue(store, kb, "ingest", "ingest")
    run = _enqueue(store, kb, "query")
    host = Host()
    result = QueryWorker(root, store, host, "test-worker").run_once()
    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "completed"
    assert result["query_result"]["answer"] == "测试答案"
    assert result["query_result"]["snapshot_id"] == host.requests[0]["snapshot_id"]
    assert result["query_result"]["skill_commit_sha"] == kb.skill.commit_sha
    assert [p["page_id"] for p in host.requests[0]["pages"]] == ["knowledge.overview"]
    assert store.get_run(other["run_id"])["execution_status"] == "queued"
    assert RunStore.for_workspace(root).get_run(run["run_id"])["query_result"] == result["query_result"]


@pytest.mark.parametrize("citation", [
    {"page_id": "hidden-page"},
    {"page_id": "knowledge.overview", "evidence_id": "fake"},
])
def test_query_worker_rejects_unverified_citations(tmp_path, citation):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "query")
    host = Host({"outcome": "PASS", "answer": "invalid", "citations": [citation]})
    result = QueryWorker(root, store, host, "test-worker").run_once()
    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "failed"
    assert result["query_result"] is None


def test_query_worker_cancel_does_not_publish_answer(tmp_path):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "query")
    host = Host(action=lambda: store.request_cancel(run["run_id"]))
    result = QueryWorker(root, store, host, "test-worker").run_once()
    assert result["execution_status"] == "cancelled"
    assert result["query_result"] is None
    assert result["workspace"]["state"] == "ready"


def test_query_worker_blocks_explicit_source_access(tmp_path):
    root, kb, store = _setup(tmp_path)
    _enqueue(store, kb, "query", source=True)
    host = Host()
    result = QueryWorker(root, store, host, "test-worker").run_once()
    assert result["outcome"] == "BLOCKED"
    assert not host.requests


def test_v2_query_migration_preserves_runs(tmp_path):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "query")
    with sqlite3.connect(store.database_path) as db:
        db.execute("ALTER TABLE runs DROP COLUMN query_result_json")
        db.execute("DROP TABLE query_workers")
        db.execute("PRAGMA user_version = 2")
    reopened = RunStore.for_workspace(root)
    assert reopened.get_run(run["run_id"])["query_result"] is None
    assert not reopened.query_worker_available()
    reopened.announce_query_worker("test-worker")
    assert reopened.query_worker_available()
    reopened.withdraw_query_worker("test-worker")
    assert not reopened.query_worker_available()


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX external adapter")
def test_external_adapter_json_transport_and_timeout(tmp_path):
    import sys
    from engineer_wiki_web.query_worker import ExternalQueryHost

    adapter = tmp_path / "adapter"
    adapter.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "request = json.load(sys.stdin)\n"
        "json.dump({'outcome': 'BLOCKED', 'answer': request['question']}, sys.stdout)\n",
        encoding="utf-8",
    )
    adapter.chmod(0o700)
    host = ExternalQueryHost(adapter, timeout=3)
    assert host.execute({"question": "test"}, lambda: None)["answer"] == "test"

    adapter.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n", encoding="utf-8")
    with pytest.raises(TimeoutError):
        ExternalQueryHost(adapter, timeout=1).execute({}, lambda: None)


def test_unconfirmed_host_stop_does_not_commit_cancel(tmp_path):
    from engineer_wiki_web.query_worker import HostStopUnconfirmed

    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "uncertain")

    class UncertainHost:
        def execute(self, request, checkpoint):
            store.request_cancel(run["run_id"])
            raise HostStopUnconfirmed("unknown")

    with pytest.raises(HostStopUnconfirmed):
        QueryWorker(root, store, UncertainHost(), "test-worker").run_once()
    record = store.get_run(run["run_id"])
    assert record["execution_status"] == "cancel_requested"
    assert record["query_result"] is None


def test_query_worker_requires_explicit_external_adapter_and_isolation(monkeypatch, capsys):
    import sys
    from engineer_wiki_web.query_worker import main

    monkeypatch.setattr(sys, "argv", ["query_worker", "--help"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "--adapter" in help_text
    assert "--external-isolation-confirmed" in help_text
    assert "--model-image" not in help_text

    for args in ([], ["--adapter", "/unused"]):
        monkeypatch.setattr(sys, "argv", ["query_worker", *args])
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 2
