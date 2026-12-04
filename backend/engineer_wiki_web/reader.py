"""Read an explicitly configured Markdown directory without Git or Skill dependencies."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import copy
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .models import KnowledgeBase
from .knowledge import load_knowledge_metadata
from .paths import is_mount_point, PathPolicyError, resolve_workspace_path, is_internal_wiki_name, is_wiki_management_path, validate_wiki_component
import yaml

from .config import _UniqueKeyLoader

class ReaderError(ValueError):
    def __init__(self, message: str, code: str = "reader_unavailable"):
        super().__init__(message)
        self.code = code


def _parse_yaml(data: bytes, label: str) -> dict[str, Any]:
    if len(data) > 1024 * 1024:
        raise ReaderError(f"{label} frontmatter 超过允许大小")
    try:
        value = yaml.load(data.decode("utf-8"), Loader=_UniqueKeyLoader)
    except (UnicodeError, yaml.YAMLError) as error:
        raise ReaderError(f"{label} frontmatter 无效") from error
    if not isinstance(value, dict):
        raise ReaderError(f"{label} frontmatter 必须是 mapping")
    return value


MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 50_000
MAX_PAGES = 10_000
MAX_METADATA_RECORD_FILES = 10_000
MAX_METADATA_FILE_BYTES = 1024 * 1024
MAX_METADATA_TOTAL_BYTES = 32 * 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _signature(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            getattr(info, "st_uid", None), getattr(info, "st_gid", None),
            getattr(info, "st_file_attributes", None))


def _same_open_file(path_info: os.stat_result, handle_info: os.stat_result) -> bool:
    # Windows may synthesize mode/attribute fields differently for path and
    # descriptor stat calls. Compare identity and content metadata across
    # interfaces; compare the complete signatures within each interface.
    if os.name != "nt":
        return _signature(path_info) == _signature(handle_info)
    return (
        stat.S_ISREG(path_info.st_mode) and stat.S_ISREG(handle_info.st_mode)
        and not _is_link(path_info) and not _is_link(handle_info)
        # On Windows, lstat() and fstat() can report different ctime_ns
        # values for the same open file (for example, due to timestamp
        # conversion). Keep ctime checks within each stat interface, but do
        # not compare ctime across the path and file-descriptor interfaces.
        and (path_info.st_dev, path_info.st_ino, path_info.st_size,
             path_info.st_mtime_ns)
        == (handle_info.st_dev, handle_info.st_ino, handle_info.st_size,
            handle_info.st_mtime_ns)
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
    # Do not open special files; O_NOFOLLOW also rejects a swapped leaf on POSIX.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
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
    if (len(raw) > MAX_PAGE_BYTES or _signature(before) != _signature(after)
            or _signature(expected) != _signature(current)
            or not _same_open_file(current, after)):
        raise ValueError("文件读取期间发生变化或超过大小限制")
    return raw


def _parse_page(raw: bytes, relative: str) -> dict[str, Any] | None:
    text = raw.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    meta: dict[str, Any] = {}
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() in {"---", "..."}), None)
        if end is None:
            raise ValueError("YAML frontmatter 未闭合")
        metadata = "".join(lines[1:end]).encode("utf-8")
        if metadata.strip():
            meta = _parse_yaml(metadata, relative)
        text = "".join(lines[end + 1:])

    status = meta.get("content_status", "unreviewed")
    if not isinstance(status, str):
        raise ValueError("content_status 不是字符串")
    if status in {"candidate", "superseded"}:
        return None
    if status not in {"accepted", "stale", "unreviewed"}:
        raise ValueError("未知的 content_status")
    page_id = meta.get("id")
    if not isinstance(page_id, str) or not _ID.fullmatch(page_id):
        page_id = "page-" + _digest(relative.encode("utf-8"))
    title = meta.get("title")
    if not isinstance(title, str) or not title.strip():
        heading = re.search(r"(?m)^#[ \t]+(.+)$", text)
        title = heading.group(1).strip() if heading else Path(relative).stem
    page_type = meta.get("type")
    page_type_explicit = isinstance(page_type, str) and bool(page_type.strip())
    if not page_type_explicit:
        page_type = "document"
    change_id = meta.get("change_id")
    revisions = []
    if isinstance(meta.get("source_revisions"), list):
        for item in meta["source_revisions"]:
            if isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in ("source_id", "revision_id")):
                pair = {k: item[k] for k in ("source_id", "revision_id")}
                if pair not in revisions:
                    revisions.append(pair)
    return {
        "page_id": page_id,
        "title": title.strip(),
        "page_type": page_type.strip(),
        "_page_type_explicit": page_type_explicit,
        "path": relative,
        "content_status": status,
        "change_id": change_id if isinstance(change_id, str) else "",
        "markdown": text,
        "source_revisions": revisions,
        "source_count": len({r["source_id"] for r in revisions}),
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


def _load_page(root: Path, path: Path, relative: str, info: os.stat_result,
               cache_namespace: tuple, *, use_cache: bool, refresh: bool) -> tuple[_CachedPage, bool]:
    key = (*cache_namespace, relative)
    signature = _signature(info)
    if use_cache and not refresh:
        cached = _PAGE_CACHE.get(key, signature)
        if cached is not None:
            # A cached file must still be inside the current directory and readable.
            # Do not return old bytes after a rename, link swap or permission change.
            _safe_path(root, path)
            if _signature(path.lstat()) != signature or not os.access(path, os.R_OK):
                raise ValueError("文件已变化或不可读")
            return cached, True
    raw = _read_page(root, path, info)
    digest = _digest(raw)
    try:
        page = _parse_page(raw, relative)
    except (ReaderError, ValueError, UnicodeError, RecursionError):
        # Invalid content still contributes to the snapshot digest and byte limit.
        # Re-parse on the next scan instead of caching a failed read.
        return _CachedPage(signature, len(raw), digest, None), False
    item = _CachedPage(signature, len(raw), digest, page)
    if use_cache:
        _PAGE_CACHE.put(key, item)
    return item, True


def _read_metadata_file(root: Path, relative: str, remaining_bytes: int) -> bytes | None:
    parts = relative.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("元数据路径无效")
    path = root.joinpath(*parts)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if _is_link(info) or is_mount_point(path) or not stat.S_ISREG(info.st_mode):
        raise ValueError("元数据不是安全的普通文件")
    if info.st_size > MAX_METADATA_FILE_BYTES or info.st_size > remaining_bytes:
        raise ValueError("元数据文件超过单文件或总大小限制")
    return _read_page(root, path, info)


def _list_metadata_files(root: Path, relative: str) -> list[str]:
    parts = relative.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("元数据目录路径无效")
    directory = root.joinpath(*parts)
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return []
    if _is_link(info) or is_mount_point(directory) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("元数据记录目录不是安全的普通目录")
    _safe_path(root, directory)
    with os.scandir(directory) as entries:
        children = sorted(entries, key=lambda item: item.name)
    if len(children) > MAX_METADATA_RECORD_FILES:
        raise ValueError("元数据记录目录条目超过安全上限")
    result = []
    for entry in children:
        path = Path(entry.path)
        child_info = path.lstat()
        if _is_link(child_info) or is_mount_point(path):
            raise ValueError("元数据目录包含链接或挂载点")
        if stat.S_ISDIR(child_info.st_mode):
            raise ValueError("元数据记录目录不允许嵌套目录")
        if stat.S_ISREG(child_info.st_mode) and path.suffix.lower() in {".yaml", ".yml"}:
            result.append(f"{relative}/{entry.name}")
    return result


def load_snapshot_data(knowledge_base: KnowledgeBase, workspace_root: Path, *, checkpoint: Callable[[], None] | None = None, use_cache: bool = True, refresh: bool = False) -> dict[str, Any]:
    try:
        root = resolve_workspace_path(workspace_root, knowledge_base.path)
        if not root.is_dir():
            raise ValueError("Wiki 路径不是目录")
        root_info = root.stat()
        cache_namespace = (str(workspace_root.resolve()), str(root), root_info.st_dev, root_info.st_ino,
                           knowledge_base.knowledge_base_id, knowledge_base.path)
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
            children.sort(key=lambda e: e.name)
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
                warnings.append({"message": "已跳过不安全或不可移植的 Wiki 路径：" + relative.encode("utf-8", errors="backslashreplace").decode("utf-8")})
                if is_markdown:
                    hidden += 1
                continue
            try:
                # DirEntry.stat on Windows 3.11 reports zero st_ino/st_dev.
                # Use lstat for the same identity data as later path checks.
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
                item, valid = _load_page(root, path, relative, info, cache_namespace, use_cache=use_cache, refresh=refresh)
                total += item.size
                if total > MAX_TOTAL_BYTES:
                    raise ReaderError("Wiki Markdown 总大小超过 64 MiB 安全上限")
                material.append((relative, item.digest))
                if not valid:
                    raise ValueError("Markdown 元数据无效")
                # The cached object is private; callers can never mutate it.
                page = copy.deepcopy(item.page)
                if page is None:
                    hidden += 1
                    continue
                if page["page_id"] in pages:
                    raise ReaderError("Wiki 存在重复页面 ID")
                pages[page["page_id"]] = page
            except ReaderError:
                raise
            except (OSError, UnicodeError, ValueError, RecursionError) as error:
                if is_markdown:
                    hidden += 1
                # Do not expose raw parser diagnostics or absolute OS paths.
                warnings.append({"message": f"无法安全读取或解析：{relative} ({type(error).__name__})"})
    metadata_bytes_read = 0

    def read_metadata_file(relative: str) -> bytes | None:
        nonlocal metadata_bytes_read
        raw = _read_metadata_file(root, relative, MAX_METADATA_TOTAL_BYTES - metadata_bytes_read)
        if raw is not None:
            metadata_bytes_read += len(raw)
        return raw

    knowledge = load_knowledge_metadata(
        pages,
        read_file=read_metadata_file,
        list_files=lambda directory: _list_metadata_files(root, directory),
        wiki_root_relative=str(knowledge_base.path).replace("\\", "/").strip("/"),
    )
    for item in knowledge["warnings"]:
        warnings.append({
            "message": f"知识元数据 {item['path']}: {item['message']}",
        })
    for page in pages.values():
        page.pop("_page_type_explicit", None)
    ordered = sorted(pages.values(), key=lambda p: (p["path"] != "index.md", p["path"]))
    warnings.sort(key=lambda w: w["message"])
    snapshot_id = _digest(json.dumps(
        [
            knowledge_base.knowledge_base_id,
            knowledge_base.path,
            sorted(material),
            knowledge["fingerprint"],
            warnings,
            hidden,
        ],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8"))
    summary_keys = ("page_id", "title", "page_type", "path", "content_status", "change_id", "source_count")
    return {
        "knowledge_base_id": knowledge_base.knowledge_base_id,
        "display_name": knowledge_base.display_name,
        "snapshot_id": snapshot_id,
        "page_count": len(ordered),
        "hidden_page_count": hidden,
        "warning_count": len(warnings),
        "knowledge_summary": knowledge["summary"],
        "knowledge_warnings": knowledge["warnings"],
        "pages": [{key: page[key] for key in summary_keys} for page in ordered],
        "warnings": warnings,
        "page_details": {page["page_id"]: page for page in ordered},
    }


def read_snapshot(knowledge_base: KnowledgeBase, workspace_root: Path) -> dict[str, Any]:
    # Explicit snapshot reload verifies bytes even when timestamps were preserved.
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
    return {"knowledge_base_id": snapshot["knowledge_base_id"], "snapshot_id": snapshot["snapshot_id"], **page}
