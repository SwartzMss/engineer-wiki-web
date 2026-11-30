"""Opt-in read-only Wiki Query worker with an operator-supplied JSON adapter."""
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

from .models import KnowledgeBase
from .query_contract import HostAnswer, bind_answer
from .reader import load_published_snapshot_data
from .run_store import RunStateConflict, RunStore
from .settings import Settings
from .workspace_lifecycle import WorkspaceLifecycle

MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 512 * 1024


class QueryCancelled(Exception):
    pass


class HostStopUnconfirmed(RuntimeError):
    """The worker cannot prove that the local adapter process has stopped."""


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


class QueryControl:
    """Query-only lease, cancellation and progress checkpoints."""

    def __init__(self, store: RunStore, run_id: str, worker_id: str):
        self.store = store
        self.run_id = run_id
        self.worker_id = worker_id
        self.next_heartbeat = 0.0

    def checkpoint(self) -> None:
        if self.store.get_run(self.run_id)["execution_status"] == "cancel_requested":
            raise QueryCancelled()
        if time.monotonic() >= self.next_heartbeat:
            self.store.heartbeat(self.run_id, self.worker_id, lease_seconds=30)
            self.store.announce_query_worker(self.worker_id)
            self.next_heartbeat = time.monotonic() + 5

    def progress(self, stage: str, message: str) -> None:
        self.checkpoint()
        self.store.append_progress(self.run_id, self.worker_id, stage=stage, message=message)


class QueryWorker:
    """The only Web-side execution path: read a published Wiki and answer questions."""

    def __init__(self, root: Path, store: RunStore, host: QueryHost, worker_id: str):
        self.root = root.resolve(strict=True)
        self.store = store
        self.host = host
        self.worker_id = worker_id
        self.lifecycle = WorkspaceLifecycle(self.root, store)

    def close(self) -> None:
        self.store.withdraw_query_worker(self.worker_id)

    def run_once(self) -> dict | None:
        self.store.announce_query_worker(self.worker_id)
        self.store.interrupt_expired_leases()
        run = self.lifecycle.claim_and_prepare(self.worker_id)
        if run is None or run["execution_status"] != "starting":
            return run

        run_id = run["run_id"]
        control = QueryControl(self.store, run_id, self.worker_id)
        try:
            record = self.lifecycle.inspect(run_id)
            if record["state"] != "ready":
                raise ValueError("Query Workspace 未准备完成")
            plan = record["plan"]
            kb = KnowledgeBase.model_validate(record["config"])
            snapshot = load_published_snapshot_data(kb, self.root)
            if (
                snapshot["snapshot_id"] != plan["snapshot_id"]
                or snapshot["wiki_commit_sha"] != plan["wiki_base_commit"]
            ):
                raise ValueError("Published Snapshot 已变化，必须重新发起问题")

            if not snapshot["page_details"]:
                answer = HostAnswer(outcome="BLOCKED", answer="当前已发布知识库没有可供问答的页面。")
                bound = bind_answer(answer.model_dump(), snapshot, plan["skill_commit_sha"])
                self.store.mark_running(run_id, self.worker_id)
                return self.store.complete_query(run_id, self.worker_id, bound.model_dump())

            skill_root = self.root / record["ref"] / "skill"
            skill = _read_skill(skill_root, plan["skill_commit_sha"], control.checkpoint)
            question = run["request"]["input"]["question"]
            payload = {
                "contract_version": "1",
                "operation": "query",
                "mode": "wiki_only",
                "question": question,
                "knowledge_base_id": run["knowledge_base_id"],
                "snapshot_id": plan["snapshot_id"],
                "wiki_commit_sha": plan["wiki_base_commit"],
                "skill_commit_sha": plan["skill_commit_sha"],
                "skill_instructions": skill,
                "pages": list(snapshot["page_details"].values()),
            }
            if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_REQUEST:
                answer = HostAnswer(
                    outcome="BLOCKED",
                    answer="已发布知识库超过当前问答上下文上限，暂不支持分段检索。",
                )
                bound = bind_answer(answer.model_dump(), snapshot, plan["skill_commit_sha"])
                self.store.mark_running(run_id, self.worker_id)
                return self.store.complete_query(run_id, self.worker_id, bound.model_dump())

            self.store.mark_running(run_id, self.worker_id)
            control.progress("querying", "正在基于固定版本的已发布 Wiki 生成答案。")
            raw = self.host.execute(payload, control.checkpoint)
            answer = HostAnswer.model_validate(raw)
            bound = bind_answer(answer.model_dump(), snapshot, plan["skill_commit_sha"])
            control.progress("validating", "正在校验答案引用和 Evidence 归属。")
            control.checkpoint()
            return self.store.complete_query(run_id, self.worker_id, bound.model_dump())
        except HostStopUnconfirmed:
            self.close()
            raise
        except QueryCancelled:
            try:
                return self.store.acknowledge_cancel(run_id, self.worker_id)
            except RunStateConflict:
                pass
        except Exception:
            try:
                if self.store.get_run(run_id)["execution_status"] == "cancel_requested":
                    return self.store.acknowledge_cancel(run_id, self.worker_id)
                return self.store.fail_run(
                    run_id, self.worker_id,
                    message="Query 执行失败；请检查 Worker、Adapter 和固定知识版本。",
                )
            except RunStateConflict:
                pass
        self.store.interrupt_expired_leases()
        return self.store.get_run(run_id)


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
        pass
    finally:
        worker.close()


if __name__ == "__main__":
    main()
