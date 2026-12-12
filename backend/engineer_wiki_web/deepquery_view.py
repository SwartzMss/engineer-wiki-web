"""Build a small ACP view containing catalog indexes and only materialized files."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .deepquery_snapshot import RawCatalog, RawSnapshotError


MANIFEST_NAME = "deepquery-manifest.json"


def set_tree_readonly(root: Path) -> None:
    if root.is_symlink() or not root.is_dir():
        raise RawSnapshotError("DeepQuery View 根目录无效")
    for directory, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
        current = Path(directory)
        for name in filenames:
            item = current / name
            if item.is_symlink():
                raise RawSnapshotError("DeepQuery View 不允许包含符号链接")
            item.chmod(0o444)
        for name in dirnames:
            item = current / name
            if item.is_symlink():
                raise RawSnapshotError("DeepQuery View 不允许包含符号链接")
            item.chmod(0o555)
        current.chmod(0o555)


def set_tree_writable(root: Path) -> None:
    if root.is_symlink() or not root.is_dir():
        raise RawSnapshotError("DeepQuery View 根目录无效")
    for directory, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        if current.is_symlink():
            raise RawSnapshotError("DeepQuery View 不允许包含符号链接")
        current.chmod(0o700)
        for name in dirnames:
            item = current / name
            if item.is_symlink():
                raise RawSnapshotError("DeepQuery View 不允许包含符号链接")
        for name in filenames:
            item = current / name
            if item.is_symlink():
                raise RawSnapshotError("DeepQuery View 不允许包含符号链接")
            item.chmod(0o600)


def write_deepquery_manifest(raw_view: Path, manifest: dict) -> None:
    if raw_view.is_symlink() or not raw_view.is_dir():
        raise RawSnapshotError("DeepQuery View 根目录无效")
    target = raw_view / MANIFEST_NAME
    if target.is_symlink() or not target.is_file():
        raise RawSnapshotError("DeepQuery Manifest 文件无效")
    temporary = raw_view / (MANIFEST_NAME + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        raise RawSnapshotError("DeepQuery Manifest 临时文件已存在")
    payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
        if target.exists() and not target.is_symlink():
            target.chmod(0o600)
        os.replace(temporary, target)
        target.chmod(0o444)
    except Exception:
        try:
            if target.exists() and not target.is_symlink():
                target.chmod(0o444)
        except OSError:
            pass
        try:
            if temporary.exists() and not temporary.is_symlink():
                temporary.chmod(0o600)
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def prepare_deepquery_view(catalog: RawCatalog, destination_root: Path) -> dict:
    """Copy catalog metadata only; source file contents are fetched on demand."""
    if destination_root.exists() or destination_root.is_symlink():
        raise RawSnapshotError("DeepQuery ACP View 必须使用全新目录")
    destination_root.mkdir(parents=True, mode=0o700)
    destination = destination_root.resolve(strict=True)
    try:
        catalog_target = destination / "catalog"
        catalog_target.mkdir(mode=0o700)
        for source_id in catalog.sources:
            source_catalog = catalog.catalog_root / source_id
            if source_catalog.is_symlink() or not source_catalog.is_dir():
                raise RawSnapshotError("Raw Catalog 来源索引目录缺失或不安全")
            shutil.copytree(source_catalog, catalog_target / source_id)
            source_view = destination / "sources" / source_id
            source_view.mkdir(parents=True, mode=0o700)
        manifest = json.loads(json.dumps(catalog.manifest, ensure_ascii=False))
        manifest_path = destination / MANIFEST_NAME
        with manifest_path.open("xb") as stream:
            stream.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        set_tree_readonly(destination)
        return manifest
    except Exception:
        try:
            from .deepquery_snapshot import cleanup_raw_snapshot
            cleanup_raw_snapshot(destination)
        except Exception:
            pass
        raise
