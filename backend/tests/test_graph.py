from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import time

import pytest

import engineer_wiki_web.graph as graph_module
from engineer_wiki_web.graph import GraphError, _resolve_page_target, build_graph, clear_graph_cache
from engineer_wiki_web.models import KnowledgeBase


@pytest.fixture(autouse=True)
def _clear_graph_index_cache_between_tests():
    clear_graph_cache()
    yield
    clear_graph_cache()


def _kb(identifier="demo"):
    return KnowledgeBase(
        knowledge_base_id=identifier,
        display_name="Demo",
        path="knowledge/wiki",
    )


def _page(page_id, path, markdown="", title=None):
    return {
        "page_id": page_id,
        "path": path,
        "title": title or path.rsplit("/", 1)[-1].removesuffix(".md"),
        "markdown": markdown,
    }


def _snapshot(pages, identifier="demo"):
    return {
        "knowledge_base_id": identifier,
        "snapshot_id": "a" * 64,
        "page_details": {page["page_id"]: page for page in pages},
    }


def test_graph_builds_only_explicit_markdown_page_links():
    snapshot = _snapshot([
        _page("page-a", "index.md", "[Core](modules/core.md) and [external](https://example.com)"),
        _page("page-b", "modules/core.md", "[Back](../index.md)"),
        _page("page-c", "modules/isolated.md", "No links"),
    ])
    result = build_graph(_kb(), snapshot)
    assert {node["page_id"] for node in result["nodes"]} == {"page-a", "page-b", "page-c"}
    assert len(result["edges"]) == 2
    assert {(edge["source_page_id"], edge["target_page_id"]) for edge in result["edges"]} == {
        ("page-a", "page-b"), ("page-b", "page-a"),
    }
    assert result["edges"][0]["link_text"] in {"Core", "Back"}
    assert "knowledge_graph" not in result


def test_graph_supports_bounded_outgoing_and_incoming_traversal():
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md)"),
        _page("page-b", "b.md", "[C](c.md)"),
        _page("page-c", "c.md", ""),
    ])
    outgoing = build_graph(_kb(), snapshot, page_id="page-a", direction="outgoing", depth=1)
    assert {node["page_id"] for node in outgoing["nodes"]} == {"page-a", "page-b"}
    assert len(outgoing["edges"]) == 1
    incoming = build_graph(_kb(), snapshot, page_id="page-c", direction="incoming", depth=2)
    assert {node["page_id"] for node in incoming["nodes"]} == {"page-a", "page-b", "page-c"}


def test_graph_warns_for_broken_or_unsafe_internal_links():
    snapshot = _snapshot([
        _page("page-a", "index.md", "[missing](missing.md) [escape](../../secret.md)"),
    ])
    result = build_graph(_kb(), snapshot)
    assert result["edges"] == []
    assert len(result["warnings"]) == 2


def test_graph_rejects_snapshot_and_query_mismatches():
    with pytest.raises(GraphError):
        build_graph(_kb(), _snapshot([_page("page-a", "a.md")], identifier="other"))
    snapshot = _snapshot([_page("page-a", "a.md")])
    with pytest.raises(GraphError):
        build_graph(_kb(), snapshot, page_id="missing")
    with pytest.raises(GraphError):
        build_graph(_kb(), snapshot, direction="sideways")
    with pytest.raises(GraphError):
        build_graph(_kb(), snapshot, depth=3)


def test_graph_resolves_relative_paths_and_rejects_external_or_escaping_links():
    assert _resolve_page_target("modules/core.md", "../index.md") == ("index.md", None, "../index.md")
    assert _resolve_page_target("index.md", "https://example.com") is None
    with pytest.raises(ValueError):
        _resolve_page_target("index.md", "../../secret.md")


def test_graph_index_is_cached_per_knowledge_base_snapshot(monkeypatch):
    clear_graph_cache()
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md)"),
        _page("page-b", "b.md", ""),
    ])
    snapshot["snapshot_id"] = "cache-snapshot-unique"
    calls = []
    real_iter = graph_module._iter_markdown_links

    def counted(markdown):
        calls.append(markdown)
        yield from real_iter(markdown)

    monkeypatch.setattr(graph_module, "_iter_markdown_links", counted)

    first = build_graph(_kb(), snapshot)
    second = build_graph(_kb(), snapshot)

    assert first["edges"] == second["edges"]
    assert calls == ["[B](b.md)", ""]

    changed_snapshot = {**snapshot, "snapshot_id": "cache-snapshot-updated"}
    build_graph(_kb(), changed_snapshot)
    assert calls == ["[B](b.md)", "", "[B](b.md)", ""]
    clear_graph_cache()


def test_graph_reports_node_limit_and_snapshot_totals():
    clear_graph_cache()
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md) [C](c.md)"),
        _page("page-b", "b.md"),
        _page("page-c", "c.md"),
    ])
    snapshot["snapshot_id"] = "node-limit-snapshot"

    result = build_graph(_kb(), snapshot, limit=2)

    assert result["truncated"] is True
    assert result["truncation_reasons"] == ["node_limit"]
    assert result["total_pages"] == 3
    assert result["indexed_edge_count"] == 2
    assert len(result["nodes"]) == 2
    clear_graph_cache()


def test_graph_does_not_mark_an_exact_edge_limit_as_truncated(monkeypatch):
    clear_graph_cache()
    monkeypatch.setattr(graph_module, "_MAX_GRAPH_EDGES", 1)
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md)"),
        _page("page-b", "b.md"),
    ])
    snapshot["snapshot_id"] = "exact-edge-limit-snapshot"

    result = build_graph(_kb(), snapshot)

    assert result["indexed_edge_count"] == 1
    assert result["truncated"] is False
    assert result["truncation_reasons"] == []
    clear_graph_cache()


