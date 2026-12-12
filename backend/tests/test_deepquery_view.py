from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engineer_wiki_web.deepquery_snapshot import build_raw_catalog, materialize_raw_file
from engineer_wiki_web.deepquery_view import (
    prepare_deepquery_view,
    set_tree_readonly,
    set_tree_writable,
    write_deepquery_manifest,
)
from engineer_wiki_web.models import KnowledgeBase


def _kb(*sources):
    return KnowledgeBase(
        knowledge_base_id="demo",
        display_name="Demo",
        path="knowledge/wiki",
        raw_sources=list(sources),
    )


def _catalog(tmp_path: Path):
    workspace = tmp_path / "workspace"
    source = workspace / "design"
    source.mkdir(parents=True)
    (source / "overview.md").write_text("# Design", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "details.txt").write_text("details", encoding="utf-8")
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})
    return build_raw_catalog(kb, workspace, tmp_path / "raw-catalog")


def test_prepare_view_copies_only_catalog_metadata_and_empty_source_directories(tmp_path):
    catalog = _catalog(tmp_path)

    result = prepare_deepquery_view(catalog, tmp_path / "acp-view")

    view = tmp_path / "acp-view"
    assert result["snapshot_id"] == catalog.manifest["snapshot_id"]
    assert result["sources"][0]["revision"] == catalog.manifest["sources"][0]["revision"]
    assert (view / result["sources"][0]["catalog_path"]).is_file()
    assert (view / "catalog/design-docs").is_dir()
    assert (view / "sources/design-docs").is_dir()
    assert not (view / "sources/design-docs/overview.md").exists()
    assert not (view / "sources/design-docs/nested/details.txt").exists()
    assert "location" not in result["sources"][0]
    assert not (view / "deepquery-manifest.json").stat().st_mode & 0o222


def test_materializing_a_file_updates_the_manifest_and_keeps_view_read_only(tmp_path):
    catalog = _catalog(tmp_path)
    view = tmp_path / "acp-view"
    manifest = prepare_deepquery_view(catalog, view)

    set_tree_writable(view)
    loaded = materialize_raw_file(catalog, "design-docs", "nested/details.txt", view)
    manifest["sources"][0]["files"].append(loaded)
    write_deepquery_manifest(view, manifest)
    set_tree_readonly(view)

    assert (view / "sources/design-docs/nested/details.txt").read_text() == "details"
    stored = json.loads((view / "deepquery-manifest.json").read_text())
    assert stored["sources"][0]["files"] == [loaded]
    assert not (view / "sources/design-docs/nested/details.txt").stat().st_mode & 0o222
    assert not (view / "deepquery-manifest.json").stat().st_mode & 0o222


def test_prepare_view_requires_fresh_destination(tmp_path):
    catalog = _catalog(tmp_path)
    destination = tmp_path / "acp-view"
    destination.mkdir()

    with pytest.raises(Exception, match="全新目录"):
        prepare_deepquery_view(catalog, destination)


def test_repeated_manifest_writes_succeed_while_view_stays_read_only(tmp_path):
    catalog = _catalog(tmp_path)
    view = tmp_path / "acp-view"
    manifest = prepare_deepquery_view(catalog, view)

    set_tree_writable(view)
    manifest["marker"] = "first"
    write_deepquery_manifest(view, manifest)
    manifest_path = view / "deepquery-manifest.json"
    assert json.loads(manifest_path.read_text())["marker"] == "first"
    assert not manifest_path.stat().st_mode & 0o222

    manifest["marker"] = "second"
    write_deepquery_manifest(view, manifest)
    assert json.loads(manifest_path.read_text())["marker"] == "second"
    assert not manifest_path.stat().st_mode & 0o222


def test_manifest_write_failure_restores_read_only_and_preserves_exception(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path)
    view = tmp_path / "acp-view"
    manifest = prepare_deepquery_view(catalog, view)
    set_tree_writable(view)
    manifest_path = view / "deepquery-manifest.json"
    manifest_path.chmod(0o444)
    original_bytes = manifest_path.read_bytes()

    class Boom(RuntimeError):
        pass

    def explode(src, dst):
        raise Boom("replace failed")

    monkeypatch.setattr("engineer_wiki_web.deepquery_view.os.replace", explode)

    with pytest.raises(Boom, match="replace failed"):
        write_deepquery_manifest(view, manifest)

    assert not (view / "deepquery-manifest.json.tmp").exists()
    assert manifest_path.read_bytes() == original_bytes
    assert not manifest_path.stat().st_mode & 0o222


def test_manifest_write_failure_cleans_temp_when_permission_restore_fails(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path)
    view = tmp_path / "acp-view"
    manifest = prepare_deepquery_view(catalog, view)
    set_tree_writable(view)
    manifest_path = view / "deepquery-manifest.json"
    manifest_path.chmod(0o444)

    class Boom(RuntimeError):
        pass

    real_chmod = os.chmod

    def flaky_chmod(path, mode, *args, **kwargs):
        if Path(path) == manifest_path and mode == 0o444:
            raise OSError(13, "permission restore denied")
        return real_chmod(path, mode, *args, **kwargs)

    def explode(src, dst):
        raise Boom("replace failed")

    monkeypatch.setattr("engineer_wiki_web.deepquery_view.os.replace", explode)
    monkeypatch.setattr("engineer_wiki_web.deepquery_view.os.chmod", flaky_chmod)

    with pytest.raises(Boom, match="replace failed"):
        write_deepquery_manifest(view, manifest)

    assert not (view / "deepquery-manifest.json.tmp").exists()
