from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import KnowledgeBase
from .paths import is_mount_point

INDEX_VERSION = 5
MAX_QUERY_LENGTH = 200
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
_SNIPPET_LENGTH = 180
_INDEX_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_FIELDS = ("title", "claim", "evidence", "body")


class SearchError(ValueError):
    def __init__(self, message: str, code: str = "search_index_unavailable"):
        super().__init__(message)
        self.code = code


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _validate_query(query: str) -> tuple[str, str]:
    display_query = query.strip()
    if not display_query or len(display_query) > MAX_QUERY_LENGTH:
        raise SearchError("查询必须包含 1～200 个字符", "invalid_query")
    if any(ord(char) < 32 for char in display_query):
        raise SearchError("查询不能包含控制字符", "invalid_query")
    normalized = normalize_text(display_query)
    if not normalized:
        raise SearchError("查询内容为空", "invalid_query")
    return display_query, normalized


def _validate_filter(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 128 or any(ord(char) < 32 for char in normalized):
        raise SearchError(f"{label} 筛选值无效", "invalid_query")
    return normalized


def _ensure_index_directory(workspace_root: Path, knowledge_base_id: str) -> tuple[Path, Path]:
    if not _INDEX_ID_RE.fullmatch(knowledge_base_id):
        raise SearchError("Knowledge Base ID 无效", "search_index_unavailable")

    root = workspace_root.resolve()
    current = root
    for part in ("runtime", "search-index"):
        current = current / part
        if current.is_symlink():
            raise SearchError("搜索索引目录不允许经过符号链接")
        try:
            current.mkdir(exist_ok=True)
            resolved = current.resolve(strict=True)
        except OSError as error:
            raise SearchError("无法创建搜索索引目录") from error
        if not resolved.is_relative_to(root) or not resolved.is_dir() or is_mount_point(current):
            raise SearchError("搜索索引目录超出授权 Workspace 或经过挂载点")

    database_path = current / f"{knowledge_base_id}.sqlite3"
    if database_path.is_symlink():
        raise SearchError("搜索索引文件不允许是符号链接")
    return current, database_path


def _remove_derived_database(database_path: Path) -> None:
    for path in (
        database_path,
        database_path.with_name(database_path.name + "-wal"),
        database_path.with_name(database_path.name + "-shm"),
    ):
        if path.is_symlink():
            raise SearchError("搜索索引文件不允许是符号链接")
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            raise SearchError("无法重建损坏的搜索索引") from error


def _supports_fts5_trigram(connection: sqlite3.Connection) -> bool:
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE temp.__fts5_trigram_probe "
            "USING fts5(value, tokenize='trigram')"
        )
        connection.execute("DROP TABLE temp.__fts5_trigram_probe")
        return True
    except sqlite3.Error:
        try:
            connection.execute("DROP TABLE IF EXISTS temp.__fts5_trigram_probe")
        except sqlite3.Error:
            pass
        return False


def _is_recoverable_database_error(error: sqlite3.Error) -> bool:
    message = str(error).lower()
    return any(
        marker in message
        for marker in (
            "malformed",
            "not a database",
            "no such module: fts5",
            "no such tokenizer: trigram",
            "no such table: page_fts",
            "no such table: search_documents",
            "no such table: page_sources",
            "no such column:",
            "file is encrypted",
        )
    )


def _text_values(values: list[Any]) -> str:
    return "\n".join(value.strip() for value in values if isinstance(value, str) and value.strip())


