import json
import stat
from pathlib import Path

from engineer_wiki_web.query_contract import bind_answer
from engineer_wiki_web.query_worker import INDEX_FILE, REPAIR_PROMPT, make_prompt, prepare_view


def _snapshot():
    page = {
        "page_id": "page-demo",
        "title": "演示页面",
        "path": "modules/demo.md",
        "markdown": "# 演示页面\n\nRaw Source: src/demo.cpp#L1-L8",
    }
    return {
        "knowledge_base_id": "demo",
        "snapshot_id": "a" * 64,
        "page_details": {page["page_id"]: page},
    }


def test_prepare_view_materializes_only_markdown_and_page_index(tmp_path):
    view = tmp_path / "view"
    view.mkdir()
    prepare_view(view, _snapshot(), lambda: None)

    markdown = view / "modules" / "demo.md"
    index = json.loads((view / INDEX_FILE).read_text(encoding="utf-8"))
    assert markdown.read_text(encoding="utf-8").startswith("# 演示页面")
    assert index == [{
        "page_id": "page-demo",
        "path": "modules/demo.md",
        "title": "演示页面",
    }]
    assert not (view / ".wiki-knowledge-index.json").exists()
    assert not (view / ".wiki-knowledge").exists()
    assert stat.S_IMODE(markdown.stat().st_mode) & 0o222 == 0
    assert stat.S_IMODE((view / INDEX_FILE).stat().st_mode) & 0o222 == 0


def test_prompt_describes_markdown_only_reading_and_page_citations():
    prompt = make_prompt("模块负责什么？")
    assert INDEX_FILE in prompt
    assert "实际读取页面" in prompt
    assert '"page_id"' in prompt
    assert "Claim ID" not in prompt
    assert "Evidence ID" not in prompt
    assert ".wiki-knowledge" not in prompt


def test_page_citations_are_bound_to_snapshot():
    result = bind_answer({
        "outcome": "PASS",
        "answer": "演示回答",
        "citations": [{"page_id": "page-demo"}],
    }, _snapshot())
    assert result.citations[0].page_id == "page-demo"
    assert result.snapshot_id == "a" * 64


def test_repair_prompt_only_preserves_page_citations():
    assert "page_id" in REPAIR_PROMPT
    assert "claim_ids" not in REPAIR_PROMPT
    assert "evidence_ids" not in REPAIR_PROMPT
