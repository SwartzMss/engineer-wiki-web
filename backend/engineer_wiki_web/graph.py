from __future__ import annotations

import posixpath
import re
from typing import Any
from urllib.parse import quote, unquote_to_bytes, urlsplit

from markdown_it import MarkdownIt

from .models import KnowledgeBase

_PAGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_INVALID_PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_TARGET_LENGTH = 2048
_MAX_LINKS_PER_PAGE = 5000
_MAX_SNAPSHOT_LINKS = 100_000
_MAX_GRAPH_EDGES = 20_000
_MAX_WARNING_TARGET_LENGTH = 512

# Use a CommonMark AST. Raw HTML is disabled and images remain image tokens,
# so only Markdown link_open tokens can become page relationships.
_MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False})


class GraphError(ValueError):
    """A request or derived graph error with an HTTP-facing error code."""

    def __init__(self, message: str, code: str = "graph_unavailable"):
        super().__init__(message)
        self.code = code


def _visible_inline_text(token: Any) -> str:
    if token.type in {"text", "code_inline", "html_inline"}:
        return token.content
    if token.type == "image":
        return token.content
    if token.type in {"softbreak", "hardbreak"}:
        return " "
    return ""


def _iter_markdown_links(markdown: str):
    """Yield (destination, visible link text) from CommonMark inline/reference links."""
    for block in _MARKDOWN.parse(markdown):
        if block.type != "inline" or not block.children:
            continue
        active: list[dict[str, Any]] = []
        for token in block.children:
            if token.type == "link_open":
                active.append({"href": token.attrGet("href"), "text": []})
            elif token.type == "link_close":
                if not active:
                    continue
                link = active.pop()
                href = link["href"]
                if isinstance(href, str):
                    yield href, "".join(link["text"]).strip()
                if active:
                    active[-1]["text"].append("".join(link["text"]))
            elif active:
                value = _visible_inline_text(token)
                if value:
                    active[-1]["text"].append(value)


def _dot_segment_kind(segment: str) -> int:
    """Return 1 / 2 for URL dot / dot-dot segments, including encoded dots."""
    normalized = re.sub(r"%2e", ".", segment, flags=re.IGNORECASE)
    if normalized == ".":
        return 1
    if normalized == "..":
        return 2
    return 0


def _decode_url_component(value: str) -> str:
    if _INVALID_PERCENT_RE.search(value):
        raise ValueError("目标链接包含无效的 URL 百分号编码")
    return unquote_to_bytes(value).decode("utf-8", errors="strict")


def _resolve_page_target(current_path: str, href: str) -> tuple[str, str | None, str] | None:
    """Mirror Reader's new URL(href, base) + decodeURIComponent(pathname) behavior.

    Returns (resolved visible-path lookup key, URL fragment, original target path).
    None means an external URL or a same-page fragment/query, not a page link.
    """
    if len(href) > _MAX_TARGET_LENGTH:
        raise ValueError("目标链接超过允许长度")
    if _CONTROL_RE.search(href):
        raise ValueError("目标链接包含控制字符")

    # The browser's special-scheme URL parser treats backslashes as slashes.
    browser_href = href.replace("\\", "/")
    parts = urlsplit(browser_href)
    if parts.scheme or parts.netloc or browser_href.startswith("//"):
        return None
    if not parts.path:
        # A fragment-only link stays within the current document.
        return None

    raw_path = parts.path
    if raw_path.startswith("//"):
        return None

    if raw_path.startswith("/"):
        segments: list[str] = []
        path_segments = raw_path[1:].split("/")
    else:
        segments = [quote(segment, safe="") for segment in current_path.split("/")[:-1]]
        path_segments = raw_path.split("/")

    for index, segment in enumerate(path_segments):
        dot_kind = _dot_segment_kind(segment)
        is_last = index == len(path_segments) - 1
        if dot_kind == 1:
            if is_last:
                segments.append("")
            continue
        if dot_kind == 2:
            if not segments:
                raise ValueError("目标路径超出 Wiki 根目录")
            segments.pop()
            if is_last:
                segments.append("")
            continue
        segments.append(segment)

    encoded_path = "/".join(segments)
    if not encoded_path:
        raise ValueError("目标路径不是页面文件路径")
    try:
        resolved_path = _decode_url_component(encoded_path)
        # Reader uses URL.hash directly and does not decode the fragment.
        anchor = parts.fragment or None
    except UnicodeDecodeError as error:
        raise ValueError("目标链接包含无效的 UTF-8 URL 编码") from error

    if (
        resolved_path.startswith("/")
        or "\\" in resolved_path
        or "\x00" in resolved_path
        or _CONTROL_RE.search(resolved_path)
        or any(part in {".", ".."} for part in resolved_path.split("/"))
    ):
        raise ValueError("目标路径无法安全解析")
    if posixpath.normpath(resolved_path) in {".", ".."} or posixpath.normpath(resolved_path).startswith("../"):
        raise ValueError("目标路径超出 Wiki 根目录")
    return resolved_path, anchor, raw_path


