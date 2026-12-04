import pytest

from engineer_wiki_web.query_contract import _resolve_page, bind_answer


SNAPSHOT_ID = "a" * 64


def _snapshot(*pages: tuple[str, str]) -> dict:
    return {
        "snapshot_id": SNAPSHOT_ID,
        "page_details": {
            page_id: {"page_id": page_id, "path": path, "knowledge": {}}
            for page_id, path in pages
        },
    }


def _answer(*page_ids: str) -> dict:
    return {
        "outcome": "PASS",
        "answer": "已找到相关页面。",
        "citations": [{"page_id": page_id} for page_id in page_ids],
    }


def test_resolve_page_prefers_canonical_page_id_over_a_matching_filename():
    snapshot = _snapshot(("index", "other.md"), ("probe", "index.md"))

    page_id, page = _resolve_page(snapshot, "index")

    assert page_id == "index"
    assert page["path"] == "other.md"


def test_resolve_page_accepts_exact_path_and_path_without_extension():
    snapshot = _snapshot(("nested", "docs/index.md"))

    assert _resolve_page(snapshot, "docs/index.md")[0] == "nested"
    assert _resolve_page(snapshot, "docs/index")[0] == "nested"


def test_resolve_page_accepts_unique_basename_and_extensionless_basename():
    snapshot = _snapshot(("nested", "docs/foo.bar.md"))

    assert _resolve_page(snapshot, "foo.bar.md")[0] == "nested"
    assert _resolve_page(snapshot, "foo.bar")[0] == "nested"


@pytest.mark.parametrize(
    "identifier",
    [
        "./docs/index.md",
        ".\\docs\\index.md",
        "docs\\index",
    ],
)
def test_resolve_page_normalizes_leading_dot_and_windows_separators(identifier):
    snapshot = _snapshot(("nested", "docs/index.md"))

    assert _resolve_page(snapshot, identifier)[0] == "nested"


@pytest.mark.parametrize(
    "identifier",
    [
        "../../index.md",
        "../docs/index",
        "/docs/index.md",
        "\\\\server\\share\\index.md",
        "C:\\docs\\index.md",
        "docs/../index.md",
        "docs//index.md",
    ],
)
def test_resolve_page_rejects_unsafe_or_malformed_paths(identifier):
    snapshot = _snapshot(("nested", "docs/index.md"))

    assert _resolve_page(snapshot, identifier) == (None, None)


def test_resolve_page_rejects_ambiguous_basename():
    snapshot = _snapshot(("first", "one/index.md"), ("second", "two/index.md"))

    assert _resolve_page(snapshot, "index") == (None, None)


def test_resolve_page_rejects_ambiguous_path_matches():
    snapshot = _snapshot(("first", "docs/index.md"), ("second", "docs/index.md"))

    assert _resolve_page(snapshot, "docs/index.md") == (None, None)


def test_bind_answer_returns_canonical_page_id_for_path_citation():
    snapshot = _snapshot(("probe", "index.md"))

    result = bind_answer(_answer("index"), snapshot)

    assert result.citations[0].page_id == "probe"


def test_bind_answer_rejects_duplicate_citations_after_page_resolution():
    snapshot = _snapshot(("probe", "index.md"))

    with pytest.raises(ValueError, match="引用不能重复"):
        bind_answer(_answer("index", "probe"), snapshot)
