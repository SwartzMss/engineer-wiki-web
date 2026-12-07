"""Offline, source-preserving parser for DOC, DOCX and PDF engineering documents.

The parser never modifies its input. It emits stable block locators that can be
bound to the SHA-256 of the original file by Ingest and DeepQuery.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

PARSER_NAME = "engineer-wiki-document"
PARSER_VERSION = "1.0.0"
SUPPORTED_EXTENSIONS = {".doc", ".docx", ".pdf"}
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_PAGES = 2_000
DEFAULT_MAX_BLOCKS = 100_000
MAX_DOCX_ENTRIES = 10_000
MAX_DOCX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_DOCX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 500
LIBREOFFICE_TIMEOUT_SECONDS = 90


class DocumentParserError(RuntimeError):
    """A document could not be parsed safely or completely."""


def _check_input(data: bytes, filename: str, max_bytes: int) -> str:
    if not isinstance(data, bytes):
        raise DocumentParserError("文档输入必须是原始 bytes")
    if len(data) > max_bytes:
        raise DocumentParserError(
            f"文档超过解析上限 {max_bytes // (1024 * 1024)} MiB"
        )
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise DocumentParserError(f"暂不支持该文档格式：{suffix or '(无扩展名)'}")
    if not data:
        raise DocumentParserError("文档为空")
    return suffix


def _check_docx_container(data: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ENTRIES:
                raise DocumentParserError("DOCX 内部条目数量超过安全上限")
            total_uncompressed = 0
            for entry in entries:
                if entry.is_dir():
                    continue
                if entry.file_size > MAX_DOCX_ENTRY_BYTES:
                    raise DocumentParserError("DOCX 内部单个资源超过安全上限")
                total_uncompressed += entry.file_size
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise DocumentParserError("DOCX 解压后总大小超过安全上限")
                if entry.file_size and entry.compress_size == 0:
                    raise DocumentParserError("DOCX 包含异常压缩条目")
                if entry.compress_size and (
                    entry.file_size / entry.compress_size > MAX_DOCX_COMPRESSION_RATIO
                ):
                    raise DocumentParserError("DOCX 压缩比超过安全上限")
            names = {entry.filename for entry in entries}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise DocumentParserError("DOCX 缺少必要的 Office Open XML 文件")
    except zipfile.BadZipFile as error:
        raise DocumentParserError("DOCX 文件不是有效的 ZIP/Office Open XML 容器") from error


def _append_block(
    blocks: list[dict[str, Any]],
    *,
    locator: str,
    kind: str,
    text: str,
    max_blocks: int,
    **metadata: Any,
) -> None:
    normalized = text.replace("\x00", "").strip()
    if not normalized:
        return
    if len(blocks) >= max_blocks:
        raise DocumentParserError(f"文档内容块数量超过安全上限 {max_blocks}")
    block: dict[str, Any] = {
        "locator": locator,
        "kind": kind,
        "text": normalized,
    }
    block.update({key: value for key, value in metadata.items() if value is not None})
    blocks.append(block)


def _docx_blocks(data: bytes, max_blocks: int) -> list[dict[str, Any]]:
    _check_docx_container(data)
    try:
        from docx import Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as error:
        raise DocumentParserError(
            "DOCX 解析依赖未安装，请安装 python-docx（其会自动安装 lxml）"
        ) from error

    try:
        document = Document(BytesIO(data))
    except Exception as error:
        raise DocumentParserError("DOCX 正文结构无法解析") from error

    blocks: list[dict[str, Any]] = []
    paragraph_number = 0
    table_number = 0
    body = document._body

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph_number += 1
            paragraph = Paragraph(child, body)
            text = paragraph.text
            style = getattr(paragraph.style, "name", None)
            heading_level = None
            if style:
                import re
                match = re.search(r"(?:heading|标题)\s*([1-9])", style, re.IGNORECASE)
                if match:
                    heading_level = int(match.group(1))
            _append_block(
                blocks,
                locator=f"paragraph:{paragraph_number}",
                kind="paragraph",
                text=text,
                max_blocks=max_blocks,
                style=style,
                heading_level=heading_level,
            )
        elif isinstance(child, CT_Tbl):
            table_number += 1
            table = Table(child, body)
            for row_number, row in enumerate(table.rows, start=1):
                for cell_number, cell in enumerate(row.cells, start=1):
                    cell_text = "\n".join(
                        paragraph.text for paragraph in cell.paragraphs if paragraph.text.strip()
                    )
                    _append_block(
                        blocks,
                        locator=(
                            f"table:{table_number}/row:{row_number}/cell:{cell_number}"
                        ),
                        kind="table_cell",
                        text=cell_text,
                        max_blocks=max_blocks,
                        table=table_number,
                        row=row_number,
                        cell=cell_number,
                    )

    # Headers and footers are separate source regions; keep their locators explicit.
    for section_number, section in enumerate(document.sections, start=1):
        for region_name, region in (("header", section.header), ("footer", section.footer)):
            for paragraph_number, paragraph in enumerate(region.paragraphs, start=1):
                _append_block(
                    blocks,
                    locator=(
                        f"section:{section_number}/{region_name}/paragraph:{paragraph_number}"
                    ),
                    kind=region_name,
                    text=paragraph.text,
                    max_blocks=max_blocks,
                    section=section_number,
                )
            for table_number, table in enumerate(region.tables, start=1):
                for row_number, row in enumerate(table.rows, start=1):
                    for cell_number, cell in enumerate(row.cells, start=1):
                        cell_text = "\n".join(
                            paragraph.text for paragraph in cell.paragraphs
                            if paragraph.text.strip()
                        )
                        _append_block(
                            blocks,
                            locator=(
                                f"section:{section_number}/{region_name}/table:{table_number}"
                                f"/row:{row_number}/cell:{cell_number}"
                            ),
                            kind=f"{region_name}_table_cell",
                            text=cell_text,
                            max_blocks=max_blocks,
                            section=section_number,
                            table=table_number,
                            row=row_number,
                            cell=cell_number,
                        )
    return blocks


def _pdf_blocks(data: bytes, max_pages: int, max_blocks: int) -> list[dict[str, Any]]:
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise DocumentParserError("PDF 解析依赖未安装，请安装 pypdf") from error

    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception as error:
                raise DocumentParserError("PDF 已加密，无法读取") from error
            if not decrypted:
                raise DocumentParserError("PDF 已加密，当前解析器不支持密码输入")
        if len(reader.pages) > max_pages:
            raise DocumentParserError(f"PDF 页数超过解析上限 {max_pages}")
        blocks: list[dict[str, Any]] = []
        for page_number, page in enumerate(reader.pages, start=1):
            try:
                page_text = page.extract_text() or ""
            except Exception as error:
                raise DocumentParserError(f"PDF 第 {page_number} 页文本提取失败") from error
            _append_block(
                blocks,
                locator=f"page:{page_number}",
                kind="pdf_page",
                text=page_text,
                max_blocks=max_blocks,
                page=page_number,
            )
        return blocks
    except DocumentParserError:
        raise
    except Exception as error:
        raise DocumentParserError("PDF 文件结构无法解析") from error


def _convert_legacy_doc(data: bytes, max_bytes: int) -> bytes:
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        raise DocumentParserError(
            "旧版 DOC 需要本机安装 LibreOffice（soffice）；当前环境未找到该程序"
        )
    with tempfile.TemporaryDirectory(prefix="engineer-doc-parser-") as temporary:
        root = Path(temporary)
        source = root / "source.doc"
        output = root / "source.docx"
        profile = root / "profile"
        profile.mkdir()
        source.write_bytes(data)
        command = [
            executable,
            "--headless",
            "--nologo",
            "--nodefault",
            "--nolockcheck",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to",
            "docx",
            "--outdir",
            str(root),
            str(source),
        ]
        try:
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=LIBREOFFICE_TIMEOUT_SECONDS,
                env={**os.environ, "HOME": str(root), "USERPROFILE": str(root)},
            )
        except subprocess.TimeoutExpired as error:
            raise DocumentParserError("LibreOffice 转换 DOC 超时") from error
        except OSError as error:
            raise DocumentParserError("无法启动 LibreOffice 转换 DOC") from error
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr or result.stdout or "").strip()
            raise DocumentParserError(
                "LibreOffice 无法将 DOC 转换为 DOCX"
                + (f"：{detail[:300]}" if detail else "")
            )
        converted = output.read_bytes()
        if len(converted) > max_bytes:
            raise DocumentParserError("DOC 转换后的 DOCX 超过解析大小上限")
        return converted


def parse_document_bytes(
    data: bytes,
    filename: str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_blocks: int = DEFAULT_MAX_BLOCKS,
) -> dict[str, Any]:
    """Parse a supported document and preserve source-level block locators."""
    suffix = _check_input(data, filename, max_bytes)
    source_sha256 = hashlib.sha256(data).hexdigest()
    parser_backend = "python-docx" if suffix in {".doc", ".docx"} else "pypdf"
    if suffix == ".docx":
        blocks = _docx_blocks(data, max_blocks)
        document_format = "docx"
    elif suffix == ".doc":
        converted = _convert_legacy_doc(data, max_bytes)
        blocks = _docx_blocks(converted, max_blocks)
        document_format = "doc"
        parser_backend = "libreoffice+python-docx"
    else:
        blocks = _pdf_blocks(data, max_pages, max_blocks)
        document_format = "pdf"

    extracted_bytes = sum(len(block["text"].encode("utf-8")) for block in blocks)
    if extracted_bytes > max_bytes * 4:
        raise DocumentParserError("文档提取文本超过安全上限")
    return {
        "schema_version": 1,
        "parser": PARSER_NAME,
        "parser_version": PARSER_VERSION,
        "parser_backend": parser_backend,
        "source": {
            "filename": Path(filename).name,
            "format": document_format,
            "size": len(data),
            "sha256": source_sha256,
        },
        "block_count": len(blocks),
        "blocks": blocks,
    }


def parse_document_path(
    path: str | Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_blocks: int = DEFAULT_MAX_BLOCKS,
) -> dict[str, Any]:
    source = Path(path)
    try:
        info = source.stat()
        if not source.is_file():
            raise DocumentParserError("文档路径必须指向普通文件")
        if info.st_size > max_bytes:
            raise DocumentParserError(
                f"文档超过解析上限 {max_bytes // (1024 * 1024)} MiB"
            )
        data = source.read_bytes()
    except OSError as error:
        raise DocumentParserError(f"无法读取文档：{source.name}") from error
    return parse_document_bytes(
        data, source.name, max_bytes=max_bytes, max_pages=max_pages, max_blocks=max_blocks,
    )


def search_document(
    parsed: dict[str, Any],
    query: str,
    *,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    needle = query.strip().casefold()
    if not needle or len(needle) > 256 or "\x00" in needle:
        raise DocumentParserError("文档搜索词无效或超过 256 个字符")
    if not 1 <= max_results <= 500:
        raise DocumentParserError("文档搜索结果上限必须在 1 到 500 之间")
    blocks = parsed.get("blocks")
    if not isinstance(blocks, list):
        raise DocumentParserError("文档解析结果缺少 blocks")
    matches = []
    for block in blocks:
        text = block.get("text")
        if not isinstance(text, str) or needle not in text.casefold():
            continue
        position = text.casefold().find(needle)
        start = max(0, position - 180)
        end = min(len(text), position + len(query) + 220)
        matches.append({
            "locator": block["locator"],
            "kind": block["kind"],
            "snippet": text[start:end],
        })
        if len(matches) >= max_results:
            break
    return matches


def _emit(payload: Any, output: str | None) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if output:
        Path(output).write_text(rendered + "\n", encoding="utf-8")
    else:
        sys.stdout.write(rendered + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="engineer-wiki-document",
        description="离线解析 DOC/DOCX/PDF，保留可追溯的段落、表格和页面 Locator。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    parse_command = subparsers.add_parser("parse", help="解析完整文档为结构化 JSON")
    parse_command.add_argument("path")
    parse_command.add_argument("--output")
    parse_command.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parse_command.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parse_command.add_argument("--max-blocks", type=int, default=DEFAULT_MAX_BLOCKS)

    search_command = subparsers.add_parser("search", help="搜索文档块并返回原文 Locator")
    search_command.add_argument("path")
    search_command.add_argument("query")
    search_command.add_argument("--max-results", type=int, default=50)
    search_command.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    search_command.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    search_command.add_argument("--max-blocks", type=int, default=DEFAULT_MAX_BLOCKS)

    args = parser.parse_args(argv)
    try:
        parsed = parse_document_path(
            args.path,
            max_bytes=args.max_bytes,
            max_pages=args.max_pages,
            max_blocks=args.max_blocks,
        )
        if args.command == "parse":
            _emit(parsed, args.output)
        else:
            _emit({
                "schema_version": 1,
                "parser_version": PARSER_VERSION,
                "source": parsed["source"],
                "query": args.query,
                "matches": search_document(
                    parsed, args.query, max_results=args.max_results,
                ),
            }, None)
        return 0
    except DocumentParserError as error:
        sys.stderr.write(f"{PARSER_NAME}: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