def _page_fields(page: dict[str, Any]) -> dict[str, str]:
    knowledge = page.get("knowledge")
    claims = knowledge.get("claims", []) if isinstance(knowledge, dict) else []
    evidence = knowledge.get("evidence", []) if isinstance(knowledge, dict) else []

    claim_values: list[Any] = []
    for claim in claims if isinstance(claims, list) else []:
        if not isinstance(claim, dict):
            continue
        claim_values.extend([
            claim.get("claim_id"),
            claim.get("statement"),
            claim.get("scope_type"),
            claim.get("scope_id"),
            claim.get("reasoning"),
            claim.get("limitations"),
        ])
        assumptions = claim.get("assumptions")
        if isinstance(assumptions, list):
            claim_values.extend(assumptions)

    evidence_values: list[Any] = []
    for record in evidence if isinstance(evidence, list) else []:
        if not isinstance(record, dict):
            continue
        evidence_values.extend([
            record.get("evidence_id"),
            record.get("source_id"),
            record.get("source_name"),
            record.get("evidence_type"),
            record.get("excerpt"),
        ])

    return {
        "title": str(page.get("title") or ""),
        "claim": _text_values(claim_values),
        "evidence": _text_values(evidence_values),
        "body": str(page.get("markdown") or ""),
    }


