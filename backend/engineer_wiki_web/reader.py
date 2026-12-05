"""Read a configured Markdown Wiki directory without Git or Skill dependencies."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable

from .models import KnowledgeBase
from .paths import (
    PathPolicyError,
    is_internal_wiki_name,
    is_mount_point,
    is_wiki_management_path,
    resolve_workspace_path,
    validate_wiki_component,
)


class ReaderError(ValueError):
    def __init__(self, message: str, code: str = "reader_unavailable"):
        super().__init__(message)
        self.code = code


MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 50_000
MAX_PAGES = 10_000
MAX_ASSET_BYTES = 10 * 1024 * 1024
_IMAGE_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
}
_ID = re.compile(r"^page-[0-9a-f]{64}$")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _signature(info: os.stat_result) -> tuple:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_size,
        info.st_mtime_ns, info.st_ctime_ns,
        getattr(info, "st_uid", None), getattr(info, "st_gid", None),
        getattr(info, "st_file_attributes", None),
    )


def _same_open_file(path_info: os.stat_result, handle_info: os.stat_result) -> bool:
    # Windows lstat() and fstat() can report different ctime values for the
    # same file. Keep the identity, size and mtime comparison cross-interface.
    if os.name != "nt":
        return _signature(path_info) == _signature(handle_info)
    return (
        stat.S_ISREG(path_info.st_mode)
        and stat.S_ISREG(handle_info.st_mode)
        and not _is_link(path_info)
        and not _is_link(handle_info)
        and (path_info.st_dev, path_info.st_ino, path_info.st_size, path_info.st_mtime_ns)
        == (handle_info.st_dev, handle_info.st_ino, handle_info.st_size, handle_info.st_mtime_ns)
    )


def _safe_path(root: Path, path: Path) -> None:
    current = path
    while current != root:
        if not current.is_relative_to(root):
            raise ValueError("路径超出 Wiki 目录")
        info = current.lstat()
        if _is_link(info) or is_mount_point(current):
            raise ValueError("不读取符号链接、重解析点或挂载点")
        current = current.parent
    if path.resolve(strict=True) != path:
        raise ValueError("路径重定向")


def _read_page(root: Path, path: Path, expected: os.stat_result) -> bytes:
    _safe_path(root, path)
    flags = (
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not _same_open_file(expected, before):
            raise ValueError("文件已变化或不是普通文件")
        if before.st_size > MAX_PAGE_BYTES:
            raise ValueError("Markdown 文件超过 2 MiB")
        raw = stream.read(MAX_PAGE_BYTES + 1)
        after = os.fstat(stream.fileno())
    _safe_path(root, path)
    current = path.lstat()
    if (
        len(raw) > MAX_PAGE_BYTES
        or _signature(before) != _signature(after)
        or _signature(expected) != _signature(current)
        or not _same_open_file(current, after)
    ):
        raise ValueError("文件读取期间发生变化或超过大小限制")
    return raw


def _parse_page(raw: bytes, relative: str) -> dict[str, Any]:
    markdown = raw.decode("utf-8-sig")
    heading = re.search(r"(?m)^#[ \t]+(.+)$", markdown)
    title = heading.group(1).strip() if heading else Path(relative).stem
    return {
        "page_id": "page-" + _digest(relative.encode("utf-8")),
        "title": title or Path(relative).stem,
        "path": relative,
        "markdown": markdown,
    }


@dataclass(frozen=True)
class _CachedPage:
    signature: tuple
    size: int
    digest: str
    page: dict[str, Any] | None


class _PageCache:
    """Bounded process-local LRU; never cache unreadable or invalid documents."""

    def __init__(self, max_bytes: int = 64 * 1024 * 1024, max_entries: int = 10_000):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.entries: OrderedDict[tuple, _CachedPage] = OrderedDict()
        self.bytes = 0
        self.lock = threading.Lock()

    def get(self, key: tuple, signature: tuple) -> _CachedPage | None:
        with self.lock:
            item = self.entries.get(key)
            if item is None:
                return None
            if item.signature != signature:
                self.bytes -= self.entries.pop(key).size
                return None
            self.entries.move_to_end(key)
            return item

    def put(self, key: tuple, item: _CachedPage) -> None:
        with self.lock:
            old = self.entries.pop(key, None)
            if old is not None:
                self.bytes -= old.size
            if item.size > self.max_bytes:
                return
            self.entries[key] = item
            self.bytes += item.size
            while self.bytes > self.max_bytes or len(self.entries) > self.max_entries:
                _, removed = self.entries.popitem(last=False)
                self.bytes -= removed.size


_PAGE_CACHE = _PageCache()


def _load_page(
    root: Path, path: Path, relative: str, info: os.stat_result,
    cache_namespace: tuple, *, use_cache: bool, refresh: bool,
) -> tuple[_CachedPage, bool]:
    key = (*cache_namespace, relative)
    signature = _signature(info)
    if use_cache and not refresh:
        cached = _PAGE_CACHE.get(key, signature)
        if cached is not None:
            _safe_path(root, path)
            if _signature(path.lstat()) != signature or not os.access(path, os.R_OK):
                raise ValueError("文件已变化或不可读")
            return cached, True
    raw = _read_page(root, path, info)
    digest = _digest(raw)
    try:
        page = _parse_page(raw, relative)
    except (UnicodeError, ValueError, RecursionError):
        return _CachedPage(signature, len(raw), digest, None), False
    item = _CachedPage(signature, len(raw), digest, page)
    if use_cache:
        _PAGE_CACHE.put(key, item)
    return item, True


def load_snapshot_data(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
    use_cache: bool = True,
    refresh: bool = False,
) -> dict[str, Any]:
    try:
        root = resolve_workspace_path(workspace_root, knowledge_base.path)
        if not root.is_dir():
            raise ValueError("Wiki 路径不是目录")
        root_info = root.stat()
        cache_namespace = (
            str(workspace_root.resolve()), str(root), root_info.st_dev, root_info.st_ino,
            knowledge_base.knowledge_base_id, knowledge_base.path,
        )
    except (PathPolicyError, OSError, ValueError) as error:
        raise ReaderError(f"Wiki 目录不可用：{error}", "workspace_unavailable") from error

    pages: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, str]] = []
    material: list[tuple[str, str]] = []
    hidden = total = visited = markdown_count = 0
    stack = [root]
    while stack:
        if checkpoint is not None:
            checkpoint()
        directory = stack.pop()
        try:
            _safe_path(root, directory)
            with os.scandir(directory) as entries:
                children = []
                for entry in entries:
                    visited += 1
                    if visited > MAX_ENTRIES:
                        raise ReaderError("Wiki 目录条目超过安全上限")
                    children.append(entry)
            children.sort(key=lambda entry: entry.name)
        except ReaderError:
            raise
        except (OSError, ValueError) as error:
            raise ReaderError("无法完整枚举 Wiki 目录", "workspace_unavailable") from error

        for entry in children:
            if checkpoint is not None:
                checkpoint()
            path = Path(entry.path)
            relative = path.relative_to(root).as_posix()
            if is_internal_wiki_name(entry.name) or is_wiki_management_path(relative):
                continue
            is_markdown = path.suffix.lower() == ".md"
            try:
                validate_wiki_component(entry.name)
            except PathPolicyError:
                warnings.append({
                    "message": "已跳过不安全或不可移植的 Wiki 路径："
                    + relative.encode("utf-8", errors="backslashreplace").decode("utf-8")
                })
                if is_markdown:
                    hidden += 1
                continue
            try:
                info = path.lstat()
                if _is_link(info) or is_mount_point(path):
                    warnings.append({"message": f"已跳过链接或挂载点：{relative}"})
                    if is_markdown:
                        hidden += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    stack.append(path)
                    continue
                if not is_markdown:
                    continue
                markdown_count += 1
                if markdown_count > MAX_PAGES:
                    raise ReaderError("Wiki Markdown 文件数量超过安全上限")
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("不是普通文件")
                item, valid = _load_page(
                    root, path, relative, info, cache_namespace,
                    use_cache=use_cache, refresh=refresh,
                )
                total += item.size
                if total > MAX_TOTAL_BYTES:
                    raise ReaderError("Wiki Markdown 总大小超过 64 MiB 安全上限")
                material.append((relative, item.digest))
                if not valid or item.page is None:
                    raise ValueError("Markdown 文件不是有效 UTF-8 文本")
                page = copy.deepcopy(item.page)
                if page["page_id"] in pages:
                    raise ReaderError("Wiki 页面 ID 重复")
                pages[page["page_id"]] = page
            except ReaderError:
                raise
            except (OSError, UnicodeError, ValueError, RecursionError) as error:
                if is_markdown:
                    hidden += 1
                warnings.append({
                    "message": f"无法安全读取或解析：{relative} ({type(error).__name__})"
                })

    ordered = sorted(pages.values(), key=lambda page: (page["path"] != "index.md", page["path"]))
    warnings.sort(key=lambda warning: warning["message"])
    snapshot_id = _digest(json.dumps(
        [
            knowledge_base.knowledge_base_id,
            knowledge_base.path,
            sorted(material),
            warnings,
            hidden,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8"))
    summary_keys = ("page_id", "title", "path")
    return {
        "knowledge_base_id": knowledge_base.knowledge_base_id,
        "display_name": knowledge_base.display_name,
        "snapshot_id": snapshot_id,
        "page_count": len(ordered),
        "hidden_page_count": hidden,
        "warning_count": len(warnings),
        "pages": [{key: page[key] for key in summary_keys} for page in ordered],
        "warnings": warnings,
        "page_details": {page["page_id"]: page for page in ordered},
    }


def read_snapshot(knowledge_base: KnowledgeBase, workspace_root: Path) -> dict[str, Any]:
    result = load_snapshot_data(knowledge_base, workspace_root, refresh=True)
    result.pop("page_details", None)
    return result


def read_page(knowledge_base: KnowledgeBase, workspace_root: Path, page_id: str) -> dict[str, Any]:
    if not _ID.fullmatch(page_id):
        raise ReaderError("page_id 格式无效", "invalid_page_id")
    snapshot = load_snapshot_data(knowledge_base, workspace_root)
    page = snapshot["page_details"].get(page_id)
    if page is None:
        raise ReaderError("页面不存在或不可见", "page_not_found")
    return {
        "knowledge_base_id": snapshot["knowledge_base_id"],
        "snapshot_id": snapshot["snapshot_id"],
        **page,
    }


def read_asset(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    *,
    page_id: str,
    asset_path: str,
    snapshot_id: str,
    root_relative: bool = False,
) -> tuple[bytes, str]:
    """Read a raster image in the context of a visible page, without leaving the Wiki root."""
    if not _ID.fullmatch(page_id):
        raise ReaderError("page_id 格式无效", "invalid_page_id")
    if (
        not isinstance(snapshot_id, str)
        or not snapshot_id.strip()
        or len(snapshot_id) > 128
        or any(ord(char) < 32 for char in snapshot_id)
    ):
        raise ReaderError("snapshot_id 参数无效", "invalid_asset_path")
    if (
        not isinstance(asset_path, str)
        or not asset_path
        or len(asset_path) > 1024
        or asset_path.startswith("/")
        or "\\" in asset_path
        or "\x00" in asset_path
        or PureWindowsPath(asset_path).drive
    ):
        raise ReaderError("图片路径无效", "invalid_asset_path")

    snapshot = load_snapshot_data(knowledge_base, workspace_root)
    if snapshot["snapshot_id"] != snapshot_id:
        raise ReaderError("Wiki 快照已变化，请刷新后重新加载图片", "snapshot_changed")
    page = snapshot["page_details"].get(page_id)
    if page is None:
        raise ReaderError("页面不存在或不可见", "page_not_found")

    parts = [] if root_relative else list(PurePosixPath(page["path"]).parent.parts)
    for component in asset_path.split("/"):
        if component in {"", "."}:
            continue
        if component == "..":
            if not parts:
                raise ReaderError("图片路径超出 Wiki 目录", "invalid_asset_path")
            parts.pop()
            continue
        try:
            validate_wiki_component(component)
        except PathPolicyError as error:
            raise ReaderError("图片路径包含不安全的目录或文件名", "invalid_asset_path") from error
        parts.append(component)
    if not parts:
        raise ReaderError("图片路径无效", "invalid_asset_path")

    relative = PurePosixPath(*parts).as_posix()
    media_type = _IMAGE_MEDIA_TYPES.get(PurePosixPath(relative).suffix.lower())
    if media_type is None:
        raise ReaderError(
            "仅支持 PNG、JPEG、GIF、WebP、AVIF 和 BMP 图片；SVG 不作为图片资源加载",
            "unsupported_asset_type",
        )

    try:
        root = resolve_workspace_path(workspace_root, knowledge_base.path)
        path = root.joinpath(*parts)
        _safe_path(root, path)
        expected = path.lstat()
        if not stat.S_ISREG(expected.st_mode) or _is_link(expected):
            raise ValueError("图片不是普通文件")
        if expected.st_size > MAX_ASSET_BYTES:
            raise ReaderError("图片超过 10 MiB 安全上限", "asset_too_large")

        flags = (
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not _same_open_file(expected, before):
                raise ValueError("图片文件在打开前已变化")
            if before.st_size > MAX_ASSET_BYTES:
                raise ReaderError("图片超过 10 MiB 安全上限", "asset_too_large")
            raw = stream.read(MAX_ASSET_BYTES + 1)
            after = os.fstat(stream.fileno())

        _safe_path(root, path)
        current = path.lstat()
        if len(raw) > MAX_ASSET_BYTES:
            raise ReaderError("图片超过 10 MiB 安全上限", "asset_too_large")
        if (
            _signature(before) != _signature(after)
            or _signature(expected) != _signature(current)
            or not _same_open_file(current, after)
        ):
            raise ValueError("图片读取期间文件发生变化")
        return raw, media_type
    except ReaderError:
        raise
    except (OSError, PathPolicyError, ValueError) as error:
        # Keep missing, linked, and otherwise unsafe assets indistinguishable.
        raise ReaderError("图片资源不存在或不安全", "asset_not_found") from error
