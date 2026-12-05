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
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("host does not permit symlink creation")

    with pytest.raises(PathPolicyError, match="超出授权工作区"):
        resolve_workspace_path(tmp_path, "escape")


def test_reject_nested_mount_boundary(tmp_path: Path, monkeypatch):
    mounted = tmp_path / "mounted"
    mounted.mkdir()
    original_is_mount = type(tmp_path).is_mount

    def fake_is_mount(path: Path) -> bool:
        if path == mounted:
            return True
        return original_is_mount(path)

    monkeypatch.setattr(type(tmp_path), "is_mount", fake_is_mount)

    with pytest.raises(PathPolicyError, match="挂载点"):
        resolve_workspace_path(tmp_path, "mounted")


def test_reject_windows_drive_relative_path(tmp_path: Path):
    with pytest.raises(PathPolicyError, match="绝对路径"):
        resolve_workspace_path(tmp_path, "C:relative")


@pytest.mark.parametrize("relative", [
    "../outside.md", "/absolute.md", "C:/page.md", "a\\page.md", "a//page.md",
    "a/./page.md", "a/../page.md", "a/.hidden/page.md", "a/_meta/page.md",
    "AGENTS.md", "claude.md/page.md", "aux.md", "bad:name.md", "bad?/page.md",
    "trail./page.md", "trail /page.md", "bad\x00.md", "bad\udcff.md", "not-markdown.txt",
])
def test_shared_wiki_path_policy_rejects_invalid_names(relative):
    from engineer_wiki_web.paths import wiki_page_parts
    from engineer_wiki_web.query_worker import _view_path

    with pytest.raises(PathPolicyError):
        wiki_page_parts(relative)
    with pytest.raises(PathPolicyError):
        _view_path(Path("view"), relative)


def test_shared_wiki_path_policy_accepts_unicode_and_spaces():
    from engineer_wiki_web.paths import wiki_page_parts

    assert wiki_page_parts("模块/Design notes.MD") == ("模块", "Design notes.MD")


def test_mount_detection_falls_back_on_python311_windows(tmp_path, monkeypatch):
    from engineer_wiki_web.paths import is_mount_point
    import os

    def unsupported(path):
        raise NotImplementedError

    monkeypatch.setattr(type(tmp_path), "is_mount", unsupported)
    monkeypatch.setattr(os.path, "ismount", lambda path: path == tmp_path)
    assert is_mount_point(tmp_path)
    assert not is_mount_point(tmp_path / "other")


def test_root_management_log_not_materializable():
    from engineer_wiki_web.paths import wiki_page_parts
    with pytest.raises(PathPolicyError):
        wiki_page_parts("log.md")
    assert wiki_page_parts("modules/log.md") == ("modules", "log.md")



def test_resolve_absolute_raw_source_outside_workspace(tmp_path: Path):
    from engineer_wiki_web.paths import resolve_raw_source_path

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external-project"
    external.mkdir()

    assert resolve_raw_source_path(workspace, str(external)) == external.resolve()


def test_raw_source_rejects_symlink_in_absolute_path(tmp_path: Path):
    from engineer_wiki_web.paths import resolve_raw_source_path

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external-project"
    external.mkdir()
    link = tmp_path / "external-link"
    try:
        link.symlink_to(external, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("host does not permit symlink creation")

    with pytest.raises(PathPolicyError, match="符号链接"):
        resolve_raw_source_path(workspace, str(link))
