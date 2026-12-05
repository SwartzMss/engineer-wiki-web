from __future__ import annotations

import os
import re
import sqlite3
import stat
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import KnowledgeBase
from .paths import is_mount_point

INDEX_VERSION = 6
MAX_QUERY_LENGTH = 200
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
SNIPPET_LENGTH = 180
INDEX_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
FIELDS = ("title", "body")


class SearchError(ValueError):
    def __init__(self, message: str, code: str = "search_index_unavailable"):
        super().__init__(message)
        self.code = code


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _validate_query(query: str) -> tuple[str, str]:
    display = query.strip()
    if not display or len(display) > MAX_QUERY_LENGTH:
        raise SearchError("查询必须包含 1～200 个字符", "invalid_query")
    if any(ord(char) < 32 for char in display):
        raise SearchError("查询不能包含控制字符", "invalid_query")
    normalized = normalize_text(display)
    if not normalized:
        raise SearchError("查询内容为空", "invalid_query")
    return display, normalized


def _ensure_index_directory(workspace_root: Path, knowledge_base_id: str) -> Path:
    if not INDEX_ID_RE.fullmatch(knowledge_base_id):
        raise SearchError("Knowledge Base ID 无效")
    root = workspace_root.resolve()
    current = root
    for part in ("runtime", "search-index"):
        current = current / part
        if current.is_symlink():
            raise SearchError("搜索索引目录不允许经过符号链接")
        try:
            current.mkdir(mode=0o700 if part == "search-index" and os.name != "nt" else 0o777,
                          exist_ok=True)
            resolved = current.resolve(strict=True)
        except OSError as error:
            raise SearchError("无法创建搜索索引目录") from error
        if not resolved.is_relative_to(root) or not resolved.is_dir() or is_mount_point(current):
            raise SearchError("搜索索引目录超出授权 Workspace 或经过挂载点")
        if part == "search-index" and os.name != "nt":
            # Search documents contain the complete Wiki text. Keep the index
            # directory private even when it already existed with loose modes.
            try:
                os.chmod(current, 0o700)
            except OSError as error:
                raise SearchError("无法限制搜索索引目录权限") from error
        # On Windows, os.chmod cannot set a private DACL. Access is inherited
        # from the configured workspace ACL; see the README boundary.
    database = current / f"{knowledge_base_id}.sqlite3"
    if database.is_symlink():
        raise SearchError("搜索索引文件不允许是符号链接")
    return database


def _prepare_index_database(database: Path) -> None:
    """Create/open the index without following links and restrict POSIX access."""
    flags = os.O_RDWR | os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(database, flags, 0o600)
    except OSError as error:
        raise SearchError("无法安全打开搜索索引文件") from error
    try:
        opened = os.fstat(descriptor)
        path_info = database.lstat()
        reparse_point = bool(
            getattr(path_info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        )
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(path_info.st_mode)
                or stat.S_ISLNK(path_info.st_mode) or reparse_point):
            raise SearchError("搜索索引文件必须是普通文件，不能是链接或重解析点")
        if (opened.st_dev, opened.st_ino) != (path_info.st_dev, path_info.st_ino):
            raise SearchError("搜索索引文件在打开期间发生变化")
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        # Windows file ACLs are inherited from the configured workspace.
        # chmod/fchmod on Windows does not provide POSIX-style ACL isolation.
    except SearchError:
        raise
    except OSError as error:
        raise SearchError("无法限制搜索索引文件权限") from error
    finally:
        os.close(descriptor)


def _remove_database(database: Path) -> None:
    for path in (database, database.with_name(database.name + "-wal"), database.with_name(database.name + "-shm")):
        if path.is_symlink():
            raise SearchError("搜索索引文件不允许是符号链接")
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            raise SearchError("无法重建损坏的搜索索引") from error


