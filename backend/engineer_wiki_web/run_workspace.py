from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .models import KnowledgeBase
from .run_store import RunStore
from .workspace import PreparedWorkspace, WorkspaceError, WorkspaceManager


_SUPPORTED_OPERATIONS = {"init", "query", "ingest", "update"}


class RunCancelled(WorkspaceError):
    """Raised when a Run is cancelled before Workspace handoff completes."""


@dataclass(frozen=True)
class ClaimedWorkspaceRun:
    run: dict
    workspace: PreparedWorkspace


class RunWorkspaceCoordinator:
    """Coordinates Run leases and durable per-Run Workspace lifecycles.

    A Worker must use this coordinator instead of calling RunStore.claim_next_run
    directly. It deliberately does not start an Agent Host or execute a Skill.
    """

    def __init__(
        self,
        workspace_root: Path,
        *,
        store: RunStore | None = None,
        manager: WorkspaceManager | None = None,
    ) -> None:
        self.workspace_root = workspace_root.resolve(strict=True)
        self.store = store or RunStore.for_workspace(self.workspace_root)
        self.manager = manager or WorkspaceManager(self.workspace_root)

    def _acknowledge_cancel_if_requested(
        self,
        run_id: str,
        worker_id: str,
    ) -> bool:
        context = self.store.get_execution_context(run_id, worker_id)
        if context["run"]["execution_status"] != "cancel_requested":
            return False
        self.store.acknowledge_cancel(run_id, worker_id)
        self.cleanup_pending_workspaces(worker_id)
        return True

    def claim_next_run(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 300,
    ) -> ClaimedWorkspaceRun | None:
        run = self.store.claim_next_run(
            worker_id,
            lease_seconds=lease_seconds,
            supported_operations=_SUPPORTED_OPERATIONS,
        )
        if run is None:
            return None
        return self._prepare_claimed_run(run["run_id"], worker_id)

    def _prepare_claimed_run(
        self,
        run_id: str,
        worker_id: str,
    ) -> ClaimedWorkspaceRun:
        try:
            context = self.store.get_execution_context(run_id, worker_id)
            run = context["run"]
            knowledge_base = KnowledgeBase.model_validate(context["config_snapshot"])
            execution_context = context["execution_context"]

            heartbeat = lambda: self.store.heartbeat(run_id, worker_id)
            if execution_context is None:
                execution_context = self.manager.resolve_execution_plan(
                    knowledge_base=knowledge_base,
                    operation=run["operation"],
                    request=context["request"],
                    heartbeat=heartbeat,
                )
                self.store.begin_workspace_preparation(
                    run_id,
                    worker_id,
                    execution_context=execution_context,
                    relative_path=self.manager.workspace_relative_path(run_id),
                )
                context = self.store.get_execution_context(run_id, worker_id)
                execution_context = context["execution_context"]

            workspace_state = context["run"]["workspace"]
            if workspace_state["status"] == "ready":
                prepared = self.manager.inspect(
                    run_id,
                    expected_manifest_sha256=workspace_state["manifest_sha256"],
                    expected_execution_context=execution_context,
                    expected_knowledge_base_id=run["knowledge_base_id"],
                    expected_operation=run["operation"],
                    heartbeat=heartbeat,
                )
            elif workspace_state["status"] == "preparing":
                run_root = self.manager.workspaces_root / run_id
                if not run_root.exists():
                    prepared = self.manager.prepare(
                        run_id=run_id,
                        knowledge_base=knowledge_base,
                        operation=run["operation"],
                        source_revisions=execution_context["source_revisions"],
                        wiki_base_commit=execution_context["wiki_base_commit"],
                        registry_base_commit=execution_context["registry_base_commit"],
                        heartbeat=heartbeat,
                    )
                prepared = self.manager.inspect(
                    run_id,
                    expected_execution_context=execution_context,
                    expected_knowledge_base_id=run["knowledge_base_id"],
                    expected_operation=run["operation"],
                    heartbeat=heartbeat,
                )
                self.store.mark_workspace_ready(
                    run_id,
                    worker_id,
                    relative_path=self.manager.workspace_relative_path(run_id),
                    manifest_sha256=self.manager.manifest_digest(prepared),
                )
            else:
                raise WorkspaceError(
                    f"Run Workspace 状态不允许准备：{workspace_state['status']}"
                )

            running = self.store.mark_running(run_id, worker_id)
            if self._acknowledge_cancel_if_requested(run_id, worker_id):
                raise RunCancelled("Run cancelled while preparing its Workspace")
            return ClaimedWorkspaceRun(run=running, workspace=prepared)
        except RunCancelled:
            raise
        except Exception as error:
            # Keep implementation details and local absolute paths out of Run
            # events. WorkspaceManager rolls back failures it observes directly;
            # interrupted partial workspaces remain fail-closed for inspection.
            safe_message = f"Workspace preparation failed: {type(error).__name__}"
            try:
                if self._acknowledge_cancel_if_requested(run_id, worker_id):
                    raise RunCancelled("Run cancelled while preparing its Workspace") from error
                current = self.store.get_execution_context(run_id, worker_id)
                if current["run"]["workspace"]["status"] in {"preparing", "failed"}:
                    self.store.mark_workspace_failed(
                        run_id, worker_id, message=safe_message
                    )
                self.store.fail_run(run_id, worker_id, message=safe_message)
            except RunCancelled:
                raise
            except Exception:
                # A lost lease must never let the old worker mutate the Run.
                pass
            self.cleanup_pending_workspaces(worker_id)
            raise WorkspaceError(safe_message) from error

    def recover_interrupted_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 300,
    ) -> ClaimedWorkspaceRun:
        self.store.claim_interrupted_run(
            run_id, worker_id, lease_seconds=lease_seconds
        )
        try:
            context = self.store.get_execution_context(run_id, worker_id)
            workspace_state = context["run"]["workspace"]
            heartbeat = lambda: self.store.heartbeat(run_id, worker_id)
            prepared = self.manager.inspect(
                run_id,
                expected_manifest_sha256=workspace_state["manifest_sha256"],
                expected_execution_context=context["execution_context"],
                expected_knowledge_base_id=context["run"]["knowledge_base_id"],
                expected_operation=context["run"]["operation"],
                heartbeat=heartbeat,
            )
            running = self.store.mark_running(run_id, worker_id)
            if self._acknowledge_cancel_if_requested(run_id, worker_id):
                raise RunCancelled("Run cancelled during Workspace recovery")
            return ClaimedWorkspaceRun(run=running, workspace=prepared)
        except RunCancelled:
            raise
        except Exception as error:
            safe_message = f"Workspace recovery blocked: {type(error).__name__}"
            try:
                if self._acknowledge_cancel_if_requested(run_id, worker_id):
                    raise RunCancelled("Run cancelled during Workspace recovery") from error
                self.store.fail_run(run_id, worker_id, message=safe_message)
            except RunCancelled:
                raise
            except Exception:
                pass
            self.cleanup_pending_workspaces(worker_id)
            raise WorkspaceError(safe_message) from error

    def heartbeat(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 300,
    ) -> dict:
        return self.store.heartbeat(
            run_id, worker_id, lease_seconds=lease_seconds
        )

    def complete_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        outcome: str,
    ) -> dict:
        self.store.complete_run(run_id, worker_id, outcome=outcome)
        self.cleanup_pending_workspaces(worker_id)
        return self.store.get_run(run_id)

    def fail_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        message: str,
    ) -> dict:
        self.store.fail_run(run_id, worker_id, message=message)
        self.cleanup_pending_workspaces(worker_id)
        return self.store.get_run(run_id)

    def acknowledge_cancel(self, run_id: str, worker_id: str) -> dict:
        self.store.acknowledge_cancel(run_id, worker_id)
        self.cleanup_pending_workspaces(worker_id)
        return self.store.get_run(run_id)

    def cleanup_pending_workspaces(self, cleanup_owner: str) -> int:
        """Retry terminal Run cleanup; failures stay queued for a later pass."""
        cleaned = 0
        while True:
            claim = self.store.claim_next_workspace_cleanup(cleanup_owner)
            if claim is None:
                return cleaned
            try:
                self.manager.cleanup(
                    claim["run_id"],
                    expected_manifest_sha256=claim["manifest_sha256"],
                    heartbeat=lambda: self.store.heartbeat_workspace_cleanup(
                        claim["run_id"], cleanup_owner
                    ),
                )
                self.store.mark_workspace_cleaned(
                    claim["run_id"], cleanup_owner
                )
                cleaned += 1
            except Exception as error:
                try:
                    self.store.release_workspace_cleanup(
                        claim["run_id"],
                        cleanup_owner,
                        message=f"Workspace cleanup deferred: {type(error).__name__}",
                    )
                except Exception:
                    # A different cleaner may already own the expired lease.
                    pass
                return cleaned
