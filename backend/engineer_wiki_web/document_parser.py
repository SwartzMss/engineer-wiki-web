"""Offline extraction of DOCX, legacy DOC and PDF into traceable text blocks.

DOCX is parsed with the Python standard library. Legacy DOC and PDF use local
command-line tools (antiword/catdoc and pdftotext); no network access is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_CHARS = 8_000_000
NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}


class DocumentParseError(RuntimeError):
    pass


def _run_local(command: list[str], *, timeout: int = 120) -> str:
    try:
        result = subprocess.run(
            command, check=True, capture_output=True, timeout=timeout,
        )
    except FileNotFoundError as error:
        raise DocumentParseError(
            f"缺少本地解析工具：{command[0]}；请安装对应的离线命令行工具"
        ) from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", errors="replace")[-1000:]
        raise DocumentParseError(f"本地解析工具执行失败：{detail}") from error
    except subprocess.TimeoutExpired as error:
        raise DocumentParseError("文档解析超时") from error
    return result.stdout.decode("utf-8", errors="replace")


def _paragraph_text(element: ET.Element) -> str:
    parts: list[str] = []
    for node in element.iter():
        if node.tag == f"{{{NS['w']}}}t":
            parts.append(node.text or "")
        elif node.tag == f"{{{NS['w']}}}tab":
            parts.append("\t")
        elif node.tag in {
            f"{{{NS['w']}}}br", f"{{{NS['w']}}}cr",
        }:
            parts.append("\n")
    return "".join(parts).strip()


def _parse_docx(data: bytes) -> list[dict]:
    try:
        with zipfile.ZipFile(__import__("io").BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise DocumentParseError("DOCX 文件结构无效或缺少 document.xml") from error
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as error:
        raise DocumentParseError("DOCX 正文 XML 无法解析") from error

    body = root.find("w:body", NS)
    if body is None:
        raise DocumentParseError("DOCX 缺少正文")
    blocks: list[dict] = []
    paragraph_number = 0
    table_number = 0
    for child in list(body):
        if child.tag == f"{{{NS['w']}}}p":
            paragraph_number += 1
            text = _paragraph_text(child)
            if text:
                style = child.find("w:pPr/w:pStyle", NS)
                style_id = style.get(f"{{{NS['w']}}}val") if style is not None else None
                blocks.append({
                    "kind": "paragraph",
                    "locator": {"paragraph": paragraph_number},
                    "style": style_id,
                    "text": text,
                })
        elif child.tag == f"{{{NS['w']}}}tbl":
            table_number += 1
            rows = []
            for row_number, row in enumerate(child.findall("w:tr", NS), 1):
                cells = []
                for cell in row.findall("w:tc", NS):
                    paragraphs = [
                        _paragraph_text(p) for p in cell.findall("w:p", NS)
                    ]
                    cells.append("\n".join(value for value in paragraphs if value))
                rows.append({"row": row_number, "cells": cells})
            blocks.append({
                "kind": "table",
                "locator": {"table": table_number},
                "rows": rows,
                "text": "\n".join(" | ".join(row["cells"]) for row in rows),
            })
    return blocks


def _parse_pdf(path: Path) -> list[dict]:
    executable = shutil.which("pdftotext")
    if not executable:
        raise DocumentParseError(
            "解析 PDF 需要本机安装 Poppler 的 pdftotext（支持离线运行）"
        )
    text = _run_local([executable, "-enc", "UTF-8", "-layout", str(path), "-"])
    pages = text.split("\f")
    blocks = []
    for page_number, page in enumerate(pages, 1):
        page = page.strip()
        if page:
            blocks.append({
                "kind": "page",
                "locator": {"page": page_number},
                "text": page,
            })
    return blocks


def _parse_doc(path: Path) -> list[dict]:
    executable = shutil.which("antiword") or shutil.which("catdoc")
    if not executable:
        raise DocumentParseError(
            "解析旧版 DOC 需要本机安装 antiword 或 catdoc（支持离线运行）"
        )
    text = _run_local([executable, str(path)])
    return [
        {"kind": "paragraph", "locator": {"paragraph": index}, "text": line}
        for index, line in enumerate(text.splitlines(), 1) if line.strip()
    ]


def parse_document(path: str | Path) -> dict:
    file_path = Path(path)
    if file_path.is_symlink() or not file_path.is_file():
        raise DocumentParseError("输入必须是普通文件，不能是符号链接")
    size = file_path.stat().st_size
    if size > MAX_INPUT_BYTES:
        raise DocumentParseError("文档超过 64 MiB 解析上限")
    suffix = file_path.suffix.lower()
    data = file_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if suffix == ".docx":
        blocks = _parse_docx(data)
        parser_name = "stdlib-docx"
    elif suffix == ".doc":
        blocks = _parse_doc(file_path)
        parser_name = "antiword-or-catdoc"
    elif suffix == ".pdf":
        blocks = _parse_pdf(file_path)
        parser_name = "poppler-pdftotext"
    else:
        raise DocumentParseError(f"不支持的文档格式：{suffix or '(无扩展名)'}")
    total_chars = sum(len(block.get("text", "")) for block in blocks)
    if total_chars > MAX_OUTPUT_CHARS:
        raise DocumentParseError("文档解析文本超过 800 万字符上限")
    return {
        "schema_version": 1,
        "source": {
            "name": file_path.name,
            "format": suffix[1:],
            "size": size,
            "sha256": digest,
        },
        "parser": parser_name,
        "block_count": len(blocks),
        "blocks": blocks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline engineering document parser")
    parser.add_argument("path", help="DOC, DOCX or PDF file")
    parser.add_argument("--output", "-o", help="write JSON to this file (default: stdout)")
    args = parser.parse_args(argv)
    try:
        result = parse_document(args.path)
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            Path(args.output).write_text(rendered + "\n", encoding="utf-8")
        else:
            print(rendered)
    except (DocumentParseError, OSError) as error:
        print(f"document-parser: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
