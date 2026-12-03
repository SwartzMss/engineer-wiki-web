from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .git import GitValidationError, inspect_repository, resolve_commit, verify_commit_available
from .models import DirectoryKnowledgeBase, KnowledgeBase
from .paths import PathPolicyError, resolve_workspace_path


class ResourceCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource: str
    locator: str
    status: Literal["ok", "warning", "error"]
    message: str
    repository_head_sha: str | None = None
    resolved_commit_sha: str | None = None
    access_mode: str | None = None


class KnowledgeBaseValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "attention"]
    checks: list[ResourceCheck]
    error_count: int
    warning_count: int


def _error(resource: str, locator: str, message: str) -> ResourceCheck:
    return ResourceCheck(resource=resource, locator=locator, status="error", message=message)


def _validate_git_resource(
    *,
    workspace_root: Path,
    resource: str,
    locator: str,
    revision_selector: str | None = None,
    pinned_commit: str | None = None,
    target_branch: str | None = None,
) -> ResourceCheck:
    try:
        path = resolve_workspace_path(workspace_root, locator)
        info = inspect_repository(path, workspace_root=workspace_root)
        if not os.access(path, os.R_OK | os.X_OK):
            raise GitValidationError("当前进程没有仓库读取权限")
        if resource == "Wiki" and not os.access(info.git_common_dir, os.W_OK):
            raise GitValidationError("Wiki 仓库的 Git 元数据目录不可写")

        resolved_commit: str | None = None
        if pinned_commit:
            resolved_commit = verify_commit_available(path, pinned_commit)
            message = "Git 仓库有效，配置的固定 Skill commit 在本地可用"
        elif revision_selector:
            resolved_commit = resolve_commit(path, revision_selector)
            message = "Git 仓库有效，Source Revision 已解析为不可变 commit"
        elif target_branch:
            resolved_commit = resolve_commit(path, target_branch)
            message = "Git 仓库有效，目标分支可解析"
        else:
            message = "Git 仓库有效"

        return ResourceCheck(
            resource=resource,
            locator=locator,
            status="ok",
            message=message,
            repository_head_sha=info.head_sha,
            resolved_commit_sha=resolved_commit,
            access_mode=(
                "read_only" if resource.startswith("Source") or resource == "Skill"
                else "read_write" if resource == "Wiki"
                else None
            ),
        )
    except (PathPolicyError, GitValidationError, OSError) as error:
        return _error(resource, locator, str(error))


def _validate_registry(workspace_root: Path, locator: str) -> ResourceCheck:
    try:
        path = resolve_workspace_path(workspace_root, locator)
        if not path.is_dir():
            return _error("Registry", locator, "Registry 路径不是目录")
        if not os.access(path, os.R_OK | os.X_OK):
            return _error("Registry", locator, "当前进程没有 Registry 读取权限")
        if not os.access(path, os.W_OK):
            return _error("Registry", locator, "当前进程没有 Registry 写入权限")

        registry_file = path / "registry.yaml"
        if registry_file.is_symlink() or registry_file.exists():
            try:
                resolved_registry_file = registry_file.resolve(strict=True)
            except OSError:
                return _error("Registry", locator, "registry.yaml 是失效链接或无法解析")
            if not resolved_registry_file.is_relative_to(workspace_root.resolve()):
                return _error("Registry", locator, "registry.yaml 解析后超出授权工作区")
            if not resolved_registry_file.is_file():
                return _error("Registry", locator, "registry.yaml 不是普通文件")
            current = resolved_registry_file.parent
            while current != workspace_root.resolve():
                if current.is_mount():
                    return _error("Registry", locator, "registry.yaml 路径经过工作区内部挂载点")
                current = current.parent

        if not registry_file.is_file():
            return ResourceCheck(
                resource="Registry",
                locator=locator,
                status="warning",
                message="目录可读写，但尚未发现 registry.yaml；该 Registry 可能尚未初始化",
            )
        if not os.access(registry_file, os.R_OK):
            return _error("Registry", locator, "registry.yaml 不可读取")
        return ResourceCheck(
            resource="Registry",
            locator=locator,
            status="ok",
            message="Registry 目录和 registry.yaml 可读取，目录可写",
        )
    except (PathPolicyError, OSError) as error:
        return _error("Registry", locator, str(error))


def validate_knowledge_base(knowledge_base: KnowledgeBase | DirectoryKnowledgeBase, workspace_root: Path) -> KnowledgeBaseValidation:
    if isinstance(knowledge_base, DirectoryKnowledgeBase):
        try:
            path = resolve_workspace_path(workspace_root, knowledge_base.path)
            if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
                raise PathPolicyError("Wiki 路径必须为可读取目录")
            check = ResourceCheck(resource="Wiki", locator=knowledge_base.path, status="ok",
                                  message="Wiki 目录可读取，无需 Git 或 Skill", access_mode="read_only")
        except (PathPolicyError, OSError) as error:
            check = _error("Wiki", knowledge_base.path, str(error))
        return KnowledgeBaseValidation(status="ready" if check.status == "ok" else "attention",
                                       checks=[check], error_count=int(check.status == "error"), warning_count=0)
    checks = [
        _validate_git_resource(
            workspace_root=workspace_root,
            resource="Wiki",
            locator=knowledge_base.wiki.repository,
            target_branch=knowledge_base.wiki.target_branch,
        ),
        _validate_git_resource(
            workspace_root=workspace_root,
            resource="Skill",
            locator=knowledge_base.skill.repository,
            pinned_commit=knowledge_base.skill.commit_sha,
        ),
    ]

    for source in knowledge_base.sources:
        checks.append(
            _validate_git_resource(
                workspace_root=workspace_root,
                resource=f"Source · {source.source_binding_id}",
                locator=source.repository,
                revision_selector=source.revision_selector,
            )
        )

    checks.append(_validate_registry(workspace_root, knowledge_base.wiki.registry))

    error_count = sum(check.status == "error" for check in checks)
    warning_count = sum(check.status == "warning" for check in checks)
    return KnowledgeBaseValidation(
        status="ready" if error_count == 0 and warning_count == 0 else "attention",
        checks=checks,
        error_count=error_count,
        warning_count=warning_count,
    )
