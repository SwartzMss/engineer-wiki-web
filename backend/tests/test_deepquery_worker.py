from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from engineer_wiki_web.deepquery_worker import (
    DeepQueryAnswer,
    DeepQueryWorker,
    make_deepquery_prompt,
    verify_deepquery_citations,
)
from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.reader import load_snapshot_data
from engineer_wiki_web.deepquery_snapshot import materialize_raw_sources
from engineer_wiki_web.deepquery_view import prepare_deepquery_view
from engineer_wiki_web.run_models import DeepQueryRunCreateRequest
from engineer_wiki_web.run_store import RunStateConflict, RunStore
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


def _enqueue(store, kb, root, key="deepquery-001", parent_run_id=None, question="分析启动流程"):
    snapshot = load_snapshot_data(kb, root, use_cache=False)
    request = DeepQueryRunCreateRequest.model_validate({
        "contract_version": "1",
        "idempotency_key": key,
        "knowledge_base_id": kb.knowledge_base_id,
        "operation": "deepquery",
        "input": {"question": question, "snapshot_id": snapshot["snapshot_id"],
                  **({"parent_run_id": parent_run_id} if parent_run_id else {})},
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
    assert result["query_result"]["answer"] == "启动入口位于 startup.c。"
    assert result["query_result"]["wiki_snapshot_id"]
    assert result["query_result"]["raw_snapshot_id"] == host.manifest["snapshot_id"]
    assert result["query_result"]["evidence_contract_version"] == 1
    citation = result["query_result"]["citations"][0]
    assert citation["revision"] == host.manifest["sources"][0]["revision"]
    assert citation["verified"] is True
    assert citation["line_count"] == 3
    assert len(citation["file_sha256"]) == 64
    assert len(citation["evidence_id"]) == 64
    assert not host.workspace.exists()
    assert not (tmp_path / "runtime/state/deepquery-views").joinpath(run["run_id"]).exists()
    assert store.deepquery_worker_available("deepquery-test-worker")

    followup = _enqueue(
        store, kb, tmp_path, key="deepquery-002",
        parent_run_id=run["run_id"], question="刚才提到的入口由谁调用？",
    )
    followup_host = Host()
    followup_result = _worker(tmp_path, store, settings, followup_host).run_once()

    assert followup_result["execution_status"] == "completed"
    assert followup_result["query_result"]["parent_run_id"] == run["run_id"]
    assert "上轮调查上下文" in followup_host.prompt
    assert "启动入口位于 startup.c。" in followup_host.prompt
    assert result["query_result"]["citations"][0]["evidence_id"] in followup_host.prompt
    assert result["query_result"]["raw_snapshot_id"] in followup_host.prompt
    assert followup_result["query_result"]["wiki_snapshot_id"] == result["query_result"]["wiki_snapshot_id"]


def test_deepquery_parent_must_be_completed_and_keep_wiki_snapshot(tmp_path):
    kb, store, _settings = _setup(tmp_path)
    parent = _enqueue(store, kb, tmp_path, key="deepquery-parent")

    with pytest.raises(RunStateConflict, match="已完成"):
        _enqueue(store, kb, tmp_path, key="deepquery-child", parent_run_id=parent["run_id"])

    snapshot_id = parent["request"]["input"]["snapshot_id"]
    with store._connection() as connection:
        connection.execute(
            "UPDATE runs SET execution_status='completed', outcome='PASS', query_result_json=? WHERE run_id=?",
            (json.dumps({"wiki_snapshot_id": snapshot_id, "answer": "parent"}), parent["run_id"]),
        )
    with pytest.raises(RunStateConflict, match="Wiki Snapshot"):
        store.get_deepquery_parent_context(
            parent["run_id"], kb.knowledge_base_id, "f" * 64,
        )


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


def _evidence_fixture(tmp_path):
    kb, _, _ = _setup(tmp_path)
    snapshot_root = tmp_path / "raw-snapshot-evidence"
    manifest = materialize_raw_sources(kb, tmp_path, snapshot_root)
    raw_view = tmp_path / "raw-view-evidence"
    prepare_deepquery_view(snapshot_root, raw_view)
    source = manifest["sources"][0]
    citation = {
        "source_id": source["id"],
        "revision": source["revision"],
        "path": "startup.c",
        "line_start": 1,
        "line_end": 3,
    }
    answer = DeepQueryAnswer.validate_answer({
        "outcome": "PASS",
        "answer": "启动入口位于 startup.c。",
        "citations": [citation],
    })
    return answer, manifest, raw_view, citation


def test_evidence_contract_binds_citation_to_snapshot_file_hash_and_line_range(tmp_path):
    answer, manifest, raw_view, citation = _evidence_fixture(tmp_path)

    verified = verify_deepquery_citations(answer, manifest, raw_view)

    assert len(verified) == 1
    item = verified[0]
    assert item["verified"] is True
    assert item["source_id"] == citation["source_id"]
    assert item["revision"] == citation["revision"]
    assert item["path"] == citation["path"]
    assert item["line_start"] == 1
    assert item["line_end"] == 3
    assert item["line_count"] == 3
    assert item["file_sha256"] == manifest["sources"][0]["files"][0]["sha256"]
    assert len(item["evidence_id"]) == 64
    assert item["preview_start"] == 1
    assert item["preview_end"] == 3
    assert item["preview_lines"] == ["int main(void) {", "  return 0;", "}"]
    assert item["preview_truncated"] is False


@pytest.mark.parametrize("mutation,match", [
    ({"source_id": "unapproved-source"}, "未授权"),
    ({"revision": "a" * 40}, "Revision"),
    ({"path": "../outside.txt"}, "路径穿越"),
    ({"path": "not-in-manifest.txt"}, "不存在|Manifest"),
    ({"line_start": 1, "line_end": 4}, "超出文件范围"),
    ({"line_start": 1, "line_end": 201}, "超出文件范围|不能超过"),
])
def test_evidence_contract_rejects_unbound_or_invalid_locators(tmp_path, mutation, match):
    _answer, manifest, raw_view, citation = _evidence_fixture(tmp_path)
    citation.update(mutation)
    candidate = DeepQueryAnswer.validate_answer({
        "outcome": "PASS", "answer": "启动入口位于 startup.c。", "citations": [citation],
    })

    with pytest.raises(ValueError, match=match):
        verify_deepquery_citations(candidate, manifest, raw_view)


def test_evidence_contract_rejects_duplicate_citations(tmp_path):
    _answer, manifest, raw_view, citation = _evidence_fixture(tmp_path)
    duplicate = DeepQueryAnswer.validate_answer({
        "outcome": "PASS", "answer": "重复证据。", "citations": [citation, citation],
    })

    with pytest.raises(ValueError, match="重复"):
        verify_deepquery_citations(duplicate, manifest, raw_view)


def test_evidence_contract_rejects_non_utf8_file_for_line_citations(tmp_path):
    kb, _, _ = _setup(tmp_path)
    source_file = tmp_path / "source-code/startup.c"
    source_file.write_bytes(b"\xff\xfe\x00")
    snapshot_root = tmp_path / "raw-snapshot-binary"
    manifest = materialize_raw_sources(kb, tmp_path, snapshot_root)
    raw_view = tmp_path / "raw-view-binary"
    prepare_deepquery_view(snapshot_root, raw_view)
    source = manifest["sources"][0]
    answer = DeepQueryAnswer.validate_answer({
        "outcome": "PASS",
        "answer": "无法读取文本行。",
        "citations": [{
            "source_id": source["id"], "revision": source["revision"],
            "path": "startup.c", "line_start": 1, "line_end": 1,
        }],
    })

    with pytest.raises(ValueError, match="不是 UTF-8 文本"):
        verify_deepquery_citations(answer, manifest, raw_view)


def test_evidence_contract_allows_verified_file_level_locator_without_line_numbers(tmp_path):
    _answer, manifest, raw_view, citation = _evidence_fixture(tmp_path)
    citation["line_start"] = None
    citation["line_end"] = None
    candidate = DeepQueryAnswer.validate_answer({
        "outcome": "PASS", "answer": "启动入口位于 startup.c。", "citations": [citation],
    })

    verified = verify_deepquery_citations(candidate, manifest, raw_view)

    assert verified[0]["line_start"] is None
    assert verified[0]["line_end"] is None
    assert verified[0]["line_count"] == 3
    assert verified[0]["verified"] is True


def test_evidence_contract_rejects_line_ranges_over_200_lines(tmp_path):
    kb, _, _ = _setup(tmp_path)
    source_file = tmp_path / "source-code/startup.c"
    source_file.write_text("\n".join(f"line {index}" for index in range(1, 251)), encoding="utf-8")
    snapshot_root = tmp_path / "raw-snapshot-long"
    manifest = materialize_raw_sources(kb, tmp_path, snapshot_root)
    raw_view = tmp_path / "raw-view-long"
    prepare_deepquery_view(snapshot_root, raw_view)
    source = manifest["sources"][0]
    answer = DeepQueryAnswer.validate_answer({
        "outcome": "PASS", "answer": "Long citation.",
        "citations": [{
            "source_id": source["id"], "revision": source["revision"],
            "path": "startup.c", "line_start": 1, "line_end": 201,
        }],
    })

    with pytest.raises(ValueError, match="不能超过 200 行"):
        verify_deepquery_citations(answer, manifest, raw_view)


def test_evidence_contract_rejects_view_file_changed_after_manifest_verification(tmp_path):
    answer, manifest, raw_view, _ = _evidence_fixture(tmp_path)
    source_file = raw_view / "sources/source-code/startup.c"
    source_file.chmod(0o600)
    source_file.write_text("int fail(void) {\n  return 0;\n}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="摘要与 Manifest 不一致"):
        verify_deepquery_citations(answer, manifest, raw_view)


def test_agent_cannot_supply_server_owned_evidence_verification_fields():
    with pytest.raises(ValidationError):
        DeepQueryAnswer.validate_answer({
            "outcome": "PASS",
            "answer": "Attempt to forge verification metadata.",
            "citations": [{
                "source_id": "source-code",
                "revision": "a" * 40,
                "path": "startup.c",
                "line_start": 1,
                "line_end": 3,
                "verified": True,
                "file_sha256": "b" * 64,
            }],
        })
