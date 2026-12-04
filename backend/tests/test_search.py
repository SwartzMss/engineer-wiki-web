from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.search import (
    SearchError,
    _supports_fts5_trigram,
    search_snapshot,
)


def _knowledge_base(knowledge_base_id: str = "demo") -> KnowledgeBase:
    return KnowledgeBase.model_validate(
        {
            "knowledge_base_id": knowledge_base_id,
            "display_name": "Demo Wiki",
            "path": "knowledge/wiki",
        }
    )


def _page(
    page_id: str,
    *,
    title: str = "",
    body: str = "",
    page_type: str = "process",
    content_status: str = "accepted",
    source_id: str = "source-demo",
    knowledge: dict | None = None,
) -> dict:
    page = {
        "page_id": page_id,
        "title": title or page_id,
        "page_type": page_type,
        "path": f"wiki/{page_id}.md",
        "content_status": content_status,
        "change_id": "change-001",
        "markdown": body,
        "source_revisions": [{"source_id": source_id, "revision_id": "r" * 40}],
    }
    if knowledge is not None:
        page["knowledge"] = knowledge
    return page


def _snapshot(pages: list[dict], snapshot_id: str = "snapshot-001") -> dict:
    return {
        "knowledge_base_id": "demo",
        "snapshot_id": snapshot_id,
        "page_details": {page["page_id"]: page for page in pages},
    }


def _search(tmp_path: Path, snapshot: dict, query: str, **kwargs) -> dict:
    return search_snapshot(
        _knowledge_base(),
        tmp_path,
        snapshot,
        query=query,
        **kwargs,
    )


def test_search_matches_title_and_body_with_field_priority(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("a-title", title="startup lifecycle"),
            _page("c-body", body="startup lifecycle"),
        ]
    )

    result = _search(tmp_path, snapshot, "startup")

    assert result["total"] == 2
    assert [item["page_id"] for item in result["results"]] == [
        "a-title",
        "c-body",
    ]
    assert result["results"][0]["matched_fields"] == ["title"]
    assert result["results"][1]["matched_fields"] == ["body"]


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


def test_search_rebuilds_when_snapshot_changes(tmp_path: Path):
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
    search_snapshot(other_kb, tmp_path, other_snapshot, query="startup")

    assert (tmp_path / "runtime/search-index/demo.sqlite3").is_file()
    assert (tmp_path / "runtime/search-index/other.sqlite3").is_file()


def test_fts_and_substring_modes_have_the_same_matching_semantics(tmp_path: Path, monkeypatch):
    import engineer_wiki_web.search as search_module

    snapshot = _snapshot(
        [
            _page("english", title="startup sequence"),
            _page("chinese", body="系统启动时序"),
            _page("punctuation", body="path/to/startup.hpp"),
            _page(
                "claim",
                knowledge={
                    "claims": [{
                        "claim_id": "claim.queue",
                        "statement": "指标通过异步队列上报",
                        "scope_type": "page",
                        "scope_id": "telemetry",
                        "status": "verified",
                        "evidence_refs": [{"evidence_id": "ev.queue", "relation": "supports"}],
                    }],
                    "evidence": [],
                },
            ),
            _page(
                "evidence",
                knowledge={
                    "claims": [],
                    "evidence": [{
                        "evidence_id": "ev.queue",
                        "source_id": "source-collector",
                        "source_name": "Collector",
                        "evidence_type": "implementation",
                        "status": "valid",
                        "excerpt": "queue.push(metric)",
                    }],
                },
            ),
        ]
    )
    connection = sqlite3.connect(":memory:")
    fts_available = _supports_fts5_trigram(connection)
    connection.close()
    if not fts_available:
        pytest.skip("当前 SQLite 构建不支持 FTS5 trigram")

    fts_probe = search_module._supports_fts5_trigram
    for query in ("startup", "系统启动", "startup.hpp", "异步队列", "queue.push"):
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
    try:
        (tmp_path / "runtime").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("host does not permit symlink creation")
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