def _build_index_once(
    database_path: Path,
    knowledge_base: KnowledgeBase,
    snapshot: dict[str, Any],
) -> tuple[sqlite3.Connection, str]:
    connection = sqlite3.connect(database_path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 15000")
    try:
        fts_available = _supports_fts5_trigram(connection)
        index_mode = "fts5_trigram" if fts_available else "substring"
        pages = snapshot.get("page_details")
        if not isinstance(pages, dict):
            raise SearchError("Reader 未提供已验证的 Snapshot 页面数据")

        expected = {
            "index_version": str(INDEX_VERSION),
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "snapshot_id": str(snapshot["snapshot_id"]),
            "index_mode": index_mode,
            "document_count": str(len(pages)),
        }

        if snapshot.get("knowledge_base_id") != knowledge_base.knowledge_base_id:
            raise SearchError("Reader Snapshot Knowledge Base ID 不匹配")
        def index_is_current() -> bool:
            table_names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            required_tables = {"index_meta", "search_documents", "page_sources"}
            if fts_available:
                required_tables.add("page_fts")
            if not required_tables.issubset(table_names):
                return False
            document_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(search_documents)")
            }
            if not {"claim", "evidence", "claim_norm", "evidence_norm"}.issubset(document_columns):
                return False
            if fts_available:
                fts_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(page_fts)")
                }
                if not {"claim", "evidence"}.issubset(fts_columns):
                    return False
            existing = dict(connection.execute("SELECT key, value FROM index_meta").fetchall())
            document_count = connection.execute(
                "SELECT COUNT(*) FROM search_documents"
            ).fetchone()[0]
            return (
                all(existing.get(key) == value for key, value in expected.items())
                and document_count == len(pages)
            )

        # Pin a read snapshot for the whole search. The common path stays
        # read-only; stale indexes upgrade to a write transaction for rebuild.
        connection.execute("BEGIN")
        if index_is_current():
            return connection, index_mode

        connection.rollback()
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS index_meta "
            "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS search_documents (
                page_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                claim TEXT NOT NULL,
                evidence TEXT NOT NULL,
                body TEXT NOT NULL,
                page_type TEXT NOT NULL,
                path TEXT NOT NULL,
                content_status TEXT NOT NULL,
                change_id TEXT NOT NULL,
                title_norm TEXT NOT NULL,
                claim_norm TEXT NOT NULL,
                evidence_norm TEXT NOT NULL,
                body_norm TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS page_sources (
                page_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                revision_id TEXT NOT NULL,
                PRIMARY KEY (page_id, source_id, revision_id)
            )
            """
        )
        # Another request may have rebuilt the index while this request waited.
        if index_is_current():
            connection.commit()
            connection.execute("BEGIN")
            connection.execute("SELECT key FROM index_meta LIMIT 1").fetchall()
            return connection, index_mode

        connection.execute("DROP TABLE IF EXISTS page_fts")
        connection.execute("DROP TABLE IF EXISTS search_documents")
        connection.execute(
            """
            CREATE TABLE search_documents (
                page_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                claim TEXT NOT NULL,
                evidence TEXT NOT NULL,
                body TEXT NOT NULL,
                page_type TEXT NOT NULL,
                path TEXT NOT NULL,
                content_status TEXT NOT NULL,
                change_id TEXT NOT NULL,
                title_norm TEXT NOT NULL,
                claim_norm TEXT NOT NULL,
                evidence_norm TEXT NOT NULL,
                body_norm TEXT NOT NULL
            )
            """
        )
        if fts_available:
            connection.execute(
                """
                CREATE VIRTUAL TABLE page_fts USING fts5(
                    page_id UNINDEXED,
                    title,
                    claim,
                    evidence,
                    body,
                    tokenize='trigram'
                )
                """
            )
        connection.execute("DELETE FROM search_documents")
        connection.execute("DELETE FROM page_sources")
        connection.execute("DELETE FROM index_meta")

        documents: list[tuple[Any, ...]] = []
        sources: list[tuple[str, str, str]] = []
        fts_rows: list[tuple[str, str, str, str, str]] = []
        for page_id, page in sorted(pages.items()):
            if not isinstance(page, dict) or page.get("page_id") != page_id:
                raise SearchError("Reader Snapshot 页面数据无效")
            fields = _page_fields(page)
            normalized = {key: normalize_text(value) for key, value in fields.items()}
            page_type = str(page.get("page_type") or "")
            content_status = str(page.get("content_status") or "")
            if content_status not in {"accepted", "stale", "unreviewed"}:
                raise SearchError("Reader Snapshot 包含不支持的页面状态")
            documents.append(
                (
                    page_id,
                    fields["title"],
                    fields["claim"],
                    fields["evidence"],
                    fields["body"],
                    page_type,
                    str(page.get("path") or ""),
                    content_status,
                    str(page.get("change_id") or ""),
                    normalized["title"],
                    normalized["claim"],
                    normalized["evidence"],
                    normalized["body"],
                )
            )
            fts_rows.append(
                (
                    page_id,
                    normalized["title"],
                    normalized["claim"],
                    normalized["evidence"],
                    normalized["body"],
                )
            )
            for revision in page.get("source_revisions", []):
                if not isinstance(revision, dict):
                    continue
                source_id = revision.get("source_id")
                revision_id = revision.get("revision_id")
                if isinstance(source_id, str) and isinstance(revision_id, str):
                    sources.append((page_id, source_id, revision_id))

        connection.executemany(
            """
            INSERT INTO search_documents (
                page_id, title, claim, evidence, body, page_type, path,
                content_status, change_id, title_norm, claim_norm, evidence_norm, body_norm
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            documents,
        )
        connection.executemany(
            "INSERT INTO page_sources (page_id, source_id, revision_id) VALUES (?, ?, ?)",
            sources,
        )
        if fts_available:
            connection.executemany(
                "INSERT INTO page_fts (page_id, title, claim, evidence, body) VALUES (?, ?, ?, ?, ?)",
                fts_rows,
            )

        metadata = {
            **expected,
            "built_at": datetime.now(timezone.utc).isoformat(),
        }
        connection.executemany(
            "INSERT INTO index_meta (key, value) VALUES (?, ?)",
            sorted(metadata.items()),
        )
        connection.commit()
        connection.execute("BEGIN")
        connection.execute("SELECT key FROM index_meta LIMIT 1").fetchall()
        return connection, index_mode
    except SearchError:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        raise
    except sqlite3.Error as error:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        if _is_recoverable_database_error(error):
            raise SearchError("搜索索引损坏，需要重建", "search_index_corrupt") from error
        raise SearchError("无法读取或更新搜索索引") from error
    except (KeyError, TypeError, ValueError) as error:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
        raise SearchError("Reader Snapshot 元数据不完整") from error


