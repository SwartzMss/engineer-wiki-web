from __future__ import annotations

import json
from pathlib import Path

import pytest

from engineer_wiki_web.deepquery_snapshot import RawSnapshotError, materialize_raw_sources
from engineer_wiki_web.deepquery_view import MANIFEST_NAME, prepare_deepquery_view
from engineer_wiki_web.models import KnowledgeBase


def _kb(*sources):
    return KnowledgeBase(
        knowledge_base_id="demo",
        display_name="Demo",
        path="knowledge/wiki",
        raw_sources=list(sources),
    )


def _snapshot(tmp_path: Path) -> tuple[Path, dict]:
    workspace = tmp_path / "workspace"
    source = workspace / "design"
    source.mkdir(parents=True)
    (source / "overview.md").write_text("# Design", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "details.txt").write_text("details", encoding="utf-8")
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})
    snapshot_root = tmp_path / "raw-snapshot"
    manifest = materialize_raw_sources(kb, workspace, snapshot_root)
    return snapshot_root, manifest


def test_prepare_view_copies_only_manifest_files_and_metadata(tmp_path):
    snapshot_root, manifest = _snapshot(tmp_path)

    result = prepare_deepquery_view(snapshot_root, tmp_path / "acp-view")

    view = tmp_path / "acp-view"
    assert result["snapshot_id"] == manifest["snapshot_id"]
    assert result["sources"][0]["revision"] == manifest["sources"][0]["revision"]
    assert (view / "sources/design-docs/overview.md").read_text() == "# Design"
    assert (view / "sources/design-docs/nested/details.txt").read_text() == "details"
    assert json.loads((view / MANIFEST_NAME).read_text())["snapshot_id"] == manifest["snapshot_id"]
    assert not (view / "sources/design-docs/overview.md").stat().st_mode & 0o222
    assert not (snapshot_root / "manifest.json").resolve() == (view / "manifest.json").resolve()


def test_prepare_view_rejects_tampered_source_file_and_cleans_view(tmp_path):
    snapshot_root, _ = _snapshot(tmp_path)
    source_file = snapshot_root / "sources/design-docs/overview.md"
    source_file.chmod(0o600)
    source_file.write_text("# Tampered", encoding="utf-8")

    destination = tmp_path / "acp-view"
    with pytest.raises(RawSnapshotError, match="SHA-256"):
        prepare_deepquery_view(snapshot_root, destination)

    assert not destination.exists()


def test_prepare_view_rejects_manifest_path_traversal(tmp_path):
    snapshot_root, manifest = _snapshot(tmp_path)
    manifest["sources"][0]["files"][0]["path"] = "../outside.txt"
    payload = {key: value for key, value in manifest.items() if key != "snapshot_id"}
    import hashlib
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    manifest["snapshot_id"] = hashlib.sha256(canonical).hexdigest()
    (snapshot_root / "manifest.json").chmod(0o600)
    (snapshot_root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(RawSnapshotError, match="路径穿越"):
        prepare_deepquery_view(snapshot_root, tmp_path / "acp-view")


def test_prepare_view_rejects_modified_filesystem_inventory_revision(tmp_path):
    snapshot_root, manifest = _snapshot(tmp_path)
    manifest["sources"][0]["revision"] = "sha256:" + "0" * 64
    payload = {key: value for key, value in manifest.items() if key != "snapshot_id"}
    import hashlib
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    manifest["snapshot_id"] = hashlib.sha256(canonical).hexdigest()
    (snapshot_root / "manifest.json").chmod(0o600)
    (snapshot_root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(RawSnapshotError, match="Revision"):
        prepare_deepquery_view(snapshot_root, tmp_path / "acp-view")


def test_prepare_view_cancellation_cleans_partial_view(tmp_path):
    snapshot_root, _ = _snapshot(tmp_path)
    calls = 0

    def cancel_after_copy():
        nonlocal calls
        calls += 1
        if calls > 2:
            raise RuntimeError("cancelled")

    destination = tmp_path / "acp-view"
    with pytest.raises(RuntimeError, match="cancelled"):
        prepare_deepquery_view(snapshot_root, destination, checkpoint=cancel_after_copy)

    assert not destination.exists()


def test_prepare_view_requires_fresh_destination(tmp_path):
    snapshot_root, _ = _snapshot(tmp_path)
    destination = tmp_path / "acp-view"
    destination.mkdir()

    with pytest.raises(RawSnapshotError, match="全新目录"):
        prepare_deepquery_view(snapshot_root, destination)
