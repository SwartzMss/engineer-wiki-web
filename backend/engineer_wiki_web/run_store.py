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
            self._migrate_workspace()
            self._migrate_query()
            self._initialize_chat()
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
        # Legacy operation values remain in the SQLite constraint for existing databases;
        # the public request model and this Worker accept Query only.
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, 1, 2, 3}:
                raise RunStoreError(
                    f"Run Store schema 版本不受支持：{version}；当前支持版本为 3"
                )
            if version in {1, 2, 3}:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                if not {"runs", "run_events"}.issubset(tables):
                    raise RunStoreError("Run Store 数据库结构不完整")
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

                PRAGMA user_version = 1;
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
        return {
            "run_id": row["run_id"],
            "workspace": {"state": row["workspace_state"], "ref": row["workspace_ref"]},
            "knowledge_base_id": row["knowledge_base_id"],
            "operation": row["operation"],
            "request": json.loads(row["request_json"]),
            "execution_status": row["execution_status"],
            "stage": row["stage"],
            "outcome": row["outcome"],
            "query_result": json.loads(row["query_result_json"]) if row["query_result_json"] else None,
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

            chat_id = request.input.chat_id
            if chat_id:
                chat = self._chat_row(connection, chat_id)
                if chat["knowledge_base_id"] != request.knowledge_base_id:
                    raise RunStateConflict("会话不属于当前知识库", "CHAT_KB_MISMATCH")
                if chat["snapshot_id"] != request.input.snapshot_id:
                    raise RunStateConflict("会话绑定其他 Wiki 快照，请新建会话", "CHAT_SNAPSHOT_CHANGED")
                last = self._last_chat_turn(connection, chat_id)
                if last is not None and last["execution_status"] not in {"completed", "failed", "cancelled", "interrupted"}:
                    raise RunStateConflict("会话已有执行中的问题", "CHAT_BUSY")
                if last is not None and (last["execution_status"] != "completed" or not last["acp_session_id"]):
                    raise RunStateConflict("上一轮未可靠结束，请新建会话", "CHAT_NOT_RESUMABLE")
                turn = last["turn"] + 1 if last else 1
                if turn > 100:
                    raise RunStateConflict("会话达到 100 轮上限，请新建会话", "CHAT_LIMIT")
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
                    None,
                    now,
                    now,
                ),
            )
            self._append_event(
                connection,
                run_id=run_id,
                event_type="run.queued",
                stage="awaiting_runner",
                message="问题已保存，等待 Query Worker 接管。",
                created_at=now,
            )
            if chat_id:
                connection.execute("INSERT INTO chat_turns(run_id,chat_id,turn) VALUES (?,?,?)", (run_id,chat_id,turn))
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

    def claim_next_run(self, worker_id: str, *, lease_seconds: int = 30) -> dict | None:
        """Atomically claim the oldest queued read-only Query."""
        if not _WORKER_ID_RE.fullmatch(worker_id):
            raise ValueError("worker_id 格式无效")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds 必须在 5 到 3600 秒之间")
        now_dt = _now()
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE execution_status = 'queued' AND operation = 'query' "
                "ORDER BY created_at ASC, run_id ASC LIMIT 1"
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
                message="Query Worker 已接管问题。",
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

    def _migrate_workspace(self) -> None:
        with self._transaction() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                connection.execute("ALTER TABLE runs ADD COLUMN workspace_state TEXT")
                connection.execute("ALTER TABLE runs ADD COLUMN workspace_ref TEXT")
                connection.execute("ALTER TABLE runs ADD COLUMN workspace_plan_json TEXT")
                connection.execute("PRAGMA user_version = 2")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(runs)")}
            if not {"workspace_state", "workspace_ref", "workspace_plan_json"}.issubset(columns):
                raise RunStoreError("Workspace 数据库结构不完整")

    def workspace_inputs(self, run_id: str, worker_id: str) -> tuple[dict, dict]:
        with self._transaction() as connection:
            row = self._require_worker_lease(connection, run_id, worker_id, {"starting"})
            return json.loads(row["request_json"]), json.loads(row["config_snapshot_json"])

    def reserve_workspace(self, run_id: str, worker_id: str, plan: dict) -> None:
        with self._transaction() as connection:
            row = self._require_worker_lease(connection, run_id, worker_id, {"starting"})
            if row["workspace_state"] is not None:
                raise RunStateConflict("Workspace 已登记，禁止重复准备")
            connection.execute(
                "UPDATE runs SET workspace_state = 'preparing', workspace_ref = ?, workspace_plan_json = ?, updated_at = ? WHERE run_id = ?",
                (f"runtime/workspaces/{run_id}", json.dumps(plan, sort_keys=True), _timestamp(), run_id),
            )
            self._append_event(connection, run_id=run_id, event_type="workspace.preparing",
                               stage="starting", message="已持久化固定版本和 Workspace 引用。")

    def mark_workspace_ready(self, run_id: str, worker_id: str) -> None:
        with self._transaction() as connection:
            row = self._require_worker_lease(connection, run_id, worker_id, {"starting"})
            if row["workspace_state"] != "preparing":
                raise RunStateConflict("Workspace 尚未登记")
            connection.execute(
                "UPDATE runs SET workspace_state = 'ready', updated_at = ? WHERE run_id = ?",
                (_timestamp(), run_id),
            )
            self._append_event(connection, run_id=run_id, event_type="workspace.ready",
                               stage="starting", message="固定版本 Workspace 已准备。")

    def workspace_record(self, run_id: str) -> dict:
        with self._connection() as connection:
            row = self._get_row(connection, run_id)
            return {
                "state": row["workspace_state"],
                "ref": row["workspace_ref"],
                "plan": json.loads(row["workspace_plan_json"]) if row["workspace_plan_json"] else None,
                "execution_status": row["execution_status"],
                "operation": row["operation"],
                "config": json.loads(row["config_snapshot_json"]),
            }

    def begin_workspace_cleanup(self, run_id: str) -> None:
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            if (row["operation"] != "query"
                or row["execution_status"] not in {"completed", "cancelled", "failed"}
                or row["workspace_state"] != "ready"):
                raise RunStateConflict("仅允许清理已结束且已确认安全的只读 Workspace")
            connection.execute("UPDATE runs SET workspace_state = 'cleaning', updated_at = ? WHERE run_id = ?",
                               (_timestamp(), run_id))

    def mark_workspace_cleaned(self, run_id: str) -> None:
        with self._transaction() as connection:
            row = self._get_row(connection, run_id)
            if row["workspace_state"] != "cleaning":
                raise RunStateConflict("Workspace 未进入清理状态")
            connection.execute("UPDATE runs SET workspace_state = 'cleaned', updated_at = ? WHERE run_id = ?",
                               (_timestamp(), run_id))
            self._append_event(connection, run_id=run_id, event_type="workspace.cleaned",
                               stage=row["stage"], message="只读 Workspace 已清理。")


    def _migrate_query(self) -> None:
        with self._transaction() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 2:
                connection.execute("ALTER TABLE runs ADD COLUMN query_result_json TEXT")
                connection.execute("""CREATE TABLE query_workers (
                    worker_id TEXT PRIMARY KEY, expires_at TEXT NOT NULL
                )""")
                connection.execute("PRAGMA user_version = 3")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(runs)")}
            tables = {row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "query_result_json" not in columns or "query_workers" not in tables:
                raise RunStoreError("Query 数据库结构不完整")

    def announce_query_worker(self, worker_id: str) -> None:
        if not _WORKER_ID_RE.fullmatch(worker_id):
            raise ValueError("worker_id 格式无效")
        with self._transaction() as connection:
            connection.execute("DELETE FROM query_workers WHERE expires_at <= ?", (_timestamp(),))
            connection.execute(
                "INSERT INTO query_workers(worker_id, expires_at) VALUES (?, ?) "
                "ON CONFLICT(worker_id) DO UPDATE SET expires_at=excluded.expires_at",
                (worker_id, _timestamp(_now() + timedelta(seconds=30))),
            )

    def withdraw_query_worker(self, worker_id: str) -> None:
        with self._transaction() as connection:
            connection.execute("DELETE FROM query_workers WHERE worker_id = ?", (worker_id,))

    def query_worker_available(self) -> bool:
        with self._connection() as connection:
            return connection.execute(
                "SELECT 1 FROM query_workers WHERE expires_at > ? LIMIT 1", (_timestamp(),)
            ).fetchone() is not None

    def bind_query_snapshot(self, run_id: str, worker_id: str, snapshot: dict) -> None:
        """Bind ACP input without reserving a Git Worktree."""
        plan = {"protocol": "acp", "snapshot_id": snapshot["snapshot_id"],
                "wiki_base_commit": snapshot["wiki_commit_sha"]}
        with self._transaction() as connection:
            row = self._require_worker_lease(connection, run_id, worker_id, {"starting"})
            if row["operation"] != "query" or row["workspace_plan_json"] is not None:
                raise RunStateConflict("Query 已绑定输入或类型无效")
            connection.execute("UPDATE runs SET workspace_plan_json=?, updated_at=? WHERE run_id=?",
                               (json.dumps(plan, sort_keys=True), _timestamp(), run_id))

    def complete_query(self, run_id: str, worker_id: str, result: dict, *, acp_session_id: str | None = None, cwd: str | None = None) -> dict:
        from .query_contract import QueryResult
        validated = QueryResult.model_validate(result)
        now = _timestamp()
        with self._transaction() as connection:
            row = self._require_worker_lease(connection, run_id, worker_id, {"running"})
            if row["operation"] != "query" or not row["workspace_plan_json"]:
                raise RunStateConflict("Query 尚未准备完成")
            plan = json.loads(row["workspace_plan_json"])
            if (plan.get("protocol") != "acp" or validated.snapshot_id != plan.get("snapshot_id")
                    or validated.wiki_commit_sha != plan.get("wiki_base_commit")
                    or validated.skill_commit_sha is not None):
                raise RunStateConflict("Query 结果未绑定当前快照")
            connection.execute(
                """UPDATE runs SET execution_status='completed', stage='finished',
                   outcome=?, query_result_json=?, completed_at=?, updated_at=?,
                   lease_owner=NULL, lease_expires_at=NULL WHERE run_id=?""",
                (validated.outcome, validated.model_dump_json(), now, now, run_id),
            )
            connection.execute("UPDATE chat_turns SET acp_session_id=?, cwd=?, preview='' WHERE run_id=?",
                               (acp_session_id, cwd, run_id))
            self._append_event(connection, run_id=run_id, event_type="run.completed",
                               stage="finished", message="Query 已结束，结果与快照绑定。")
            return self._public_run(self._get_row(connection, run_id))


    def _initialize_chat(self) -> None:
        with self._transaction() as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS chat_sessions (
                chat_id TEXT PRIMARY KEY, knowledge_base_id TEXT NOT NULL,
                snapshot_id TEXT NOT NULL, created_at TEXT NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS chat_turns (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
                chat_id TEXT NOT NULL REFERENCES chat_sessions(chat_id),
                turn INTEGER NOT NULL, acp_session_id TEXT, cwd TEXT,
                preview TEXT NOT NULL DEFAULT '', UNIQUE(chat_id, turn)
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_chat_kb ON chat_sessions(knowledge_base_id, created_at)")

    @staticmethod
    def _chat_row(connection, chat_id):
        row = connection.execute("SELECT * FROM chat_sessions WHERE chat_id=?", (chat_id,)).fetchone()
        if row is None:
            raise RunNotFound("Chat 会话不存在")
        return row

    @staticmethod
    def _last_chat_turn(connection, chat_id):
        return connection.execute("""SELECT r.*, t.turn, t.acp_session_id, t.cwd
            FROM chat_turns t JOIN runs r ON r.run_id=t.run_id
            WHERE t.chat_id=? ORDER BY t.turn DESC LIMIT 1""", (chat_id,)).fetchone()

    def create_chat(self, knowledge_base_id: str, snapshot_id: str) -> dict:
        chat_id = "chat_" + uuid.uuid4().hex
        with self._transaction() as connection:
            connection.execute("INSERT INTO chat_sessions VALUES (?,?,?,?)",
                               (chat_id, knowledge_base_id, snapshot_id, _timestamp()))
        return self.get_chat(chat_id)

    def list_chats(self, knowledge_base_id: str) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute("""SELECT c.*,
                (SELECT json_extract(r.request_json, '$.input.question')
                 FROM chat_turns t JOIN runs r ON r.run_id=t.run_id
                 WHERE t.chat_id=c.chat_id ORDER BY t.turn LIMIT 1) AS title
                FROM chat_sessions c WHERE knowledge_base_id=?
                ORDER BY created_at DESC, chat_id DESC LIMIT 100""", (knowledge_base_id,)).fetchall()
            return [dict(row) for row in rows]

    def get_chat(self, chat_id: str) -> dict:
        with self._connection() as connection:
            connection.execute("BEGIN")
            chat = dict(self._chat_row(connection, chat_id))
            rows = connection.execute("""SELECT r.*, t.turn, t.preview, t.acp_session_id
                FROM chat_turns t JOIN runs r ON r.run_id=t.run_id
                WHERE t.chat_id=? ORDER BY t.turn""", (chat_id,)).fetchall()
            terminal = {"completed", "failed", "cancelled", "interrupted"}
            turns = []
            for row in rows:
                public = self._public_run(row)
                public["turn"] = row["turn"]
                public["preview"] = row["preview"] if row["execution_status"] not in terminal else ""
                turns.append(public)
            last = rows[-1] if rows else None
            chat["active"] = last is not None and last["execution_status"] not in terminal
            chat["can_continue"] = len(rows) < 100 and (last is None or (
                last["execution_status"] == "completed" and bool(last["acp_session_id"])))
            chat["turns"] = turns
            return chat

    def chat_context(self, run_id: str, worker_id: str) -> dict | None:
        with self._transaction() as connection:
            self._require_worker_lease(connection, run_id, worker_id, {"starting"})
            turn = connection.execute("SELECT * FROM chat_turns WHERE run_id=?", (run_id,)).fetchone()
            if turn is None:
                return None
            previous = connection.execute("""SELECT t.acp_session_id, t.cwd, r.execution_status
                FROM chat_turns t JOIN runs r ON r.run_id=t.run_id
                WHERE t.chat_id=? AND t.turn=?""", (turn["chat_id"], turn["turn"] - 1)).fetchone()
            if turn["turn"] > 1 and (previous is None or previous["execution_status"] != "completed"
                                    or not previous["acp_session_id"] or not previous["cwd"]):
                raise RunStateConflict("上轮 ACP 会话不能恢复")
            return {"chat_id": turn["chat_id"], "expected_session": previous["acp_session_id"] if previous else None,
                    "cwd": previous["cwd"] if previous else None}

    def update_chat_preview(self, run_id: str, worker_id: str, preview: str) -> None:
        with self._transaction() as connection:
            self._require_worker_lease(connection, run_id, worker_id, {"running"})
            connection.execute("UPDATE chat_turns SET preview=? WHERE run_id=?", (preview[:40000], run_id))

