from __future__ import annotations

from pathlib import Path, PureWindowsPath


class PathPolicyError(ValueError):
    pass


def resolve_workspace_path(workspace_root: Path, locator: str) -> Path:
    """Resolve a configured relative path and enforce the workspace boundary.

    Resolution follows symlinks before checking containment, so a symlink that
    escapes the authorized root is rejected as well.
    """
    if not locator or "\x00" in locator or "\\" in locator:
        raise PathPolicyError("路径必须是非空的工作区相对路径")

    candidate_path = Path(locator)
    if candidate_path.is_absolute() or PureWindowsPath(locator).is_absolute():
        raise PathPolicyError("不允许使用绝对路径")
    if any(part == ".." for part in candidate_path.parts):
        raise PathPolicyError("路径穿越被拒绝")

    root = workspace_root.resolve()
    try:
        resolved = (root / candidate_path).resolve(strict=True)
    except FileNotFoundError as error:
        raise PathPolicyError("配置路径不存在") from error
    except OSError as error:
        raise PathPolicyError(f"无法解析配置路径：{error}") from error

    if not resolved.is_relative_to(root):
        raise PathPolicyError("路径解析后超出授权工作区")

    # A mount nested below the workspace can expose another filesystem while
    # still looking like an ordinary child path. Reject it; the workspace root
    # itself may be a mount point (for example, a dedicated workspace volume).
    current = resolved
    while current != root:
        if current.is_mount():
            raise PathPolicyError("路径经过工作区内部挂载点，拒绝跨越授权边界")
        current = current.parent

    return resolved
