from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .models import KnowledgeBase
from .paths import PathPolicyError, resolve_workspace_path


class ResourceCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource: str
    locator: str
    status: Literal["ok", "warning", "error"]
    message: str
    access_mode: str | None = None


class KnowledgeBaseValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "attention"]
    checks: list[ResourceCheck]
    error_count: int
    warning_count: int


def _error(resource: str, locator: str, message: str) -> ResourceCheck:
    return ResourceCheck(resource=resource, locator=locator, status="error", message=message)


def validate_knowledge_base(knowledge_base: KnowledgeBase, workspace_root: Path) -> KnowledgeBaseValidation:
    try:
        path = resolve_workspace_path(workspace_root, knowledge_base.path)
        if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
            raise PathPolicyError("Wiki 路径必须为可读取目录")
        check = ResourceCheck(resource="Wiki", locator=knowledge_base.path, status="ok",
                              message="Wiki 目录可读取", access_mode="read_only")
    except (PathPolicyError, OSError) as error:
        check = _error("Wiki", knowledge_base.path, str(error))
    return KnowledgeBaseValidation(status="ready" if check.status == "ok" else "attention",
                                   checks=[check], error_count=int(check.status == "error"), warning_count=0)
