from __future__ import annotations

import pytest

from engineer_wiki_web.graph import (
    GraphError,
    _iter_markdown_links,
    _resolve_page_target,
    build_graph,
)
from engineer_wiki_web.models import KnowledgeBase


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
    path: str,
    markdown: str = "",
    *,
    title: str | None = None,
    page_type: str = "process",
    content_status: str = "accepted",
) -> dict:
    return {
        "page_id": page_id,
        "title": title or page_id,
        "page_type": page_type,
        "path": path,
        "content_status": content_status,
        "change_id": "change-001",
        "markdown": markdown,
        "source_revisions": [],
    }


def _snapshot(
    pages: list[dict],
    knowledge_base_id: str = "demo",
    knowledge_summary: dict | None = None,
) -> dict:
    snapshot = {
        "knowledge_base_id": knowledge_base_id,
        "snapshot_id": "snapshot-001",
        "page_details": {page["page_id"]: page for page in pages},
    }
    if knowledge_summary is not None:
        snapshot["knowledge_summary"] = knowledge_summary
    return snapshot


def _graph(pages: list[dict], **kwargs) -> dict:
    return build_graph(_knowledge_base(), _snapshot(pages), **kwargs)


def test_commonmark_parser_extracts_inline_and_reference_links_only():
    markdown = """\
[inline **bold**](../target.md#section)
[reference][target]
![image](image.md)
[external](https://example.com/page.md)
[email](mailto:reader@example.com)
<a href="raw-html.md">raw HTML</a>
`[code](code.md)`
    
[shortcut]

[target]: ../reference.md "Reference"
[shortcut]: ../shortcut.md
"""

    links = list(_iter_markdown_links(markdown))

    assert links == [
        ("../target.md#section", "inline bold"),
        ("../reference.md", "reference"),
        ("https://example.com/page.md", "external"),
        ("mailto:reader@example.com", "email"),
        ("../shortcut.md", "shortcut"),
    ]


def test_reader_compatible_relative_paths_encoding_and_anchors():
    assert _resolve_page_target(
        "wiki/process/start.md",
        "../other/power%20state.md?view=compact#startup",
    ) == (
        "wiki/other/power state.md",
        "startup",
        "../other/power%20state.md",
    )
    assert _resolve_page_target(
        "wiki/process/start.md",
        "/wiki/reference.md#details",
    ) == ("wiki/reference.md", "details", "/wiki/reference.md")
    assert _resolve_page_target(
        "wiki/process/start.md",
        "%2e%2e/other/power.md",
    ) == ("wiki/other/power.md", None, "%2e%2e/other/power.md")


def test_external_mailto_and_fragment_only_links_are_not_page_targets():
    assert _resolve_page_target("wiki/a.md", "https://example.com/a.md") is None
    assert _resolve_page_target("wiki/a.md", "http://example.com/a.md") is None
    assert _resolve_page_target("wiki/a.md", "mailto:user@example.com") is None
    assert _resolve_page_target("wiki/a.md", "#section") is None
    assert _resolve_page_target("wiki/a.md", "?view=full") is None
    assert _resolve_page_target("wiki/a.md", "//example.com/a.md") is None
    assert _resolve_page_target("wiki/a.md", "///example.com/a.md") is None


def test_path_traversal_and_invalid_utf8_are_rejected():
    with pytest.raises(ValueError, match="Wiki 根目录"):
        _resolve_page_target("wiki/a.md", "../../escape.md")
    with pytest.raises(ValueError, match="Wiki 根目录"):
        _resolve_page_target("wiki/dir/a.md", "../../../escape.md")
    with pytest.raises(ValueError, match="UTF-8"):
        _resolve_page_target("wiki/a.md", "bad-%FF.md")
    with pytest.raises(ValueError, match="百分号"):
        _resolve_page_target("wiki/a.md", "bad-%ZZ.md")


def test_graph_builds_multiple_directed_edges_and_reports_unresolved_targets():
    pages = [
        _page(
            "page-a",
            "wiki/process/a.md",
            """\
[inline **B**](b.md#top)
[another B](b.md#other)
[reference C][c]
[missing](missing.md)
[hidden](hidden.md)
![image](b.md)
[external](https://example.com/b.md)
[email](mailto:b@example.com)
<a href="b.md">raw HTML</a>
`[code](b.md)`

[c]: ../other/c%20page.md?mode=1#overview
""",
            title="Page A",
        ),
        _page("page-b", "wiki/process/b.md", "[A](a.md)", title="Page B"),
        _page("page-c", "wiki/other/c page.md", "[A](../process/a.md)", title="Page C"),
    ]

    result = _graph(pages)

    assert result["snapshot_id"] == "snapshot-001"
    assert [node["page_id"] for node in result["nodes"]] == ["page-a", "page-b", "page-c"]
    assert [
        (edge["source_page_id"], edge["target_page_id"], edge["anchor"])
        for edge in result["edges"]
    ] == [
        ("page-a", "page-b", "other"),
        ("page-a", "page-b", "top"),
        ("page-a", "page-c", "overview"),
        ("page-b", "page-a", None),
        ("page-c", "page-a", None),
    ]
    assert result["edges"][0]["link_text"] == "another B"
    assert result["edges"][2]["target_path"] == "../other/c%20page.md"
    assert {(warning["page_id"], warning["target"]) for warning in result["warnings"]} == {
        ("page-a", "missing.md"),
        ("page-a", "hidden.md"),
    }
    assert result["truncated"] is False