def test_graph_reports_edge_limit_when_an_additional_edge_is_omitted(monkeypatch):
    clear_graph_cache()
    monkeypatch.setattr(graph_module, "_MAX_GRAPH_EDGES", 1)
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md) [C](c.md)"),
        _page("page-b", "b.md"),
        _page("page-c", "c.md"),
    ])
    snapshot["snapshot_id"] = "edge-limit-snapshot"

    result = build_graph(_kb(), snapshot)

    assert result["indexed_edge_count"] == 1
    assert result["truncated"] is True
    assert result["truncation_reasons"] == ["edge_limit"]
    clear_graph_cache()


def test_graph_reports_link_and_warning_limits_separately(monkeypatch):
    clear_graph_cache()
    monkeypatch.setattr(graph_module, "_MAX_LINKS_PER_PAGE", 1)
    link_snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md) [C](c.md)"),
        _page("page-b", "b.md"),
        _page("page-c", "c.md"),
    ])
    link_snapshot["snapshot_id"] = "link-limit-snapshot"

    link_result = build_graph(_kb(), link_snapshot)
    assert link_result["truncated"] is True
    assert link_result["truncation_reasons"] == ["link_limit"]

    clear_graph_cache()
    monkeypatch.setattr(graph_module, "_MAX_LINKS_PER_PAGE", 5000)
    monkeypatch.setattr(graph_module, "_MAX_GRAPH_WARNINGS", 1)
    warning_snapshot = _snapshot([
        _page("page-a", "a.md", "[Missing](missing.md) [Other](other.md)"),
    ])
    warning_snapshot["snapshot_id"] = "warning-limit-snapshot"

    warning_result = build_graph(_kb(), warning_snapshot)
    assert warning_result["truncated"] is True
    assert warning_result["truncation_reasons"] == ["warning_limit"]
    assert len(warning_result["warnings"]) == 1
    clear_graph_cache()


def test_graph_index_cache_uses_a_bounded_lru():
    clear_graph_cache()
    capacity = graph_module._GRAPH_CACHE_CAPACITY
    snapshots = []
    for index in range(capacity):
        snapshot = _snapshot([_page("page-a", "a.md", "[B](b.md)"), _page("page-b", "b.md")])
        snapshot["snapshot_id"] = f"lru-snapshot-{index}"
        snapshots.append(snapshot)
        build_graph(_kb(), snapshot)

    # Touch the oldest entry so the next insertion evicts the next-oldest one.
    build_graph(_kb(), snapshots[0])
    newest = {**snapshots[0], "snapshot_id": f"lru-snapshot-{capacity}"}
    build_graph(_kb(), newest)

    keys = list(graph_module._GRAPH_INDEX_CACHE)
    assert len(keys) == capacity
    assert ("demo", "lru-snapshot-0") in keys
    assert ("demo", "lru-snapshot-1") not in keys
    assert ("demo", f"lru-snapshot-{capacity}") in keys
    clear_graph_cache()


def test_concurrent_requests_share_one_graph_index_build(monkeypatch):
    clear_graph_cache()
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md)"),
        _page("page-b", "b.md"),
    ])
    snapshot["snapshot_id"] = "concurrent-cache-snapshot"
    calls = []
    start = Barrier(4)
    real_iter = graph_module._iter_markdown_links

    def counted(markdown):
        calls.append(markdown)
        time.sleep(0.02)
        yield from real_iter(markdown)

    monkeypatch.setattr(graph_module, "_iter_markdown_links", counted)

    def request_graph():
        start.wait()
        return build_graph(_kb(), snapshot)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: request_graph(), range(4)))

    assert len(calls) == 2
    assert all(result["edges"] == results[0]["edges"] for result in results)
    clear_graph_cache()


def test_per_page_link_limit_does_not_stop_later_pages(monkeypatch):
    monkeypatch.setattr(graph_module, "_MAX_LINKS_PER_PAGE", 1)
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md) [C](c.md)"),
        _page("page-b", "b.md", "[C](c.md)"),
        _page("page-c", "c.md", ""),
    ])
    snapshot["snapshot_id"] = "per-page-link-limit-continues-snapshot"

    result = build_graph(_kb(), snapshot)

    assert result["truncation_reasons"] == ["link_limit"]
    assert result["indexed_edge_count"] == 2
    assert {
        (edge["source_page_id"], edge["target_page_id"])
        for edge in result["edges"]
    } == {
        ("page-a", "page-b"),
        ("page-b", "page-c"),
    }


def test_snapshot_link_limit_stops_indexing_later_pages(monkeypatch):
    monkeypatch.setattr(graph_module, "_MAX_SNAPSHOT_LINKS", 1)
    snapshot = _snapshot([
        _page("page-a", "a.md", "[B](b.md)"),
        _page("page-b", "b.md", "[C](c.md)"),
        _page("page-c", "c.md", ""),
    ])
    snapshot["snapshot_id"] = "snapshot-wide-link-limit-stops-snapshot"

    result = build_graph(_kb(), snapshot)

    assert result["truncation_reasons"] == ["link_limit"]
    assert result["indexed_edge_count"] == 1
    assert {
        (edge["source_page_id"], edge["target_page_id"])
        for edge in result["edges"]
    } == {("page-a", "page-b")}
