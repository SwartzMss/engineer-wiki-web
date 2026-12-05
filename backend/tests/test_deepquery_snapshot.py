from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from engineer_wiki_web.deepquery_snapshot import (
    RawSnapshotError,
    cleanup_raw_snapshot,
    materialize_raw_sources,
)
from engineer_wiki_web.models import KnowledgeBase


def _kb(*sources):
    return KnowledgeBase(
        knowledge_base_id="demo",
        display_name="Demo",
        path="knowledge/wiki",
        raw_sources=list(sources),
    )


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _git_repo(root: Path) -> Path:
    repo = root / "code"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Snapshot Test")
    _git(repo, "config", "user.email", "snapshot@example.invalid")
    _git(repo, "branch", "-M", "main")
    return repo


def test_filesystem_snapshot_has_stable_inventory_and_read_only_files(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "design"
    source.mkdir(parents=True)
    (source / "overview.md").write_text("design-v1", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "detail.txt").write_text("detail", encoding="utf-8")
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})

    first = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-one")
    second = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-two")

    assert first["snapshot_id"] == second["snapshot_id"]
    assert first["sources"][0]["revision"] == second["sources"][0]["revision"]
    assert (tmp_path / "snapshot-one/sources/design-docs/overview.md").read_text() == "design-v1"
    assert (tmp_path / "snapshot-one/sources/design-docs/nested/detail.txt").read_text() == "detail"
    assert json.loads((tmp_path / "snapshot-one/manifest.json").read_text())["snapshot_id"] == first["snapshot_id"]
    assert not (tmp_path / "snapshot-one/sources/design-docs/overview.md").stat().st_mode & 0o222


def test_filesystem_snapshot_supports_absolute_source_outside_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external-project"
    external.mkdir()
    (external / "design.md").write_text("external design", encoding="utf-8")
    kb = _kb({"id": "external-docs", "adapter": "filesystem", "location": str(external)})

    result = materialize_raw_sources(kb, workspace, tmp_path / "snapshot")

    assert result["sources"][0]["file_count"] == 1
    assert (tmp_path / "snapshot/sources/external-docs/design.md").read_text() == "external design"


def test_filesystem_single_file_source_is_supported(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "design.md").write_text("single file", encoding="utf-8")
    kb = _kb({"id": "design-doc", "adapter": "filesystem", "location": "design.md"})

    result = materialize_raw_sources(kb, workspace, tmp_path / "snapshot")

    assert result["sources"][0]["file_count"] == 1
    assert (tmp_path / "snapshot/sources/design-doc/design.md").read_text() == "single file"


def test_filesystem_revision_changes_when_any_file_changes(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    file = source / "a.md"
    file.write_text("v1", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})

    first = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-one")
    file.write_text("v2", encoding="utf-8")
    second = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-two")

    assert first["sources"][0]["revision"] != second["sources"][0]["revision"]
    assert first["snapshot_id"] != second["snapshot_id"]


def test_git_snapshot_pins_commit_and_ignores_later_worktree_changes(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    source_file = repo / "module.txt"
    source_file.write_text("commit-one", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "first")
    first_commit = _git(repo, "rev-parse", "HEAD")
    kb = _kb({"id": "product-code", "adapter": "git", "location": "code", "ref": "main"})

    first = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-one")
    source_file.write_text("uncommitted-change", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "second")
    second = materialize_raw_sources(kb, workspace, tmp_path / "snapshot-two")

    assert first["sources"][0]["revision"] == first_commit
    assert (tmp_path / "snapshot-one/sources/product-code/module.txt").read_text() == "commit-one"
    assert second["sources"][0]["revision"] != first["sources"][0]["revision"]
    assert (tmp_path / "snapshot-two/sources/product-code/module.txt").read_text() == "uncommitted-change"


def test_git_snapshot_rejects_symlinks_without_materializing_partial_data(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    try:
        (repo / "linked.txt").symlink_to(outside)
    except OSError:
        pytest.skip("当前环境不允许创建文件符号链接")
    _git(repo, "add", "linked.txt")
    _git(repo, "commit", "-qm", "symlink")
    kb = _kb({"id": "product-code", "adapter": "git", "location": "code"})

    destination = tmp_path / "snapshot"
    with pytest.raises(RawSnapshotError, match="符号链接"):
        materialize_raw_sources(kb, workspace, destination)

    assert not destination.exists()


def test_snapshot_cancellation_cleans_partial_output(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    (source / "a.md").write_text("data", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})

    def cancel():
        raise RuntimeError("cancelled")

    destination = tmp_path / "snapshot"
    with pytest.raises(RuntimeError, match="cancelled"):
        materialize_raw_sources(kb, workspace, destination, checkpoint=cancel)

    assert not destination.exists()


def test_snapshot_requires_a_new_destination_directory(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "docs").mkdir(parents=True)
    destination = tmp_path / "existing"
    destination.mkdir()

    with pytest.raises(RawSnapshotError, match="全新的目录"):
        materialize_raw_sources(
            _kb({"id": "docs", "adapter": "filesystem", "location": "docs"}),
            workspace,
            destination,
        )


def test_cleanup_removes_read_only_snapshot_tree(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    (source / "nested").mkdir()
    (source / "nested" / "a.md").write_text("data", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})
    destination = tmp_path / "snapshot"
    materialize_raw_sources(kb, workspace, destination)

    cleanup_raw_snapshot(destination)

    assert not destination.exists()