def _supports_trigram(connection: sqlite3.Connection) -> bool:
    try:
        connection.execute("CREATE VIRTUAL TABLE temp.__fts_probe USING fts5(value, tokenize='trigram')")
        connection.execute("DROP TABLE temp.__fts_probe")
        return True
    except sqlite3.Error:
        try:
            connection.execute("DROP TABLE IF EXISTS temp.__fts_probe")
        except sqlite3.Error:
            pass
        return False


def _recoverable(error: sqlite3.Error) -> bool:
    message = str(error).lower()
    return any(marker in message for marker in (
        "malformed", "not a database", "no such module: fts5",
        "no such tokenizer: trigram", "no such table: page_fts",
        "no such table: search_documents", "no such column:", "file is encrypted",
    ))


def _build_index(database: Path, knowledge_base: KnowledgeBase, snapshot: dict[str, Any]):
    _prepare_index_database(database)
    connection = sqlite3.connect(database, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 15000")
    try:
        pages = snapshot.get("page_details")
        if not isinstance(pages, dict):
            raise SearchError("Reader 未提供已验证的 Snapshot 页面数据")
        if snapshot.get("knowledge_base_id") != knowledge_base.knowledge_base_id:
            raise SearchError("Reader Snapshot Knowledge Base ID 不匹配")
        fts = _supports_trigram(connection)
        mode = "fts5_trigram" if fts else "substring"
        expected = {
            "index_version": str(INDEX_VERSION),
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "snapshot_id": str(snapshot["snapshot_id"]),
            "index_mode": mode,
            "document_count": str(len(pages)),
        }

        def current() -> bool:
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
            required = {"index_meta", "search_documents"} | ({"page_fts"} if fts else set())
            if not required.issubset(tables):
                return False
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(search_documents)")}
            if not {"page_id", "title", "path", "body", "title_norm", "body_norm"}.issubset(columns):
                return False
            existing = dict(connection.execute("SELECT key, value FROM index_meta").fetchall())
            count = connection.execute("SELECT COUNT(*) FROM search_documents").fetchone()[0]
            return all(existing.get(key) == value for key, value in expected.items()) and count == len(pages)

        connection.execute("BEGIN")
        if current():
            return connection, mode
        connection.rollback()
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DROP TABLE IF EXISTS page_fts")
        connection.execute("DROP TABLE IF EXISTS search_documents")
        connection.execute("DROP TABLE IF EXISTS index_meta")
        connection.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("""
            CREATE TABLE search_documents (
                page_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                path TEXT NOT NULL,
                body TEXT NOT NULL,
                title_norm TEXT NOT NULL,
                body_norm TEXT NOT NULL
            )
        """)
        if fts:
            connection.execute("""
                CREATE VIRTUAL TABLE page_fts USING fts5(
                    page_id UNINDEXED, title, body, tokenize='trigram'
                )
            """)
        documents = []
        fts_rows = []
        for page_id, page in sorted(pages.items()):
            if not isinstance(page, dict) or page.get("page_id") != page_id:
                raise SearchError("Reader Snapshot 页面数据无效")
            title = str(page.get("title") or "")
            path = str(page.get("path") or "")
            body = str(page.get("markdown") or "")
            title_norm = normalize_text(title)
            body_norm = normalize_text(body)
            documents.append((page_id, title, path, body, title_norm, body_norm))
            fts_rows.append((page_id, title_norm, body_norm))
        connection.executemany(
            "INSERT INTO search_documents VALUES (?, ?, ?, ?, ?, ?)", documents
        )
        if fts:
            connection.executemany("INSERT INTO page_fts VALUES (?, ?, ?)", fts_rows)
        metadata = {**expected, "built_at": datetime.now(timezone.utc).isoformat()}
        connection.executemany("INSERT INTO index_meta VALUES (?, ?)", sorted(metadata.items()))
        connection.commit()
        connection.execute("BEGIN")
        return connection, mode
    except SearchError:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        raise
    except sqlite3.Error as error:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        if _recoverable(error):
            raise SearchError("搜索索引损坏，需要重建", "search_index_corrupt") from error
        raise SearchError("无法读取或更新搜索索引") from error
    except (KeyError, TypeError, ValueError) as error:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        raise SearchError("Reader Snapshot 数据不完整") from error


def _ensure_index(workspace_root: Path, knowledge_base: KnowledgeBase, snapshot: dict[str, Any]):
    database = _ensure_index_directory(workspace_root, knowledge_base.knowledge_base_id)
    try:
        return _build_index(database, knowledge_base, snapshot)
    except SearchError as error:
        if error.code != "search_index_corrupt":
            raise
        _remove_database(database)
        try:
            return _build_index(database, knowledge_base, snapshot)
        except SearchError as retry_error:
            raise SearchError("无法重建搜索索引") from retry_error


def _snippet(raw: str, query: str) -> str:
    text = " ".join(raw.split())
    if len(text) <= SNIPPET_LENGTH:
        return text
    normalized = normalize_text(text)
    position = normalized.find(query)
    start = max(0, position - 60) if position >= 0 else 0
    end = min(len(text), start + SNIPPET_LENGTH)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def _matched_fields(row: sqlite3.Row, query: str) -> list[str]:
    return [field for field in FIELDS if query in str(row[f"{field}_norm"])]


def _search(connection: sqlite3.Connection, mode: str, query: str, limit: int, offset: int):
    if mode == "fts5_trigram" and len(query) >= 3:
        fts_query = '"' + query.replace('"', '""') + '"'
        total = connection.execute("""
            SELECT COUNT(*) FROM page_fts
            JOIN search_documents d ON d.page_id = page_fts.page_id
            WHERE page_fts MATCH ?
        """, (fts_query,)).fetchone()[0]
        rows = connection.execute("""
            SELECT d.*, bm25(page_fts, 0.0, 12.0, 2.0) AS rank
            FROM page_fts
            JOIN search_documents d ON d.page_id = page_fts.page_id
            WHERE page_fts MATCH ?
            ORDER BY CASE WHEN instr(d.title_norm, ?) > 0 THEN 0 ELSE 1 END,
                     rank ASC, d.page_id ASC
            LIMIT ? OFFSET ?
        """, (fts_query, query, limit, offset)).fetchall()
        return int(total), rows
    rows = connection.execute("""
        SELECT * FROM search_documents
        WHERE instr(title_norm, ?) > 0 OR instr(body_norm, ?) > 0
    """, (query, query)).fetchall()
    rows = sorted(rows, key=lambda row: (
        0 if query in row["title_norm"] else 1,
        min((p for p in (row["title_norm"].find(query), row["body_norm"].find(query)) if p >= 0), default=0),
        row["page_id"],
    ))
    return len(rows), rows[offset:offset + limit]


def search_snapshot(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    snapshot: dict[str, Any],
    *,
    query: str,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    display_query, normalized_query = _validate_query(query)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise SearchError("limit 必须在 1～100 之间", "invalid_query")
    if type(offset) is not int or offset < 0:
        raise SearchError("offset 必须是非负整数", "invalid_query")
    connection, mode = _ensure_index(workspace_root, knowledge_base, snapshot)
    try:
        total, rows = _search(connection, mode, normalized_query, limit, offset)
        results = []
        pages = snapshot.get("page_details", {})
        for row in rows:
            matched = _matched_fields(row, normalized_query)
            page = pages.get(row["page_id"], {})
            snippet_field = matched[0] if matched else "body"
            results.append({
                "page_id": row["page_id"],
                "title": row["title"],
                "path": row["path"],
                "snippet": _snippet(str(row[snippet_field] or ""), normalized_query),
                "matched_fields": matched,
            })
        return {
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "snapshot_id": snapshot["snapshot_id"],
            "query": display_query,
            "total": total,
            "limit": limit,
            "offset": offset,
            "results": results,
        }
    except sqlite3.Error as error:
        raise SearchError("搜索索引查询失败") from error
    finally:
        connection.close()
