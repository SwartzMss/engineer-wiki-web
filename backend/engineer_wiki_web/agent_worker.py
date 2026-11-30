"""Shared execution lifecycle. Only explicitly implemented handlers may claim Runs."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

from .agent_contract import (
    AgentCancelled, AgentHost, ExecutionContext, ExecutionControl, ExecutionResult,
    HostCapabilities, HostStopUnconfirmed, Operation, SKILL_IDS, Stage,
)
from .run_models import RunInput
from .run_store import RunStateConflict, RunStore
from .workspace_lifecycle import WorkspaceLifecycle


class OperationHandler(Protocol):
    operation: Operation

    def prepare(self, context: ExecutionContext, record: dict,
                control: ExecutionControl) -> dict | ExecutionResult:
        """Return an adapter payload, or a preflight BLOCKED result."""
        ...

    def complete(self, context: ExecutionContext, record: dict,
                 result: ExecutionResult, control: ExecutionControl) -> dict:
        """Validate actual artifacts and persist atomically using the Run Store."""
        ...


_PROGRESS = {
    "host_starting": "正在启动已绑定 Agent Host。",
    "host_running": "Agent Host 正在执行固定 Skill。",
    "host_collecting": "正在校验执行结果与产物。",
}


class RunControl:
    def __init__(self, store: RunStore, run_id: str, worker_id: str, query_available: bool):
        self.store = store
        self.run_id = run_id
        self.worker_id = worker_id
        self.query_available = query_available
        self.next_heartbeat = 0.0
        self.last_stage = None

    def checkpoint(self) -> None:
        if self.store.get_run(self.run_id)["execution_status"] == "cancel_requested":
            raise AgentCancelled()
        if time.monotonic() >= self.next_heartbeat:
            self.store.heartbeat(self.run_id, self.worker_id, lease_seconds=30)
            if self.query_available:
                self.store.announce_query_worker(self.worker_id)
            self.next_heartbeat = time.monotonic() + 5

    def progress(self, stage: Stage) -> None:
        # Fixed messages only: never persist raw CLI output, source, or secrets.
        if stage not in _PROGRESS:
            raise ValueError("未知 Agent 执行阶段")
        self.checkpoint()
        order = tuple(_PROGRESS)
        if self.last_stage is not None and order.index(stage) <= order.index(self.last_stage):
            return
        self.store.append_progress(self.run_id, self.worker_id, stage=stage, message=_PROGRESS[stage])
        self.last_stage = stage


class AgentWorker:
    def __init__(self, root: Path, store: RunStore, host: AgentHost, worker_id: str,
                 handlers: tuple[OperationHandler, ...]):
        self.root = root.resolve(strict=True)
        self.store = store
        self.host = host
        self.worker_id = worker_id
        self.lifecycle = WorkspaceLifecycle(self.root, store)
        self.capabilities = HostCapabilities.model_validate(host.capabilities().model_dump())
        self.handlers = {handler.operation: handler for handler in handlers}
        if len(self.handlers) != len(handlers):
            raise ValueError("重复 operation handler")
        # Intentionally fail closed. Candidate checkout, OS isolation, and Lint
        # binding must exist before any non-Query handler can execute.
        if set(self.handlers) - {"query"}:
            raise ValueError("候选工作区强制隔离尚未实现，不允许写入型执行")
        self.operations = tuple(op for op in self.capabilities.operations if op in self.handlers)
        if not self.operations:
            raise ValueError("宿主没有可执行的 operation")

    def close(self) -> None:
        if "query" in self.operations:
            self.store.withdraw_query_worker(self.worker_id)

    def run_once(self) -> dict | None:
        if self.host.capabilities() != self.capabilities:
            self.close()
            raise ValueError("Agent Host 能力或版本已变化，必须重启 Worker")
        if "query" in self.operations:
            self.store.announce_query_worker(self.worker_id)
        self.store.interrupt_expired_leases()
        run = self.lifecycle.claim_and_prepare(self.worker_id, operations=self.operations,
                                               host=self.capabilities)
        if run is None or run["execution_status"] != "starting":
            return run
        run_id = run["run_id"]
        control = RunControl(self.store, run_id, self.worker_id, "query" in self.operations)

        try:
            record = self.lifecycle.inspect(run_id)
            if record["state"] != "ready":
                raise ValueError("Workspace 未准备完成")
            plan = record["plan"]
            if HostCapabilities.model_validate(plan["agent_host"]) != self.capabilities:
                raise ValueError("宿主与持久化计划不一致")
            operation = run["operation"]
            handler = self.handlers[operation]
            context = ExecutionContext(
                run_id=run_id, knowledge_base_id=run["knowledge_base_id"],
                operation=operation, skill_id=SKILL_IDS[operation],
                input=RunInput.model_validate(run["request"]["input"]),
                host=self.capabilities, workspace_ref=record["ref"],
                skill_commit_sha=plan["skill_commit_sha"], wiki_base_commit=plan["wiki_base_commit"],
                registry_base_commit=plan["registry_base_commit"],
                source_revisions=plan["source_revisions"], snapshot_id=plan.get("snapshot_id"),
            )
            control.checkpoint()
            self.store.mark_running(run_id, self.worker_id)
            payload = handler.prepare(context, record, control)
            if isinstance(payload, ExecutionResult):
                result = payload
                if result.outcome != "BLOCKED":
                    raise ValueError("预检只能返回 BLOCKED")
            else:
                control.progress("host_starting")
                if self.host.capabilities() != self.capabilities:
                    raise ValueError("执行前宿主能力或版本已变化")
                control.progress("host_running")
                result = self.host.execute(context, payload, control)
            result = ExecutionResult.model_validate(result)
            if result.operation != operation:
                raise ValueError("宿主结果 operation 不一致")
            control.progress("host_collecting")
            return handler.complete(context, record, result, control)
        except HostStopUnconfirmed:
            self.close()
            raise
        except AgentCancelled:
            try:
                return self.store.acknowledge_cancel(run_id, self.worker_id)
            except RunStateConflict:
                pass
        except Exception:
            try:
                if self.store.get_run(run_id)["execution_status"] == "cancel_requested":
                    return self.store.acknowledge_cancel(run_id, self.worker_id)
                return self.store.fail_run(
                    run_id, self.worker_id, message="Agent 执行失败；请检查宿主、固定版本与执行租约。"
                )
            except RunStateConflict:
                pass
        self.store.interrupt_expired_leases()
        return self.store.get_run(run_id)
