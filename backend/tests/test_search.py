import os
import stat
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.search import SearchError, search_snapshot


def _kb(identifier="demo"):
    return KnowledgeBase(
        knowledge_base_id=identifier,
        display_name="Demo",
        path="knowledge/wiki",
    )


def _page(page_id, title, path, body):
    return {
        "page_id": page_id,
        "title": title,
        "path": path,
        "markdown": body,
    }


def _snapshot(pages, identifier="demo"):
    details = {page["page_id"]: page for page in pages}
    return {
        "knowledge_base_id": identifier,
        "snapshot_id": "a" * 64,
        "page_details": details,
    }


def _search(tmp_path, snapshot, query, **kwargs):
    return search_snapshot(_kb(snapshot["knowledge_base_id"]), tmp_path, snapshot, query=query, **kwargs)


def test_search_indexes_markdown_title_and_body_with_title_priority(tmp_path: Path):
    snapshot = _snapshot([
        _page("title-hit", "系统启动流程", "startup.md", "其他正文"),
        _page("body-hit", "电源管理", "power.md", "系统启动流程"),
        _page("no-hit", "网络模块", "network.md", "网卡初始化"),
    ])
    result = _search(tmp_path, snapshot, "启动流程")
    assert result["total"] == 2
    assert [item["page_id"] for item in result["results"]] == ["title-hit", "body-hit"]
    assert result["results"][0]["matched_fields"] == ["title"]
    assert result["results"][1]["matched_fields"] == ["body"]
    assert result["results"][1]["snippet"] == "系统启动流程"
    assert "knowledge_matches" not in result["results"][0]
    assert "source_ids" not in result["results"][0]


def test_search_supports_short_queries_and_unicode_normalization(tmp_path: Path):
    snapshot = _snapshot([
        _page("one", "Power", "power.md", "启动流程"),
        _page("two", "ＡＢＣ", "abc.md", "内容"),
    ])
    assert _search(tmp_path, snapshot, "启")["total"] == 1
    assert _search(tmp_path, snapshot, "abc")["results"][0]["page_id"] == "two"


def test_search_index_isolated_per_knowledge_base(tmp_path: Path):
    first = _snapshot([_page("a", "启动", "a.md", "power")])
    second = _snapshot([_page("b", "网络", "b.md", "network")], identifier="other")
    assert _search(tmp_path, first, "启动")["total"] == 1
    assert _search(tmp_path, second, "启动")["total"] == 0
    assert _search(tmp_path, second, "网络")["results"][0]["page_id"] == "b"


def test_search_rebuilds_old_schema_and_pins_snapshot(tmp_path: Path):
    import sqlite3

    database = tmp_path / "runtime" / "search-index" / "demo.sqlite3"
    database.parent.mkdir(parents=True)
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO index_meta VALUES ('index_version', '5')")
    connection.execute("CREATE TABLE search_documents (old_column TEXT)")
    connection.commit()
    connection.close()

    snapshot = _snapshot([_page("a", "启动流程", "a.md", "正文")])
    result = _search(tmp_path, snapshot, "启动流程")
    assert result["total"] == 1
    connection = sqlite3.connect(database)
    metadata = dict(connection.execute("SELECT key, value FROM index_meta").fetchall())
    columns = {row[1] for row in connection.execute("PRAGMA table_info(search_documents)")}
    connection.close()
    assert metadata["index_version"] == "6"
    assert {"page_id", "title", "path", "body", "title_norm", "body_norm"}.issubset(columns)


@pytest.mark.skipif(os.name == "nt", reason="Windows uses the configured workspace ACL")
def test_search_index_directory_and_database_are_private(tmp_path: Path):
    index_directory = tmp_path / "runtime" / "search-index"
    index_directory.mkdir(parents=True)
    os.chmod(index_directory, 0o755)
    snapshot = _snapshot([_page("a", "启动流程", "a.md", "正文")])

    assert _search(tmp_path, snapshot, "启动流程")["total"] == 1
    database = index_directory / "demo.sqlite3"
    assert stat.S_IMODE(index_directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(database.stat().st_mode) == 0o600

    # Existing permissive artifacts are tightened again on the next open.
    os.chmod(index_directory, 0o755)
    os.chmod(database, 0o644)
    assert _search(tmp_path, snapshot, "启动流程")["total"] == 1
    assert stat.S_IMODE(index_directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


@pytest.mark.parametrize("query", ["", "   ", "x" * 201, "bad\x00query"])
def test_search_rejects_invalid_queries(tmp_path: Path, query: str):
    snapshot = _snapshot([_page("a", "Title", "a.md", "Body")])
    with pytest.raises(SearchError):
        _search(tmp_path, snapshot, query)


def test_search_validates_pagination(tmp_path: Path):
    snapshot = _snapshot([_page("a", "Title", "a.md", "Body")])
    with pytest.raises(SearchError):
        _search(tmp_path, snapshot, "Title", limit=0)
    with pytest.raises(SearchError):
        _search(tmp_path, snapshot, "Title", offset=-1)
