"""Query-only worker with external or isolated container model adapter."""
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
from .query_contract import bind_answer
from .reader import load_published_snapshot_data
from .run_store import RunStateConflict, RunStore
from .settings import Settings
from .workspace_lifecycle import WorkspaceLifecycle

MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 512 * 1024


class QueryCancelled(Exception):
    pass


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


class HostStopUnconfirmed(RuntimeError):
    """Do not claim a terminal outcome when host termination is unconfirmed."""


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


class QueryWorker:
    def __init__(self, root: Path, store: RunStore, host: QueryHost, worker_id: str):
        self.root = root.resolve(strict=True)
        self.store = store
        self.host = host
        self.worker_id = worker_id
        self.lifecycle = WorkspaceLifecycle(self.root, store)

    def run_once(self) -> dict | None:
        self.store.announce_query_worker(self.worker_id)
        self.store.interrupt_expired_leases()
        run = self.lifecycle.claim_and_prepare(self.worker_id, operation="query")
        if run is None or run["execution_status"] != "starting":
            return run
        run_id = run["run_id"]
        next_heartbeat = 0.0

        def checkpoint() -> None:
            nonlocal next_heartbeat
            if self.store.get_run(run_id)["execution_status"] == "cancel_requested":
                raise QueryCancelled()
            if time.monotonic() >= next_heartbeat:
                self.store.heartbeat(run_id, self.worker_id, lease_seconds=30)
                self.store.announce_query_worker(self.worker_id)
                next_heartbeat = time.monotonic() + 5

        try:
            record = self.lifecycle.inspect(run_id)
            if record["state"] != "ready":
                raise ValueError("Workspace 未准备完成")
            plan = record["plan"]
            kb = KnowledgeBase.model_validate(record["config"])
            checkpoint()
            self.store.mark_running(run_id, self.worker_id)
            snapshot = load_published_snapshot_data(kb, self.root)
            if (snapshot["snapshot_id"] != plan["snapshot_id"]
                    or snapshot["wiki_commit_sha"] != plan["wiki_base_commit"]):
                raise ValueError("Published Snapshot 已变化，必须创建新 Run")
            # This first adapter supports Wiki-only Query. Never silently drop
            # the user's request for explicit Source access.
            if run["request"]["input"].get("source_binding_ids"):
                raw = {"outcome": "BLOCKED", "answer": "当前 Adapter 仅支持已发布 Wiki，尚不支持 Source 辅助查询。"}
            elif not snapshot["page_details"]:
                raw = {"outcome": "BLOCKED", "answer": "当前快照没有已发布页面。"}
            else:
                skill = _read_skill(self.root / record["ref"] / "skill", plan["skill_commit_sha"], checkpoint)
                request = {
                    "contract_version": "1", "operation": "query", "mode": "wiki_only",
                    "question": run["request"]["input"]["question"],
                    "knowledge_base_id": kb.knowledge_base_id,
                    "snapshot_id": snapshot["snapshot_id"],
                    "wiki_commit_sha": snapshot["wiki_commit_sha"],
                    "skill_commit_sha": plan["skill_commit_sha"],
                    "skill_instructions": skill,
                    "pages": list(snapshot["page_details"].values()),
                }
                if len(json.dumps(request, ensure_ascii=False).encode()) > MAX_REQUEST:
                    raw = {"outcome": "BLOCKED", "answer": "已发布快照超过 Adapter 输入上限，尚未接入分段检索。"}
                else:
                    checkpoint()
                    raw = self.host.execute(request, checkpoint)
            checkpoint()
            # Never return an answer against a newly changed publication set.
            current = load_published_snapshot_data(kb, self.root)
            if current["snapshot_id"] != plan["snapshot_id"]:
                raise ValueError("Published Snapshot 已变化")
            result = bind_answer(raw, snapshot, plan["skill_commit_sha"])
            return self.store.complete_query(run_id, self.worker_id, result.model_dump())
        except HostStopUnconfirmed:
            # Keep the Run nonterminal until lease recovery; never certify a stop.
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
                return self.store.fail_run(run_id, self.worker_id, message="Query 执行失败；请检查 Adapter、固定快照与执行租约。")
            except RunStateConflict:
                pass
        self.store.interrupt_expired_leases()
        return self.store.get_run(run_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Opt-in Wiki-only Query worker")
    hosts = parser.add_mutually_exclusive_group(required=True)
    hosts.add_argument("--adapter", type=Path,
                       help="operator-supplied isolated JSON adapter executable")
    hosts.add_argument("--model-image", help="local immutable Docker image ID (sha256:...)")
    parser.add_argument("--model-network", help="operator-provisioned Docker bridge network")
    parser.add_argument("--docker-socket", default="/var/run/docker.sock",
                        help="local Docker Unix socket path")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--external-isolation-confirmed", action="store_true",
                        help="operator confirmation, not a sandbox verification")
    args = parser.parse_args()
    if args.adapter:
        if not args.external_isolation_confirmed:
            parser.error("必须先确认外部 Adapter 的隔离和信任边界")
        if args.model_network:
            parser.error("--model-network 仅用于 --model-image")
        host = ExternalQueryHost(args.adapter, args.timeout)
    else:
        if not args.model_network:
            parser.error("--model-image 需要 --model-network")
        from .container_query_host import ContainerQueryHost
        host = ContainerQueryHost(args.model_image, args.model_network, args.docker_socket,
                                  args.timeout)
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
        store.withdraw_query_worker(worker_id)


if __name__ == "__main__":
    main()
