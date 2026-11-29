from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
import uuid
from dataclasses import dataclass
from pathlib import Path

from .git import GitValidationError, inspect_repository, verify_commit_available
from .models import KnowledgeBase
from .paths import PathPolicyError, resolve_workspace_path

_RUN_ID_RE = re.compile(r"^run_[0-9a-f]{32}$")
_BINDING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MANIFEST_NAME = "workspace.json"


class WorkspaceError(RuntimeError):
    pass


@dataclass(frozen=True)
class WorkspaceRepository:
    role: str
    locator: str
    repository: Path
    path: Path
    commit_sha: str
    access: str


@dataclass(frozen=True)
class PreparedWorkspace:
    run_id: str
    root: Path
    manifest_path: Path
    repositories: tuple[WorkspaceRepository, ...]


def _run_git(repository: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repository), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError as error:
        raise WorkspaceError("未找到 Git") from error
    except subprocess.TimeoutExpired as error:
        raise WorkspaceError("Git Worktree 操作超时") from error
    if result.returncode != 0:
        raise WorkspaceError("Git Worktree 操作失败")
    return result.stdout.strip()


def _make_tree_read_only(root: Path) -> None:
    """Best-effort filesystem permissions; not an OS sandbox boundary."""
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in directories + files:
            item = current_path / name
            if item.is_symlink():
                raise WorkspaceError("只读工作区包含符号链接，拒绝准备")
        for name in files:
            (current_path / name).chmod(0o444)
        for name in directories:
            (current_path / name).chmod(0o555)
    root.chmod(0o555)


