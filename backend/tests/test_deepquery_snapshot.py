from __future__ import annotations

import json
import shutil
import subprocess
from io import BytesIO

from docx import Document
from pathlib import Path

import pytest

from engineer_wiki_web.deepquery_snapshot import (
    RawFile,
    RawSnapshotError,
    _filesystem_revision,
    build_raw_catalog,
    cleanup_raw_snapshot,
    materialize_raw_file,
    search_raw_source,
)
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


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()



def _new_git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "Snapshot Test")
    _git(path, "config", "user.email", "snapshot@example.invalid")
    _git(path, "branch", "-M", "main")
    return path


def _git_repo(root: Path) -> Path:
    repo = root / "code"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Snapshot Test")
    _git(repo, "config", "user.email", "snapshot@example.invalid")
    _git(repo, "branch", "-M", "main")
    return repo


def _view(catalog, root: Path):
    raw_view = root / "raw-view"
    manifest = prepare_deepquery_view(catalog, raw_view)
    return raw_view, manifest


def _load_file(catalog, raw_view: Path, manifest: dict, source_id: str, path: str):
    set_tree_writable(raw_view)
    loaded = materialize_raw_file(catalog, source_id, path, raw_view)
    source = next(item for item in manifest["sources"] if item["id"] == source_id)
    source["files"].append(loaded)
    write_deepquery_manifest(raw_view, manifest)
    set_tree_readonly(raw_view)
    return loaded


def test_filesystem_catalog_is_stable_and_does_not_copy_source_contents(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "design"
    source.mkdir(parents=True)
    (source / "overview.md").write_text("design-v1", encoding="utf-8")
    (source / "nested").mkdir()
    (source / "nested" / "detail.txt").write_text("detail", encoding="utf-8")
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})

    first = build_raw_catalog(kb, workspace, tmp_path / "catalog-one")
    second = build_raw_catalog(kb, workspace, tmp_path / "catalog-two")

    assert first.manifest["snapshot_id"] == second.manifest["snapshot_id"]
    assert first.sources["design-docs"].revision == second.sources["design-docs"].revision
    raw_view, manifest = _view(first, tmp_path)
    assert not (raw_view / "sources/design-docs/overview.md").exists()
    assert (raw_view / manifest["sources"][0]["catalog_path"]).is_file()

    loaded = _load_file(first, raw_view, manifest, "design-docs", "overview.md")

    assert loaded["size"] == len("design-v1")
    assert (raw_view / "sources/design-docs/overview.md").read_text() == "design-v1"
    stored = json.loads((raw_view / "deepquery-manifest.json").read_text())
    assert stored["sources"][0]["files"] == [loaded]
    assert not (raw_view / "sources/design-docs/overview.md").stat().st_mode & 0o222


def test_filesystem_revision_matches_shared_contract_vector(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "revision-source"
    (source / "docs").mkdir(parents=True)
    (source / "empty-directory").mkdir()
    (source / "a b.txt").write_bytes(b"alpha\n")
    (source / "docs" / "设计.md").write_bytes(b"beta\n")
    (source / "}z%name#1.txt").write_bytes(b"gamma\n")
    kb = _kb({
        "id": "revision-source", "adapter": "filesystem", "location": "revision-source",
    })

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")

    assert catalog.sources["revision-source"].revision == (
        "sha256:a1d4427d4ddfee3996f6dfab6e5107f1eeee3f11d2a298f96fb389754e410ffa"
    )
    assert catalog.sources["revision-source"].file_count == 3


def test_filesystem_revision_ignores_non_content_file_metadata():
    digest = "a" * 64
    first = {
        "a b.txt": RawFile(
            path="a b.txt", size=1, sha256=digest, stat_signature=(1, 2, 3, 4),
        ),
    }
    second = {
        "a b.txt": RawFile(
            path="a b.txt", size=999, sha256=digest, stat_signature=(5, 6, 7, 8),
        ),
    }

    assert _filesystem_revision(first) == _filesystem_revision(second)


def test_filesystem_catalog_supports_absolute_source_outside_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external-project"
    external.mkdir()
    (external / "design.md").write_text("external design", encoding="utf-8")
    kb = _kb({"id": "external-docs", "adapter": "filesystem", "location": str(external)})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)

    assert catalog.sources["external-docs"].file_count == 1
    assert not (raw_view / "sources/external-docs/design.md").exists()
    _load_file(catalog, raw_view, manifest, "external-docs", "design.md")
    assert (raw_view / "sources/external-docs/design.md").read_text() == "external design"


