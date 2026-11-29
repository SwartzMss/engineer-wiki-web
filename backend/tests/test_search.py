from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.search import (
    SearchError,
    _supports_fts5_trigram,
    search_published_snapshot,
)


def _knowledge_base(knowledge_base_id: str = "demo") -> KnowledgeBase:
    return KnowledgeBase.model_validate(
        {
            "knowledge_base_id": knowledge_base_id,
            "display_name": "Demo Wiki",
            "wiki": {
                "repository": "knowledge/wiki",
                "target_branch": "main",
                "registry": "knowledge/records",
            },
            "skill": {
                "repository": "skills/engineer-llm-wiki",
                "commit_sha": "a" * 40,
            },
            "sources": [
                {
                    "source_binding_id": "demo-source",
                    "adapter": "git",
                    "repository": "sources/demo",
                    "revision_selector": "refs/heads/main",
                    "source_id": "source-demo",
                    "access": "read_only",
                }
            ],
        }
    )


def _page(
    page_id: str,
    *,
    title: str = "",
    body: str = "",
    claim: str = "",
    evidence: str = "",
    page_type: str = "process",
    content_status: str = "accepted",
    source_id: str = "source-demo",
) -> dict:
    return {
        "page_id": page_id,
        "title": title or page_id,
        "page_type": page_type,
        "path": f"wiki/{page_id}.md",
        "content_status": content_status,
        "change_id": "change-001",
        "markdown": body,
        "claims": [{"statement": claim}] if claim else [],
        "evidence": [{"source_name": "Demo Source", "excerpt": evidence}] if evidence else [],
        "source_revisions": [{"source_id": source_id, "revision_id": "r" * 40}],
    }


def _snapshot(pages: list[dict], snapshot_id: str = "snapshot-001") -> dict:
    return {
        "knowledge_base_id": "demo",
        "wiki_repository_id": "wiki-repo",
        "snapshot_id": snapshot_id,
        "wiki_commit_sha": "b" * 40,
        "page_details": {page["page_id"]: page for page in pages},
    }


def _search(tmp_path: Path, snapshot: dict, query: str, **kwargs) -> dict:
    return search_published_snapshot(
        _knowledge_base(),
        tmp_path,
        snapshot,
        query=query,
        **kwargs,
    )


def test_search_matches_title_claim_body_and_evidence_with_field_priority(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("a-title", title="startup lifecycle"),
            _page("b-claim", claim="startup lifecycle"),
            _page("c-body", body="startup lifecycle"),
            _page("d-evidence", evidence="startup lifecycle"),
        ]
    )

    result = _search(tmp_path, snapshot, "startup")

    assert result["total"] == 4
    assert [item["page_id"] for item in result["results"]] == [
        "a-title",
        "b-claim",
        "c-body",
        "d-evidence",
    ]
    assert result["results"][0]["matched_fields"] == ["title"]
    assert result["results"][1]["matched_fields"] == ["claims"]
    assert result["results"][2]["matched_fields"] == ["body"]
    assert result["results"][3]["matched_fields"] == ["evidence"]


def test_search_supports_chinese_short_queries_and_source_filters(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("startup", title="系统启动时序", body="系统启动流程", source_id="source-a"),
            _page("power", title="电源管理", body="电源启动条件", source_id="source-b"),
        ]
    )

    result = _search(
        tmp_path,
        snapshot,
        "启动",
        source_id="source-a",
        page_type="process",
        content_status="accepted",
    )

    assert result["total"] == 1
    assert result["results"][0]["page_id"] == "startup"
    assert result["results"][0]["source_ids"] == ["source-a"]


def test_search_filters_page_type_and_stale_status(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("accepted", title="boot accepted", page_type="process"),
            _page("stale", title="boot stale", page_type="module", content_status="stale"),
        ]
    )

    result = _search(tmp_path, snapshot, "boot", page_type="module", content_status="stale")

    assert result["total"] == 1
    assert result["results"][0]["page_id"] == "stale"
    assert result["results"][0]["content_status"] == "stale"


def test_search_pagination_is_stable_and_returns_bounded_snippets(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("page-a", title="startup " + ("x" * 240)),
            _page("page-b", title="startup " + ("y" * 240)),
        ]
    )

    first = _search(tmp_path, snapshot, "startup", limit=1, offset=0)
    second = _search(tmp_path, snapshot, "startup", limit=1, offset=1)

    assert first["total"] == 2
    assert len(first["results"]) == 1
    assert len(second["results"]) == 1
    assert first["results"][0]["page_id"] != second["results"][0]["page_id"]
    assert len(first["results"][0]["snippet"]) <= 180


