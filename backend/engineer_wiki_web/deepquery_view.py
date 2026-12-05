"""Verify a pinned Raw Snapshot and materialize an isolated ACP read-only view."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

from .deepquery_snapshot import (
    MAX_FILE_BYTES,
    MAX_FILES_PER_SOURCE,
    MAX_SOURCE_BYTES,
    RawSnapshotError,
    cleanup_raw_snapshot,
)

_SHA_RE = re.compile(r"^[0-9a-f]{40,64}$")
_INVENTORY_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_INVALID_CHARS = frozenset('<>:"\\\\|?*')
MANIFEST_NAME = "deepquery-manifest.json"


def _checkpoint(checkpoint: Callable[[], None] | None) -> None:
    if checkpoint is not None:
        checkpoint()


def _parts(value: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value or value.startswith("/"):
        raise RawSnapshotError("Raw Snapshot Manifest 包含无效路径")
    parts = tuple(value.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise RawSnapshotError("Raw Snapshot Manifest 包含路径穿越")
    for part in parts:
        if (part.endswith((" ", ".")) or any(ch in _INVALID_CHARS for ch in part)
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in part)
                or PureWindowsPath(part).is_reserved()):
            raise RawSnapshotError("Raw Snapshot Manifest 包含不安全路径名称")
    return parts


def _read_manifest(snapshot_root: Path) -> dict[str, Any]:
    root = snapshot_root.resolve(strict=True)
    if not root.is_dir() or snapshot_root.is_symlink():
        raise RawSnapshotError("Raw Snapshot 根目录无效")
    manifest_path = root / "manifest.json"
    try:
        info = manifest_path.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024 * 1024:
            raise RawSnapshotError("Raw Snapshot Manifest 文件无效")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise RawSnapshotError("无法读取 Raw Snapshot Manifest") from error
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest.get("schema_version") != 1):
        raise RawSnapshotError("Raw Snapshot Manifest 版本不支持")
    snapshot_id = manifest.get("snapshot_id")
    payload = {key: value for key, value in manifest.items() if key != "snapshot_id"}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if not isinstance(snapshot_id, str) or hashlib.sha256(canonical).hexdigest() != snapshot_id:
        raise RawSnapshotError("Raw Snapshot Manifest 摘要校验失败")
    if not isinstance(manifest.get("knowledge_base_id"), str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{0,62}", manifest["knowledge_base_id"]
    ):
        raise RawSnapshotError("Raw Snapshot Knowledge Base ID 无效")
    if (not isinstance(manifest.get("sources"), list) or not manifest["sources"]
            or len(manifest["sources"]) > 20):
        raise RawSnapshotError("Raw Snapshot 来源数量无效")
    return manifest


def _copy_verified_file(source: Path, target: Path, expected_size: int, expected_hash: str,
                        checkpoint: Callable[[], None] | None) -> None:
    if not 0 <= expected_size <= MAX_FILE_BYTES or not re.fullmatch(r"[0-9a-f]{64}", expected_hash or ""):
        raise RawSnapshotError("Raw Snapshot 文件清单字段无效")
    try:
        info = source.lstat()
    except OSError as error:
        raise RawSnapshotError("Raw Snapshot 文件缺失") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size != expected_size:
        raise RawSnapshotError("Raw Snapshot 文件类型或大小与 Manifest 不一致")
    digest = hashlib.sha256()
    written = 0
    try:
        with source.open("rb") as input_stream, target.open("xb") as output_stream:
            opened = os.fstat(input_stream.fileno())
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
            ):
                raise RawSnapshotError("Raw Snapshot 文件在打开前发生变化")
            while True:
                _checkpoint(checkpoint)
                chunk = input_stream.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > expected_size:
                    raise RawSnapshotError("Raw Snapshot 文件读取长度超过 Manifest")
                digest.update(chunk)
                output_stream.write(chunk)
            after = os.fstat(input_stream.fileno())
        if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
        ):
            raise RawSnapshotError("Raw Snapshot 文件在读取期间发生变化")
    except OSError as error:
        raise RawSnapshotError("无法复制 Raw Snapshot 文件") from error
    if written != expected_size or digest.hexdigest() != expected_hash:
        raise RawSnapshotError("Raw Snapshot 文件 SHA-256 校验失败")
    target.chmod(0o444)


def prepare_deepquery_view(
    snapshot_root: Path,
    destination_root: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Verify every manifest entry and copy only those files into a fresh ACP cwd."""
    manifest = _read_manifest(snapshot_root)
    source_root = snapshot_root.resolve(strict=True) / "sources"
    if source_root.is_symlink() or not source_root.is_dir():
        raise RawSnapshotError("Raw Snapshot sources 目录无效")
    if destination_root.exists() or destination_root.is_symlink():
        raise RawSnapshotError("DeepQuery ACP View 必须使用全新目录")
    destination_root.mkdir(parents=True, mode=0o700)
    destination = destination_root.resolve(strict=True)
    total_all = 0
    seen_ids: set[str] = set()
    try:
        view_sources = destination / "sources"
        view_sources.mkdir(mode=0o700)
        for source in manifest["sources"]:
            _checkpoint(checkpoint)
            if not isinstance(source, dict):
                raise RawSnapshotError("Raw Snapshot 来源条目无效")
            source_id = source.get("id")
            adapter = source.get("adapter")
            revision = source.get("revision")
            if not isinstance(source_id, str) or not _SOURCE_ID_RE.fullmatch(source_id) or source_id in seen_ids:
                raise RawSnapshotError("Raw Snapshot 来源 ID 无效或重复")
            seen_ids.add(source_id)
            if adapter == "git":
                if not isinstance(revision, str) or not _SHA_RE.fullmatch(revision):
                    raise RawSnapshotError("Git Raw Snapshot Revision 无效")
            elif adapter == "filesystem":
                if not isinstance(revision, str) or not _INVENTORY_RE.fullmatch(revision):
                    raise RawSnapshotError("Filesystem Raw Snapshot Revision 无效")
            else:
                raise RawSnapshotError("Raw Snapshot Adapter 不支持")
            location = source.get("location")
            if not isinstance(location, str):
                raise RawSnapshotError("Raw Snapshot 来源定位信息缺失")
            _parts(location)
            entries = source.get("files")
            if not isinstance(entries, list) or len(entries) > MAX_FILES_PER_SOURCE:
                raise RawSnapshotError("Raw Snapshot 文件清单无效")
            if type(source.get("file_count")) is not int or source["file_count"] != len(entries):
                raise RawSnapshotError("Raw Snapshot 文件数量与 Manifest 不一致")
            source_dir = source_root / source_id
            if source_dir.is_symlink() or not source_dir.is_dir():
                raise RawSnapshotError("Raw Snapshot 来源目录缺失或不安全")
            view_dir = view_sources / source_id
            view_dir.mkdir(mode=0o700)
            seen_paths: set[str] = set()
            source_total = 0
            for entry in entries:
                _checkpoint(checkpoint)
                if not isinstance(entry, dict):
                    raise RawSnapshotError("Raw Snapshot 文件条目无效")
                relative = entry.get("path")
                parts = _parts(relative)
                key = "/".join(parts).casefold()
                if key in seen_paths or any(
                    existing.startswith(key + "/") or key.startswith(existing + "/")
                    for existing in seen_paths
                ):
                    raise RawSnapshotError("Raw Snapshot 存在重复、大小写冲突或文件目录前缀冲突")
                seen_paths.add(key)
                size = entry.get("size")
                if type(size) is not int or size < 0:
                    raise RawSnapshotError("Raw Snapshot 文件大小无效")
                source_total += size
                total_all += size
                if source_total > MAX_SOURCE_BYTES:
                    raise RawSnapshotError("Raw Snapshot 单来源大小超过安全上限")
                if total_all > MAX_SOURCE_BYTES * len(manifest["sources"]):
                    raise RawSnapshotError("Raw Snapshot 总大小超过安全上限")
                source_file = source_dir.joinpath(*parts)
                current = source_dir
                for part in parts:
                    current = current / part
                    try:
                        current_info = current.lstat()
                    except OSError as error:
                        raise RawSnapshotError("Raw Snapshot 文件路径缺失") from error
                    if stat.S_ISLNK(current_info.st_mode):
                        raise RawSnapshotError("Raw Snapshot 文件路径包含符号链接")
                target = view_dir.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                _copy_verified_file(source_file, target, size, entry.get("sha256"), checkpoint)
            if type(source.get("total_bytes")) is not int or source["total_bytes"] != source_total:
                raise RawSnapshotError("Raw Snapshot 来源总大小与 Manifest 不一致")
            if adapter == "filesystem":
                inventory = hashlib.sha256(
                    json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()
                if revision != "sha256:" + inventory:
                    raise RawSnapshotError("Filesystem Raw Snapshot Revision 与文件清单不一致")
            view_sources.joinpath(source_id).chmod(0o555)

        # Copy the verified manifest under a stable, discoverable name for the Skill.
        manifest_payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        manifest_target = destination / MANIFEST_NAME
        with manifest_target.open("xb") as stream:
            stream.write(manifest_payload)
        manifest_target.chmod(0o444)
        for directory, _, _ in os.walk(destination, topdown=False):
            Path(directory).chmod(0o555)
        return {
            "knowledge_base_id": manifest["knowledge_base_id"],
            "snapshot_id": manifest["snapshot_id"],
            "sources": [
                {
                    "id": item["id"], "adapter": item["adapter"],
                    "location": item["location"], "revision": item["revision"],
                    "file_count": item["file_count"], "total_bytes": item["total_bytes"],
                }
                for item in manifest["sources"]
            ],
            "view_path": str(destination),
        }
    except Exception:
        try:
            cleanup_raw_snapshot(destination)
        except Exception:
            pass
        raise
