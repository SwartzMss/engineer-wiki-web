import subprocess
from pathlib import Path

import pytest

from engineer_wiki_web.git import GitValidationError, inspect_repository, resolve_commit, verify_commit_available


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _make_repo(path: Path) -> str:
    path.mkdir()
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / "README.md").write_text("test\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


def test_inspect_repository_and_resolve_branch(tmp_path: Path):
    repo = tmp_path / "repo"
    sha = _make_repo(repo)

    info = inspect_repository(repo)

    assert info.head_sha == sha
    assert resolve_commit(repo, "main") == sha
    assert resolve_commit(repo, "refs/heads/main") == sha
    assert verify_commit_available(repo, sha) == sha


def test_unknown_revision_is_rejected(tmp_path: Path):
    repo = tmp_path / "repo"
    _make_repo(repo)

    with pytest.raises(GitValidationError):
        resolve_commit(repo, "refs/heads/does-not-exist")


def test_non_repository_is_rejected(tmp_path: Path):
    directory = tmp_path / "not-a-repo"
    directory.mkdir()

    with pytest.raises(GitValidationError):
        inspect_repository(directory)


def test_reject_git_common_directory_outside_workspace(tmp_path: Path):
    outside_repo = tmp_path / "outside-repo"
    sha = _make_repo(outside_repo)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    linked_worktree = workspace / "source-worktree"
    _git(outside_repo, "worktree", "add", "--detach", str(linked_worktree), sha)

    with pytest.raises(GitValidationError, match="元数据目录超出授权工作区"):
        inspect_repository(linked_worktree, workspace_root=workspace)


def test_state_dependent_revision_selector_is_rejected(tmp_path: Path):
    repo = tmp_path / "repo"
    _make_repo(repo)

    with pytest.raises(GitValidationError, match="当前 Git 操作状态"):
        resolve_commit(repo, "@{-1}")
