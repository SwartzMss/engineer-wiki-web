from __future__ import annotations

import os
from pathlib import Path, PurePosixPath, PureWindowsPath


class PathPolicyError(ValueError):
    pass


def is_mount_point(path: Path) -> bool:
    # pathlib WindowsPath.is_mount is not implemented on Python 3.11.
    try:
        return path.is_mount()
    except NotImplementedError:
        return os.path.ismount(path)


def resolve_workspace_path(workspace_root: Path, locator: str) -> Path:
    """Resolve a configured relative path and enforce the workspace boundary.

    Resolution follows symlinks before checking containment, so a symlink that
    escapes the authorized root is rejected as well.
    """
    if not locator or "\x00" in locator or "\\" in locator:
        raise PathPolicyError("路径必须是非空的工作区相对路径")

    candidate_path = Path(locator)
    if PurePosixPath(locator).is_absolute() or candidate_path.is_absolute() or PureWindowsPath(locator).is_absolute() or PureWindowsPath(locator).drive:
        raise PathPolicyError("不允许使用绝对路径")
    if any(part == ".." for part in candidate_path.parts):
        raise PathPolicyError("路径穿越被拒绝")

    root = workspace_root.resolve()
    try:
        resolved = (root / candidate_path).resolve(strict=True)
    except FileNotFoundError as error:
        raise PathPolicyError("配置路径不存在") from error
    except (OSError, RuntimeError) as error:
        raise PathPolicyError(f"无法解析配置路径：{error}") from error

    if not resolved.is_relative_to(root):
        raise PathPolicyError("路径解析后超出授权工作区")

    current = resolved
    while current != root:
        if is_mount_point(current):
            raise PathPolicyError("路径经过工作区内部挂载点，拒绝跨越授权边界")
        current = current.parent

    return resolved


# A page visible to the Reader must also be materializable in the ACP view.
_INTERNAL_NAMES = {"_meta", "__pycache__", "agents.md", "claude.md", "gemini.md"}
_INVALID_PORTABLE_CHARS = frozenset('<>:"\\|?*')


def is_internal_wiki_name(name: str) -> bool:
    return name.startswith(".") or name.lower() in _INTERNAL_NAMES


def validate_wiki_component(name: str) -> None:
    if (not name or name in {".", ".."} or is_internal_wiki_name(name)
            or "/" in name or any(ch in _INVALID_PORTABLE_CHARS for ch in name)
            or name.endswith((" ", ".")) or PureWindowsPath(name).is_reserved()
            or any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name)):
        raise PathPolicyError("Wiki 路径包含不安全或不可移植的名称")


def is_wiki_management_path(relative: str) -> bool:
    # Producer root maintenance log is not a knowledge page. Nested log.md
    # files may be legitimate component documentation.
    return relative.lower() == "log.md"


def wiki_page_parts(relative: str) -> tuple[str, ...]:
    parts = tuple(relative.split("/"))
    if is_wiki_management_path(relative):
        raise PathPolicyError("Wiki 管理日志不是知识页面")
    if not relative.lower().endswith(".md"):
        raise PathPolicyError("Wiki 页面必须为 Markdown 文件")
    for part in parts:
        validate_wiki_component(part)
    return parts
