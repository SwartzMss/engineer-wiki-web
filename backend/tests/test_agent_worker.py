import pytest
from pydantic import ValidationError

from engineer_wiki_web.agent_contract import (
    CandidateArtifact, ExecutionContext, ExecutionResult, HostCapabilities,
)
from engineer_wiki_web.agent_worker import AgentWorker
from engineer_wiki_web.query_worker import QueryOperation
from test_query_worker import _setup, _enqueue


class FakeAgent:
    def __init__(self, operations=("query", "ingest")):
        self.binding = HostCapabilities(host_id="fake-cli", version="1.0", operations=operations)
        self.contexts = []

    def capabilities(self):
        return self.binding

    def execute(self, context, payload, control):
        self.contexts.append(context)
        control.progress("host_running")
        control.checkpoint()
        assert "workspace_ref" not in payload
        return ExecutionResult(operation="query", outcome="PASS", query={
            "outcome": "PASS", "answer": "测试答案",
            "citations": [{"page_id": "knowledge.overview", "evidence_id": "evidence-001"}],
        })


def test_shared_worker_binds_host_and_skips_unimplemented_operations(tmp_path):
    root, kb, store = _setup(tmp_path)
    ingest = _enqueue(store, kb, "ingest", "ingest")
    query = _enqueue(store, kb, "query")
    host = FakeAgent()
    worker = AgentWorker(root, store, host, "worker", (QueryOperation(root, store, "worker"),))
    result = worker.run_once()
    assert result["run_id"] == query["run_id"]
    assert result["execution_status"] == "completed"
    assert result["agent_host"] == host.binding.model_dump(mode="json")
    assert result["query_result"]["answer"] == "测试答案"
    context = host.contexts[0]
    assert context.skill_id == "wiki-query"
    assert context.skill_commit_sha == kb.skill.commit_sha
    assert context.workspace_ref == "runtime/workspaces/" + query["run_id"]
    assert store.workspace_record(query["run_id"])["plan"]["agent_host"] == result["agent_host"]
    assert store.get_run(ingest["run_id"])["execution_status"] == "queued"
    events = store.list_events(query["run_id"])["events"]
    assert [e["stage"] for e in events if e["event_type"] == "run.progress"] == [
        "host_starting", "host_running", "host_collecting",
    ]
    assert worker.run_once() is None
    worker.close()
    assert not store.query_worker_available()


def test_host_without_query_capability_cannot_claim(tmp_path):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "query")
    with pytest.raises(ValueError, match="没有可执行"):
        AgentWorker(root, store, FakeAgent(("ingest",)), "worker",
                    (QueryOperation(root, store, "worker"),))
    assert store.get_run(run["run_id"])["execution_status"] == "queued"


def test_worker_rejects_changed_host_identity_before_claim(tmp_path):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "query")
    host = FakeAgent()
    worker = AgentWorker(root, store, host, "worker", (QueryOperation(root, store, "worker"),))
    host.binding = HostCapabilities(host_id="fake-cli", version="2.0", operations=("query",))
    with pytest.raises(ValueError, match="版本已变化"):
        worker.run_once()
    assert store.get_run(run["run_id"])["execution_status"] == "queued"


def test_unisolated_candidate_handler_is_rejected(tmp_path):
    root, _, store = _setup(tmp_path)

    class CandidateHandler:
        operation = "ingest"

    with pytest.raises(ValueError, match="强制隔离"):
        AgentWorker(root, store, FakeAgent(), "worker", (CandidateHandler(),))


@pytest.mark.parametrize("path", ["../outside", "/absolute", ".git/config", "folder/", "a//b", "C:/outside"])
def test_candidate_locator_rejects_unsafe_path(path):
    with pytest.raises(ValidationError):
        CandidateArtifact(role="wiki", path=path)


def test_candidate_result_cannot_claim_query_or_publish():
    with pytest.raises(ValidationError):
        ExecutionResult(operation="query", outcome="PASS",
                        artifacts=[{"role": "wiki", "path": "wiki/page.md"}])
    with pytest.raises(ValidationError):
        ExecutionResult(operation="ingest", outcome="PASS", publication_ref="fake")
    assert ExecutionResult(operation="ingest", outcome="PARTIAL",
                           artifacts=[{"role": "wiki", "path": "wiki/page.md"}]).artifacts


def test_context_rejects_wrong_skill_or_workspace(tmp_path):
    root, kb, store = _setup(tmp_path)
    _enqueue(store, kb, "query")
    host = FakeAgent()
    AgentWorker(root, store, host, "worker", (QueryOperation(root, store, "worker"),)).run_once()
    data = host.contexts[0].model_dump()
    for field, value in (("skill_id", "wiki-ingest"), ("workspace_ref", "/tmp/other")):
        with pytest.raises(ValidationError):
            ExecutionContext.model_validate({**data, field: value})


def test_claim_operation_set_never_falls_back_to_unfiltered_queue(tmp_path):
    root, kb, store = _setup(tmp_path)
    ingest = _enqueue(store, kb, "ingest", "ingest")
    query = _enqueue(store, kb, "query")
    with pytest.raises(ValueError):
        store.claim_next_run("worker", operations=())
    with pytest.raises(ValueError):
        store.claim_next_run("worker", operation="query", operations=("query",))
    claimed = store.claim_next_run("worker", operations=("query", "init"))
    assert claimed["run_id"] == query["run_id"]
    assert store.get_run(ingest["run_id"])["execution_status"] == "queued"