def test_outgoing_incoming_and_both_directions_are_distinct():
    pages = [
        _page("a", "wiki/a.md", "[B](b.md)"),
        _page("b", "wiki/b.md", "[C](c.md)"),
        _page("c", "wiki/c.md", "[A](a.md)"),
    ]

    outgoing = _graph(pages, page_id="a", direction="outgoing", depth=1)
    incoming = _graph(pages, page_id="a", direction="incoming", depth=1)
    both = _graph(pages, page_id="a", direction="both", depth=1)

    assert [node["page_id"] for node in outgoing["nodes"]] == ["a", "b"]
    assert [(edge["source_page_id"], edge["target_page_id"]) for edge in outgoing["edges"]] == [
        ("a", "b")
    ]
    assert [node["page_id"] for node in incoming["nodes"]] == ["a", "c"]
    assert [(edge["source_page_id"], edge["target_page_id"]) for edge in incoming["edges"]] == [
        ("c", "a")
    ]
    assert [node["page_id"] for node in both["nodes"]] == ["a", "b", "c"]
    assert {(edge["source_page_id"], edge["target_page_id"]) for edge in both["edges"]} == {
        ("a", "b"),
        ("b", "c"),
        ("c", "a"),
    }


def test_depth_two_traversal_follows_the_requested_direction():
    pages = [
        _page("a", "wiki/a.md", "[B](b.md)"),
        _page("b", "wiki/b.md", "[C](c.md)"),
        _page("c", "wiki/c.md", "[A](a.md)"),
    ]

    outgoing = _graph(pages, page_id="a", direction="outgoing", depth=2)
    incoming = _graph(pages, page_id="a", direction="incoming", depth=2)

    assert [node["page_id"] for node in outgoing["nodes"]] == ["a", "b", "c"]
    assert {(edge["source_page_id"], edge["target_page_id"]) for edge in outgoing["edges"]} == {
        ("a", "b"),
        ("b", "c"),
    }
    assert [node["page_id"] for node in incoming["nodes"]] == ["a", "b", "c"]
    assert {(edge["source_page_id"], edge["target_page_id"]) for edge in incoming["edges"]} == {
        ("b", "c"),
        ("c", "a"),
    }


def test_graph_node_limit_is_stable_and_reports_truncation():
    pages = [
        _page("a", "wiki/a.md", "[D](d.md) [C](c.md) [B](b.md)"),
        _page("b", "wiki/b.md"),
        _page("c", "wiki/c.md"),
        _page("d", "wiki/d.md"),
    ]

    centered = _graph(pages, page_id="a", direction="outgoing", limit=2)
    summary = _graph(pages, limit=2)

    assert [node["page_id"] for node in centered["nodes"]] == ["a", "b"]
    assert centered["truncated"] is True
    assert any("截断" in warning["reason"] for warning in centered["warnings"])
    assert [node["page_id"] for node in summary["nodes"]] == ["a", "b"]
    assert summary["truncated"] is True


def test_graph_only_emits_edges_with_both_visible_selected_endpoints():
    pages = [
        _page("a", "wiki/a.md", "[B](b.md) [missing](hidden.md)"),
        _page("b", "wiki/b.md", "[C](c.md)"),
        _page("c", "wiki/c.md"),
    ]

    result = _graph(pages, limit=2)

    assert [node["page_id"] for node in result["nodes"]] == ["a", "b"]
    assert [(edge["source_page_id"], edge["target_page_id"]) for edge in result["edges"]] == [
        ("a", "b")
    ]
    assert all(
        edge["source_page_id"] in {"a", "b"} and edge["target_page_id"] in {"a", "b"}
        for edge in result["edges"]
    )


def test_graph_rejects_invalid_parameters_and_unknown_pages():
    pages = [_page("a", "wiki/a.md")]

    with pytest.raises(GraphError) as invalid_direction:
        _graph(pages, direction="sideways")
    assert invalid_direction.value.code == "invalid_query"

    with pytest.raises(GraphError) as invalid_depth:
        _graph(pages, depth=3)
    assert invalid_depth.value.code == "invalid_query"

    with pytest.raises(GraphError) as invalid_limit:
        _graph(pages, limit=201)
    assert invalid_limit.value.code == "invalid_query"

    with pytest.raises(GraphError) as invalid_page_id:
        _graph(pages, page_id="../a")
    assert invalid_page_id.value.code == "invalid_query"

    with pytest.raises(GraphError) as missing_page:
        _graph(pages, page_id="not-visible")
    assert missing_page.value.code == "page_not_found"


