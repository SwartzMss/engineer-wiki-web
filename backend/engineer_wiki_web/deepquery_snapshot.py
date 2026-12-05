"""Create bounded, deterministic, read-only snapshots of authorized Raw Sources.

This module is a preparation primitive only. It does not start an Agent or grant
an ACP process access to the original source directories.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

from .models import KnowledgeBase
from .paths import is_mount_point, resolve_workspace_path

MAX_FILES_PER_SOURCE = 5000
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_SNAPSHOT_BYTES = 256 * 1024 * 1024
MAX_GIT_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 16 * 1024 * 1024
GIT_TIMEOUT_SECONDS = 30
_ARCHIVE_TIMEOUT_SECONDS = 90
_SHA_RE = re.compile(r"^[0-9a-f]{40,64}$")
_INVALID_COMPONENT_CHARS = frozenset('<>:"\\\\|?*')


class RawSnapshotError(RuntimeError):
    """A Raw Source could not be captured as a complete immutable snapshot."""


def _checkpoint(checkpoint: Callable[[], None] | None) -> None:
    if checkpoint is not None:
        checkpoint()


def _safe_parts(name: str) -> tuple[str, ...]:
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        raise RawSnapshotError("Raw Source 包含不安全的绝对路径或分隔符")
    parts = tuple(name.split("/"))
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise RawSnapshotError("Raw Source 包含路径穿越")
    for part in parts:
        if (part.endswith((" ", ".")) or any(ch in _INVALID_COMPONENT_CHARS for ch in part)
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in part)
                or PureWindowsPath(part).is_reserved()):
            raise RawSnapshotError("Raw Source 包含不可移植的路径名称")
    return parts


def _safe_destination(root: Path, parts: tuple[str, ...]) -> Path:
    target = root.joinpath(*parts)
    if not target.resolve(strict=False).is_relative_to(root.resolve(strict=True)):
        raise RawSnapshotError("快照目标路径超出隔离目录")
    return target


def _write_stream(source, target: Path, *, expected_size: int, total: int,
                  checkpoint: Callable[[], None] | None) -> tuple[str, int]:
    if expected_size < 0 or expected_size > MAX_FILE_BYTES or total + expected_size > MAX_SOURCE_BYTES:
        raise RawSnapshotError("Raw Source 文件或总大小超过安全上限")
    digest = hashlib.sha256()
    written = 0
    with target.open("xb") as output:
        while True:
            _checkpoint(checkpoint)
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > expected_size or total + written > MAX_SOURCE_BYTES:
                raise RawSnapshotError("Raw Source 在读取期间超过大小限制")
            digest.update(chunk)
            output.write(chunk)
    if written != expected_size:
        raise RawSnapshotError("Raw Source 文件在快照期间发生变化或读取不完整")
    target.chmod(0o444)
    return digest.hexdigest(), written


def _prepare_target(path: Path) -> Path:
    if path.exists() or path.is_symlink():
        raise RawSnapshotError("Raw Snapshot 目标必须是全新的目录")
    path.mkdir(parents=True, mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise RawSnapshotError("Raw Snapshot 目标目录不安全")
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
    if not _SHA_RE.fullmatch(commit):
        raise RawSnapshotError("Git 返回了无效的完整 Commit SHA")
    return commit


def _capture_git(source_path: Path, destination: Path, source_id: str,
                 ref: str | None, checkpoint: Callable[[], None] | None) -> dict[str, Any]:
    commit = _git_revision(source_path, ref)
    fd, archive_name = tempfile.mkstemp(prefix="raw-", suffix=".tar", dir=destination.parent)
    os.close(fd)
    archive_path = Path(archive_name)
    try:
        _checkpoint(checkpoint)
        try:
            subprocess.run(
                ["git", "-C", str(source_path), "archive", "--format=tar",
                 "--output", str(archive_path), commit],
                check=True, capture_output=True, timeout=_ARCHIVE_TIMEOUT_SECONDS,
                env=_git_env(),
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RawSnapshotError("无法从固定 Commit 创建 Git 归档") from error
        if archive_path.stat().st_size > MAX_GIT_ARCHIVE_BYTES:
            raise RawSnapshotError("Git Raw Source 归档超过 128 MiB 安全上限")
        files: list[dict[str, Any]] = []
        seen: set[str] = set()
        total = 0
        with tarfile.open(archive_path, mode="r:") as archive:
            for member in archive:
                _checkpoint(checkpoint)
                if member.isdir():
                    parts = _safe_parts(member.name.rstrip("/"))
                    directory = _safe_destination(destination, parts)
                    directory.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise RawSnapshotError("Git Raw Source 包含符号链接、硬链接或特殊文件")
                parts = _safe_parts(member.name)
                key = "/".join(parts).casefold()
                if key in seen:
                    raise RawSnapshotError("Git Raw Source 存在重复或大小写冲突的路径")
                seen.add(key)
                if len(files) >= MAX_FILES_PER_SOURCE:
                    raise RawSnapshotError("Git Raw Source 文件数量超过 5000 个")
                target = _safe_destination(destination, parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = archive.extractfile(member)
                if stream is None:
                    raise RawSnapshotError("无法读取 Git 归档文件")
                with stream:
                    digest, size = _write_stream(
                        stream, target, expected_size=member.size, total=total,
                        checkpoint=checkpoint,
                    )
                total += size
                files.append({"path": "/".join(parts), "size": size, "sha256": digest})
        files.sort(key=lambda item: item["path"])
        return {
            "id": source_id, "adapter": "git", "revision": commit,
            "files": files, "file_count": len(files), "total_bytes": total,
        }
    finally:
        archive_path.unlink(missing_ok=True)


def _capture_filesystem_file(source_path: Path, destination: Path,
                              checkpoint: Callable[[], None] | None) -> dict[str, Any]:
    parts = _safe_parts(source_path.name)
    info = source_path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise RawSnapshotError("Filesystem Raw Source 必须是普通文件")
    target = _safe_destination(destination, parts)
    with source_path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
        ):
            raise RawSnapshotError("Filesystem Raw Source 在打开前发生变化")
        digest, size = _write_stream(
            stream, target, expected_size=info.st_size, total=0,
            checkpoint=checkpoint,
        )
        after = os.fstat(stream.fileno())
    if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    ):
        raise RawSnapshotError("Filesystem Raw Source 在读取期间发生变化")
    files = [{"path": "/".join(parts), "size": size, "sha256": digest}]
    inventory = hashlib.sha256(
        json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "adapter": "filesystem", "revision": "sha256:" + inventory,
        "files": files, "file_count": 1, "total_bytes": size,
    }


def _capture_filesystem(source_path: Path, destination: Path, source_id: str,
                        checkpoint: Callable[[], None] | None) -> dict[str, Any]:
    if source_path.is_file():
        captured = _capture_filesystem_file(source_path, destination, checkpoint)
        return {"id": source_id, **captured}
    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = 0
    stack = [(source_path, ())]
    while stack:
        _checkpoint(checkpoint)
        directory, prefix = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda item: item.name, reverse=True)
        except OSError as error:
            raise RawSnapshotError("无法完整枚举 Filesystem Raw Source") from error
        for entry in entries:
            _checkpoint(checkpoint)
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
                raise RawSnapshotError("Filesystem Raw Source 在快照期间发生变化") from error
            if stat.S_ISLNK(info.st_mode) or is_mount_point(path):
                raise RawSnapshotError("Filesystem Raw Source 包含符号链接或挂载点")
            if stat.S_ISDIR(info.st_mode):
                stack.append((path, parts))
                continue
            if not stat.S_ISREG(info.st_mode):
                raise RawSnapshotError("Filesystem Raw Source 包含特殊文件")
            if len(files) >= MAX_FILES_PER_SOURCE:
                raise RawSnapshotError("Filesystem Raw Source 文件数量超过 5000 个")
            if info.st_size > MAX_FILE_BYTES or total + info.st_size > MAX_SOURCE_BYTES:
                raise RawSnapshotError("Filesystem Raw Source 文件或总大小超过安全上限")
            target = _safe_destination(destination, parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
                    ):
                        raise RawSnapshotError("Filesystem Raw Source 在打开前发生变化")
                    digest, size = _write_stream(
                        stream, target, expected_size=info.st_size, total=total,
                        checkpoint=checkpoint,
                    )
                    after = os.fstat(stream.fileno())
                if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
                    info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
                ):
                    raise RawSnapshotError("Filesystem Raw Source 在读取期间发生变化")
            except OSError as error:
                raise RawSnapshotError("无法读取 Filesystem Raw Source 文件") from error
            total += size
            files.append({"path": relative, "size": size, "sha256": digest})
    files.sort(key=lambda item: item["path"])
    inventory = hashlib.sha256(
        json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "id": source_id, "adapter": "filesystem", "revision": "sha256:" + inventory,
        "files": files, "file_count": len(files), "total_bytes": total,
    }


def cleanup_raw_snapshot(snapshot_root: Path) -> None:
    """Remove a snapshot created by this module, including read-only files on Windows."""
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


def materialize_raw_sources(
    knowledge_base: KnowledgeBase,
    workspace_root: Path,
    destination_root: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Capture every explicitly authorized source; any partial failure aborts all output."""
    workspace = workspace_root.resolve(strict=True)
    target = _prepare_target(destination_root)
    source_root = target / "sources"
    manifest_sources = []
    total_snapshot_bytes = 0
    try:
        source_root.mkdir(mode=0o700)
        for source in knowledge_base.raw_sources:
            _checkpoint(checkpoint)
            source_path = resolve_workspace_path(workspace, source.location)
            # Re-check all path components immediately before materialization.
            current = workspace
            for part in Path(source.location).parts:
                current = current / part
                if stat.S_ISLNK(current.lstat().st_mode):
                    raise RawSnapshotError("Raw Source 路径包含符号链接")
            if is_mount_point(source_path):
                raise RawSnapshotError("Raw Source 不允许跨越挂载点")
            info = source_path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise RawSnapshotError("Raw Source 必须是普通文件或目录")
            if source.adapter == "git" and not stat.S_ISDIR(info.st_mode):
                raise RawSnapshotError("Git Raw Source 必须是仓库目录")
            source_destination = source_root / source.id
            source_destination.mkdir(mode=0o700)
            if source.adapter == "git":
                captured = _capture_git(
                    source_path, source_destination, source.id, source.ref, checkpoint
                )
            else:
                captured = _capture_filesystem(
                    source_path, source_destination, source.id, checkpoint
                )
            total_snapshot_bytes += captured["total_bytes"]
            if total_snapshot_bytes > MAX_TOTAL_SNAPSHOT_BYTES:
                raise RawSnapshotError("Raw Snapshot 总大小超过 256 MiB 安全上限")
            captured["location"] = source.location
            captured["requested_ref"] = source.ref
            manifest_sources.append(captured)

        manifest_payload = {
            "schema_version": 1,
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "sources": manifest_sources,
        }
        canonical = json.dumps(
            manifest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        manifest = {
            **manifest_payload,
            "snapshot_id": hashlib.sha256(canonical).hexdigest(),
        }
        manifest_path = target / "manifest.json"
        with manifest_path.open("xb") as stream:
            stream.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        manifest_path.chmod(0o444)
        for directory, _, _ in os.walk(target, topdown=False):
            Path(directory).chmod(0o555)
        return manifest
    except Exception:
        try:
            cleanup_raw_snapshot(target)
        except Exception:
            pass
        raise
