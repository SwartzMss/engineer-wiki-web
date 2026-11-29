from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Literal

from .run_models import RunCreateRequest

_RUN_OUTCOMES = {"PASS", "PARTIAL", "BLOCKED", "FAIL"}
_WORKER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_STAGE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class RunStoreError(RuntimeError):
    pass


class RunNotFound(RunStoreError):
    pass


class IdempotencyConflict(RunStoreError):
    pass


class RunStateConflict(RunStoreError):
    def __init__(self, message: str, code: str = "RUN_STATE_CONFLICT") -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime | None = None) -> str:
    current = value or _now()
    return current.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _workspace_store_path(workspace_root: Path) -> Path:
    try:
        root = workspace_root.resolve(strict=True)
        if not root.is_dir():
            raise RunStoreError("授权工作区根目录不是目录")

        current = root
        for part in ("runtime", "state"):
            candidate = current / part
            if candidate.exists() or candidate.is_symlink():
                resolved = candidate.resolve(strict=True)
            else:
                candidate.mkdir()
                resolved = candidate.resolve(strict=True)
            if not resolved.is_dir():
                raise RunStoreError(f"Run Store 目录不是普通目录：{part}")
            if not resolved.is_relative_to(root):
                raise RunStoreError("Run Store 路径超出授权工作区")
            ancestor = resolved
            while ancestor != root:
                if ancestor.is_mount():
                    raise RunStoreError("Run Store 路径经过工作区内部挂载点")
                ancestor = ancestor.parent
            current = resolved

        database = current / "runs.sqlite3"
        if database.is_symlink():
            raise RunStoreError("Run Store 数据库不能是符号链接")
        if database.exists() and not database.is_file():
            raise RunStoreError("Run Store 数据库路径不是普通文件")
        return database
    except RunStoreError:
        raise
    except OSError as error:
        raise RunStoreError("无法准备授权工作区内的 Run Store 目录") from error


