from __future__ import annotations

import os
import stat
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


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def reject_symlink_components(path: Path) -> None:
    """Reject symlinks and Windows reparse points in an explicitly authorized path."""
    candidate = Path(path)
    if not candidate.is_absolute():
        raise PathPolicyError("Raw Source 必须解析为绝对路径")
    current = Path(candidate.anchor)
    for part in candidate.parts[1:]:
        current = current / part
        try:
            info = current.lstat()
        except OSError as error:
            raise PathPolicyError(f"Raw Source 路径不存在或不可访问：{current}") from error
        if _is_link_or_reparse(info):
            raise PathPolicyError("Raw Source 路径包含符号链接或重解析点")


def resolve_raw_source_path(workspace_root: Path, locator: str) -> Path:
    """Resolve one explicitly allowlisted Raw Source, inside or outside workspace_root.

    Relative paths remain workspace-relative. Absolute paths are accepted only
    because the caller obtained them from trusted Raw Source configuration.
    """
    if not locator or "\x00" in locator:
        raise PathPolicyError("Raw Source 路径不能为空")
    candidate = Path(locator)
    windows = PureWindowsPath(locator)
    if candidate.is_absolute() or windows.is_absolute():
        if not candidate.is_absolute():
            raise PathPolicyError("Raw Source 绝对路径与当前操作系统不匹配")
        reject_symlink_components(candidate)
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise PathPolicyError(f"无法解析 Raw Source 绝对路径：{error}") from error
        if resolved == Path(resolved.anchor):
            raise PathPolicyError("不能将磁盘根目录或文件系统根目录作为 Raw Source")
        return resolved
    root = workspace_root.resolve(strict=True)
    relative_candidate = root / candidate
    reject_symlink_components(relative_candidate)
    return resolve_workspace_path(root, locator)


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