def test_search_matches_claim_statement_and_reasoning(tmp_path: Path):
    page = _page(
        "telemetry",
        body="页面正文没有描述上报机制。",
        knowledge={
            "claims": [
                {
                    "claim_id": "claim.telemetry.queue",
                    "statement": "指标通过异步队列上报。",
                    "scope_type": "page",
                    "scope_id": "telemetry",
                    "status": "verified",
                    "evidence_integrity": "complete",
                    "reasoning": "采集线程不直接执行网络发送。",
                    "evidence_refs": [{"evidence_id": "ev.queue", "relation": "supports"}],
                }
            ],
            "evidence": [],
        },
    )
    snapshot = _snapshot([page])

    statement_result = _search(tmp_path, snapshot, "异步队列")
    reasoning_result = _search(tmp_path, snapshot, "网络发送")

    assert statement_result["total"] == 1
    statement_hit = statement_result["results"][0]
    assert statement_hit["matched_fields"] == ["claim"]
    assert statement_hit["snippet"] == "指标通过异步队列上报。"
    assert statement_hit["knowledge_matches"]["claims"][0]["claim_id"] == "claim.telemetry.queue"
    assert statement_hit["knowledge_matches"]["claims"][0]["matched_fields"] == ["statement"]

    assert reasoning_result["total"] == 1
    reasoning_hit = reasoning_result["results"][0]
    assert reasoning_hit["matched_fields"] == ["claim"]
    assert "网络发送" in reasoning_hit["snippet"]
    assert reasoning_hit["knowledge_matches"]["claims"][0]["matched_fields"] == ["reasoning"]


def test_search_matches_evidence_excerpt_and_returns_source_status(tmp_path: Path):
    page = _page(
        "telemetry",
        body="页面正文没有实现细节。",
        knowledge={
            "claims": [],
            "evidence": [
                {
                    "evidence_id": "ev.queue.push",
                    "source_id": "source-collector",
                    "source_name": "Telemetry Collector",
                    "revision_id": "a" * 40,
                    "revision_status": "selected",
                    "evidence_type": "implementation",
                    "status": "valid",
                    "excerpt": "queue.push(metric) 将采集指标写入异步队列。",
                    "locator": {"type": "git.line_range", "value": {"path": "src/collector.cpp"}},
                }
            ],
        },
    )
    result = _search(tmp_path, _snapshot([page]), "queue.push(metric)")

    assert result["total"] == 1
    hit = result["results"][0]
    assert hit["matched_fields"] == ["evidence"]
    assert "queue.push(metric)" in hit["snippet"]
    assert hit["knowledge_matches"]["claims"] == []
    evidence_hit = hit["knowledge_matches"]["evidence"][0]
    assert evidence_hit["evidence_id"] == "ev.queue.push"
    assert evidence_hit["source_name"] == "Telemetry Collector"
    assert evidence_hit["status"] == "valid"
    assert evidence_hit["revision_status"] == "selected"


def test_search_indexes_claim_evidence_ids_and_source_names(tmp_path: Path):
    page = _page(
        "telemetry",
        knowledge={
            "claims": [
                {
                    "claim_id": "claim.telemetry.queue",
                    "statement": "指标异步上报。",
                    "scope_type": "page",
                    "scope_id": "telemetry",
                    "status": "verified",
                    "evidence_refs": [{"evidence_id": "ev.queue", "relation": "supports"}],
                }
            ],
            "evidence": [
                {
                    "evidence_id": "ev.queue",
                    "source_id": "source-collector",
                    "source_name": "Telemetry Collector",
                    "evidence_type": "implementation",
                    "status": "valid",
                    "excerpt": "queue.push(metric)",
                }
            ],
        },
    )
    snapshot = _snapshot([page])

    claim_id_result = _search(tmp_path, snapshot, "claim.telemetry.queue")
    source_name_result = _search(tmp_path, snapshot, "Telemetry Collector")

    assert claim_id_result["results"][0]["matched_fields"] == ["claim"]
    assert source_name_result["results"][0]["matched_fields"] == ["evidence"]
    assert source_name_result["results"][0]["knowledge_matches"]["evidence"][0]["source_id"] == "source-collector"