def test_filesystem_single_file_source_is_supported(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source_file = workspace / "design.md"
    source_file.write_text("single file", encoding="utf-8")
    kb = _kb({"id": "design-doc", "adapter": "filesystem", "location": "design.md"})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    _load_file(catalog, raw_view, manifest, "design-doc", "design.md")

    assert catalog.sources["design-doc"].file_count == 1
    assert (raw_view / "sources/design-doc/design.md").read_text() == "single file"


def test_filesystem_revision_changes_when_any_file_changes(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    file = source / "a.md"
    file.write_text("v1", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})

    first = build_raw_catalog(kb, workspace, tmp_path / "catalog-one")
    file.write_text("v2", encoding="utf-8")
    second = build_raw_catalog(kb, workspace, tmp_path / "catalog-two")

    assert first.sources["docs"].revision != second.sources["docs"].revision
    assert first.manifest["snapshot_id"] != second.manifest["snapshot_id"]


def test_filesystem_file_change_after_catalog_fails_on_demand_read(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    file = source / "a.md"
    file.write_text("v1", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, _manifest = _view(catalog, tmp_path)
    file.write_text("v2", encoding="utf-8")
    set_tree_writable(raw_view)

    with pytest.raises(RawSnapshotError, match="发生变化|SHA-256"):
        materialize_raw_file(catalog, "docs", "a.md", raw_view)

    assert not (raw_view / "sources/docs/a.md").exists()


def test_git_catalog_pins_commit_and_materializes_only_requested_blob(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    source_file = repo / "module.txt"
    source_file.write_text("commit-one", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "first")
    first_commit = _git(repo, "rev-parse", "HEAD")
    kb = _kb({"id": "product-code", "adapter": "git", "location": "code", "ref": "main"})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    assert catalog.sources["product-code"].revision == first_commit
    assert not (raw_view / "sources/product-code/module.txt").exists()

    source_file.write_text("uncommitted-change", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "second")
    loaded = _load_file(catalog, raw_view, manifest, "product-code", "module.txt")

    assert (raw_view / "sources/product-code/module.txt").read_text() == "commit-one"
    assert loaded["blob_sha"] == catalog.sources["product-code"].files["module.txt"].blob_sha
    assert manifest["sources"][0]["revision"] == first_commit



def test_git_catalog_records_local_ref_resolution_and_fixed_commit(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    source_file = repo / "module.txt"
    source_file.write_text("first commit", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "first")
    first_commit = _git(repo, "rev-parse", "HEAD")
    _git(repo, "tag", "-a", "v1", "-m", "version one", first_commit)
    _git(repo, "tag", "release", first_commit)

    source_file.write_text("second commit", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "second")
    second_commit = _git(repo, "rev-parse", "HEAD")
    _git(repo, "branch", "release", second_commit)

    kb = _kb(
        {"id": "local-head", "adapter": "git", "location": "code"},
        {"id": "local-branch", "adapter": "git", "location": "code", "ref": "release"},
        {"id": "local-tag", "adapter": "git", "location": "code", "ref": "v1"},
        {"id": "explicit-sha", "adapter": "git", "location": "code", "ref": first_commit},
        {"id": "explicit-tag-ref", "adapter": "git", "location": "code", "ref": "refs/tags/v1"},
    )
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    sources = {item["id"]: item for item in catalog.manifest["sources"]}

    expected = {
        "local-head": (None, second_commit, "local_head"),
        # When a short name exists as both a branch and tag, branch wins deterministically.
        "local-branch": ("release", second_commit, "local_branch"),
        "local-tag": ("v1", first_commit, "local_tag"),
        "explicit-sha": (first_commit, first_commit, "sha"),
        "explicit-tag-ref": ("refs/tags/v1", first_commit, "local_tag"),
    }
    for source_id, (requested_ref, resolved_commit, resolution) in expected.items():
        source = sources[source_id]
        assert source["requested_ref"] == requested_ref
        assert source["resolved_commit"] == resolved_commit
        assert source["ref_resolution"] == resolution
        assert source["revision"] == resolved_commit


def test_git_catalog_rejects_unavailable_or_non_local_refs_without_fetch(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    (repo / "module.txt").write_text("content", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "first")

    for ref in ("missing-branch", "origin/main", "refs/remotes/origin/main"):
        kb = _kb({
            "id": "product-code", "adapter": "git", "location": "code", "ref": ref,
        })
        with pytest.raises(RawSnapshotError, match="不会执行 fetch|仅支持"):
            build_raw_catalog(kb, workspace, tmp_path / ("catalog-" + ref.replace("/", "-")))


def test_git_catalog_rejects_full_sha_that_is_not_a_commit_object(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    (repo / "module.txt").write_text("content", encoding="utf-8")
    _git(repo, "add", "module.txt")
    _git(repo, "commit", "-qm", "first")
    tree_sha = _git(repo, "rev-parse", "HEAD^{tree}")

    kb = _kb({
        "id": "product-code", "adapter": "git", "location": "code", "ref": tree_sha,
    })
    with pytest.raises(RawSnapshotError, match="不是 Commit 对象"):
        build_raw_catalog(kb, workspace, tmp_path / "catalog")


def test_git_catalog_indexes_repository_larger_than_old_archive_limit(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    large_file = repo / "large.bin"
    with large_file.open("wb") as stream:
        stream.truncate(129 * 1024 * 1024)
    _git(repo, "add", "large.bin")
    _git(repo, "commit", "-qm", "large tree")
    kb = _kb({"id": "large-code", "adapter": "git", "location": "code", "ref": "main"})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")

    assert catalog.sources["large-code"].file_count == 1
    assert catalog.sources["large-code"].total_bytes == 129 * 1024 * 1024
    assert not (catalog.root / "sources/large-code/large.bin").exists()



def test_git_search_uses_the_pinned_commit_and_returns_locator_hints(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    source_file = repo / "src" / "startup.c"
    source_file.parent.mkdir()
    source_file.write_text("void startupSequence(void) {\n  boot();\n}\n", encoding="utf-8")
    _git(repo, "add", "src/startup.c")
    _git(repo, "commit", "-qm", "first")
    first_commit = _git(repo, "rev-parse", "HEAD")
    kb = _kb({"id": "product-code", "adapter": "git", "location": "code", "ref": "main"})
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")

    source_file.write_text("void replacement(void) {}\n", encoding="utf-8")
    _git(repo, "add", "src/startup.c")
    _git(repo, "commit", "-qm", "second")

    result = search_raw_source(
        catalog, "product-code", "startupSequence", "src", max_results=10,
    )

    assert result["revision"] == first_commit
    assert result["matches"][0]["path"] == "src/startup.c"
    assert result["matches"][0]["line"] == 1
    assert "startupSequence" in result["matches"][0]["snippet"]
    assert not result["truncated"]


def test_filesystem_search_returns_matches_from_the_pinned_inventory(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "design"
    (source / "docs").mkdir(parents=True)
    (source / "docs" / "startup.md").write_text(
        "# Startup\n\nstartupSequence is described here.\n",
        encoding="utf-8",
    )
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")

    result = search_raw_source(
        catalog, "design-docs", "startupSequence", "docs", max_results=10,
    )

    assert result["matches"][0]["path"] == "docs/startup.md"
    assert result["matches"][0]["line"] == 3
    assert "startupSequence" in result["matches"][0]["snippet"]
    assert result["scanned_files"] == 1



def test_git_submodule_is_indexed_searched_and_materialized_from_gitlink_commit(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    child_origin = _new_git_repo(workspace / "child-origin")
    child_file = child_origin / "src" / "child.c"
    child_file.parent.mkdir()
    child_file.write_text("int childToken(void) { return 1; }\n", encoding="utf-8")
    _git(child_origin, "add", "src/child.c")
    _git(child_origin, "commit", "-qm", "child first")
    child_commit = _git(child_origin, "rev-parse", "HEAD")

    parent = _git_repo(workspace)
    _git(parent, "-c", "protocol.file.allow=always", "submodule", "add",
         str(child_origin), "modules/child")
    _git(parent, "commit", "-qm", "add child submodule")
    parent_commit = _git(parent, "rev-parse", "HEAD")

    checked_out_child = parent / "modules" / "child"
    _git(checked_out_child, "config", "user.name", "Snapshot Test")
    _git(checked_out_child, "config", "user.email", "snapshot@example.invalid")
    (checked_out_child / "src" / "child.c").write_text(
        "int changedToken(void) { return 2; }\n", encoding="utf-8",
    )
    _git(checked_out_child, "add", "src/child.c")
    _git(checked_out_child, "commit", "-qm", "child second")

    kb = _kb({
        "id": "product-code", "adapter": "git", "location": "code", "ref": "main",
    })
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)

    source = catalog.sources["product-code"]
    assert source.revision == parent_commit
    assert source.git_repositories["modules/child"].revision == child_commit
    assert source.files["modules/child/src/child.c"].repository_prefix == "modules/child"
    assert source.file_count == 2  # .gitmodules plus the submodule source file
    assert not (raw_view / "sources/product-code/modules/child/src/child.c").exists()
    assert manifest["sources"][0]["repositories"] == [
        {"path": "", "revision": parent_commit, "object_format": "sha1"},
        {"path": "modules/child", "revision": child_commit, "object_format": "sha1"},
    ]

    root_index = json.loads(
        (raw_view / manifest["sources"][0]["catalog_path"]).read_text(encoding="utf-8")
    )
    assert any(item["name"] == "modules" and item["kind"] == "directory"
               for item in root_index["entries"])

    search = search_raw_source(
        catalog, "product-code", "childToken", "modules/child/src", max_results=10,
    )
    assert search["matches"][0]["path"] == "modules/child/src/child.c"
    assert search["matches"][0]["repository_revision"] == child_commit
    assert "childToken" in search["matches"][0]["snippet"]

    loaded = _load_file(
        catalog, raw_view, manifest, "product-code", "modules/child/src/child.c",
    )
    assert (raw_view / "sources/product-code/modules/child/src/child.c").read_text() == (
        "int childToken(void) { return 1; }\n"
    )
    assert loaded["repository_path"] == "modules/child"
    assert loaded["repository_revision"] == child_commit
    assert manifest["sources"][0]["revision"] == parent_commit


def test_git_nested_submodules_are_recursively_indexed(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    nested_origin = _new_git_repo(workspace / "nested-origin")
    nested_file = nested_origin / "deep.c"
    nested_file.write_text("int nestedToken(void) { return 7; }\n", encoding="utf-8")
    _git(nested_origin, "add", "deep.c")
    _git(nested_origin, "commit", "-qm", "nested first")
    nested_commit = _git(nested_origin, "rev-parse", "HEAD")

    child_origin = _new_git_repo(workspace / "child-origin")
    _git(child_origin, "-c", "protocol.file.allow=always", "submodule", "add",
         str(nested_origin), "nested")
    _git(child_origin, "commit", "-qm", "add nested submodule")
    child_commit = _git(child_origin, "rev-parse", "HEAD")

    parent = _git_repo(workspace)
    _git(parent, "-c", "protocol.file.allow=always", "submodule", "add",
         str(child_origin), "modules/child")
    _git(parent / "modules" / "child", "-c", "protocol.file.allow=always",
         "submodule", "update", "--init", "--recursive")
    _git(parent, "commit", "-qm", "add child submodule")
    kb = _kb({
        "id": "product-code", "adapter": "git", "location": "code", "ref": "main",
    })

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    source = catalog.sources["product-code"]

    assert source.git_repositories["modules/child"].revision == child_commit
    assert source.git_repositories["modules/child/nested"].revision == nested_commit
    assert "modules/child/nested/deep.c" in source.files
    assert manifest["sources"][0]["repositories"] == [
        {"path": "", "revision": source.revision, "object_format": "sha1"},
        {"path": "modules/child", "revision": child_commit, "object_format": "sha1"},
        {"path": "modules/child/nested", "revision": nested_commit, "object_format": "sha1"},
    ]

    search = search_raw_source(
        catalog, "product-code", "nestedToken", "modules/child/nested", max_results=10,
    )
    assert search["matches"][0]["path"] == "modules/child/nested/deep.c"
    assert search["matches"][0]["repository_revision"] == nested_commit

    loaded = _load_file(
        catalog, raw_view, manifest, "product-code", "modules/child/nested/deep.c",
    )
    assert (raw_view / "sources/product-code/modules/child/nested/deep.c").read_text() == (
        "int nestedToken(void) { return 7; }\n"
    )
    assert loaded["repository_revision"] == nested_commit


def test_git_catalog_fails_clearly_for_uninitialized_submodule(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    child_origin = _new_git_repo(workspace / "child-origin")
    (child_origin / "child.txt").write_text("child", encoding="utf-8")
    _git(child_origin, "add", "child.txt")
    _git(child_origin, "commit", "-qm", "child")
    parent = _git_repo(workspace)
    _git(parent, "-c", "protocol.file.allow=always", "submodule", "add",
         str(child_origin), "modules/child")
    _git(parent, "commit", "-qm", "add child submodule")
    shutil.rmtree(parent / "modules" / "child")
    (parent / "modules" / "child").mkdir(parents=True)

    kb = _kb({"id": "product-code", "adapter": "git", "location": "code", "ref": "main"})
    with pytest.raises(RawSnapshotError, match="子模块未初始化"):
        build_raw_catalog(kb, workspace, tmp_path / "catalog")




def _docx_bytes(*paragraphs: str) -> bytes:
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Parameter"
    table.cell(0, 1).text = "Timeout is 500 ms"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_filesystem_document_search_and_materialization_preserve_original_locator(tmp_path):
    workspace = tmp_path / "workspace"
    source_root = workspace / "design"
    source_root.mkdir(parents=True)
    original = _docx_bytes("Startup design", "The startup sequence waits for readiness.")
    (source_root / "startup.docx").write_bytes(original)
    kb = _kb({
        "id": "design-docs", "adapter": "filesystem", "location": "design",
    })

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    search = search_raw_source(
        catalog, "design-docs", "500 ms", max_results=10,
    )

    assert search["matches"][0]["path"] == "startup.docx"
    assert search["matches"][0]["document"] is True
    assert search["matches"][0]["locator"] == "table:1/row:1/cell:2"
    loaded = _load_file(
        catalog, raw_view, manifest, "design-docs", "startup.docx",
    )
    parsed_path = raw_view / loaded["materialized_path"]
    parsed = json.loads(parsed_path.read_text(encoding="utf-8"))

    assert loaded["content_type"] == "document"
    assert loaded["sha256"] == __import__("hashlib").sha256(original).hexdigest()
    assert parsed["source"]["sha256"] == loaded["sha256"]
    assert parsed["blocks"][0]["locator"] == "paragraph:1"
    assert not (raw_view / "sources/design-docs/startup.docx").exists()


def test_git_document_search_and_materialization_use_the_pinned_blob(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _git_repo(workspace)
    original = _docx_bytes("The original design requires startupToken.")
    document_path = repo / "design.docx"
    document_path.write_bytes(original)
    _git(repo, "add", "design.docx")
    _git(repo, "commit", "-qm", "original document")
    original_commit = _git(repo, "rev-parse", "HEAD")

    document_path.write_bytes(_docx_bytes("A later document has different content."))
    _git(repo, "add", "design.docx")
    _git(repo, "commit", "-qm", "replace document")

    kb = _kb({
        "id": "design-docs", "adapter": "git", "location": "code", "ref": original_commit,
    })
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    search = search_raw_source(
        catalog, "design-docs", "startupToken", max_results=10,
    )

    assert search["matches"][0]["path"] == "design.docx"
    assert search["matches"][0]["locator"] == "paragraph:1"
    loaded = _load_file(catalog, raw_view, manifest, "design-docs", "design.docx")
    parsed = json.loads((raw_view / loaded["materialized_path"]).read_text(encoding="utf-8"))

    assert loaded["repository_revision"] == original_commit
    assert parsed["source"]["sha256"] == loaded["sha256"]
    assert "startupToken" in parsed["blocks"][0]["text"]


@pytest.mark.parametrize("adapter", ["filesystem", "git"])
def test_unsupported_documents_are_skipped_in_search_and_rejected_on_read(tmp_path, adapter):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = _git_repo(workspace) if adapter == "git" else workspace / "code"
    source.mkdir(exist_ok=True)
    (source / "design").mkdir()
    for filename in ("legacy.DOC", "design/manual.PDF", "design/notes.md"):
        (source / filename).write_text("startupToken", encoding="utf-8")
    if adapter == "git":
        _git(source, "add", ".")
        _git(source, "commit", "-qm", "mixed document formats")
    kb = _kb({"id": "design-docs", "adapter": adapter, "location": "code"})
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, _ = _view(catalog, tmp_path)

    for prefix in ("", "design"):
        search = search_raw_source(catalog, "design-docs", "startupToken", path_prefix=prefix)
        assert [match["path"] for match in search["matches"]] == ["design/notes.md"]
    for filename in ("legacy.DOC", "design/manual.PDF"):
        with pytest.raises(RawSnapshotError, match="暂不支持读取"):
            materialize_raw_file(catalog, "design-docs", filename, raw_view)


def test_git_catalog_rejects_symlinks_without_publishing_partial_catalog(tmp_path):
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

    destination = tmp_path / "catalog"
    with pytest.raises(RawSnapshotError, match="符号链接"):
        build_raw_catalog(kb, workspace, destination)

    assert not destination.exists()


def test_directory_catalog_indexes_are_paged(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "many"
    source.mkdir(parents=True)
    for index in range(501):
        (source / f"file-{index:03}.txt").write_text(str(index), encoding="utf-8")
    kb = _kb({"id": "many-files", "adapter": "filesystem", "location": "many"})

    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")
    raw_view, manifest = _view(catalog, tmp_path)
    root_index = json.loads((raw_view / manifest["sources"][0]["catalog_path"]).read_text())
    next_index = json.loads((raw_view / root_index["next"]).read_text())

    assert len(root_index["entries"]) == 500
    assert len(next_index["entries"]) == 1
    assert catalog.sources["many-files"].file_count == 501


def test_cleanup_removes_read_only_catalog_tree(tmp_path):
    workspace = tmp_path / "workspace"
    source = workspace / "docs"
    source.mkdir(parents=True)
    (source / "a.md").write_text("data", encoding="utf-8")
    kb = _kb({"id": "docs", "adapter": "filesystem", "location": "docs"})
    catalog = build_raw_catalog(kb, workspace, tmp_path / "catalog")

    cleanup_raw_snapshot(catalog.root)

    assert not catalog.root.exists()