def _ensure_index(
    workspace_root: Path,
    knowledge_base: KnowledgeBase,
    snapshot: dict[str, Any],
) -> tuple[sqlite3.Connection, str]:
    _, database_path = _ensure_index_directory(workspace_root, knowledge_base.knowledge_base_id)
    try:
        return _build_index_once(database_path, knowledge_base, snapshot)
    except SearchError as error:
        if error.code != "search_index_corrupt":
            raise
        _remove_derived_database(database_path)
        try:
            return _build_index_once(database_path, knowledge_base, snapshot)
        except SearchError as retry_error:
            raise SearchError("无法重建搜索索引") from retry_error


def _filter_clauses(
    *,
    page_type: str | None,
    content_status: str | None,
    source_id: str | None,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if page_type is not None:
        clauses.append("d.page_type = ?")
        params.append(page_type)
    if content_status is not None:
        clauses.append("d.content_status = ?")
        params.append(content_status)
    if source_id is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM page_sources ps "
            "WHERE ps.page_id = d.page_id AND ps.source_id = ?)"
        )
        params.append(source_id)
    return clauses, params


def _matched_fields(row: sqlite3.Row, query: str) -> list[str]:
    return [
        field
        for field in _FIELDS
        if query in str(row[f"{field}_norm"])
    ]


def _make_text_snippet(raw: str, query: str) -> str:
    text = " ".join(raw.split())
    if len(text) <= _SNIPPET_LENGTH:
        return text
    normalized = normalize_text(text)
    position = normalized.find(query)
    start = max(0, position - 60) if position >= 0 else 0
    end = min(len(text), start + _SNIPPET_LENGTH)
    snippet = text[start:end].strip()
    prefix = "…" if start else ""
    suffix = "…" if end < len(text) else ""
    return (prefix + snippet + suffix)[:_SNIPPET_LENGTH]


def _knowledge_matches(page: dict[str, Any], query: str) -> dict[str, list[dict[str, Any]]]:
    knowledge = page.get("knowledge")
    if not isinstance(knowledge, dict):
        return {"claims": [], "evidence": []}

    claim_matches: list[dict[str, Any]] = []
    claims = knowledge.get("claims", [])
    for claim in claims if isinstance(claims, list) else []:
        if not isinstance(claim, dict):
            continue
        fields: list[tuple[str, str]] = []
        for key in ("claim_id", "statement", "scope_type", "scope_id", "reasoning", "limitations"):
            value = claim.get(key)
            if isinstance(value, str) and value.strip():
                fields.append((key, value))
        assumptions = claim.get("assumptions")
        if isinstance(assumptions, list):
            fields.extend(
                ("assumptions", value)
                for value in assumptions
                if isinstance(value, str) and value.strip()
            )
        matched = [(name, value) for name, value in fields if query in normalize_text(value)]
        if matched:
            claim_matches.append({
                "claim_id": str(claim.get("claim_id") or ""),
                "statement": str(claim.get("statement") or ""),
                "status": str(claim.get("status") or ""),
                "evidence_integrity": str(claim.get("evidence_integrity") or "complete"),
                "matched_fields": list(dict.fromkeys(name for name, _ in matched)),
                "matched_text": _make_text_snippet(matched[0][1], query),
            })
        if len(claim_matches) >= 5:
            break

    evidence_matches: list[dict[str, Any]] = []
    evidence = knowledge.get("evidence", [])
    for record in evidence if isinstance(evidence, list) else []:
        if not isinstance(record, dict):
            continue
        fields = []
        for key in ("evidence_id", "source_id", "source_name", "evidence_type", "excerpt"):
            value = record.get(key)
            if isinstance(value, str) and value.strip():
                fields.append((key, value))
        matched = [(name, value) for name, value in fields if query in normalize_text(value)]
        if matched:
            evidence_matches.append({
                "evidence_id": str(record.get("evidence_id") or ""),
                "source_id": str(record.get("source_id") or ""),
                "source_name": str(record.get("source_name") or ""),
                "evidence_type": str(record.get("evidence_type") or ""),
                "status": str(record.get("status") or ""),
                "revision_status": str(record.get("revision_status") or ""),
                "matched_fields": list(dict.fromkeys(name for name, _ in matched)),
                "matched_text": _make_text_snippet(matched[0][1], query),
            })
        if len(evidence_matches) >= 5:
            break
    return {"claims": claim_matches, "evidence": evidence_matches}


