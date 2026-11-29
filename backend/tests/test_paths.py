from pathlib import Path

import pytest

from engineer_wiki_web.paths import PathPolicyError, resolve_workspace_path


def test_resolve_relative_path_inside_workspace(tmp_path: Path):
    target = tmp_path / "sources" / "demo"
    target.mkdir(parents=True)

    assert resolve_workspace_path(tmp_path, "sources/demo") == target.resolve()


def test_reject_absolute_path(tmp_path: Path):
    with pytest.raises(PathPolicyError, match="绝对路径"):
        resolve_workspace_path(tmp_path, "/etc/passwd")


def test_reject_parent_traversal(tmp_path: Path):
    with pytest.raises(PathPolicyError, match="路径穿越"):
        resolve_workspace_path(tmp_path, "../outside")


def test_reject_symlink_escape(tmp_path: Path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    link = tmp_path / "escape"
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(PathPolicyError, match="超出授权工作区"):
        resolve_workspace_path(tmp_path, "escape")


def test_reject_nested_mount_boundary(tmp_path: Path, monkeypatch):
    mounted = tmp_path / "mounted"
    mounted.mkdir()
    original_is_mount = Path.is_mount

    def fake_is_mount(path: Path) -> bool:
        if path == mounted:
            return True
        return original_is_mount(path)

    monkeypatch.setattr(Path, "is_mount", fake_is_mount)

    with pytest.raises(PathPolicyError, match="挂载点"):
        resolve_workspace_path(tmp_path, "mounted")


def test_reject_windows_drive_relative_path(tmp_path: Path):
    with pytest.raises(PathPolicyError, match="绝对路径"):
        resolve_workspace_path(tmp_path, "C:relative")
