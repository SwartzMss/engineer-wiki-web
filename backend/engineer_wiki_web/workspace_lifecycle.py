from __future__ import annotations

import json
from pathlib import Path

from .git import inspect_repository, resolve_commit
from .models import KnowledgeBase
from .paths import resolve_workspace_path
from .reader import read_published_snapshot
from .run_store import RunStore, RunStateConflict
from .workspace import WorkspaceManager, WorkspaceError


class WorkspaceLifecycle:
    """Prepare and inspect immutable inputs for read-only Wiki Query only."""

    def __init__(self, root: Path, store: RunStore):
        self.root = root.resolve(strict=True)
        self.store = store
        self.manager = WorkspaceManager(self.root)

    def _repo(self, locator: str) -> Path:
        path = resolve_workspace_path(self.root, locator)
        inspect_repository(path, self.root)
        return path

    def claim_and_prepare(self, worker_id: str) -> dict | None:
        run = self.store.claim_next_run(worker_id, lease_seconds=3600)
        if run is None:
            return None
        run_id = run["run_id"]
        try:
            request, config = self.store.workspace_inputs(run_id, worker_id)
            if request["operation"] != "query" or set(request["input"]) != {"question"}:
                raise WorkspaceError("Web 只执行不带 Source 范围的只读 Wiki Query")
            kb = KnowledgeBase.model_validate(config)
            snapshot = read_published_snapshot(kb, self.root)
            wiki = snapshot["wiki_commit_sha"]
            skill = resolve_commit(self._repo(kb.skill.repository), kb.skill.commit_sha)
            plan = {
                "source_revisions": {},
                "wiki_base_commit": wiki,
                "registry_base_commit": None,
                "skill_commit_sha": skill,
                "snapshot_id": snapshot["snapshot_id"],
            }
            self.store.reserve_workspace(run_id, worker_id, plan)
            self.manager.prepare(
                run_id=run_id,
                knowledge_base=kb,
                wiki_base_commit=wiki,
            )
            self.store.mark_workspace_ready(run_id, worker_id)
        except Exception:
            status = self.store.get_run(run_id)["execution_status"]
            try:
                if status == "cancel_requested":
                    self.store.acknowledge_cancel(run_id, worker_id)
                elif status == "starting":
                    self.store.fail_run(
                        run_id, worker_id,
                        message="Query 输入准备失败；请检查已发布 Wiki 和固定 Skill 版本。",
                    )
                elif status != "interrupted":
                    raise
            except RunStateConflict:
                self.store.interrupt_expired_leases()
        return self.store.get_run(run_id)

    def inspect(self, run_id: str) -> dict:
        """Verify only the fixed read-only Skill and Wiki worktrees."""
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
        if (
            manifest.get("run_id") != run_id
            or manifest.get("manifest_version") != 1
            or manifest.get("knowledge_base_id") != kb.knowledge_base_id
            or manifest.get("operation") != "query"
            or manifest.get("wiki_base_commit") != plan["wiki_base_commit"]
            or manifest.get("source_revisions") != {}
            or plan["source_revisions"] != {}
            or plan["registry_base_commit"] is not None
        ):
            raise WorkspaceError("Workspace manifest 与 Query 计划不一致")

        expected = {
            "skill": (kb.skill.repository, plan["skill_commit_sha"]),
            "wiki": (kb.wiki.repository, plan["wiki_base_commit"]),
        }
        seen = set()
        for item in manifest["repositories"]:
            relative = item["path"]
            if relative in seen or relative not in expected:
                raise WorkspaceError("Workspace 包含未知目录")
            seen.add(relative)
            locator, sha = expected[relative]
            if (item["locator"], item["commit_sha"], item["access"]) != (
                locator, sha, "read_only"
            ):
                raise WorkspaceError("Workspace 仓库与固定 Query 计划不一致")
            target = path / relative
            if (
                target.resolve(strict=True) != target
                or target.is_mount()
                or any(parent.is_mount() for parent in target.parents if parent.is_relative_to(path))
            ):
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
        self.manager.cleanup(run_id)
        self.store.mark_workspace_cleaned(run_id)