def test_search_rebuilds_when_snapshot_changes_even_if_commit_is_same(tmp_path: Path):
    first_snapshot = _snapshot([_page("page-a", title="alpha startup")], "snapshot-one")
    second_snapshot = _snapshot([_page("page-b", title="beta shutdown")], "snapshot-two")

    first = _search(tmp_path, first_snapshot, "alpha")
    second_old = _search(tmp_path, second_snapshot, "alpha")
    second_new = _search(tmp_path, second_snapshot, "beta")

    assert first["total"] == 1
    assert second_old["total"] == 0
    assert second_new["results"][0]["page_id"] == "page-b"


def test_search_index_is_isolated_per_knowledge_base(tmp_path: Path):
    snapshot = _snapshot([_page("page-a", title="startup")])
    _search(tmp_path, snapshot, "startup")

    other_kb = _knowledge_base("other")
    other_snapshot = {**snapshot, "knowledge_base_id": "other"}
    search_published_snapshot(other_kb, tmp_path, other_snapshot, query="startup")

    assert (tmp_path / "runtime/search-index/demo.sqlite3").is_file()
    assert (tmp_path / "runtime/search-index/other.sqlite3").is_file()


def test_fts_and_substring_modes_have_the_same_matching_semantics(tmp_path: Path, monkeypatch):
    import engineer_wiki_web.search as search_module

    snapshot = _snapshot(
        [
            _page("english", title="startup sequence"),
            _page("chinese", body="系统启动时序"),
            _page("punctuation", body="path/to/startup.hpp"),
        ]
    )
    connection = sqlite3.connect(":memory:")
    fts_available = _supports_fts5_trigram(connection)
    connection.close()
    if not fts_available:
        pytest.skip("当前 SQLite 构建不支持 FTS5 trigram")

    fts_probe = search_module._supports_fts5_trigram
    for query in ("startup", "系统启动", "startup.hpp"):
        monkeypatch.setattr(search_module, "_supports_fts5_trigram", fts_probe)
        fts_result = _search(tmp_path, snapshot, query)
        monkeypatch.setattr(search_module, "_supports_fts5_trigram", lambda connection: False)
        fallback_result = _search(tmp_path, snapshot, query)

        assert [item["page_id"] for item in fts_result["results"]] == [
            item["page_id"] for item in fallback_result["results"]
        ]


def test_search_rejects_blank_and_overlong_queries(tmp_path: Path):
    snapshot = _snapshot([_page("page-a", title="startup")])

    with pytest.raises(SearchError) as blank:
        _search(tmp_path, snapshot, "   ")
    assert blank.value.code == "invalid_query"

    with pytest.raises(SearchError) as long:
        _search(tmp_path, snapshot, "x" * 201)
    assert long.value.code == "invalid_query"


def test_search_rejects_a_symlinked_runtime_directory(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "runtime").symlink_to(outside, target_is_directory=True)
    snapshot = _snapshot([_page("page-a", title="startup")])

    with pytest.raises(SearchError):
        _search(tmp_path, snapshot, "startup")



def test_search_treats_query_and_filter_values_as_literal_data(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("plain", body="startup sequence"),
            _page("literal", body='startup" OR * sequence'),
        ]
    )

    result = _search(tmp_path, snapshot, 'startup" OR *')
    injected_filter = _search(
        tmp_path,
        snapshot,
        "startup",
        page_type="process' OR 1=1 --",
    )

    assert [item["page_id"] for item in result["results"]] == ["literal"]
    assert injected_filter["total"] == 0


def test_search_rebuilds_a_malformed_derived_database(tmp_path: Path):
    database_path = tmp_path / "runtime/search-index/demo.sqlite3"
    database_path.parent.mkdir(parents=True)
    database_path.write_bytes(b"not a SQLite database")
    snapshot = _snapshot([_page("page-a", title="startup")])

    result = _search(tmp_path, snapshot, "startup")

    assert result["total"] == 1
    assert result["results"][0]["page_id"] == "page-a"


def test_search_rebuilds_when_the_fts_table_is_missing(tmp_path: Path):
    snapshot = _snapshot([_page("page-a", title="startup")])
    connection = sqlite3.connect(":memory:")
    fts_available = _supports_fts5_trigram(connection)
    connection.close()
    if not fts_available:
        pytest.skip("当前 SQLite 构建不支持 FTS5 trigram")

    first = _search(tmp_path, snapshot, "startup")
    database_path = tmp_path / "runtime/search-index/demo.sqlite3"
    connection = sqlite3.connect(database_path)
    connection.execute("DROP TABLE page_fts")
    connection.commit()
    connection.close()

    second = _search(tmp_path, snapshot, "startup")

    assert first["total"] == second["total"] == 1
    assert second["results"][0]["page_id"] == "page-a"
