from __future__ import annotations

import base64
import hashlib
import subprocess
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from engineer_wiki_web import document_parser as parser


def _docx_bytes() -> bytes:
    document = Document()
    document.add_heading("Startup Design", level=1)
    document.add_paragraph("The startup sequence waits for service readiness.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Parameter"
    table.cell(0, 1).text = "Timeout is 500 ms"
    document.sections[0].header.paragraphs[0].text = "Engineering Specification"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_docx_extracts_paragraphs_tables_headers_and_stable_locators():
    raw = _docx_bytes()
    parsed = parser.parse_document_bytes(raw, "startup.docx")

    assert parsed["source"]["format"] == "docx"
    assert parsed["source"]["sha256"] == hashlib.sha256(raw).hexdigest()
    blocks = {item["locator"]: item for item in parsed["blocks"]}
    assert blocks["paragraph:1"]["text"] == "Startup Design"
    assert blocks["paragraph:1"]["heading_level"] == 1
    assert blocks["paragraph:2"]["text"].startswith("The startup sequence")
    assert blocks["table:1/row:1/cell:2"]["text"] == "Timeout is 500 ms"
    assert blocks["section:1/header/paragraph:1"]["text"] == "Engineering Specification"


def test_document_search_returns_original_block_locator():
    parsed = parser.parse_document_bytes(_docx_bytes(), "startup.docx")
    matches = parser.search_document(parsed, "500 ms")

    assert matches == [{
        "locator": "table:1/row:1/cell:2",
        "kind": "table_cell",
        "snippet": "Timeout is 500 ms",
    }]


def test_pdf_extracts_page_text_and_page_locator():
    raw = base64.b64decode("$pdfBase64")
    parsed = parser.parse_document_bytes(raw, "startup.pdf")

    assert parsed["source"]["format"] == "pdf"
    assert parsed["blocks"][0]["locator"] == "page:1"
    assert "Startup requirements are documented" in parsed["blocks"][0]["text"]


def test_legacy_doc_uses_libreoffice_conversion(monkeypatch):
    converted = _docx_bytes()
    monkeypatch.setattr(
        parser.shutil, "which",
        lambda name: "soffice" if name == "soffice" else None,
    )

    def fake_run(command, **kwargs):
        Path(command[-1]).with_suffix(".docx").write_bytes(converted)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(parser.subprocess, "run", fake_run)
    parsed = parser.parse_document_bytes(b"legacy-doc-placeholder", "legacy.doc")

    assert parsed["source"]["format"] == "doc"
    assert parsed["parser_backend"] == "libreoffice+python-docx"
    assert parsed["source"]["sha256"] == hashlib.sha256(b"legacy-doc-placeholder").hexdigest()
    assert any(block["text"] == "Startup Design" for block in parsed["blocks"])


def test_legacy_doc_fails_clearly_without_libreoffice(monkeypatch):
    monkeypatch.setattr(parser.shutil, "which", lambda _name: None)
    with pytest.raises(parser.DocumentParserError, match="LibreOffice"):
        parser.parse_document_bytes(b"legacy-doc-placeholder", "legacy.doc")


def test_docx_rejects_invalid_container():
    with pytest.raises(parser.DocumentParserError, match="DOCX"):
        parser.parse_document_bytes(b"not-a-docx", "bad.docx")


def test_parser_rejects_unsupported_formats_and_oversized_input():
    with pytest.raises(parser.DocumentParserError, match="不支持"):
        parser.parse_document_bytes(b"data", "readme.txt")
    with pytest.raises(parser.DocumentParserError, match="超过解析上限"):
        parser.parse_document_bytes(b"12345", "large.pdf", max_bytes=4)


def test_parse_document_path_reads_local_file(tmp_path):
    path = tmp_path / "startup.docx"
    path.write_bytes(_docx_bytes())
    parsed = parser.parse_document_path(path)

    assert parsed["source"]["filename"] == "startup.docx"
    assert parsed["source"]["size"] == path.stat().st_size