def test_search_keeps_markdown_only_wikis_compatible(tmp_path: Path):
    snapshot = _snapshot([_page("page-a", title="startup", body="ordinary markdown")])

    result = _search(tmp_path, snapshot, "ordinary markdown")

    assert result["total"] == 1
    assert result["results"][0]["matched_fields"] == ["body"]
    assert result["results"][0]["knowledge_matches"] == {"claims": [], "evidence": []}



def test_search_orders_title_claim_evidence_and_body_matches(tmp_path: Path):
    snapshot = _snapshot(
        [
            _page("d-body", body="startup"),
            _page(
                "c-evidence",
                knowledge={
                    "claims": [],
                    "evidence": [{
                        "evidence_id": "ev.startup",
                        "source_id": "source-demo",
                        "source_name": "startup source",
                        "evidence_type": "implementation",
                        "status": "valid",
                        "excerpt": "startup evidence",
                    }],
                },
            ),
            _page(
                "b-claim",
                knowledge={
                    "claims": [{
                        "claim_id": "claim.startup",
                        "statement": "startup claim",
                        "scope_type": "page",
                        "scope_id": "startup",
                        "status": "verified",
                        "evidence_refs": [{"evidence_id": "ev.startup", "relation": "supports"}],
                    }],
                    "evidence": [],
                },
            ),
            _page("a-title", title="startup"),
        ]
    )

    result = _search(tmp_path, snapshot, "startup")

    assert [item["page_id"] for item in result["results"]] == [
        "a-title",
        "b-claim",
        "c-evidence",
        "d-body",
    ]



def test_search_rebuilds_v4_index_for_structured_knowledge(tmp_path: Path):
    database_path = tmp_path / "runtime/search-index/demo.sqlite3"
    database_path.parent.mkdir(parents=True)
    connection = sqlite3.connect(database_path)
    connection.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.executemany(
        "INSERT INTO index_meta (key, value) VALUES (?, ?)",
        [
            ("index_version", "4"),
            ("knowledge_base_id", "demo"),
            ("snapshot_id", "snapshot-001"),
            ("index_mode", "substring"),
            ("document_count", "0"),
        ],
    )
    connection.execute(
        """CREATE TABLE search_documents (
            page_id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
            page_type TEXT NOT NULL, path TEXT NOT NULL, content_status TEXT NOT NULL,
            change_id TEXT NOT NULL, title_norm TEXT NOT NULL, body_norm TEXT NOT NULL
        )"""
    )
    connection.execute(
        """CREATE TABLE page_sources (
            page_id TEXT NOT NULL, source_id TEXT NOT NULL, revision_id TEXT NOT NULL,
            PRIMARY KEY (page_id, source_id, revision_id)
        )"""
    )
    connection.commit()
    connection.close()

    snapshot = _snapshot([
        _page(
            "telemetry",
            knowledge={
                "claims": [{
                    "claim_id": "claim.queue",
                    "statement": "指标通过异步队列上报",
                    "scope_type": "page",
                    "scope_id": "telemetry",
                    "status": "verified",
                    "evidence_refs": [{"evidence_id": "ev.queue", "relation": "supports"}],
                }],
                "evidence": [],
            },
        )
    ])

    result = _search(tmp_path, snapshot, "异步队列")

    assert result["total"] == 1
    assert result["results"][0]["matched_fields"] == ["claim"]
    connection = sqlite3.connect(database_path)
    metadata = dict(connection.execute("SELECT key, value FROM index_meta").fetchall())
    columns = {row[1] for row in connection.execute("PRAGMA table_info(search_documents)")}
    connection.close()
    assert metadata["index_version"] == "5"
    assert {"claim", "evidence", "claim_norm", "evidence_norm"}.issubset(columns)