def _make_snippet(
    row: sqlite3.Row,
    matched_fields: list[str],
    query: str,
    knowledge_matches: dict[str, list[dict[str, Any]]],
) -> str:
    if not matched_fields:
        return ""
    if matched_fields[0] == "claim" and knowledge_matches["claims"]:
        return knowledge_matches["claims"][0]["matched_text"]
    if matched_fields[0] == "evidence" and knowledge_matches["evidence"]:
        return knowledge_matches["evidence"][0]["matched_text"]
    return _make_text_snippet(str(row[matched_fields[0]] or ""), query)


def _source_ids(connection: sqlite3.Connection, page_ids: list[str]) -> dict[str, list[str]]:
    if not page_ids:
        return {}
    placeholders = ",".join("?" for _ in page_ids)
    rows = connection.execute(
        f"SELECT DISTINCT page_id, source_id FROM page_sources "
        f"WHERE page_id IN ({placeholders}) ORDER BY page_id, source_id",
        page_ids,
    ).fetchall()
    result: dict[str, list[str]] = {}
    for row in rows:
        result.setdefault(row["page_id"], []).append(row["source_id"])
    return result


def _format_results(
    connection: sqlite3.Connection,
    rows: list[sqlite3.Row],
    query: str,
    page_details: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    page_ids = [row["page_id"] for row in rows]
    sources = _source_ids(connection, page_ids)
    results = []
    for row in rows:
        matched = _matched_fields(row, query)
        page = page_details.get(row["page_id"], {})
        knowledge_matches = _knowledge_matches(page, query)
        results.append(
            {
                "page_id": row["page_id"],
                "title": row["title"],
                "page_type": row["page_type"],
                "path": row["path"],
                "content_status": row["content_status"],
                "change_id": row["change_id"],
                "snippet": _make_snippet(row, matched, query, knowledge_matches),
                "matched_fields": matched,
                "knowledge_matches": knowledge_matches,
                "source_ids": sources.get(row["page_id"], []),
            }
        )
    return results


def _search_fts(
    connection: sqlite3.Connection,
    query: str,
    *,
    page_type: str | None,
    content_status: str | None,
    source_id: str | None,
    limit: int,
    offset: int,
) -> tuple[int, list[sqlite3.Row]]:
    clauses, filter_params = _filter_clauses(
        page_type=page_type,
        content_status=content_status,
        source_id=source_id,
    )
    where = "page_fts MATCH ?"
    if clauses:
        where += " AND " + " AND ".join(clauses)
    # Quote the entire input as one FTS phrase; user input is never FTS syntax.
    fts_query = '"' + query.replace('"', '""') + '"'
    total = connection.execute(
        f"""
        SELECT COUNT(*)
        FROM page_fts
        JOIN search_documents d ON d.page_id = page_fts.page_id
        WHERE {where}
        """,
        [fts_query, *filter_params],
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT d.*,
               bm25(page_fts, 0.0, 12.0, 8.0, 5.0, 2.0) AS rank
        FROM page_fts
        JOIN search_documents d ON d.page_id = page_fts.page_id
        WHERE {where}
        ORDER BY
            CASE
                WHEN instr(d.title_norm, ?) > 0 THEN 0
                WHEN instr(d.claim_norm, ?) > 0 THEN 1
                WHEN instr(d.evidence_norm, ?) > 0 THEN 2
                ELSE 3
            END ASC,
            rank ASC,
            d.page_id ASC
        LIMIT ? OFFSET ?
        """,
        [fts_query, *filter_params, query, query, query, limit, offset],
    ).fetchall()
    return int(total), rows


def _search_substring(
    connection: sqlite3.Connection,
    query: str,
    *,
    page_type: str | None,
    content_status: str | None,
    source_id: str | None,
    limit: int,
    offset: int,
) -> tuple[int, list[sqlite3.Row]]:
    clauses, params = _filter_clauses(
        page_type=page_type,
        content_status=content_status,
        source_id=source_id,
    )
    matches = " OR ".join(f"instr(d.{field}_norm, ?) > 0" for field in _FIELDS)
    where = f"({matches})"
    if clauses:
        where += " AND " + " AND ".join(clauses)
    rows = connection.execute(
        f"SELECT d.* FROM search_documents d WHERE {where}",
        [query] * len(_FIELDS) + params,
    ).fetchall()

    def rank(row: sqlite3.Row) -> tuple[int, int, str]:
        for priority, field in enumerate(_FIELDS):
            position = str(row[f"{field}_norm"]).find(query)
            if position >= 0:
                return priority, position, row["page_id"]
        return len(_FIELDS), 0, row["page_id"]

    rows.sort(key=rank)
    total = len(rows)
    return total, rows[offset:offset + limit]


def _execute_search(
    connection: sqlite3.Connection,
    index_mode: str,
    normalized_query: str,
    *,
    page_type: str | None,
    content_status: str | None,
    source_id: str | None,
    limit: int,
    offset: int,
) -> tuple[int, list[sqlite3.Row]]:
    if index_mode == "fts5_trigram" and len(normalized_query) >= 3:
        return _search_fts(
            connection,
            normalized_query,
            page_type=page_type,
            content_status=content_status,
            source_id=source_id,
            limit=limit,
            offset=offset,
        )
    return _search_substring(
        connection,
        normalized_query,
        page_type=page_type,
        content_status=content_status,
        source_id=source_id,
        limit=limit,
        offset=offset,
    )


def search_snapshot(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    snapshot: dict[str, Any],
    *,
    query: str,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    page_type: str | None = None,
    content_status: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    display_query, normalized_query = _validate_query(query)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise SearchError("limit 必须在 1～100 之间", "invalid_query")
    if type(offset) is not int or offset < 0:
        raise SearchError("offset 必须是非负整数", "invalid_query")
    page_type = _validate_filter(page_type, "page_type")
    source_id = _validate_filter(source_id, "source_id")
    if content_status not in (None, "accepted", "stale", "unreviewed"):
        raise SearchError("content_status 仅支持 accepted / stale / unreviewed", "invalid_query")

    connection, index_mode = _ensure_index(workspace_root, knowledge_base, snapshot)
    try:
        try:
            total, rows = _execute_search(
                connection,
                index_mode,
                normalized_query,
                page_type=page_type,
                content_status=content_status,
                source_id=source_id,
                limit=limit,
                offset=offset,
            )
        except sqlite3.Error as error:
            if not _is_recoverable_database_error(error):
                raise SearchError("搜索索引查询失败") from error
            connection.close()
            _, database_path = _ensure_index_directory(
                workspace_root, knowledge_base.knowledge_base_id
            )
            _remove_derived_database(database_path)
            connection, index_mode = _ensure_index(workspace_root, knowledge_base, snapshot)
            try:
                total, rows = _execute_search(
                    connection,
                    index_mode,
                    normalized_query,
                    page_type=page_type,
                    content_status=content_status,
                    source_id=source_id,
                    limit=limit,
                    offset=offset,
                )
            except sqlite3.Error as retry_error:
                raise SearchError("重建后仍无法查询搜索索引") from retry_error
        return {
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "snapshot_id": snapshot["snapshot_id"],
            "query": display_query,
            "total": total,
            "limit": limit,
            "offset": offset,
            "results": _format_results(connection, rows, normalized_query, snapshot["page_details"]),
        }
    finally:
        connection.close()
