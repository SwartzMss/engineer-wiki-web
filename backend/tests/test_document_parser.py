from __future__ import annotations

import hashlib
import json
import zipfile

from engineer_wiki_web.document_parser import parse_document


def _docx(path):
    document = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Overview</w:t></w:r></w:p>
        <w:p><w:r><w:t>Design requirement</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Signal</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>Value</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      </w:body>
    </w:document>'''
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)


def test_docx_parser_preserves_paragraph_and_table_locators(tmp_path):
    path = tmp_path / "design.docx"
    _docx(path)
    result = parse_document(path)
    assert result["source"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result["parser"] == "stdlib-docx"
    assert result["blocks"][0]["locator"] == {"paragraph": 1}
    assert result["blocks"][0]["style"] == "Heading1"
    assert result["blocks"][1]["text"] == "Design requirement"
    assert result["blocks"][2]["locator"] == {"table": 1}
    assert result["blocks"][2]["rows"][0]["cells"] == ["Signal", "Value"]


def test_docx_parser_rejects_invalid_zip(tmp_path):
    path = tmp_path / "bad.docx"
    path.write_bytes(b"not a zip")
    try:
        parse_document(path)
    except RuntimeError as error:
        assert "DOCX" in str(error)
    else:
        raise AssertionError("invalid DOCX should fail")
