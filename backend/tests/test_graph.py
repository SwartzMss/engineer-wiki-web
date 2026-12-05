import pytest

from engineer_wiki_web.graph import GraphError, _resolve_page_target, build_graph
from engineer_wiki_web.models import KnowledgeBase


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
