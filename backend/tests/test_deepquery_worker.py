from __future__ import annotations

import json

import pytest

from engineer_wiki_web.deepquery_worker import (
    DeepQueryAnswer,
    DeepQueryWorker,
    make_deepquery_prompt,
)
from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.reader import load_snapshot_data
from engineer_wiki_web.run_models import DeepQueryRunCreateRequest
from engineer_wiki_web.run_store import RunStore
from engineer_wiki_web.settings import Settings


def _setup(tmp_path):
    kb = KnowledgeBase(
        knowledge_base_id="demo",
        display_name="Demo",
        path="knowledge/wiki",
        raw_sources=[{
            "id": "source-code",
            "adapter": "filesystem",
            "location": "source-code",
        }],
    )
    wiki = tmp_path / kb.path
    wiki.mkdir(parents=True)
    (wiki / "index.md").write_text("# Overview\n\nStartup flow is documented.", encoding="utf-8")
    source = tmp_path / "source-code"
    source.mkdir()
    (source / "startup.c").write_text("int main(void) {\n  return 0;\n}\n", encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(json.dumps({
        "schema_version": 1,
        "workspace_root": ".",
        "knowledge_bases": [kb.model_dump(mode="json")],
    }), encoding="utf-8")
    store = RunStore.for_workspace(tmp_path)
    settings = Settings(
        workspace_root=tmp_path.resolve(),
        config_path=config,
        config_display_path="config.yaml",
    )
    return kb, store, settings


def _enqueue(store, kb, root, key="deepquery-001"):
    snapshot = load_snapshot_data(kb, root, use_cache=False)
    request = DeepQueryRunCreateRequest.model_validate({
        "contract_version": "1",
        "idempotency_key": key,
        "knowledge_base_id": kb.knowledge_base_id,
        "operation": "deepquery",
        "input": {"question": "分析启动流程", "snapshot_id": snapshot["snapshot_id"]},
    })
    return store.create_deepquery_run(request, kb.model_dump(mode="json"))[0]


class Host:
    def __init__(self, action=None):
        self.action = action
        self.workspace = None
        self.prompt = None
        self.manifest = None

    def execute(self, workspace, prompt, checkpoint):
        self.workspace = workspace
        self.prompt = prompt
        assert (workspace / "wiki/index.md").read_text(encoding="utf-8").endswith(
            "Startup flow is documented."
        )
        assert (workspace / "raw/sources/source-code/startup.c").is_file()
        self.manifest = json.loads(
            (workspace / "raw/deepquery-manifest.json").read_text(encoding="utf-8")
        )
        assert not (workspace / "raw-snapshot").exists()
        assert str(workspace).find("source-code") == -1
        assert "wiki-deepquery" in prompt
        assert "Wiki 与 Raw Source 快照" in prompt
        if self.action:
            self.action()
        checkpoint()
        source = self.manifest["sources"][0]
        return {
            "outcome": "PASS",
            "answer": "启动入口位于 startup.c。",
            "citations": [{
                "source_id": source["id"],
                "revision": source["revision"],
                "path": "startup.c",
                "line_start": 1,
                "line_end": 3,
            }],
        }


def _worker(tmp_path, store, settings, host):
    return DeepQueryWorker(
        tmp_path, store, host, "deepquery-test-worker", settings=settings,
    )


def test_deepquery_worker_builds_isolated_wiki_and_raw_view_then_cleans_it(tmp_path, monkeypatch):
    import engineer_wiki_web.deepquery as deepquery_module

    kb, store, settings = _setup(tmp_path)
    run = _enqueue(store, kb, tmp_path)
    monkeypatch.setattr(
        deepquery_module,
        "discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )
    host = Host()

    result = _worker(tmp_path, store, settings, host).run_once()

    assert result["run_id"] == run["run_id"]
    assert result["execution_status"] == "completed"
    assert result["query_result"]["answer"] == "启动入口位于 startup.c。"\n    assert result["query_result"]["wiki_snapshot_id"]\n    assert result["query_result"]["raw_snapshot_id"] == host.manifest["snapshot_id"]
    assert result["query_result"]["citations"][0]["revision"] == host.manifest["sources"][0]["revision"]
    assert not host.workspace.exists()
    assert not (tmp_path / "runtime/state/deepquery-views").joinpath(run["run_id"]).exists()
    assert store.deepquery_worker_available("deepquery-test-worker")


def test_deepquery_worker_rejects_changed_raw_source_allowlist(tmp_path, monkeypatch):
    import engineer_wiki_web.deepquery as deepquery_module

    kb, store, settings = _setup(tmp_path)
    run = _enqueue(store, kb, tmp_path)
    monkeypatch.setattr(
        deepquery_module,
        "discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )
    config = json.loads((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    config["knowledge_bases"][0]["raw_sources"] = []
    (tmp_path / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
    host = Host()

    result = _worker(tmp_path, store, settings, host).run_once()

    assert result["execution_status"] == "failed"
    assert host.workspace is None
    assert store.get_run(run["run_id"])["query_result"] is None


def test_deepquery_worker_cancellation_does_not_publish_answer(tmp_path, monkeypatch):
    import engineer_wiki_web.deepquery as deepquery_module

    kb, store, settings = _setup(tmp_path)
    run = _enqueue(store, kb, tmp_path)
    monkeypatch.setattr(
        deepquery_module,
        "discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )
    host = Host(action=lambda: store.request_cancel(run["run_id"]))

    result = _worker(tmp_path, store, settings, host).run_once()

    assert result["execution_status"] == "cancelled"
    assert result["query_result"] is None
    assert not host.workspace.exists()


def test_deepquery_answer_requires_citations_for_pass_and_valid_line_ranges():
    with pytest.raises(ValueError):
        DeepQueryAnswer.validate_answer({
            "outcome": "PASS", "answer": "No citations", "citations": [],
        })
    with pytest.raises(ValueError):
        DeepQueryAnswer.validate_answer({
            "outcome": "PARTIAL", "answer": "Bad line range", "citations": [{
                "source_id": "source-code", "revision": "a" * 40,
                "path": "startup.c", "line_start": 4, "line_end": 2,
            }],
        })


def test_deepquery_prompt_pins_wiki_and_raw_manifest_metadata():
    manifest = {
        "snapshot_id": "b" * 64,
        "knowledge_base_id": "demo",
        "sources": [{
            "id": "source-code", "adapter": "git", "location": "source-code",
            "revision": "a" * 40, "file_count": 2, "total_bytes": 100,
        }],
    }

    prompt = make_deepquery_prompt("分析启动流程", "c" * 64, manifest)

    assert "wiki_snapshot_id" in prompt
    assert "c" * 64 in prompt
    assert "source-code" in prompt
    assert "a" * 40 in prompt
    assert "不得访问工作目录之外" in prompt