def test_graph_rejects_a_snapshot_for_another_knowledge_base():
    snapshot = _snapshot([_page("a", "wiki/a.md")], knowledge_base_id="other")

    with pytest.raises(GraphError):
        build_graph(_knowledge_base(), snapshot)



def test_graph_builds_deduplicated_claim_evidence_revision_and_source_relations():
    revision_id = "a" * 40
    claim = {
        "claim_id": "claim.startup.order",
        "statement": "启动时先初始化配置，再启动服务。",
        "scope_type": "process",
        "scope_id": "startup",
        "status": "verified",
        "evidence_integrity": "complete",
        "evidence_refs": [{"evidence_id": "ev.startup.config", "relation": "supports"}],
    }
    evidence = {
        "evidence_id": "ev.startup.config",
        "source_id": "source.repo",
        "source_name": "工程源码",
        "revision_id": revision_id,
        "revision_status": "selected",
        "evidence_type": "implementation",
        "status": "valid",
        "excerpt": "initialize_config(); start_service();",
        "locator": {"type": "git.line_range", "value": {"path": "src/startup.cpp", "start": 10}},
    }
    source = {
        "source_id": "source.repo",
        "name": "工程源码",
        "adapter": "git",
        "access_status": "accessible",
    }
    knowledge = {
        "claims": [claim],
        "evidence": [evidence],
        "sources": [source],
        "source_revisions": [{"source_id": "source.repo", "revision_id": revision_id}],
    }
    pages = [
        _page("page-a", "wiki/a.md", "[B](b.md)", title="启动流程", page_type="process", content_status="accepted")
        | {"knowledge": knowledge},
        _page("page-b", "wiki/b.md", title="配置模块", page_type="module", content_status="accepted")
        | {"knowledge": knowledge},
    ]
    snapshot = _snapshot(
        pages,
        knowledge_summary={
            "status": "complete",
            "source_count": 1,
            "claim_count": 1,
            "evidence_count": 1,
            "mapped_page_count": 2,
            "warning_count": 0,
        },
    )

    result = build_graph(_knowledge_base(), snapshot)
    knowledge_graph = result["knowledge_graph"]
    nodes = knowledge_graph["nodes"]
    edges = knowledge_graph["edges"]

    assert knowledge_graph["status"] == "complete"
    assert [node["node_type"] for node in nodes].count("claim") == 1
    assert [node["node_type"] for node in nodes].count("evidence") == 1
    assert [node["node_type"] for node in nodes].count("revision") == 1
    assert [node["node_type"] for node in nodes].count("source") == 1
    assert any(
        edge["source_id"] == "page:page-a"
        and edge["target_id"] == "claim:claim.startup.order"
        and edge["relation_type"] == "has_claim"
        for edge in edges
    )
    assert any(
        edge["source_id"] == "claim:claim.startup.order"
        and edge["target_id"] == "evidence:ev.startup.config"
        and edge["relation_type"] == "supports"
        for edge in edges
    )
    assert any(edge["relation_type"] == "from_revision" for edge in edges)
    assert any(edge["relation_type"] == "belongs_to_source" for edge in edges)
    assert any(edge["relation_type"] == "references_revision" for edge in edges)
    assert result["edges"][0]["source_page_id"] == "page-a"
    assert "locator" not in str(nodes)


def test_graph_keeps_markdown_only_wikis_usable_without_knowledge_nodes():
    result = _graph([_page("a", "wiki/a.md", "[B](b.md)"), _page("b", "wiki/b.md")])

    assert result["knowledge_graph"]["status"] == "not_present"
    assert result["knowledge_graph"]["nodes"] == []
    assert result["knowledge_graph"]["edges"] == []
    assert len(result["nodes"]) == 2
    assert len(result["edges"]) == 1


def test_graph_limits_knowledge_nodes_and_drops_edges_to_truncated_nodes():
    claims = [
        {
            "claim_id": f"claim.{index:03d}",
            "statement": f"结论 {index}",
            "scope_type": "module",
            "scope_id": "demo",
            "status": "unknown",
            "evidence_refs": [],
        }
        for index in range(250)
    ]
    page = _page("a", "wiki/a.md") | {
        "knowledge": {
            "claims": claims,
            "evidence": [],
            "sources": [],
            "source_revisions": [],
        }
    }

    result = _graph([page])
    knowledge_graph = result["knowledge_graph"]

    assert knowledge_graph["truncated"] is True
    assert len(knowledge_graph["nodes"]) == 200
    kept_ids = {node["id"] for node in knowledge_graph["nodes"]}
    assert all(
        edge["source_id"] in kept_ids | {"page:a"}
        and edge["target_id"] in kept_ids | {"page:a"}
        for edge in knowledge_graph["edges"]
    )
    assert any("数量上限" in item["message"] for item in knowledge_graph["warnings"])
