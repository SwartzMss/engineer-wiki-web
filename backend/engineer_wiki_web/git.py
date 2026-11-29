from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

_SHA1_RE = re.compile(r"^[0-9a-fA-F]{40}$")


class GitValidationError(ValueError):
    pass


@dataclass(frozen=True)
class GitRepositoryInfo:
    repository_root: Path
    git_common_dir: Path
    head_sha: str


def _run_git(repository: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repository), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except FileNotFoundError as error:
        raise GitValidationError("未找到 Git，请先安装 Git 并确保其位于 PATH 中") from error
    except subprocess.TimeoutExpired as error:
        raise GitValidationError("Git 操作超时") from error

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "Git 命令执行失败"
        raise GitValidationError(detail[:500])
    return result.stdout.strip()


def inspect_repository(path: Path, workspace_root: Path | None = None) -> GitRepositoryInfo:
    if not path.is_dir():
        raise GitValidationError("仓库路径不是目录")
    try:
        is_work_tree = _run_git(path, "rev-parse", "--is-inside-work-tree")
        root_text = _run_git(path, "rev-parse", "--show-toplevel")
        common_dir_text = _run_git(path, "rev-parse", "--git-common-dir")
        head_sha = _run_git(path, "rev-parse", "--verify", "HEAD^{commit}")
    except GitValidationError:
        raise

    if is_work_tree != "true":
        raise GitValidationError("仅支持非 bare Git 工作区")

    repository_root = Path(root_text).resolve()
    if repository_root != path.resolve():
        raise GitValidationError("配置路径不是 Git 仓库根目录")

    common_dir = Path(common_dir_text)
    if not common_dir.is_absolute():
        common_dir = repository_root / common_dir
    common_dir = common_dir.resolve()
    if not common_dir.is_dir():
        raise GitValidationError("Git 元数据目录不存在")
    if workspace_root is not None:
        authorized_root = workspace_root.resolve()
        if not common_dir.is_relative_to(authorized_root):
            raise GitValidationError("Git 元数据目录超出授权工作区")
        current = common_dir
        while current != authorized_root:
            if current.is_mount():
                raise GitValidationError("Git 元数据目录经过工作区内部挂载点")
            current = current.parent

    if not _SHA1_RE.fullmatch(head_sha):
        raise GitValidationError("无法解析仓库 HEAD commit")

    return GitRepositoryInfo(
        repository_root=repository_root,
        git_common_dir=common_dir,
        head_sha=head_sha.lower(),
    )


def _resolve_ref(repository: Path, ref: str) -> str | None:
    try:
        return _run_git(repository, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").lower()
    except GitValidationError:
        return None


def resolve_commit(repository: Path, selector: str) -> str:
    """Resolve only a full SHA or an exact branch/tag ref to a commit."""
    selector = selector.strip()
    if "@{" in selector:
        raise GitValidationError("不支持依赖当前 Git 操作状态的 Revision selector")
    if _SHA1_RE.fullmatch(selector):
        commit = _resolve_ref(repository, selector.lower())
        if commit is None:
            raise GitValidationError("指定的完整 commit SHA 在本地仓库中不可用")
        return commit

    if selector.startswith("refs/heads/") or selector.startswith("refs/tags/"):
        try:
            _run_git(repository, "check-ref-format", selector)
        except GitValidationError as error:
            raise GitValidationError("Git ref 格式无效") from error
        commit = _resolve_ref(repository, selector)
        if commit is None:
            raise GitValidationError("指定的 branch / tag 不存在或无法解析为 commit")
        return commit

    if selector.startswith("refs/"):
        raise GitValidationError("仅支持 refs/heads/*、refs/tags/* 或完整 commit SHA")

    try:
        _run_git(repository, "check-ref-format", "--branch", selector)
    except GitValidationError as error:
        raise GitValidationError("Revision selector 格式无效") from error

    branch_commit = _resolve_ref(repository, f"refs/heads/{selector}")
    tag_commit = _resolve_ref(repository, f"refs/tags/{selector}")
    if branch_commit and tag_commit and branch_commit != tag_commit:
        raise GitValidationError("同名 branch 和 tag 指向不同 commit，请使用完整 ref 消除歧义")
    commit = branch_commit or tag_commit
    if commit is None:
        raise GitValidationError("指定的 branch / tag 不存在或无法解析为 commit")
    return commit


def verify_commit_available(repository: Path, commit_sha: str) -> str:
    if not _SHA1_RE.fullmatch(commit_sha):
        raise GitValidationError("Skill commit_sha 必须是完整的 40 位 SHA")
    commit = _resolve_ref(repository, commit_sha.lower())
    if commit is None:
        raise GitValidationError("配置的 Skill commit 在本地仓库中不可用")
    if commit != commit_sha.lower():
        raise GitValidationError("Skill commit 解析结果与配置不一致")
    return commit
