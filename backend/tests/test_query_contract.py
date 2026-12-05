import pytest

from engineer_wiki_web.query_contract import _resolve_page, bind_answer


SNAPSHOT_ID = "a" * 64


def _snapshot(*pages: tuple[str, str]) -> dict:
    return {
        "snapshot_id": SNAPSHOT_ID,
        "page_details": {
            page_id: {"page_id": page_id, "path": path, "title": path, "markdown": "body"}
            for page_id, path in pages
        },
    }


def _answer(*page_ids: str) -> dict:
    return {
        "outcome": "PASS",
        "answer": "已找到相关页面。",
        "citations": [{"page_id": page_id} for page_id in page_ids],
    }


def test_resolve_page_prefers_canonical_page_id_over_filename():
    snapshot = _snapshot(("index", "other.md"), ("probe", "index.md"))
    page_id, page = _resolve_page(snapshot, "index")
    assert page_id == "index"
    assert page["path"] == "other.md"


def test_resolve_page_accepts_exact_path_and_extensionless_path():
    snapshot = _snapshot(("nested", "docs/index.md"))
    assert _resolve_page(snapshot, "docs/index.md")[0] == "nested"
    assert _resolve_page(snapshot, "docs/index")[0] == "nested"


@pytest.mark.parametrize("identifier", ["./docs/index.md", ".\\docs\\index.md", "docs\\index"])
def test_resolve_page_normalizes_relative_paths(identifier):
    snapshot = _snapshot(("nested", "docs/index.md"))
    assert _resolve_page(snapshot, identifier)[0] == "nested"


@pytest.mark.parametrize("identifier", [
    "../../index.md", "../docs/index", "/docs/index.md",
    "\\\\server\\share\\index.md", "C:\\docs\\index.md",
    "docs/../index.md", "docs//index.md",
])
def test_resolve_page_rejects_unsafe_or_malformed_paths(identifier):
    snapshot = _snapshot(("nested", "docs/index.md"))
    assert _resolve_page(snapshot, identifier) == (None, None)


def test_resolve_page_rejects_ambiguous_basename():
    snapshot = _snapshot(("first", "one/index.md"), ("second", "two/index.md"))
    assert _resolve_page(snapshot, "index") == (None, None)


def test_bind_answer_returns_only_canonical_page_citations():
    snapshot = _snapshot(("probe", "index.md"))
    result = bind_answer(_answer("index"), snapshot)
    assert result.citations[0].page_id == "probe"
    assert result.snapshot_id == SNAPSHOT_ID
    assert set(result.citations[0].model_dump()) == {"page_id"}


def test_bind_answer_rejects_duplicate_citations_after_path_resolution():
    snapshot = _snapshot(("probe", "index.md"))
    with pytest.raises(ValueError, match="引用不能重复"):
        bind_answer(_answer("index", "probe"), snapshot)


def test_pass_requires_page_citation():
    with pytest.raises(ValueError):
        bind_answer({"outcome": "PASS", "answer": "No source", "citations": []}, _snapshot(("a", "a.md")))