class RunStore:
    """Persistent SQLite control plane for queued and executing Runs."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            if self.database_path.is_symlink():
                raise RunStoreError("Run Store 数据库不能是符号链接")
            if self.database_path.exists() and not self.database_path.is_file():
                raise RunStoreError("Run Store 数据库路径不是普通文件")
            self._initialize()
            os.chmod(self.database_path, 0o600)
        except RunStoreError:
            raise
        except (OSError, sqlite3.Error) as error:
            raise RunStoreError("无法初始化 Run Store；请检查数据库文件和目录权限") from error

    @classmethod
    def for_workspace(cls, workspace_root: Path) -> "RunStore":
        return cls(_workspace_store_path(workspace_root))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=5.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, 1, 2}:
                raise RunStoreError(
                    f"Run Store schema 版本不受支持：{version}；当前支持版本为 2"
                )

            if version in {1, 2}:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                if not {"runs", "run_events"}.issubset(tables):
                    raise RunStoreError("Run Store 数据库结构不完整")

            if version == 2:
                columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(runs)").fetchall()
                }
                required = {
                    "execution_context_json",
                    "workspace_status",
                    "workspace_relative_path",
                    "workspace_manifest_sha256",
                    "workspace_error",
                    "workspace_created_at",
                    "workspace_cleaned_at",
                    "workspace_cleanup_owner",
                    "workspace_cleanup_expires_at",
                }
                if not required.issubset(columns):
                    raise RunStoreError("Run Store schema version 2 数据库结构不完整")
                return

            if version == 1:
                connection.executescript(
                    """
                    BEGIN IMMEDIATE;
                    ALTER TABLE runs ADD COLUMN execution_context_json TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_status TEXT NOT NULL
                        DEFAULT 'not_created'
                        CHECK (workspace_status IN (
                            'not_created', 'preparing', 'ready', 'failed',
                            'cleanup_pending', 'cleaning', 'cleaned'
                        ));
                    ALTER TABLE runs ADD COLUMN workspace_relative_path TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_manifest_sha256 TEXT
                        CHECK (
                            workspace_manifest_sha256 IS NULL
                            OR (
                                length(workspace_manifest_sha256) = 64
                                AND workspace_manifest_sha256 NOT GLOB '*[^0-9a-f]*'
                            )
                        );
                    ALTER TABLE runs ADD COLUMN workspace_error TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_created_at TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_cleaned_at TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_cleanup_owner TEXT;
                    ALTER TABLE runs ADD COLUMN workspace_cleanup_expires_at TEXT;
                    CREATE INDEX IF NOT EXISTS idx_runs_workspace_cleanup
                        ON runs (workspace_status, execution_status, updated_at);
                    PRAGMA user_version = 2;
                    COMMIT;
                    """
                )
                return

            connection.executescript(
                """
                BEGIN IMMEDIATE;

                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    knowledge_base_id TEXT NOT NULL,
                    operation TEXT NOT NULL CHECK (
                        operation IN ('init', 'query', 'ingest', 'update', 'lint')
                    ),
                    idempotency_key TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    config_snapshot_json TEXT NOT NULL,
                    execution_context_json TEXT,
                    workspace_status TEXT NOT NULL DEFAULT 'not_created' CHECK (
                        workspace_status IN (
                            'not_created', 'preparing', 'ready', 'failed',
                            'cleanup_pending', 'cleaning', 'cleaned'
                        )
                    ),
                    workspace_relative_path TEXT,
                    workspace_manifest_sha256 TEXT CHECK (
                        workspace_manifest_sha256 IS NULL
                        OR (
                            length(workspace_manifest_sha256) = 64
                            AND workspace_manifest_sha256 NOT GLOB '*[^0-9a-f]*'
                        )
                    ),
                    workspace_error TEXT,
                    workspace_created_at TEXT,
                    workspace_cleaned_at TEXT,
                    workspace_cleanup_owner TEXT,
                    workspace_cleanup_expires_at TEXT,
                    execution_status TEXT NOT NULL CHECK (
                        execution_status IN (
                            'queued', 'starting', 'running', 'cancel_requested',
                            'completed', 'failed', 'cancelled', 'interrupted'
                        )
                    ),
                    stage TEXT NOT NULL,
                    outcome TEXT CHECK (
                        outcome IS NULL OR outcome IN ('PASS', 'PARTIAL', 'BLOCKED', 'FAIL')
                    ),
                    change_id TEXT,
                    change_status TEXT,
                    review_execution_status TEXT CHECK (
                        review_execution_status IS NULL OR review_execution_status IN (
                            'NOT_RUN', 'RUNNING', 'COMPLETED', 'INVALID'
                        )
                    ),
                    review_decision TEXT CHECK (
                        review_decision IS NULL OR review_decision IN ('PASS', 'REVISE', 'REJECT')
                    ),
                    human_decision_ref TEXT,
                    publication_ref TEXT,
                    cancel_requested_at TEXT,
                    lease_owner TEXT,
                    lease_expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    UNIQUE (knowledge_base_id, idempotency_key)
                );

                CREATE INDEX IF NOT EXISTS idx_runs_status_created
                    ON runs (execution_status, created_at);
                CREATE INDEX IF NOT EXISTS idx_runs_workspace_cleanup
                    ON runs (workspace_status, execution_status, updated_at);

                CREATE TABLE IF NOT EXISTS run_events (
                    event_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    cursor INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (run_id, cursor)
                );

                CREATE INDEX IF NOT EXISTS idx_run_events_run_cursor
                    ON run_events (run_id, cursor);

                PRAGMA user_version = 2;
                COMMIT;
                """
            )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        *,
        run_id: str,
        event_type: str,
        stage: str,
        message: str,
        level: Literal["info", "warning", "error"] = "info",
        created_at: str | None = None,
    ) -> None:
        cursor = int(
            connection.execute(
                "SELECT COALESCE(MAX(cursor), 0) + 1 FROM run_events WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
        )
        connection.execute(
            """
            INSERT INTO run_events (
                event_id, run_id, cursor, event_type, stage, level, message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"evt_{uuid.uuid4().hex}",
                run_id,
                cursor,
                event_type,
                stage,
                level,
                message[:500],
                created_at or _timestamp(),
            ),
        )

    @staticmethod
    def _get_row(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFound("Run 不存在")
        return row

    @staticmethod
    def _public_run(row: sqlite3.Row) -> dict:
        request = json.loads(row["request_json"])
        change = None
        if row["change_id"] is not None:
            change = {
                "change_id": row["change_id"],
                "status": row["change_status"],
            }
        return {
            "run_id": row["run_id"],
            "knowledge_base_id": row["knowledge_base_id"],
            "operation": row["operation"],
            "request": request,
            "execution_status": row["execution_status"],
            "stage": row["stage"],
            "outcome": row["outcome"],
            "change": change,
            "review": {
                "execution_status": row["review_execution_status"],
                "decision": row["review_decision"],
            },
            "human_decision_ref": row["human_decision_ref"],
            "publication_ref": row["publication_ref"],
            "workspace": {
                "status": row["workspace_status"],
                "relative_path": row["workspace_relative_path"],
                "manifest_sha256": row["workspace_manifest_sha256"],
                "created_at": row["workspace_created_at"],
                "cleaned_at": row["workspace_cleaned_at"],
                "error": row["workspace_error"],
            },
            "cancel_requested_at": row["cancel_requested_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
        }
    
    def find_idempotent_run(self, request: RunCreateRequest) -> dict | None:
        request_payload = {
            "contract_version": request.contract_version,
            "knowledge_base_id": request.knowledge_base_id,
            "operation": request.operation,
            "input": request.input.model_dump(mode="json", exclude_none=True),
        }
        request_json = json.dumps(
            request_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        request_digest = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
        with self._connection() as connection:
            existing = connection.execute(
                """
                SELECT * FROM runs
                WHERE knowledge_base_id = ? AND idempotency_key = ?
                """,
                (request.knowledge_base_id, request.idempotency_key),
            ).fetchone()
        if existing is None:
            return None
        if existing["request_digest"] != request_digest:
            raise IdempotencyConflict("相同 idempotency_key 已用于不同请求内容")
        return self._public_run(existing)


    def get_execution_context(self, run_id: str, worker_id: str) -> dict:
        with self._connection() as connection:
            row = self._get_row(connection, run_id)
            self._require_worker_lease(
                connection, run_id, worker_id,
                {"starting", "running", "cancel_requested"},
            )
            return {
                "run": self._public_run(row),
                "request": json.loads(row["request_json"]),
                "config_snapshot": json.loads(row["config_snapshot_json"]),
                "execution_context": (
                    json.loads(row["execution_context_json"])
                    if row["execution_context_json"] is not None else None
                ),
            }

    def begin_workspace_preparation(
        self,
        run_id: str,
        worker_id: str,
        *,
        execution_context: dict,
        relative_path: str,
    ) -> dict:
        expected_path = f"runtime/workspaces/{run_id}"
        if relative_path != expected_path:
            raise ValueError("Workspace 相对路径必须由 Run ID 确定")
        if (
            not isinstance(execution_context, dict)
            or execution_context.get("plan_version") != 1
            or not re.fullmatch(r"[0-9a-f]{40}", str(execution_context.get("skill_commit_sha", "")))
            or not re.fullmatch(r"[0-9a-f]{40}", str(execution_context.get("wiki_base_commit", "")))
            or not isinstance(execution_context.get("source_revisions"), dict)
            or any(
                not isinstance(binding_id, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", binding_id)
                or not isinstance(commit, str)
                or not re.fullmatch(r"[0-9a-f]{40}", commit)
                for binding_id, commit in execution_context.get("source_revisions", {}).items()
            )
            or (
                execution_context.get("registry_base_commit") is not None
                and not re.fullmatch(
                    r"[0-9a-f]{40}",
                    str(execution_context.get("registry_base_commit")),
                )
            )
        ):
            raise ValueError("Execution Context 格式或固定 Revision 无效")
        encoded = json.dumps(
            execution_context, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(
                connection, run_id, worker_id, {"starting"}
            )
            existing = row["execution_context_json"]
            if existing is not None:
                if json.loads(existing) != execution_context:
                    raise RunStateConflict(
                        "Run 已固定不同的 Execution Context，拒绝重新解析 Revision。",
                        code="EXECUTION_CONTEXT_CONFLICT",
                    )
                if row["workspace_status"] in {"preparing", "ready"}:
                    return self._public_run(row)
                raise RunStateConflict(
                    "Run Workspace 当前状态不允许重新准备。",
                    code="WORKSPACE_STATE_CONFLICT",
                )
            if row["workspace_status"] != "not_created":
                raise RunStateConflict(
                    "Run Workspace 已进入其他状态，拒绝重复准备。",
                    code="WORKSPACE_STATE_CONFLICT",
                )
            connection.execute(
                """
                UPDATE runs
                SET execution_context_json = ?, workspace_status = 'preparing',
                    workspace_relative_path = ?, workspace_created_at = ?,
                    stage = 'preparing_workspace', workspace_error = NULL,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (encoded, relative_path, now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="workspace.preparing",
                stage="preparing_workspace",
                message="已固定本次 Run 的 Source、Wiki、Skill 和 Registry Revision，正在准备隔离工作区。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def mark_workspace_ready(
        self,
        run_id: str,
        worker_id: str,
        *,
        relative_path: str,
        manifest_sha256: str,
    ) -> dict:
        if relative_path != f"runtime/workspaces/{run_id}":
            raise ValueError("Workspace 相对路径必须由 Run ID 确定")
        if not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
            raise ValueError("Workspace manifest SHA-256 格式无效")
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(
                connection, run_id, worker_id, {"starting"}
            )
            if row["workspace_status"] == "ready":
                if (
                    row["workspace_relative_path"] == relative_path
                    and row["workspace_manifest_sha256"] == manifest_sha256
                ):
                    return self._public_run(row)
                raise RunStateConflict(
                    "Workspace 已就绪但引用不一致，拒绝覆盖。",
                    code="WORKSPACE_REFERENCE_CONFLICT",
                )
            if row["workspace_status"] != "preparing":
                raise RunStateConflict(
                    "Workspace 尚未进入准备状态。",
                    code="WORKSPACE_STATE_CONFLICT",
                )
            connection.execute(
                """
                UPDATE runs
                SET workspace_status = 'ready', workspace_relative_path = ?,
                    workspace_manifest_sha256 = ?, stage = 'workspace_ready',
                    workspace_error = NULL, updated_at = ?
                WHERE run_id = ?
                """,
                (relative_path, manifest_sha256, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="workspace.ready",
                stage="workspace_ready",
                message="隔离工作区已创建并完成固定版本校验。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def mark_workspace_failed(
        self, run_id: str, worker_id: str, *, message: str
    ) -> dict:
        if not message.strip() or len(message) > 500:
            raise ValueError("message 必须为 1 到 500 个字符")
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(
                connection, run_id, worker_id, {"starting"}
            )
            if row["workspace_status"] not in {"preparing", "failed"}:
                raise RunStateConflict(
                    "当前 Workspace 状态不能标记为准备失败。",
                    code="WORKSPACE_STATE_CONFLICT",
                )
            connection.execute(
                """
                UPDATE runs
                SET workspace_status = 'failed', workspace_error = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (message, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="workspace.failed",
                stage="workspace_failed",
                message=message,
                level="error",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def claim_interrupted_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 30,
    ) -> dict:
        if not _WORKER_ID_RE.fullmatch(worker_id):
            raise ValueError("worker_id 格式无效")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            if (
                row["execution_status"] != "interrupted"
                or row["workspace_status"] != "ready"
                or row["workspace_manifest_sha256"] is None
                or row["execution_context_json"] is None
            ):
                raise RunStateConflict(
                    "只有具有完整、已登记 Workspace 的中断 Run 才能恢复。",
                    code="RUN_NOT_RECOVERABLE",
                )
            connection.execute(
                """
                UPDATE runs
                SET execution_status = 'starting', stage = 'recovery_check',
                    outcome = NULL, completed_at = NULL,
                    lease_owner = ?, lease_expires_at = ?, updated_at = ?
                WHERE run_id = ? AND execution_status = 'interrupted'
                """,
                (worker_id, expires, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.recovery_claimed",
                stage="recovery_check",
                message="Runner 正在验证中断前的 Workspace 和固定 Revision。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    @staticmethod
    def _require_cleanup_lease(
        row: sqlite3.Row,
        cleanup_owner: str,
    ) -> None:
        expires = row["workspace_cleanup_expires_at"]
        if (
            row["workspace_status"] != "cleaning"
            or row["workspace_cleanup_owner"] != cleanup_owner
            or expires is None
            or expires <= _timestamp()
        ):
            raise RunStateConflict(
                "Workspace 清理租约已失效。",
                code="WORKSPACE_CLEANUP_LEASE_LOST",
            )

    def claim_next_workspace_cleanup(
        self,
        cleanup_owner: str,
        *,
        lease_seconds: int = 300,
    ) -> dict | None:
        if not _WORKER_ID_RE.fullmatch(cleanup_owner):
            raise ValueError("cleanup_owner 格式无效")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT * FROM runs
                WHERE execution_status IN ('completed', 'failed', 'cancelled')
                  AND workspace_status IN ('cleanup_pending', 'cleaning')
                  AND (
                    workspace_status = 'cleanup_pending'
                    OR workspace_cleanup_expires_at IS NULL
                    OR workspace_cleanup_expires_at <= ?
                  )
                ORDER BY completed_at ASC, run_id ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                """
                UPDATE runs
                SET workspace_status = 'cleaning',
                    workspace_cleanup_owner = ?,
                    workspace_cleanup_expires_at = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (cleanup_owner, expires, now, row["run_id"]),
            )
            self._append_event(
                connection,
                run_id=row["run_id"],
                event_type="workspace.cleanup_started",
                stage="workspace_cleanup",
                message="Run 已结束，正在清理其隔离工作区。",
                created_at=now,
            )
            updated = self._get_row(connection, row["run_id"])
            return {
                "run_id": updated["run_id"],
                "relative_path": updated["workspace_relative_path"],
                "manifest_sha256": updated["workspace_manifest_sha256"],
            }

    def heartbeat_workspace_cleanup(
        self,
        run_id: str,
        cleanup_owner: str,
        *,
        lease_seconds: int = 300,
    ) -> dict:
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            self._require_cleanup_lease(row, cleanup_owner)
            connection.execute(
                """
                UPDATE runs
                SET workspace_cleanup_expires_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (expires, now, run_id),
            )
            return self._public_run(self._get_row(connection, run_id))

    def mark_workspace_cleaned(self, run_id: str, cleanup_owner: str) -> dict:
        now = _timestamp()
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            self._require_cleanup_lease(row, cleanup_owner)
            connection.execute(
                """
                UPDATE runs
                SET workspace_status = 'cleaned', workspace_cleaned_at = ?,
                    workspace_error = NULL, workspace_cleanup_owner = NULL,
                    workspace_cleanup_expires_at = NULL, updated_at = ?
                WHERE run_id = ?
                """,
                (now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="workspace.cleaned",
                stage="workspace_cleaned",
                message="Run 隔离工作区已清理。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def release_workspace_cleanup(
        self,
        run_id: str,
        cleanup_owner: str,
        *,
        message: str,
    ) -> dict:
        if not message.strip() or len(message) > 500:
            raise ValueError("message 必须为 1 到 500 个字符")
        now = _timestamp()
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            self._require_cleanup_lease(row, cleanup_owner)
            connection.execute(
                """
                UPDATE runs
                SET workspace_status = 'cleanup_pending', workspace_error = ?,
                    workspace_cleanup_owner = NULL,
                    workspace_cleanup_expires_at = NULL, updated_at = ?
                WHERE run_id = ?
                """,
                (message, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="workspace.cleanup_deferred",
                stage="workspace_cleanup",
                message=message,
                level="warning",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def create_run(
        self,
        request: RunCreateRequest,
        config_snapshot: dict,
    ) -> tuple[dict, bool]:
        request_payload = {
            "contract_version": request.contract_version,
            "knowledge_base_id": request.knowledge_base_id,
            "operation": request.operation,
            "input": request.input.model_dump(mode="json", exclude_none=True),
        }
        request_json = json.dumps(
            request_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        request_digest = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
        config_json = json.dumps(
            config_snapshot,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        now = _timestamp()
        review_status = (
            "NOT_RUN" if request.operation in {"ingest", "update", "lint"} else None
        )

        with self._transaction() as connection:
            existing = connection.execute(
                """
                SELECT * FROM runs
                WHERE knowledge_base_id = ? AND idempotency_key = ?
                """,
                (request.knowledge_base_id, request.idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["request_digest"] != request_digest:
                    raise IdempotencyConflict(
                        "相同 idempotency_key 已用于不同请求内容"
                    )
                return self._public_run(existing), False

            run_id = f"run_{uuid.uuid4().hex}"
            connection.execute(
                """
                INSERT INTO runs (
                    run_id, knowledge_base_id, operation, idempotency_key,
                    request_digest, request_json, config_snapshot_json,
                    execution_status, stage, review_execution_status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'awaiting_runner', ?, ?, ?)
                """,
                (
                    run_id,
                    request.knowledge_base_id,
                    request.operation,
                    request.idempotency_key,
                    request_digest,
                    request_json,
                    config_json,
                    review_status,
                    now,
                    now,
                ),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.queued",
                stage="awaiting_runner",
                message=(
                    "任务已持久化，等待 Runner 接管；当前版本尚未接入 Agent Host，不会执行 Skill。"
                ),
                created_at=now,
            )
            row = self._get_row(connection, run_id)
            return self._public_run(row), True

    def get_run(self, run_id: str) -> dict:
        with self._connection() as connection:
            row = self._get_row(connection, run_id)
            return self._public_run(row)

    def list_events(self, run_id: str, *, cursor: int = 0, limit: int = 100) -> dict:
        with self._connection() as connection:
            self._get_row(connection, run_id)
            rows = connection.execute(
                """
                SELECT event_id, run_id, cursor, event_type, stage, level, message, created_at
                FROM run_events
                WHERE run_id = ? AND cursor > ?
                ORDER BY cursor ASC
                LIMIT ?
                """,
                (run_id, cursor, limit + 1),
            ).fetchall()
        has_more = len(rows) > limit
        selected = rows[:limit]
        events = [dict(row) for row in selected]
        next_cursor = events[-1]["cursor"] if events else cursor
        return {
            "run_id": run_id,
            "events": events,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def request_cancel(self, run_id: str) -> dict:
        now = _timestamp()
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            status = row["execution_status"]
            if status in {"cancelled", "cancel_requested"}:
                return self._public_run(row)
            if status == "queued":
                connection.execute(
                    """
                    UPDATE runs
                    SET execution_status = 'cancelled', stage = 'cancelled',
                        updated_at = ?, completed_at = ?
                    WHERE run_id = ?
                    """,
                    (now, now, run_id),
                )
                self._append_event(
                    connection,
                    run_id=run_id,
                    event_type="run.cancelled",
                    stage="cancelled",
                    message="任务尚未开始执行，已取消。",
                    created_at=now,
                )
            elif status in {"starting", "running"}:
                connection.execute(
                    """
                    UPDATE runs
                    SET execution_status = 'cancel_requested', stage = 'cancellation_requested',
                        cancel_requested_at = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (now, now, run_id),
                )
                self._append_event(
                    connection,
                    run_id=run_id,
                    event_type="run.cancel_requested",
                    stage="cancellation_requested",
                    message="已记录取消请求；Runner 需要在安全检查点确认停止。",
                    created_at=now,
                )
            else:
                raise RunStateConflict(
                    "Run 已进入终态，不能再请求取消。",
                    code="RUN_NOT_CANCELLABLE",
                )
            return self._public_run(self._get_row(connection, run_id))

    def claim_next_run(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 30,
        supported_operations: set[str] | None = None,
    ) -> dict | None:
        if not _WORKER_ID_RE.fullmatch(worker_id):
            raise ValueError("worker_id 格式无效")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        if supported_operations is not None:
            allowed_operations = {"init", "query", "ingest", "update", "lint"}
            if not supported_operations or not supported_operations.issubset(allowed_operations):
                raise ValueError("supported_operations 必须是非空的合法 operation 集合")
        with self._transaction() as connection:
            if supported_operations is None:
                row = connection.execute(
                    """
                    SELECT * FROM runs
                    WHERE execution_status = 'queued'
                    ORDER BY created_at ASC, run_id ASC
                    LIMIT 1
                    """
                ).fetchone()
            else:
                placeholders = ",".join("?" for _ in supported_operations)
                row = connection.execute(
                    f"""
                    SELECT * FROM runs
                    WHERE execution_status = 'queued'
                      AND operation IN ({placeholders})
                    ORDER BY created_at ASC, run_id ASC
                    LIMIT 1
                    """,
                    tuple(sorted(supported_operations)),
                ).fetchone()
            if row is None:
                return None
            run_id = row["run_id"]
            connection.execute(
                """
                UPDATE runs
                SET execution_status = 'starting', stage = 'starting',
                    lease_owner = ?, lease_expires_at = ?, started_at = ?, updated_at = ?
                WHERE run_id = ? AND execution_status = 'queued'
                """,
                (worker_id, expires, now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.claimed",
                stage="starting",
                message="Runner 已接管任务。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    @staticmethod
    def _require_worker_lease(
        connection: sqlite3.Connection,
        run_id: str,
        worker_id: str,
        allowed_statuses: set[str],
    ) -> sqlite3.Row:
        row = RunStore._get_row(connection, run_id)
        lease_expires_at = row["lease_expires_at"]
        if (
            row["lease_owner"] != worker_id
            or row["execution_status"] not in allowed_statuses
            or lease_expires_at is None
            or lease_expires_at <= _timestamp()
        ):
            raise RunStateConflict(
                "Runner 执行租约已失效或 Run 状态不允许此操作。",
                code="RUN_LEASE_LOST",
            )
        return row

    def heartbeat(self, run_id: str, worker_id: str, *, lease_seconds: int = 30) -> dict:
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self._transaction() as connection:
            self._require_worker_lease(
                connection,
                run_id,
                worker_id,
                {"starting", "running", "cancel_requested"},
            )
            connection.execute(
                "UPDATE runs SET lease_expires_at = ?, updated_at = ? WHERE run_id = ?",
                (expires, now, run_id),
            )
            return self._public_run(self._get_row(connection, run_id))

    def mark_running(self, run_id: str, worker_id: str) -> dict:
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(
                connection, run_id, worker_id, {"starting"}
            )
            connection.execute(
                "UPDATE runs SET execution_status = 'running', stage = 'running', updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.started",
                stage="running",
                message="Runner 已开始执行任务。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def append_progress(
        self,
        run_id: str,
        worker_id: str,
        *,
        stage: str,
        message: str,
        level: Literal["info", "warning", "error"] = "info",
    ) -> dict:
        if not _STAGE_RE.fullmatch(stage):
            raise ValueError("stage 格式无效")
        if not message.strip() or len(message) > 500:
            raise ValueError("message 必须为 1 到 500 个字符")
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(
                connection,
                run_id,
                worker_id,
                {"starting", "running", "cancel_requested"},
            )
            connection.execute(
                "UPDATE runs SET stage = ?, updated_at = ? WHERE run_id = ?",
                (stage, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.progress",
                stage=stage,
                message=message,
                level=level,
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def complete_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        outcome: Literal["PASS", "PARTIAL", "BLOCKED", "FAIL"],
    ) -> dict:
        if outcome not in _RUN_OUTCOMES:
            raise ValueError("Run outcome 无效")
        now = _timestamp()
        with self._transaction() as connection:
            self._require_worker_lease(
                connection,
                run_id,
                worker_id,
                {"starting", "running", "cancel_requested"},
            )
            connection.execute(
                """
                UPDATE runs
                SET execution_status = 'completed', stage = 'finished',
                    outcome = ?, updated_at = ?, completed_at = ?,
                    workspace_status = CASE
                        WHEN workspace_status IN ('preparing', 'ready', 'failed')
                        THEN 'cleanup_pending' ELSE workspace_status END,
                    lease_owner = NULL, lease_expires_at = NULL
                WHERE run_id = ?
                """,
                (outcome, now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.completed",
                stage="finished",
                message=f"Run 执行结束，结果：{outcome}。",
                level="warning" if outcome in {"PARTIAL", "BLOCKED", "FAIL"} else "info",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def fail_run(self, run_id: str, worker_id: str, *, message: str) -> dict:
        if not message.strip() or len(message) > 500:
            raise ValueError("message 必须为 1 到 500 个字符")
        now = _timestamp()
        with self._transaction() as connection:
            self._require_worker_lease(
                connection,
                run_id,
                worker_id,
                {"starting", "running", "cancel_requested"},
            )
            connection.execute(
                """
                UPDATE runs
                SET execution_status = 'failed', stage = 'failed', outcome = 'FAIL',
                    updated_at = ?, completed_at = ?,
                    workspace_status = CASE
                        WHEN workspace_status IN ('preparing', 'ready', 'failed')
                        THEN 'cleanup_pending' ELSE workspace_status END,
                    lease_owner = NULL, lease_expires_at = NULL
                WHERE run_id = ?
                """,
                (now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.failed",
                stage="failed",
                message=message,
                level="error",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def acknowledge_cancel(self, run_id: str, worker_id: str) -> dict:
        now = _timestamp()
        with self._transaction() as connection:
            self._require_worker_lease(
                connection, run_id, worker_id, {"cancel_requested"}
            )
            connection.execute(
                """
                UPDATE runs
                SET execution_status = 'cancelled', stage = 'cancelled',
                    updated_at = ?, completed_at = ?,
                    workspace_status = CASE
                        WHEN workspace_status IN ('preparing', 'ready', 'failed')
                        THEN 'cleanup_pending' ELSE workspace_status END,
                    lease_owner = NULL, lease_expires_at = NULL
                WHERE run_id = ?
                """,
                (now, now, run_id),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.cancelled",
                stage="cancelled",
                message="Runner 已在安全检查点确认取消。",
                created_at=now,
            )
            return self._public_run(self._get_row(connection, run_id))

    def interrupt_expired_leases(self, *, now: datetime | None = None) -> int:
        current = _timestamp(now)
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT run_id FROM runs
                WHERE execution_status IN ('starting', 'running', 'cancel_requested')
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at < ?
                """,
                (current,),
            ).fetchall()
            for row in rows:
                run_id = row["run_id"]
                connection.execute(
                    """
                    UPDATE runs
                    SET execution_status = 'interrupted', stage = 'interrupted',
                        outcome = 'BLOCKED', updated_at = ?, completed_at = ?,
                        lease_owner = NULL, lease_expires_at = NULL
                    WHERE run_id = ?
                    """,
                    (current, current, run_id),
                )
                self._append_event(
                    connection,
                    run_id=run_id,
                    event_type="run.interrupted",
                    stage="interrupted",
                    message="Runner 租约过期，任务被标记为中断；恢复前必须检查实际工作区和产物。",
                    level="warning",
                    created_at=current,
                )
            return len(rows)
