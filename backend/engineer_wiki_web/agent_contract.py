"""Internal Agent Host boundary; never accepts browser-provided commands or paths."""
from __future__ import annotations

from typing import Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .query_contract import HostAnswer
from .run_models import RunCreateRequest, RunInput

Operation = Literal["init", "query", "ingest", "update", "lint"]
Stage = Literal["host_starting", "host_running", "host_collecting"]
_SHA = r"^[0-9a-f]{40}$"
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"
SKILL_IDS = {operation: "wiki-" + operation for operation in ("init", "query", "ingest", "update", "lint")}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HostCapabilities(ContractModel):
    host_id: str = Field(pattern=_ID)
    version: str = Field(pattern=_ID)
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def unique_operations(self):
        if len(set(self.operations)) != len(self.operations):
            raise ValueError("宿主 operation 不能重复")
        return self


class ExecutionContext(ContractModel):
    run_id: str = Field(pattern=r"^run_[0-9a-f]{32}$")
    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    operation: Operation
    skill_id: str
    input: RunInput
    host: HostCapabilities
    workspace_ref: str
    skill_commit_sha: str = Field(pattern=_SHA)
    wiki_base_commit: str = Field(pattern=_SHA)
    registry_base_commit: str | None = Field(pattern=_SHA)
    source_revisions: dict[str, str]
    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def check_binding(self):
        import re

        if self.operation not in self.host.operations or self.skill_id != SKILL_IDS[self.operation]:
            raise ValueError("宿主能力或 Skill ID 与 operation 不一致")
        if self.workspace_ref != "runtime/workspaces/" + self.run_id:
            raise ValueError("Workspace 引用未绑定当前 Run")
        if any(not re.fullmatch(_ID, k) or not re.fullmatch(_SHA, v)
               for k, v in self.source_revisions.items()):
            raise ValueError("Source 版本绑定无效")
        if self.operation == "query":
            if self.snapshot_id is None or self.registry_base_commit is not None:
                raise ValueError("Query 必须绑定已发布快照")
        elif self.snapshot_id is not None or self.registry_base_commit is None:
            raise ValueError("写入任务必须绑定候选基线")
        RunCreateRequest(contract_version="1", idempotency_key=self.run_id,
                         knowledge_base_id=self.knowledge_base_id, operation=self.operation,
                         input=self.input)
        return self


class CandidateArtifact(ContractModel):
    """Untrusted locator proposal, not an accepted or verified artifact."""
    role: Literal["wiki", "registry", "output"]
    path: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def check_path(self):
        from .run_models import _validate_repo_relative_path

        if _validate_repo_relative_path(self.path) != self.path or self.path.endswith("/"):
            raise ValueError("候选产物必须是规范的相对文件路径")
        if ".git" in self.path.lower().split("/"):
            raise ValueError("禁止将 Git 元数据作为候选产物")
        return self


class ExecutionResult(ContractModel):
    operation: Operation
    outcome: Literal["PASS", "PARTIAL", "BLOCKED", "FAIL"]
    query: HostAnswer | None = None
    artifacts: tuple[CandidateArtifact, ...] = Field(default=(), max_length=256)

    @model_validator(mode="after")
    def check_result(self):
        if self.operation == "query":
            if self.query is None or self.query.outcome != self.outcome or self.artifacts:
                raise ValueError("Query 结果不得包含写入产物")
        elif self.query is not None:
            raise ValueError("候选工作流不得返回 Query 结果")
        if len({(a.role, a.path) for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("候选产物不能重复")
        return self


class AgentCancelled(Exception):
    pass


class HostStopUnconfirmed(RuntimeError):
    """A host cannot confirm local termination. Never certify completion."""


class ExecutionControl(Protocol):
    def checkpoint(self) -> None: ...
    def progress(self, stage: Stage) -> None: ...


class AgentHost(Protocol):
    def capabilities(self) -> HostCapabilities: ...
    def execute(self, context: ExecutionContext, payload: dict,
                control: ExecutionControl) -> ExecutionResult:
        """Return or raise only after confirmed stop; otherwise raise HostStopUnconfirmed."""
        ...
