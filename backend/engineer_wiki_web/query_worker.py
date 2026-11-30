"""Query-only worker with an operator-supplied isolated JSON adapter."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable, Protocol

from .agent_contract import (AgentCancelled, ExecutionContext, ExecutionControl, ExecutionResult,
                             HostCapabilities, HostStopUnconfirmed)
from .agent_worker import AgentWorker
from .models import KnowledgeBase
from .query_contract import HostAnswer, bind_answer
from .reader import load_published_snapshot_data
from .run_store import RunStore
from .settings import Settings

MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 512 * 1024


QueryCancelled = AgentCancelled


class QueryHost(Protocol):
    def execute(self, request: dict, checkpoint: Callable[[], None]) -> dict: ...


class ExternalQueryHost:
    """JSON stdin/stdout adapter, not a direct Agent CLI or a sandbox."""
    def __init__(self, executable: Path, timeout: float = 300):
        if os.name != "posix":
            raise ValueError("外部 Adapter 当前仅支持 POSIX")
        if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError("Adapter 必须为管理员指定的绝对可执行文件")
        if not 1 <= timeout <= 3600:
            raise ValueError("Adapter timeout 必须在 1 到 3600 秒之间")
        self.executable = executable.resolve(strict=True)
        self.timeout = timeout

    def execute(self, request: dict, checkpoint: Callable[[], None]) -> dict:
        return exchange_json([str(self.executable)], request, checkpoint, self.timeout,
                             {"PATH": os.defpath, "LANG": "C.UTF-8"})


def exchange_json(command: list[str], request: dict, checkpoint: Callable[[], None],
                  timeout: float, env: dict[str, str]) -> dict:
    payload = json.dumps(request, ensure_ascii=False).encode()
    if len(payload) > MAX_REQUEST:
        raise ValueError("Query 输入超过上限")
    with tempfile.TemporaryDirectory(prefix="wiki-query-") as cwd, tempfile.TemporaryFile() as inp, tempfile.TemporaryFile() as out:
        inp.write(payload + b"\n")
        inp.seek(0)
        checkpoint()
        with subprocess.Popen(
            command, stdin=inp, stdout=out,
            stderr=subprocess.DEVNULL, cwd=cwd, start_new_session=True,
            env=env,
        ) as process:
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    checkpoint()
                    if os.fstat(out.fileno()).st_size > MAX_RESPONSE:
                        raise ValueError("Adapter 输出超过上限")
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Adapter 超时")
                    time.sleep(0.2)
                checkpoint()
                if process.returncode != 0:
                    raise RuntimeError("Adapter 执行失败")
            finally:
                # Stop remaining processes in the adapter group. This is not
                # proof that a hostile descendant cannot escape the group.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        out.seek(0)
        raw = out.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("Adapter 输出超过上限")
        return json.loads(raw)


def _read_skill(root: Path, sha: str, checkpoint: Callable[[], None] = lambda: None) -> dict[str, str]:
    result = {}
    paths = ["SKILL.md", "skills/wiki-query/SKILL.md"]
    entries = subprocess.check_output(
        ["git", "-C", str(root), "ls-tree", "-r", "-z", "--name-only", sha, "--", "docs", "profiles"],
        timeout=15,
    ).decode("utf-8").split("\0")
    paths.extend(path for path in entries if path.endswith(".md"))
    if len(paths) > 128:
        raise ValueError("Skill 引用文件数量超过限制")
    total_size = 0
    for path in paths:
        checkpoint()
        spec = f"{sha}:{path}"
        size = int(subprocess.check_output(
            ["git", "-C", str(root), "cat-file", "-s", spec], timeout=15
        ))
        total_size += size
        if not 0 < size <= 128 * 1024 or total_size > 1024 * 1024:
            raise ValueError("Skill 文件超过限制")
        result[path] = subprocess.check_output(
            ["git", "-C", str(root), "show", spec], timeout=15
        ).decode("utf-8")
    return result


class LegacyQueryAdapter:
    """Bridge the existing JSON protocol; no host filesystem references are sent."""

    def __init__(self, host: QueryHost):
        self.host = host

    def capabilities(self) -> HostCapabilities:
        # This identifies the transport contract, not a verified CLI version.
        return HostCapabilities(host_id="external-json", version="contract-v1", operations=("query",))

    def execute(self, context: ExecutionContext, payload: dict,
                control: ExecutionControl) -> ExecutionResult:
        answer = HostAnswer.model_validate(self.host.execute(payload, control.checkpoint))
        return ExecutionResult(operation="query", outcome=answer.outcome, query=answer)


class QueryOperation:
    operation = "query"

    def __init__(self, root: Path, store: RunStore, worker_id: str):
        self.root = root
        self.store = store
        self.worker_id = worker_id

    @staticmethod
    def blocked(message: str) -> ExecutionResult:
        return ExecutionResult(operation="query", outcome="BLOCKED",
                               query=HostAnswer(outcome="BLOCKED", answer=message))

    def _snapshot(self, context: ExecutionContext, record: dict) -> dict:
        kb = KnowledgeBase.model_validate(record["config"])
        snapshot = load_published_snapshot_data(kb, self.root)
        if (snapshot["snapshot_id"] != context.snapshot_id
                or snapshot["wiki_commit_sha"] != context.wiki_base_commit):
            raise ValueError("Published Snapshot 已变化，必须创建新 Run")
        return snapshot

    def prepare(self, context: ExecutionContext, record: dict,
                control: ExecutionControl) -> dict | ExecutionResult:
        snapshot = self._snapshot(context, record)
        if context.input.source_binding_ids:
            return self.blocked("当前 Adapter 仅支持已发布 Wiki，尚不支持 Source 辅助查询。")
        if not snapshot["page_details"]:
            return self.blocked("当前快照没有已发布页面。")
        skill = _read_skill(self.root / context.workspace_ref / "skill",
                            context.skill_commit_sha, control.checkpoint)
        payload = {
            "contract_version": "1", "operation": "query", "mode": "wiki_only",
            "question": context.input.question,
            "knowledge_base_id": context.knowledge_base_id,
            "snapshot_id": context.snapshot_id,
            "wiki_commit_sha": context.wiki_base_commit,
            "skill_commit_sha": context.skill_commit_sha,
            "skill_instructions": skill,
            "pages": list(snapshot["page_details"].values()),
        }
        if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_REQUEST:
            return self.blocked("已发布快照超过 Adapter 输入上限，尚未接入分段检索。")
        return payload

    def complete(self, context: ExecutionContext, record: dict,
                 result: ExecutionResult, control: ExecutionControl) -> dict:
        snapshot = self._snapshot(context, record)
        if result.query is None:
            raise ValueError("缺少 Query 结果")
        bound = bind_answer(result.query.model_dump(), snapshot, context.skill_commit_sha)
        control.checkpoint()
        return self.store.complete_query(context.run_id, self.worker_id, bound.model_dump())


class QueryWorker(AgentWorker):
    """Existing Query entry point backed by the shared execution lifecycle."""

    def __init__(self, root: Path, store: RunStore, host: QueryHost, worker_id: str):
        super().__init__(root, store, LegacyQueryAdapter(host), worker_id,
                         (QueryOperation(root.resolve(strict=True), store, worker_id),))


def main() -> None:
    parser = argparse.ArgumentParser(description="Opt-in Wiki-only Query worker")
    parser.add_argument("--adapter", type=Path, required=True,
                        help="operator-supplied isolated JSON adapter executable")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--external-isolation-confirmed", action="store_true",
                        help="operator confirmation, not a sandbox verification")
    args = parser.parse_args()
    if not args.external_isolation_confirmed:
        parser.error("必须先确认外部 Adapter 的隔离和信任边界")
    host = ExternalQueryHost(args.adapter, args.timeout)
    settings = Settings.from_env()
    store = RunStore.for_workspace(settings.workspace_root)
    worker_id = "query-" + uuid.uuid4().hex
    worker = QueryWorker(settings.workspace_root, store, host, worker_id)
    try:
        while True:
            result = worker.run_once()
            if args.once:
                break
            if result is None:
                time.sleep(1)
    except KeyboardInterrupt:
        # Interrupted runs/workspaces are retained for inspection, never retried.
        pass
    finally:
        worker.close()


if __name__ == "__main__":
    main()
