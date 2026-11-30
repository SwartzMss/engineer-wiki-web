from __future__ import annotations

import json
from pathlib import Path

from .agent_contract import HostCapabilities
from .git import inspect_repository, resolve_commit
from .models import KnowledgeBase
from .paths import resolve_workspace_path
from .reader import read_published_snapshot
from .run_store import RunStore, RunStateConflict
from .workspace import WorkspaceManager, WorkspaceError


class WorkspaceLifecycle:
    """Internal preparation worker. No Agent execution or automatic retries."""

    def __init__(self, root: Path, store: RunStore):
        self.root = root.resolve(strict=True)
        self.store = store
        self.manager = WorkspaceManager(self.root)

    def _repo(self, locator: str) -> Path:
        path = resolve_workspace_path(self.root, locator)
        inspect_repository(path, self.root)
        return path

    def claim_and_prepare(self, worker_id: str, *, operation: str | None = None,
                          host: HostCapabilities | None = None,
                          operations: tuple[str, ...] | None = None) -> dict | None:
        if host is not None:
            requested = operations if operations is not None else ((operation,) if operation else ())
            if not requested or not set(requested).issubset(host.operations):
                raise ValueError("Worker operation 未获宿主能力授权")
        run = self.store.claim_next_run(worker_id, lease_seconds=3600, operation=operation,
                                        operations=operations)
        if run is None:
            return None
        run_id = run["run_id"]
        try:
            request, config = self.store.workspace_inputs(run_id, worker_id)
            kb = KnowledgeBase.model_validate(config)
            operation = request["operation"]
            if operation == "lint":
                raise WorkspaceError("Lint 必须绑定已冻结候选")
            data = request["input"]
            bindings = {item.source_binding_id: item for item in kb.sources}
            if operation == "init":
                selected = data.get("source_binding_ids") or list(bindings)
            elif operation == "query":
                selected = data.get("source_binding_ids", [])
            else:
                selected = [item["source_binding_id"] for item in data["source_scope"]]
            revisions = {
                key: resolve_commit(self._repo(bindings[key].repository),
                                    bindings[key].revision_selector)
                for key in selected
            }
            if operation == "query":
                snapshot = read_published_snapshot(kb, self.root)
                wiki = snapshot["wiki_commit_sha"]
                registry = None
            else:
                wiki = resolve_commit(self._repo(kb.wiki.repository),
                                      f"refs/heads/{kb.wiki.target_branch}")
                registry = inspect_repository(self._repo(kb.wiki.registry), self.root).head_sha
            plan = {"source_revisions": revisions, "wiki_base_commit": wiki,
                    "registry_base_commit": registry, "skill_commit_sha": kb.skill.commit_sha.lower()}
            if operation == "query":
                plan["snapshot_id"] = snapshot["snapshot_id"]
            if host is not None:
                plan["agent_host"] = host.model_dump(mode="json")
            self.store.reserve_workspace(run_id, worker_id, plan)
            self.manager.prepare(run_id=run_id, knowledge_base=kb, operation=operation,
                                 source_revisions=revisions, wiki_base_commit=wiki,
                                 registry_base_commit=registry)
            self.store.mark_workspace_ready(run_id, worker_id)
        except Exception:
            # Never retry or erase an uncertain candidate. A lost lease leaves
            # the durable preparation record for inspection.
            status = self.store.get_run(run_id)["execution_status"]
            try:
                if status == "cancel_requested":
                    self.store.acknowledge_cancel(run_id, worker_id)
                elif status == "starting":
                    self.store.fail_run(run_id, worker_id, message="Workspace 准备失败；保留登记供检查。")
                elif status != "interrupted":
                    raise
            except RunStateConflict:
                self.store.interrupt_expired_leases()
        return self.store.get_run(run_id)

    def inspect(self, run_id: str) -> dict:
        """Recover metadata only; never resume an interrupted execution."""
        record = self.store.workspace_record(run_id)
        if record["state"] not in {"ready", "preparing"}:
            return record
        expected_ref = f"runtime/workspaces/{run_id}"
        if record["ref"] != expected_ref:
            raise WorkspaceError("Workspace 引用无效")
        path = resolve_workspace_path(self.root, expected_ref)
        if path != self.root / expected_ref:
            raise WorkspaceError("Workspace 路径发生重定向")
        manifest_path = path / "workspace.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise WorkspaceError("Workspace manifest 缺失")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plan = record["plan"]
        kb = KnowledgeBase.model_validate(record["config"])
        if (manifest.get("run_id") != run_id
                or manifest.get("manifest_version") != 1
                or manifest.get("knowledge_base_id") != kb.knowledge_base_id
                or manifest.get("operation") != record["operation"]
                or manifest.get("wiki_base_commit") != plan["wiki_base_commit"]
                or manifest.get("source_revisions") != plan["source_revisions"]):
            raise WorkspaceError("Workspace manifest 与持久化计划不一致")
        expected = {"skill": (kb.skill.repository, plan["skill_commit_sha"]),
                    "wiki": (kb.wiki.repository, plan["wiki_base_commit"])}
        if plan["registry_base_commit"] is not None:
            expected["registry"] = (kb.wiki.registry, plan["registry_base_commit"])
        for binding in kb.sources:
            if binding.source_binding_id in plan["source_revisions"]:
                expected["sources/" + binding.source_binding_id] = (
                    binding.repository, plan["source_revisions"][binding.source_binding_id])
        seen = set()
        for item in manifest["repositories"]:
            relative = item["path"]
            if relative in seen or relative not in expected:
                raise WorkspaceError("Workspace 包含未知目录")
            seen.add(relative)
            locator, sha = expected[relative]
            if (item["locator"], item["commit_sha"]) != (locator, sha):
                raise WorkspaceError("Workspace 仓库与固定计划不一致")
            target = path / relative
            if (target.resolve(strict=True) != target or target.is_mount()
                    or any(parent.is_mount() for parent in target.parents if parent.is_relative_to(path))):
                raise WorkspaceError("Workspace 路径异常")
            actual = inspect_repository(target, self.root)
            original = inspect_repository(self._repo(locator), self.root)
            if actual.git_common_dir != original.git_common_dir or actual.head_sha != sha:
                raise WorkspaceError("Workspace Git 身份或版本变化")
        if seen != set(expected):
            raise WorkspaceError("Workspace 仓库不完整")
        return record

    def cleanup_read_only(self, run_id: str) -> None:
        record = self.inspect(run_id)
        if record["state"] == "cleaned":
            return
        self.store.begin_workspace_cleanup(run_id)
        # Failure deliberately leaves 'cleaning' for manual reconciliation.
        self.manager.cleanup(run_id)
        self.store.mark_workspace_cleaned(run_id)
