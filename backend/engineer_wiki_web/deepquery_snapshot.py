"""Build revision-pinned Raw Source catalogs and materialize only requested files."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

from .models import KnowledgeBase
from .paths import is_mount_point, reject_symlink_components, resolve_raw_source_path

# Catalog metadata is cheap compared with copying a repository. This guard protects
# pathological directory trees without imposing a repository byte-size limit.
MAX_CATALOG_FILES = 1_000_000
MAX_MATERIALIZED_FILE_BYTES = 64 * 1024 * 1024
MAX_MATERIALIZED_FILES_PER_RUN = 400
MAX_MATERIALIZED_BYTES_PER_RUN = 256 * 1024 * 1024
MAX_FILE_REQUESTS_PER_TURN = 50
MAX_MATERIALIZATION_ROUNDS = 8
MAX_SEARCH_ROUNDS = 8
MAX_AGENT_TURNS = 17
MAX_SEARCH_REQUESTS_PER_TURN = 10
MAX_SEARCH_RESULTS = 100
MAX_SEARCH_FILES_PER_REQUEST = 5_000
MAX_SEARCH_BYTES_PER_REQUEST = 512 * 1024 * 1024
MAX_SEARCH_OUTPUT_BYTES = 4 * 1024 * 1024
GIT_SEARCH_TIMEOUT_SECONDS = 90
INDEX_PAGE_SIZE = 500
GIT_TIMEOUT_SECONDS = 120
GIT_READ_TIMEOUT_SECONDS = 120
_INVALID_COMPONENT_CHARS = frozenset('<>:"\\\\|?*')


class RawSnapshotError(RuntimeError):
    """A Raw Source could not be indexed or materialized safely."""


@dataclass(frozen=True)
class RawFile:
    path: str
    size: int
    blob_sha: str | None = None
    sha256: str | None = None
    stat_signature: tuple[int, int, int, int] | None = None


@dataclass
class RawSourceCatalog:
    source_id: str
    adapter: str
    source_path: Path
    revision: str
    file_count: int
    total_bytes: int
    files: dict[str, RawFile]
    source_is_file: bool = False
    object_format: str | None = None


@dataclass
class RawCatalog:
    root: Path
    catalog_root: Path
    manifest: dict[str, Any]
    sources: dict[str, RawSourceCatalog]


def _checkpoint(checkpoint: Callable[[], None] | None) -> None:
    if checkpoint is not None:
        checkpoint()


def _safe_parts(name: str) -> tuple[str, ...]:
    if not name or len(name) > 1024 or "\x00" in name or "\\" in name or name.startswith("/"):
        raise RawSnapshotError("Raw Source 包含不安全的绝对路径或分隔符")
    parts = tuple(name.split("/"))
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise RawSnapshotError("Raw Source 包含路径穿越")
    for part in parts:
        if (part.endswith((" ", ".")) or any(ch in _INVALID_COMPONENT_CHARS for ch in part)
                or any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in part)
                or PureWindowsPath(part).is_reserved()):
            raise RawSnapshotError("Raw Source 包含不可移植的路径名称")
    return parts


def _prepare_target(path: Path) -> Path:
    if path.exists() or path.is_symlink():
        raise RawSnapshotError("Raw Catalog 目标必须是全新的目录")
    path.mkdir(parents=True, mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise RawSnapshotError("Raw Catalog 目标目录不安全")
    return path.resolve(strict=True)


def _git_env() -> dict[str, str]:
    env = {
        key: value for key, value in os.environ.items()
        if key in {"PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "TMP", "TEMP"}
    }
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    })
    return env


def _git_revision(source_path: Path, ref: str | None) -> str:
    revision = ref or "HEAD"
    try:
        result = subprocess.run(
            ["git", "-C", str(source_path), "rev-parse", "--verify", revision + "^{commit}"],
            check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RawSnapshotError("无法解析 Git Raw Source Revision") from error
    commit = result.stdout.strip().lower()
    if len(commit) not in {40, 64} or any(ch not in "0123456789abcdef" for ch in commit):
        raise RawSnapshotError("Git 返回了无效的完整 Commit SHA")
    return commit


def _safe_signature(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _hash_filesystem_file(path: Path, checkpoint: Callable[[], None] | None) -> tuple[str, int, tuple[int, int, int, int]]:
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise RawSnapshotError("Filesystem Raw Source 必须是普通文件")
        signature = _safe_signature(before)
        digest = hashlib.sha256()
        total = 0
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if _safe_signature(opened) != signature:
                raise RawSnapshotError("Filesystem Raw Source 在打开前发生变化")
            while True:
                _checkpoint(checkpoint)
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if _safe_signature(after) != signature or total != before.st_size:
            raise RawSnapshotError("Filesystem Raw Source 在索引期间发生变化")
    except OSError as error:
        raise RawSnapshotError("无法完整读取 Filesystem Raw Source 文件") from error
    return digest.hexdigest(), total, signature


def _build_git_catalog(source_path: Path, source_id: str, ref: str | None,
                       checkpoint: Callable[[], None] | None) -> RawSourceCatalog:
    commit = _git_revision(source_path, ref)
    try:
        result = subprocess.run(
            ["git", "-C", str(source_path), "ls-tree", "-r", "-l", "-z", commit],
            check=True, capture_output=True, timeout=GIT_TIMEOUT_SECONDS, env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RawSnapshotError("无法枚举固定 Git Commit 的文件目录") from error

    files: dict[str, RawFile] = {}
    seen: set[str] = set()
    total = 0
    for record in result.stdout.split(b"\0"):
        _checkpoint(checkpoint)
        if not record:
            continue
        try:
            header, path_bytes = record.split(b"\t", 1)
            mode, kind, object_id, size_text = header.decode("ascii").split(" ", 3)
            relative = path_bytes.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise RawSnapshotError("Git Tree 包含无法解析的文件条目") from error
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise RawSnapshotError("Git Raw Source 包含符号链接、子模块或非普通文件")
        try:
            size = int(size_text)
        except ValueError as error:
            raise RawSnapshotError("Git Tree 文件大小字段无效") from error
        _safe_parts(relative)
        key = relative.casefold()
        if key in seen:
            raise RawSnapshotError("Git Raw Source 存在重复或大小写冲突的路径")
        seen.add(key)
        if len(files) >= MAX_CATALOG_FILES:
            raise RawSnapshotError(f"Git Raw Source 文件数量超过索引安全上限 {MAX_CATALOG_FILES}")
        if size < 0 or len(object_id) not in {40, 64}:
            raise RawSnapshotError("Git Tree 文件大小或 Blob SHA 无效")
        files[relative] = RawFile(path=relative, size=size, blob_sha=object_id)
        total += size

    return RawSourceCatalog(
        source_id=source_id, adapter="git", source_path=source_path,
        revision=commit, file_count=len(files), total_bytes=total, files=files,
        object_format="sha256" if len(commit) == 64 else "sha1",
    )


def _build_filesystem_catalog(source_path: Path, source_id: str,
                              checkpoint: Callable[[], None] | None) -> RawSourceCatalog:
    files: dict[str, RawFile] = {}
    seen: set[str] = set()
    total = 0
    source_is_file = stat.S_ISREG(source_path.lstat().st_mode)
    if source_is_file:
        candidates = [(source_path, source_path.name)]
    else:
        candidates = []
        stack = [(source_path, ())]
        while stack:
            _checkpoint(checkpoint)
            directory, prefix = stack.pop()
            try:
                entries = sorted(os.scandir(directory), key=lambda item: item.name, reverse=True)
            except OSError as error:
                raise RawSnapshotError("无法完整枚举 Filesystem Raw Source") from error
            for entry in entries:
                parts = prefix + (entry.name,)
                relative = "/".join(parts)
                _safe_parts(relative)
                key = relative.casefold()
                if key in seen:
                    raise RawSnapshotError("Filesystem Raw Source 存在重复或大小写冲突的路径")
                seen.add(key)
                path = Path(entry.path)
                try:
                    info = path.lstat()
                except OSError as error:
                    raise RawSnapshotError("Filesystem Raw Source 在索引期间发生变化") from error
                if _is_link_or_reparse(info) or is_mount_point(path):
                    raise RawSnapshotError("Filesystem Raw Source 包含符号链接或挂载点")
                if stat.S_ISDIR(info.st_mode):
                    stack.append((path, parts))
                elif stat.S_ISREG(info.st_mode):
                    candidates.append((path, relative))
                else:
                    raise RawSnapshotError("Filesystem Raw Source 包含特殊文件")

    for path, relative in candidates:
        _checkpoint(checkpoint)
        parts = _safe_parts(relative)
        reject_symlink_components(path)
        current = source_path
        if is_mount_point(current):
            raise RawSnapshotError("Filesystem Raw Source 不允许跨越挂载点")
        if not source_is_file:
            for part in parts:
                current = current / part
                if is_mount_point(current):
                    raise RawSnapshotError("Filesystem Raw Source 不允许跨越挂载点")
        key = relative.casefold()
        if key in seen and source_is_file:
            raise RawSnapshotError("Filesystem Raw Source 文件路径冲突")
        seen.add(key)
        if len(files) >= MAX_CATALOG_FILES:
            raise RawSnapshotError(f"Filesystem Raw Source 文件数量超过索引安全上限 {MAX_CATALOG_FILES}")
        digest, size, signature = _hash_filesystem_file(path, checkpoint)
        files[relative] = RawFile(
            path=relative, size=size, sha256=digest, stat_signature=signature,
        )
        total += size

    inventory = hashlib.sha256()
    for relative, entry in sorted(files.items()):
        payload = json.dumps(
            {"path": relative, "size": entry.size, "sha256": entry.sha256},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        inventory.update(payload + b"\n")
    return RawSourceCatalog(
        source_id=source_id, adapter="filesystem", source_path=source_path,
        revision="sha256:" + inventory.hexdigest(), file_count=len(files),
        total_bytes=total, files=files, source_is_file=source_is_file,
    )


def _directory_index_path(source_id: str, directory: str, page: int = 1) -> str:
    if not directory:
        return f"catalog/{source_id}/root-{page:04d}.json"
    digest = hashlib.sha256(directory.encode("utf-8")).hexdigest()
    return f"catalog/{source_id}/dirs/{digest}/{page:04d}.json"


def _write_directory_indexes(catalog_root: Path, source: RawSourceCatalog) -> None:
    directories: dict[str, dict[str, dict[str, Any]]] = {"": {}}
    for relative, file_entry in sorted(source.files.items()):
        parts = _safe_parts(relative)
        parent_parts: list[str] = []
        for name in parts[:-1]:
            parent = "/".join(parent_parts)
            child_parts = parent_parts + [name]
            child_path = "/".join(child_parts)
            child_index = _directory_index_path(source.source_id, child_path)
            existing = directories.setdefault(parent, {}).get(name)
            if existing and existing.get("kind") != "directory":
                raise RawSnapshotError("Raw Source 存在文件与目录路径冲突")
            directories[parent][name] = {
                "name": name, "kind": "directory", "index": child_index,
            }
            directories.setdefault(child_path, {})
            parent_parts = child_parts
        parent = "/".join(parent_parts)
        name = parts[-1]
        if name in directories.setdefault(parent, {}):
            raise RawSnapshotError("Raw Source 存在文件与目录路径冲突")
        entry: dict[str, Any] = {
            "name": name, "kind": "file", "path": relative, "size": file_entry.size,
        }
        if file_entry.blob_sha:
            entry["blob_sha"] = file_entry.blob_sha
        if file_entry.sha256:
            entry["sha256"] = file_entry.sha256
        directories[parent][name] = entry

    for directory, children in directories.items():
        entries = [children[name] for name in sorted(children)]
        pages = [entries[i:i + INDEX_PAGE_SIZE] for i in range(0, len(entries), INDEX_PAGE_SIZE)] or [[]]
        for page_number, page_entries in enumerate(pages, start=1):
            relative_index = _directory_index_path(source.source_id, directory, page_number)
            target = catalog_root / relative_index
            target.parent.mkdir(parents=True, exist_ok=True)
            next_path = (
                _directory_index_path(source.source_id, directory, page_number + 1)
                if page_number < len(pages) else None
            )
            payload = {
                "source_id": source.source_id,
                "directory": directory,
                "page": page_number,
                "entries": page_entries,
                "next": next_path,
            }
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            target.chmod(0o444)


def build_raw_catalog(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    destination_root: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> RawCatalog:
    """Pin source revisions and build path indexes without copying repository contents."""
    workspace = workspace_root.resolve(strict=True)
    target = _prepare_target(destination_root)
    catalog_root = target / "catalog"
    catalog_root.mkdir(mode=0o700)
    sources: dict[str, RawSourceCatalog] = {}
    manifest_sources: list[dict[str, Any]] = []
    try:
        for source in knowledge_base.raw_sources:
            _checkpoint(checkpoint)
            source_path = resolve_raw_source_path(workspace, source.location)
            reject_symlink_components(source_path)
            if is_mount_point(source_path):
                raise RawSnapshotError("Raw Source 不允许跨越挂载点")
            info = source_path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
            ):
                raise RawSnapshotError("Raw Source 必须是普通文件或目录")
            if source.adapter == "git":
                if not stat.S_ISDIR(info.st_mode):
                    raise RawSnapshotError("Git Raw Source 必须是仓库目录")
                captured = _build_git_catalog(
                    source_path, source.id, source.ref, checkpoint,
                )
            else:
                captured = _build_filesystem_catalog(source_path, source.id, checkpoint)
            _write_directory_indexes(target, captured)
            sources[source.id] = captured
            manifest_sources.append({
                "id": captured.source_id,
                "adapter": captured.adapter,
                "revision": captured.revision,
                "file_count": captured.file_count,
                "total_bytes": captured.total_bytes,
                "catalog_path": _directory_index_path(captured.source_id, ""),
                "files": [],
            })

        payload = {
            "schema_version": 2,
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "sources": manifest_sources,
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        manifest = {**payload, "snapshot_id": hashlib.sha256(canonical).hexdigest()}
        for directory, _, _ in os.walk(target, topdown=False):
            Path(directory).chmod(0o555)
        return RawCatalog(
            root=target, catalog_root=catalog_root, manifest=manifest, sources=sources,
        )
    except Exception:
        try:
            cleanup_raw_snapshot(target)
        except Exception:
            pass
        raise


def materialize_raw_file(
    catalog: RawCatalog,
    source_id: str,
    relative_path: str,
    raw_view: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Read one catalogued file from its pinned source and copy it into the ACP view."""
    source = catalog.sources.get(source_id)
    if source is None:
        raise RawSnapshotError(f"请求了本轮未授权的 Raw Source：{source_id}")
    parts = _safe_parts(relative_path)
    entry = source.files.get(relative_path)
    if entry is None:
        raise RawSnapshotError(f"文件不在固定 Raw Catalog 中：{source_id}/{relative_path}")
    if entry.size > MAX_MATERIALIZED_FILE_BYTES:
        raise RawSnapshotError(
            f"文件超过单文件按需读取上限 {MAX_MATERIALIZED_FILE_BYTES // (1024 * 1024)} MiB：{relative_path}"
        )
    source_root = raw_view / "sources" / source_id
    target = source_root.joinpath(*parts)
    if target.exists() or target.is_symlink():
        raise RawSnapshotError(f"文件已经物化，拒绝重复读取：{relative_path}")
    if not target.resolve(strict=False).is_relative_to(source_root.resolve(strict=True)):
        raise RawSnapshotError("Raw Source 目标路径超出隔离目录")
    target.parent.mkdir(parents=True, exist_ok=True)
    _checkpoint(checkpoint)
    digest = hashlib.sha256()
    try:
        if source.adapter == "git":
            try:
                reject_symlink_components(source.source_path)
                if is_mount_point(source.source_path):
                    raise RawSnapshotError("Git Raw Source 路径在调查期间变成挂载点")
                if _git_revision(source.source_path, source.revision) != source.revision:
                    raise RawSnapshotError("Git Raw Source Revision 在按需读取前发生变化")
                result = subprocess.run(
                    ["git", "-C", str(source.source_path), "cat-file", "blob", entry.blob_sha or ""],
                    check=True, capture_output=True, timeout=GIT_READ_TIMEOUT_SECONDS,
                    env=_git_env(),
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise RawSnapshotError(f"无法读取固定 Git Blob：{relative_path}") from error
            data = result.stdout
            if len(data) != entry.size:
                raise RawSnapshotError(f"Git Blob 大小与固定 Tree 不一致：{relative_path}")
            git_hasher = hashlib.sha256() if source.object_format == "sha256" else hashlib.sha1()
            git_hasher.update(f"blob {len(data)}\0".encode("ascii"))
            git_hasher.update(data)
            if git_hasher.hexdigest() != entry.blob_sha:
                raise RawSnapshotError(f"Git Blob 对象摘要校验失败：{relative_path}")
            digest.update(data)
            with target.open("xb") as output:
                output.write(data)
        else:
            try:
                before = entry.stat_signature
                source_file_path = (
                    source.source_path
                    if source.source_is_file
                    else source.source_path.joinpath(*parts)
                )
                reject_symlink_components(source_file_path)
                current = source.source_path
                if is_mount_point(current):
                    raise RawSnapshotError("Filesystem Raw Source 在调查期间变成挂载点")
                if not source.source_is_file:
                    for part in parts:
                        current = current / part
                        if is_mount_point(current):
                            raise RawSnapshotError("Filesystem Raw Source 在调查期间跨越挂载点")
                info = source_file_path.lstat()
                if _is_link_or_reparse(info):
                    raise RawSnapshotError("Filesystem Raw Source 在调查期间变成符号链接或重解析点")
                if (before is None or not stat.S_ISREG(info.st_mode)
                        or _safe_signature(info) != before):
                    raise RawSnapshotError(f"Filesystem Raw Source 在按需读取前发生变化：{relative_path}")
                with source_file_path.open("rb") as input_stream, target.open("xb") as output:
                    opened = os.fstat(input_stream.fileno())
                    if _safe_signature(opened) != before:
                        raise RawSnapshotError(f"Filesystem Raw Source 在打开前发生变化：{relative_path}")
                    written = 0
                    while True:
                        _checkpoint(checkpoint)
                        chunk = input_stream.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > entry.size:
                            raise RawSnapshotError(f"Filesystem Raw Source 读取长度异常：{relative_path}")
                        digest.update(chunk)
                        output.write(chunk)
                    after = os.fstat(input_stream.fileno())
                if _safe_signature(after) != before or written != entry.size:
                    raise RawSnapshotError(f"Filesystem Raw Source 在按需读取期间发生变化：{relative_path}")
            except OSError as error:
                raise RawSnapshotError(f"无法按需读取 Filesystem Raw Source：{relative_path}") from error
            if digest.hexdigest() != entry.sha256:
                raise RawSnapshotError(f"Filesystem Raw Source SHA-256 与固定索引不一致：{relative_path}")
        target.chmod(0o444)
    except Exception:
        target.unlink(missing_ok=True)
        raise

    return {
        "path": relative_path,
        "size": entry.size,
        "sha256": digest.hexdigest(),
        **({"blob_sha": entry.blob_sha} if entry.blob_sha else {}),
    }



def search_raw_source(
    catalog: RawCatalog,
    source_id: str,
    query: str,
    path_prefix: str = "",
    max_results: int = 50,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Search a pinned source without materializing its contents into the ACP view."""
    source = catalog.sources.get(source_id)
    if source is None:
        raise RawSnapshotError(f"搜索请求引用了本轮未授权的 Raw Source：{source_id}")
    query = query.strip()
    if (not query or len(query) > 256 or "\x00" in query
            or any(ord(ch) < 32 for ch in query)):
        raise RawSnapshotError("Raw Source 搜索词无效或超过 256 个字符")
    if not 1 <= max_results <= MAX_SEARCH_RESULTS:
        raise RawSnapshotError(f"Raw Source 搜索结果上限必须在 1 到 {MAX_SEARCH_RESULTS} 之间")

    prefix = path_prefix.rstrip("/")
    if prefix:
        _safe_parts(prefix)
        if not any(path == prefix or path.startswith(prefix + "/") for path in source.files):
            raise RawSnapshotError(f"搜索目录不在本轮固定 Catalog 中：{source_id}/{prefix}")

    matches: list[dict[str, Any]] = []
    truncated = False
    scanned_files = 0
    scanned_bytes = 0

    if source.adapter == "git":
        try:
            reject_symlink_components(source.source_path)
            if is_mount_point(source.source_path):
                raise RawSnapshotError("Git Raw Source 路径在搜索期间变成挂载点")
            if _git_revision(source.source_path, source.revision) != source.revision:
                raise RawSnapshotError("Git Raw Source Revision 在搜索前发生变化")
            command = [
                "git", "-c", "core.quotePath=false", "-C", str(source.source_path),
                "grep", "-n", "-I", "-F",
                "--max-count=1", "--full-name", "-e", query, source.revision, "--",
            ]
            if prefix:
                command.append(prefix if prefix in source.files else prefix + "/")
            result = subprocess.run(
                command, check=False, capture_output=True,
                timeout=GIT_SEARCH_TIMEOUT_SECONDS, env=_git_env(),
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RawSnapshotError("无法在固定 Git Revision 中搜索 Raw Source") from error
        if result.returncode not in {0, 1}:
            raise RawSnapshotError("Git Raw Source 搜索失败")
        output = result.stdout
        if len(output) > MAX_SEARCH_OUTPUT_BYTES:
            output = output[:MAX_SEARCH_OUTPUT_BYTES]
            truncated = True
        lines = output.splitlines()
        if truncated and lines and not output.endswith(b"\n"):
            lines = lines[:-1]
        for raw_line in lines:
            _checkpoint(checkpoint)
            try:
                fields = raw_line.decode("utf-8", errors="replace").split(":", 3)
                if len(fields) == 4 and fields[0] == source.revision:
                    _, file_name, line_text, snippet = fields
                else:
                    file_name, line_text, snippet = raw_line.decode(
                        "utf-8", errors="replace"
                    ).split(":", 2)
                line_number = int(line_text)
                _safe_parts(file_name)
            except (ValueError, UnicodeDecodeError) as error:
                raise RawSnapshotError("Git Raw Source 搜索结果无法解析") from error
            matches.append({
                "source_id": source_id,
                "revision": source.revision,
                "path": file_name,
                "line": line_number,
                "snippet": snippet[:500],
            })
            if len(matches) >= max_results:
                truncated = truncated or len(lines) > len(matches)
                break
    else:
        query_bytes = query.encode("utf-8")
        for relative, entry in sorted(source.files.items()):
            _checkpoint(checkpoint)
            if prefix and not (relative == prefix or relative.startswith(prefix + "/")):
                continue
            if scanned_files >= MAX_SEARCH_FILES_PER_REQUEST:
                truncated = True
                break
            if scanned_bytes + entry.size > MAX_SEARCH_BYTES_PER_REQUEST:
                truncated = True
                break
            parts = _safe_parts(relative)
            file_path = (
                source.source_path
                if source.source_is_file
                else source.source_path.joinpath(*parts)
            )
            try:
                reject_symlink_components(file_path)
                current = source.source_path
                if is_mount_point(current):
                    raise RawSnapshotError("Filesystem Raw Source 在搜索期间变成挂载点")
                if not source.source_is_file:
                    for part in parts:
                        current = current / part
                        if is_mount_point(current):
                            raise RawSnapshotError("Filesystem Raw Source 搜索期间跨越挂载点")
                before = file_path.lstat()
                signature = _safe_signature(before)
                if not stat.S_ISREG(before.st_mode) or signature != entry.stat_signature:
                    raise RawSnapshotError(f"Filesystem Raw Source 在搜索前发生变化：{relative}")
                digest = hashlib.sha256()
                file_matches: list[dict[str, Any]] = []
                line_number = 0
                with file_path.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if _safe_signature(opened) != signature:
                        raise RawSnapshotError(f"Filesystem Raw Source 在搜索打开前发生变化：{relative}")
                    for line in stream:
                        _checkpoint(checkpoint)
                        digest.update(line)
                        line_number += 1
                        if query_bytes in line and len(matches) + len(file_matches) < max_results:
                            file_matches.append({
                                "source_id": source_id,
                                "revision": source.revision,
                                "path": relative,
                                "line": line_number,
                                "snippet": line.decode("utf-8", errors="replace").rstrip("\r\n")[:500],
                            })
                    after = os.fstat(stream.fileno())
                if _safe_signature(after) != signature or digest.hexdigest() != entry.sha256:
                    raise RawSnapshotError(f"Filesystem Raw Source 搜索内容与固定 Revision 不一致：{relative}")
            except OSError as error:
                raise RawSnapshotError(f"无法搜索 Filesystem Raw Source：{relative}") from error
            scanned_files += 1
            scanned_bytes += entry.size
            matches.extend(file_matches)
            if len(matches) >= max_results:
                truncated = True
                break

    return {
        "source_id": source_id,
        "revision": source.revision,
        "query": query,
        "path_prefix": prefix,
        "matches": matches,
        "truncated": truncated,
        "scanned_files": scanned_files if source.adapter == "filesystem" else None,
        "scanned_bytes": scanned_bytes if source.adapter == "filesystem" else None,
    }

def cleanup_raw_snapshot(snapshot_root: Path) -> None:
    """Remove a catalog or view created by this module, including read-only files."""
    if snapshot_root.is_symlink():
        raise RawSnapshotError("拒绝清理符号链接形式的 Raw Snapshot")
    if not snapshot_root.exists():
        return
    if not snapshot_root.is_dir():
        raise RawSnapshotError("Raw Snapshot 清理目标不是目录")
    for directory, dirnames, filenames in os.walk(snapshot_root, topdown=False, followlinks=False):
        current = Path(directory)
        for name in filenames:
            item = current / name
            if item.is_symlink():
                item.unlink()
            else:
                item.chmod(0o600)
        for name in dirnames:
            item = current / name
            if item.is_symlink():
                item.unlink()
            else:
                item.chmod(0o700)
        current.chmod(0o700)
    shutil.rmtree(snapshot_root)
