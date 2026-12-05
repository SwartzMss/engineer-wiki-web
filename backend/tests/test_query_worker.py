import json
import stat
from pathlib import Path

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.query_contract import bind_answer
from engineer_wiki_web.query_worker import (
    INDEX_FILE, REPAIR_PROMPT, QueryWorker, make_prompt, prepare_view,
)
from engineer_wiki_web.reader import load_snapshot_data
from engineer_wiki_web.run_models import RunCreateRequest
from engineer_wiki_web.run_store import RunStore
from engineer_wiki_web.settings import Settings


def _setup(tmp_path):
    kb = KnowledgeBase(knowledge_base_id="demo", display_name="Demo", path="knowledge/wiki")
    root = tmp_path / kb.path
    root.mkdir(parents=True)
    (root / "index.md").write_text("# Overview\n\nVisible", encoding="utf-8")
    (root / "log.md").write_text("# Maintenance log", encoding="utf-8")
    (root / "_meta").mkdir()
    (root / "_meta" / "private.md").write_text("Hidden metadata", encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(json.dumps({
        "schema_version": 1, "workspace_root": ".",
        "knowledge_bases": [kb.model_dump()],
    }), encoding="utf-8")
    return kb, RunStore.for_workspace(tmp_path)


def _worker(tmp_path, store, host, worker_id):
    settings = Settings(
        workspace_root=tmp_path.resolve(),
        config_path=tmp_path / "config.yaml",
        config_display_path="config.yaml",
    )
    return QueryWorker(tmp_path, store, host, worker_id, settings=settings)


def _enqueue(store, kb, key="query", snapshot_id=None):
    snapshot_id = snapshot_id or load_snapshot_data(kb, store.database_path.parents[2])["snapshot_id"]
    chat = store.create_chat(kb.knowledge_base_id, snapshot_id)
    request = RunCreateRequest.model_validate({
        "contract_version": "1",
        "idempotency_key": key,
        "knowledge_base_id": kb.knowledge_base_id,
        "operation": "query",
        "input": {
            "question": "介绍模块",
            "snapshot_id": snapshot_id,
            "chat_id": chat["chat_id"],
        },
    })
    return store.create_run(request, kb.model_dump(mode="json"))[0]


class Host:
    def __init__(self):
        self.views = []
        self.prompts = []

    def execute_chat(self, workspace, prompt, checkpoint, expected_session, on_preview):
        self.views.append(workspace)
        self.prompts.append(prompt)
        assert (workspace / "index.md").read_text(encoding="utf-8").endswith("Visible")
        assert not (workspace / "log.md").exists()
        assert not (workspace / "_meta").exists()
        assert not (workspace / ".git").exists()
        index = json.loads((workspace / INDEX_FILE).read_text(encoding="utf-8"))
        assert index[0]["path"] == "index.md"
        assert "Visible" not in prompt
        checkpoint()
        return {
            "outcome": "PASS",
            "answer": "测试答案",
            "citations": [{"page_id": "index.md"}],
        }, "acp-test-session"


def _snapshot():
    page = {
        "page_id": "page-demo",
        "title": "演示页面",
        "path": "modules/demo.md",
        "markdown": "# 演示页面\n\nRaw Source: src/demo.cpp#L1-L8",
    }
    return {
        "knowledge_base_id": "demo",
        "snapshot_id": "a" * 64,
        "page_details": {page["page_id"]: page},
    }


def test_prepare_view_materializes_only_markdown_and_page_index(tmp_path):
    view = tmp_path / "view"
    view.mkdir()
    prepare_view(view, _snapshot(), lambda: None)

    markdown = view / "modules" / "demo.md"
    index = json.loads((view / INDEX_FILE).read_text(encoding="utf-8"))
    assert markdown.read_text(encoding="utf-8").startswith("# 演示页面")
    assert index == [{
        "page_id": "page-demo",
        "path": "modules/demo.md",
        "title": "演示页面",
    }]
    assert not (view / ".wiki-knowledge-index.json").exists()
    assert not (view / ".wiki-knowledge").exists()
    assert stat.S_IMODE(markdown.stat().st_mode) & 0o222 == 0
    assert stat.S_IMODE((view / INDEX_FILE).stat().st_mode) & 0o222 == 0


def test_prompt_describes_markdown_only_reading_and_page_citations():
    prompt = make_prompt("模块负责什么？")
    assert INDEX_FILE in prompt
    assert "实际读取页面" in prompt
    assert '"page_id"' in prompt
    assert "Claim ID" not in prompt
    assert "Evidence ID" not in prompt
    assert ".wiki-knowledge" not in prompt


def test_query_worker_completes_with_snapshot_bound_page_citation(tmp_path):
    kb, store = _setup(tmp_path)
    snapshot = load_snapshot_data(kb, tmp_path)
    run = _enqueue(store, kb, snapshot_id=snapshot["snapshot_id"])
    host = Host()

    result = _worker(tmp_path, store, host, "worker").run_once()

    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "completed"
    assert result["query_result"]["answer"] == "测试答案"
    assert result["query_result"]["snapshot_id"] == snapshot["snapshot_id"]
    assert result["query_result"]["citations"][0]["page_id"] == snapshot["pages"][0]["page_id"]
    assert not host.views[0].exists()
    assert not (tmp_path / "runtime/workspaces").exists()
    assert "介绍模块" in host.prompts[0]


def test_page_citations_are_bound_to_snapshot():
    result = bind_answer({
        "outcome": "PASS",
        "answer": "演示回答",
        "citations": [{"page_id": "page-demo"}],
    }, _snapshot())
    assert result.citations[0].page_id == "page-demo"
    assert result.snapshot_id == "a" * 64


def test_repair_prompt_only_preserves_page_citations():
    assert "page_id" in REPAIR_PROMPT
    assert "claim_ids" not in REPAIR_PROMPT
    assert "evidence_ids" not in REPAIR_PROMPT