class WorkspaceManager:
    """Creates run-owned detached Git worktrees under the authorized workspace."""

    def __init__(self, workspace_root: Path) -> None:
        try:
            self.workspace_root = workspace_root.resolve(strict=True)
            if not self.workspace_root.is_dir():
                raise WorkspaceError("授权工作区根目录不是目录")
            runtime_root = self.workspace_root / "runtime"
            if runtime_root.is_symlink():
                raise WorkspaceError("runtime 目录不能是符号链接")
            runtime_root.mkdir(mode=0o700, exist_ok=True)
            runtime_root = runtime_root.resolve(strict=True)
            if not runtime_root.is_relative_to(self.workspace_root) or runtime_root.is_mount():
                raise WorkspaceError("runtime 目录超出授权工作区边界")

            self.workspaces_root = runtime_root / "workspaces"
            if self.workspaces_root.is_symlink():
                raise WorkspaceError("workspaces 目录不能是符号链接")
            self.workspaces_root.mkdir(mode=0o700, exist_ok=True)
            resolved = self.workspaces_root.resolve(strict=True)
            if (
                not resolved.is_relative_to(self.workspace_root)
                or resolved.is_mount()
                or not resolved.is_dir()
            ):
                raise WorkspaceError("Workspace 根目录超出授权工作区边界")
            self.workspaces_root = resolved
        except (OSError, PathPolicyError) as error:
            raise WorkspaceError("无法准备授权 Workspace 目录") from error

    def _repository(self, locator: str) -> tuple[Path, GitRepositoryInfo]:
        try:
            path = resolve_workspace_path(self.workspace_root, locator)
            info = inspect_repository(path, workspace_root=self.workspace_root)
        except (PathPolicyError, GitValidationError, OSError) as error:
            raise WorkspaceError(f"仓库配置无效：{type(error).__name__}") from error
        return path, info

    @staticmethod
    def _fixed_commit(repository: Path, commit_sha: str) -> str:
        if not isinstance(commit_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit_sha):
            raise WorkspaceError("Revision 必须是完整 40 位 SHA")
        try:
            return verify_commit_available(repository, commit_sha)
        except GitValidationError as error:
            raise WorkspaceError("固定 Revision 在本地仓库中不可用") from error

    def _add_worktree(
        self,
        *,
        source_repository: Path,
        locator: str,
        target: Path,
        commit_sha: str,
        role: str,
        access: str,
    ) -> WorkspaceRepository:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            raise WorkspaceError("Run Workspace 目标目录已存在")
        _run_git(source_repository, "worktree", "add", "--detach", str(target), commit_sha)
        try:
            info = inspect_repository(target, workspace_root=self.workspace_root)
            if info.head_sha != commit_sha:
                raise WorkspaceError("创建的 Worktree HEAD 与固定 commit 不一致")
            if access == "read_only":
                _make_tree_read_only(target)
        except Exception:
            try:
                self._remove_worktree(source_repository, target)
            except Exception:
                pass
            raise
        return WorkspaceRepository(
            role=role,
            locator=locator,
            repository=source_repository,
            path=target,
            commit_sha=commit_sha,
            access=access,
        )

    def prepare(
        self,
        *,
        run_id: str,
        knowledge_base: KnowledgeBase,
        operation: str,
        source_revisions: Mapping[str, str],
        wiki_base_commit: str,
        registry_base_commit: str | None = None,
    ) -> PreparedWorkspace:
        if not _RUN_ID_RE.fullmatch(run_id):
            raise WorkspaceError("run_id 格式无效")
        if operation not in {"init", "query", "ingest", "update"}:
            raise WorkspaceError("当前 Workspace Manager 不支持该 operation")

        configured_sources = {item.source_binding_id: item for item in knowledge_base.sources}
        if set(source_revisions) - set(configured_sources):
            raise WorkspaceError("Source Revision 包含未配置的 Source Binding")
        if operation in {"init", "ingest", "update"} and not source_revisions:
            raise WorkspaceError("写入型 Run 必须固定至少一个 Source Revision")
        if operation == "query" and not source_revisions:
            source_revisions = {}
        if not re.fullmatch(r"[0-9a-fA-F]{40}", wiki_base_commit):
            raise WorkspaceError("Wiki base commit 必须是完整 40 位 SHA")
        if operation in {"init", "ingest", "update"} and (
            registry_base_commit is None
            or not re.fullmatch(r"[0-9a-fA-F]{40}", registry_base_commit)
        ):
            raise WorkspaceError("写入型 Run 必须固定 Registry base commit")

        run_root = self.workspaces_root / run_id
        if run_root.exists() or run_root.is_symlink():
            raise WorkspaceError("该 Run 的 Workspace 已存在；不得覆盖或复用未知目录")
        run_root.mkdir(mode=0o700)
        created: list[WorkspaceRepository] = []
        try:
            skill_repo, _ = self._repository(knowledge_base.skill.repository)
            skill_sha = self._fixed_commit(skill_repo, knowledge_base.skill.commit_sha)
            created.append(self._add_worktree(
                source_repository=skill_repo,
                locator=knowledge_base.skill.repository,
                target=run_root / "skill",
                commit_sha=skill_sha,
                role="skill",
                access="read_only",
            ))

            selected_sources = [
                configured_sources[binding_id]
                for binding_id in sorted(source_revisions)
            ]
            for binding in selected_sources:
                if not _BINDING_ID_RE.fullmatch(binding.source_binding_id):
                    raise WorkspaceError("Source Binding ID 格式无效")
                source_repo, _ = self._repository(binding.repository)
                source_sha = self._fixed_commit(
                    source_repo, source_revisions[binding.source_binding_id]
                )
                created.append(self._add_worktree(
                    source_repository=source_repo,
                    locator=binding.repository,
                    target=run_root / "sources" / binding.source_binding_id,
                    commit_sha=source_sha,
                    role=f"source:{binding.source_binding_id}",
                    access="read_only",
                ))

            wiki_repo, _ = self._repository(knowledge_base.wiki.repository)
            wiki_sha = self._fixed_commit(wiki_repo, wiki_base_commit)
            wiki_access = "read_only" if operation in {"query", "lint"} else "candidate"
            created.append(self._add_worktree(
                source_repository=wiki_repo,
                locator=knowledge_base.wiki.repository,
                target=run_root / "wiki",
                commit_sha=wiki_sha,
                role="wiki",
                access=wiki_access,
            ))

            if operation in {"init", "ingest", "update"}:
                registry_repo, _ = self._repository(knowledge_base.wiki.registry)
                registry_sha = self._fixed_commit(registry_repo, registry_base_commit)
                created.append(self._add_worktree(
                    source_repository=registry_repo,
                    locator=knowledge_base.wiki.registry,
                    target=run_root / "registry",
                    commit_sha=registry_sha,
                    role="registry",
                    access="candidate",
                ))

            manifest = {
                "manifest_version": 1,
                "run_id": run_id,
                "knowledge_base_id": knowledge_base.knowledge_base_id,
                "operation": operation,
                "wiki_base_commit": wiki_sha,
                "source_revisions": {
                    binding_id: source_revisions[binding_id]
                    for binding_id in sorted(source_revisions)
                },
                "repositories": [
                    {
                        "role": item.role,
                        "locator": item.locator,
                        "path": item.path.relative_to(run_root).as_posix(),
                        "commit_sha": item.commit_sha,
                        "access": item.access,
                    }
                    for item in created
                ],
            }
            manifest_path = run_root / _MANIFEST_NAME
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
            manifest_path.chmod(0o600)
            run_root.chmod(0o700)
            return PreparedWorkspace(
                run_id=run_id,
                root=run_root,
                manifest_path=manifest_path,
                repositories=tuple(created),
            )
        except Exception:
            for item in reversed(created):
                try:
                    self._remove_worktree(item.repository, item.path)
                except Exception:
                    pass
            try:
                shutil.rmtree(run_root)
            except OSError:
                pass
            raise

    @staticmethod
    def _remove_worktree(repository: Path, target: Path) -> None:
        for current, directories, files in os.walk(target, followlinks=False):
            current_path = Path(current)
            if any((current_path / name).is_symlink() for name in directories + files):
                raise WorkspaceError("拒绝清理包含符号链接的 Worktree")
            for name in files:
                (current_path / name).chmod(0o600)
            for name in directories:
                (current_path / name).chmod(0o700)
        target.chmod(0o700)
        _run_git(repository, "worktree", "remove", "--force", str(target))

    def cleanup(self, run_id: str) -> None:
        if not _RUN_ID_RE.fullmatch(run_id):
            raise WorkspaceError("run_id 格式无效")
        run_root = self.workspaces_root / run_id
        if run_root.is_symlink() or not run_root.is_dir():
            raise WorkspaceError("Run Workspace 不存在或不是普通目录")
        for current, directories, files in os.walk(run_root, followlinks=False):
            current_path = Path(current)
            if any((current_path / name).is_symlink() for name in directories + files):
                raise WorkspaceError("Workspace 包含符号链接，拒绝清理")
        manifest_path = run_root / _MANIFEST_NAME
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise WorkspaceError("缺少可信 Workspace manifest，拒绝清理")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise WorkspaceError("Workspace manifest 无法读取") from error
        if (
            manifest.get("manifest_version") != 1
            or manifest.get("run_id") != run_id
            or not isinstance(manifest.get("repositories"), list)
        ):
            raise WorkspaceError("Workspace manifest 身份或结构无效")

        targets: list[tuple[Path, Path]] = []
        for item in manifest["repositories"]:
            relative = item.get("path")
            if (
                not isinstance(relative, str)
                or relative not in {"skill", "wiki", "registry"}
                and not re.fullmatch(r"sources/[A-Za-z0-9][A-Za-z0-9._-]{0,127}", relative)
            ):
                raise WorkspaceError("Workspace manifest 包含未授权路径")
            candidate = run_root / relative
            if candidate.is_symlink():
                raise WorkspaceError("Workspace manifest 指向符号链接")
            target = candidate.resolve(strict=True)
            if not target.is_relative_to(run_root.resolve(strict=True)):
                raise WorkspaceError("Workspace manifest 路径超出 Run Workspace")
            locator = item.get("locator")
            if not isinstance(locator, str):
                raise WorkspaceError("Workspace manifest 缺少仓库 Locator")
            repository, _ = self._repository(locator)
            targets.append((repository, target))

        for repository, target in reversed(targets):
            self._remove_worktree(repository, target)
        shutil.rmtree(run_root)