def _warning(page_id: str | None, target: str | None, reason: str) -> dict[str, Any]:
    return {
        "page_id": page_id,
        "target": target[:_MAX_WARNING_TARGET_LENGTH] if target else target,
        "reason": reason,
    }


def _build_links(snapshot: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    pages = snapshot.get("page_details")
    if not isinstance(pages, dict):
        raise GraphError("Reader Snapshot 缺少已验证页面数据")

    pages_by_path: dict[str, str] = {}
    for page_id, page in pages.items():
        if (
            not isinstance(page_id, str)
            or not _PAGE_ID_RE.fullmatch(page_id)
            or not isinstance(page, dict)
            or page.get("page_id") != page_id
            or not isinstance(page.get("path"), str)
            or not isinstance(page.get("markdown"), str)
        ):
            raise GraphError("Reader Snapshot 页面数据无效")
        path = page["path"]
        if path in pages_by_path:
            raise GraphError("Reader Snapshot 存在重复页面路径")
        pages_by_path[path] = page_id

    edges: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    truncated = False
    total_links = 0

    for source_page_id in sorted(pages):
        page = pages[source_page_id]
        page_link_count = 0
        for href, link_text in _iter_markdown_links(page["markdown"]):
            page_link_count += 1
            total_links += 1
            if page_link_count > _MAX_LINKS_PER_PAGE or total_links > _MAX_SNAPSHOT_LINKS:
                warnings.append(
                    _warning(
                        source_page_id,
                        None,
                        "链接数量达到安全上限，剩余链接未解析",
                    )
                )
                truncated = True
                break

            try:
                target = _resolve_page_target(page["path"], href)
            except ValueError as error:
                warnings.append(_warning(source_page_id, href, str(error)))
                continue
            if target is None:
                continue

            resolved_path, anchor, original_path = target
            target_page_id = pages_by_path.get(resolved_path)
            if target_page_id is None:
                warnings.append(
                    _warning(
                        source_page_id,
                        href,
                        "目标不在当前 Wiki 快照的可见页面中",
                    )
                )
                continue

            if len(edges) >= _MAX_GRAPH_EDGES:
                warnings.append(
                    _warning(
                        source_page_id,
                        None,
                        "关系边数量达到安全上限，剩余链接未返回",
                    )
                )
                truncated = True
                break

            edges.append(
                {
                    "source_page_id": source_page_id,
                    "target_page_id": target_page_id,
                    "link_text": link_text[:500],
                    "target_path": original_path,
                    "anchor": anchor,
                }
            )
        if total_links > _MAX_SNAPSHOT_LINKS or len(edges) >= _MAX_GRAPH_EDGES:
            break

    edges.sort(
        key=lambda edge: (
            edge["source_page_id"],
            edge["target_page_id"],
            edge["target_path"],
            edge["anchor"] or "",
            edge["link_text"],
        )
    )
    warnings.sort(
        key=lambda warning: (
            warning["page_id"],
            warning["target"] or "",
            warning["reason"],
        )
    )
    return edges, warnings, truncated


def build_published_graph(
    knowledge_base: KnowledgeBase,
    snapshot: dict[str, Any],
    *,
    page_id: str | None = None,
    direction: str = "both",
    depth: int = 1,
    limit: int = 100,
) -> dict[str, Any]:
    """Build a bounded directed graph from Reader-validated Published Snapshot data."""
    if snapshot.get("knowledge_base_id") != knowledge_base.knowledge_base_id:
        raise GraphError("Reader Snapshot Knowledge Base ID 不匹配")
    if direction not in {"outgoing", "incoming", "both"}:
        raise GraphError("direction 仅支持 outgoing / incoming / both", "invalid_query")
    if type(depth) is not int or not 1 <= depth <= 2:
        raise GraphError("depth 必须在 1～2 之间", "invalid_query")
    if type(limit) is not int or not 1 <= limit <= 200:
        raise GraphError("limit 必须在 1～200 之间", "invalid_query")
    if page_id is not None and (not isinstance(page_id, str) or not _PAGE_ID_RE.fullmatch(page_id)):
        raise GraphError("page_id 格式无效", "invalid_query")

    pages = snapshot.get("page_details")
    if not isinstance(pages, dict):
        raise GraphError("Reader Snapshot 缺少已验证页面数据")
    if page_id is not None and page_id not in pages:
        raise GraphError("页面不存在或未通过 Published Snapshot 验证", "page_not_found")

    all_edges, all_warnings, parse_truncated = _build_links(snapshot)
    truncated = parse_truncated

    if page_id is None:
        selected_ids = sorted(pages)[:limit]
        if len(pages) > limit:
            truncated = True
    else:
        selected = {page_id}
        distances = {page_id: 0}
        frontier = {page_id}
        for level in range(1, depth + 1):
            candidates: set[str] = set()
            for edge in all_edges:
                if direction in {"outgoing", "both"} and edge["source_page_id"] in frontier:
                    candidates.add(edge["target_page_id"])
                if direction in {"incoming", "both"} and edge["target_page_id"] in frontier:
                    candidates.add(edge["source_page_id"])
            candidates.difference_update(selected)
            ordered = sorted(candidates)
            if not ordered:
                break
            remaining = limit - len(selected)
            if remaining <= 0:
                truncated = True
                break
            added = ordered[:remaining]
            selected.update(added)
            distances.update({item: level for item in added})
            frontier = set(added)
            if len(ordered) > len(added):
                truncated = True
                break
        selected_ids = sorted(selected)

    selected_set = set(selected_ids)
    nodes = [
        {
            "page_id": current_id,
            "title": pages[current_id]["title"],
            "page_type": pages[current_id]["page_type"],
            "content_status": pages[current_id]["content_status"],
        }
        for current_id in selected_ids
    ]
    if page_id is None or direction == "both":
        edges = [
            edge for edge in all_edges
            if edge["source_page_id"] in selected_set and edge["target_page_id"] in selected_set
        ]
    elif direction == "outgoing":
        edges = [
            edge for edge in all_edges
            if edge["source_page_id"] in selected_set
            and edge["target_page_id"] in selected_set
            and distances.get(edge["target_page_id"], 0) > distances.get(edge["source_page_id"], 0)
        ]
    else:
        edges = [
            edge for edge in all_edges
            if edge["source_page_id"] in selected_set
            and edge["target_page_id"] in selected_set
            and distances.get(edge["source_page_id"], 0) > distances.get(edge["target_page_id"], 0)
        ]
    warnings = [
        warning for warning in all_warnings
        if warning["page_id"] in selected_set
    ]
    if truncated:
        warnings.append(
            _warning(
                page_id,
                None,
                "图谱已截断：达到节点或解析安全上限，部分关系未返回",
            )
        )

    return {
        "knowledge_base_id": snapshot["knowledge_base_id"],
        "snapshot_id": snapshot["snapshot_id"],
        "wiki_commit_sha": snapshot["wiki_commit_sha"],
        "nodes": nodes,
        "edges": edges,
        "warnings": warnings,
        "truncated": truncated,
    }
