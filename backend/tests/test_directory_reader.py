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
    import engineer_wiki_web.settings as settings_module

    monkeypatch.setattr(settings_module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    _write(tmp_path, "config/knowledge-bases.yaml", yaml.safe_dump({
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


def test_cache_reuses_unchanged_files_and_invalidates_changed_files(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    root = tmp_path / _kb().path
    first = _write(root, "index.md", "# Overview")
    second = _write(root, "modules/core.md", "# Core")
    calls = []
    real_read = reader._read_page

    def counted(root, path, info):
        calls.append(path)
        return real_read(root, path, info)

    monkeypatch.setattr(reader, "_read_page", counted)
    monkeypatch.setattr(reader, "_PAGE_CACHE", reader._PageCache())
    a = reader.load_snapshot_data(_kb(), tmp_path)
    assert set(calls) == {first, second}
    calls.clear()
    b = reader.load_snapshot_data(_kb(), tmp_path)
    assert a == b
    assert not calls
    reader.read_page(_kb(), tmp_path, a["pages"][0]["page_id"])
    assert not calls
    second.write_text("# Changed core", encoding="utf-8")
    c = reader.load_snapshot_data(_kb(), tmp_path)
    assert calls == [second]
    assert c["snapshot_id"] != a["snapshot_id"]
    calls.clear()
    third = _write(root, "other.md", "# Other")
    first.unlink()
    d = reader.load_snapshot_data(_kb(), tmp_path)
    assert calls == [third]
    assert d["snapshot_id"] != c["snapshot_id"]
    assert {p["path"] for p in d["pages"]} == {"modules/core.md", "other.md"}


def test_cache_results_are_isolated_and_force_read_bypasses_cache(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    root = tmp_path / _kb().path
    path = _write(root, "index.md", "# Original")
    snap = reader.load_snapshot_data(_kb(), tmp_path)
    page_id = snap["pages"][0]["page_id"]
    snap["page_details"][page_id]["markdown"] = "modified by caller"
    assert reader.load_snapshot_data(_kb(), tmp_path)["page_details"][page_id]["markdown"] == "# Original"
    calls = []
    real_read = reader._read_page

    def counted(root, path, info):
        calls.append(path)
        return real_read(root, path, info)

    monkeypatch.setattr(reader, "_read_page", counted)
    fresh = reader.load_snapshot_data(_kb(), tmp_path, use_cache=False)
    assert calls == [path]
    assert fresh["snapshot_id"] == snap["snapshot_id"]


def test_cache_never_reuses_invalid_or_unreadable_file(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    root = tmp_path / _kb().path
    valid = _write(root, "index.md", "# Valid")
    bad = _write(root, "bad.md", "---\ninvalid: [\n---\nbody")
    reader.load_snapshot_data(_kb(), tmp_path)
    calls = []
    real_read = reader._read_page

    def counted(root, path, info):
        calls.append(path)
        return real_read(root, path, info)

    monkeypatch.setattr(reader, "_read_page", counted)
    real_access = reader.os.access
    monkeypatch.setattr(reader.os, "access", lambda path, mode: False if path == valid else real_access(path, mode))
    snap = reader.load_snapshot_data(_kb(), tmp_path)
    assert calls == [bad]
    assert snap["page_count"] == 0
    assert snap["hidden_page_count"] == 2


def test_cache_does_not_follow_replaced_symlink(tmp_path):
    root = tmp_path / _kb().path
    page = _write(root, "index.md", "# Visible")
    load_snapshot_data(_kb(), tmp_path)
    outside = _write(tmp_path, "private.md", "# Secret")
    page.unlink()
    try:
        page.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink unavailable")
    snap = load_snapshot_data(_kb(), tmp_path)
    assert snap["page_count"] == 0
    assert snap["warning_count"] == 1


def test_cache_is_bounded(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    cache = reader._PageCache(max_bytes=20, max_entries=2)
    monkeypatch.setattr(reader, "_PAGE_CACHE", cache)
    root = tmp_path / _kb().path
    for i in range(5):
        _write(root, f"{i}.md", "# Page")
    snap = reader.load_snapshot_data(_kb(), tmp_path)
    assert snap["page_count"] == 5
    assert len(cache.entries) <= 2
    assert cache.bytes <= 20


def test_reader_and_view_share_portable_paths(tmp_path):
    import os
    from engineer_wiki_web.query_worker import prepare_view

    root = tmp_path / _kb().path
    _write(root, "index.md", "# Visible")
    _write(root, "中文/设计.md", "# Design")
    _write(root, "AGENTS.md/hidden.md", "# Hidden instructions")
    if os.name != "nt":
        _write(root, "bad:name.md", "# Invalid")
        _write(root, "aux.md", "# Reserved")
        _write(root, "bad?/hidden.md", "# Invalid directory")
    snap = load_snapshot_data(_kb(), tmp_path)
    assert {p["path"] for p in snap["pages"]} == {"index.md", "中文/设计.md"}
    view = tmp_path / "view"
    view.mkdir()
    try:
        prepare_view(view, snap, lambda: None)
        assert (view / "中文/设计.md").read_text(encoding="utf-8") == "# Design"
        assert {p.relative_to(view).as_posix() for p in view.rglob("*.md")} == {"index.md", "中文/设计.md"}
    finally:
        from engineer_wiki_web.query_worker import cleanup_view
        cleanup_view(view)


def test_explicit_snapshot_refresh_rehashes_and_populates_cache(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    path = _write(tmp_path / _kb().path, "index.md", "# Page")
    reader.load_snapshot_data(_kb(), tmp_path)
    calls = []
    real_read = reader._read_page

    def counted(root, file_path, info):
        calls.append(file_path)
        return real_read(root, file_path, info)

    monkeypatch.setattr(reader, "_read_page", counted)
    snap = reader.read_snapshot(_kb(), tmp_path)
    assert calls == [path]
    calls.clear()
    reader.read_page(_kb(), tmp_path, snap["pages"][0]["page_id"])
    assert calls == []


def test_reader_uses_full_path_stat_not_scandir_cached_identity(tmp_path, monkeypatch):
    import engineer_wiki_web.reader as reader

    root = tmp_path / _kb().path
    _write(root, "index.md", "# Visible")
    real_scandir = reader.os.scandir

    class Entry:
        def __init__(self, entry):
            self.name = entry.name
            self.path = entry.path

        def stat(self, *args, **kwargs):
            raise AssertionError("DirEntry.stat is not a portable file identity")

    class Scan:
        def __init__(self, path):
            self.scan = real_scandir(path)

        def __enter__(self):
            return (Entry(entry) for entry in self.scan.__enter__())

        def __exit__(self, *args):
            return self.scan.__exit__(*args)

    with monkeypatch.context() as patch:
        patch.setattr(reader.os, "scandir", Scan)
        snap = reader.load_snapshot_data(_kb(), tmp_path, use_cache=False)
    assert snap["page_count"] == 1
    assert snap["warning_count"] == 0


def test_read_page_compares_current_path_identity(tmp_path):
    import engineer_wiki_web.reader as reader

    root = tmp_path / _kb().path
    page = _write(root, "index.md", "# Before")
    expected = page.lstat()
    assert reader._read_page(root, page, expected) == b"# Before"
    page.write_text("# Changed content", encoding="utf-8")
    with pytest.raises(ValueError, match="变化"):
        reader._read_page(root, page, expected)


def test_root_maintenance_log_is_excluded_from_all_consumers(tmp_path, monkeypatch):
    root = tmp_path / _kb().path
    _write(root, "index.md", "# Index\n\n[Core](modules/core.md)")
    _write(root, "modules/core.md", "# Core")
    _write(root, "log.md", "# Internal maintenance marker secretlog")
    _write(root, "modules/log.md", "# Component logging documentation")
    client = _client(tmp_path, monkeypatch)
    base = "/api/v1/knowledge-bases/demo"
    snap = client.get(base + "/snapshot").json()
    assert {p["path"] for p in snap["pages"]} == {"index.md", "modules/core.md", "modules/log.md"}
    result = client.get(base + "/search", params={"q": "secretlog", "snapshot_id": snap["snapshot_id"]})
    assert result.status_code == 200 and result.json()["total"] == 0
    _write(root, "log.md", "# Changed maintenance log")
    assert client.get(base + "/snapshot").json()["snapshot_id"] == snap["snapshot_id"]
