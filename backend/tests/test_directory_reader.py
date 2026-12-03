from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from engineer_wiki_web.main import app
from engineer_wiki_web.models import KnowledgeBase, KnowledgeBaseConfig
from engineer_wiki_web.reader import ReaderError, load_snapshot_data
from engineer_wiki_web.validation import validate_knowledge_base


def _kb():
    return KnowledgeBase(knowledge_base_id="demo", display_name="Demo Wiki", path="knowledge/demo")


def _write(root: Path, relative: str, text: str):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    _write(tmp_path, "runtime/config/knowledge-bases.yaml", yaml.safe_dump({
        "schema_version": 1,
        "knowledge_bases": [_kb().model_dump()],
    }))
    return TestClient(app)


def test_directory_without_git_supports_reader_search_graph(tmp_path, monkeypatch):
    root = tmp_path / _kb().path
    _write(root, "index.md", "# Overview\n\n[Module](modules/core.md)\n")
    _write(root, "modules/core.md", "# Core\n\n启动流程 startup\n")
    client = _client(tmp_path, monkeypatch)
    catalog = client.get("/api/v1/knowledge-bases").json()
    assert catalog["config_status"] == "loaded"
    assert catalog["knowledge_bases"][0]["validation"]["status"] == "ready"
    assert len(catalog["knowledge_bases"][0]["validation"]["checks"]) == 1
    base = "/api/v1/knowledge-bases/demo"
    response = client.get(base + "/snapshot")
    assert response.status_code == 200
    snap = response.json()
    assert snap["page_count"] == 2
    assert "page_details" not in snap
    index, core = snap["pages"]
    assert index["path"] == "index.md"
    assert core["path"] == "modules/core.md"
    assert index["content_status"] == "unreviewed"
    page = client.get(base + "/pages/" + core["page_id"]).json()
    assert "启动流程 startup" in page["markdown"]
    assert page["snapshot_id"] == snap["snapshot_id"]
    result = client.get(base + "/search", params={
        "q": "startup", "snapshot_id": snap["snapshot_id"], "content_status": "unreviewed",
    })
    assert result.status_code == 200
    assert result.json()["results"][0]["page_id"] == core["page_id"]
    graph = client.get(base + "/graph", params={"page_id": index["page_id"], "snapshot_id": snap["snapshot_id"]})
    assert graph.status_code == 200
    assert graph.json()["edges"][0]["target_page_id"] == core["page_id"]
    assert not (root / ".git").exists()
    assert not (tmp_path / "runtime/workspaces").exists()
    _write(root, "modules/core.md", "# Core\n\nnew content")
    newer = client.get(base + "/snapshot").json()
    assert newer["snapshot_id"] != snap["snapshot_id"]
    assert newer["pages"][1]["page_id"] == core["page_id"]
    assert client.get(base + "/search", params={"q": "startup", "snapshot_id": snap["snapshot_id"]}).status_code == 409


def test_optional_frontmatter_and_visibility(tmp_path):
    root = tmp_path / _kb().path
    _write(root, "design.md", "---\nid: design.main\ntitle: Design\ntype: module\ncontent_status: accepted\nsource_revisions:\n  - source_id: doc\n    revision_id: rev\n---\nBody")
    _write(root, "draft.md", "---\ncontent_status: candidate\n---\nsecret draft")
    _write(root, "old.md", "---\ncontent_status: superseded\n---\nold")
    _write(root, "bad.md", "---\ncontent_status: [\n---\nbody")
    _write(root, "_meta/changes/change.md", "internal")
    _write(root, ".git/secret.md", "git")
    _write(root, "AGENTS.md", "instructions")
    snap = load_snapshot_data(_kb(), tmp_path)
    assert snap["page_count"] == 1
    assert snap["hidden_page_count"] == 3
    page = snap["page_details"]["design.main"]
    assert page["markdown"] == "Body"
    assert page["source_revisions"] == [{"source_id": "doc", "revision_id": "rev"}]
    assert "claims" not in page and "evidence" not in page


def test_symlink_files_and_directories_are_not_read(tmp_path):
    root = tmp_path / _kb().path
    _write(root, "index.md", "# Visible")
    outside = _write(tmp_path, "outside/private.md", "private")
    try:
        (root / "link.md").symlink_to(outside)
        (root / "linked").symlink_to(outside.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink unavailable on host")
    snap = load_snapshot_data(_kb(), tmp_path)
    assert [p["path"] for p in snap["pages"]] == ["index.md"]
    assert snap["warning_count"] == 2


def test_duplicate_frontmatter_ids_fail_closed(tmp_path):
    root = tmp_path / _kb().path
    for name in ("a.md", "b.md"):
        _write(root, name, "---\nid: same\n---\nbody")
    with pytest.raises(ReaderError, match="重复页面 ID"):
        load_snapshot_data(_kb(), tmp_path)


def test_directory_config_excludes_legacy_fields_and_bad_paths(tmp_path):
    assert validate_knowledge_base(_kb(), tmp_path).status == "attention"
    for invalid in ("../outside", "/etc", "C:\\outside"):
        with pytest.raises(ValidationError):
            KnowledgeBase(knowledge_base_id="demo", display_name="Demo", path=invalid)
    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate({
            "schema_version": 1,
            "knowledge_bases": [{**_kb().model_dump(), "sources": []}],
        })


def test_directory_query_accepts_acp_run(tmp_path, monkeypatch):
    _write(tmp_path / _kb().path, "index.md", "# Wiki")
    client = _client(tmp_path, monkeypatch)
    base = "/api/v1/knowledge-bases/demo"
    snap = client.get(base + "/snapshot").json()["snapshot_id"]
    chat = client.post(base + "/chats", json={"snapshot_id": snap}).json()
    response = client.post("/api/v1/runs", json={
        "contract_version": "1", "idempotency_key": "directory-test",
        "knowledge_base_id": "demo", "operation": "query", "input": {"question": "test", "snapshot_id": snap, "chat_id": chat["chat_id"]},
    })
    assert response.status_code == 202
    assert response.json()["execution_status"] == "queued"
    assert response.json()["query_result"] is None
    assert (tmp_path / "runtime/state/runs.sqlite3").exists()
    assert not (tmp_path / "runtime/workspaces").exists()
