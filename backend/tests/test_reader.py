import hashlib
import subprocess
from pathlib import Path

import yaml
import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.reader import (
    ReaderError,
    _safe_relative_path,
    load_published_snapshot_data,
    read_published_page,
    read_published_snapshot,
)


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _write_yaml(path: Path, value: dict) -> bytes:
    data = yaml.safe_dump(value, sort_keys=False, allow_unicode=True).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_workspace(
    tmp_path: Path, *, plan_fault: str | None = None, origin: str = "ingest"
) -> tuple[Path, KnowledgeBase, str]:
    workspace = tmp_path / "workspace"
    wiki = workspace / "knowledge" / "wiki"
    registry = workspace / "knowledge" / "records"
    source = workspace / "sources" / "demo"
    wiki.mkdir(parents=True)
    registry.mkdir(parents=True)
    source.mkdir(parents=True)

    for repo in (wiki, source):
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "Reader Test")
        _git(repo, "config", "user.email", "reader@example.invalid")

    (source / "source.txt").write_text("source evidence\n", encoding="utf-8")
    source_commit = _commit(source, "source baseline")

    (wiki / "README.md").write_text("Wiki test fixture\\n", encoding="utf-8")
    base = _commit(wiki, "empty wiki baseline")
    page_path = "wiki/knowledge/overview.md"
    map_path = "wiki/_meta/page-source-map.yaml"
    manifest_path = "wiki/_meta/source-manifest.yaml"
    change_path = "wiki/_meta/changes/change-001/change-set.yaml"
    binding_ref = {
        "registry_id": "records",
        "binding_id": "binding-001",
        "record_path": "bindings/binding-001/binding.yaml",
    }
    publication_ref = {
        "registry_id": "records",
        "publication_id": "publish-001",
        "record_path": "publications/publish-001/progress.yaml",
    }

    manifest = {
        "schema_version": 4,
        "manifest_id": "manifest-001",
        "generated_at": "2026-11-29T10:00:00+08:00",
        "sources": [{
            "id": "source-demo",
            "name": "Demo Source",
            "adapter": "git",
            "reference": "local/demo",
            "access_status": "accessible",
            "revisions": [{"id": source_commit, "status": "selected", "display_ref": "main"}],
        }],
    }
    manifest_bytes = _write_yaml(wiki / manifest_path, manifest)

    evidence = {
        "schema_version": 2,
        "evidence_id": "evidence-001",
        "source_id": "source-demo",
        "revision_id": source_commit,
        "locator": {
            "type": "git.line_range",
            "value": {"path": "source.txt", "start_line": 1, "end_line": 1},
        },
        "evidence_type": "documentation",
        "status": "valid",
    }
    evidence_path = "wiki/_meta/evidence/evidence-001.yaml"
    evidence_bytes = _write_yaml(wiki / evidence_path, evidence)
    claim = {
        "claim_id": "claim-001",
        "statement": "来源文件包含一条测试证据。",
        "scope_type": "page",
        "scope_id": "knowledge.overview",
        "status": "verified",
        "evidence_refs": [{"evidence_id": "evidence-001", "relation": "supports"}],
    }
    claim_path = "wiki/_meta/claims/claim-001.yaml"
    claim_bytes = _write_yaml(wiki / claim_path, claim)

    page_frontmatter = {
        "id": "knowledge.overview",
        "title": "知识库概览",
        "type": "overview",
        "content_status": "candidate",
        "change_id": "change-001",
        "source_manifest_version": 4,
        "source_revisions": [{"source_id": "source-demo", "revision_id": source_commit}],
        "claim_ids": ["claim-001"],
    }
    page_bytes = (
        b"---\n"
        + yaml.safe_dump(page_frontmatter, sort_keys=False, allow_unicode=True).encode("utf-8")
        + "---\n\n# 知识库概览\n\n这是已发布页面正文。\n".encode("utf-8")
    )
    page_file = wiki / page_path
    page_file.parent.mkdir(parents=True, exist_ok=True)
    page_file.write_bytes(page_bytes)

    page_map = {
        "schema_version": 2,
        "pages": [{
            "page_id": "knowledge.overview",
            "path": page_path,
            "page_type": "overview",
            "content_status": "candidate",
            "claim_ids": ["claim-001"],
            "source_refs": [{
                "source_id": "source-demo",
                "revision_id": source_commit,
                "evidence_ids": ["evidence-001"],
            }],
        }],
    }
    map_bytes = _write_yaml(wiki / map_path, page_map)

    analysis_path = "wiki/_meta/changes/change-001/analysis-plan.md"
    include_plan = (origin == "ingest" or plan_fault == "unexpected") and plan_fault != "missing"
    analysis_bytes = (
        "---\nschema_version: 1\nplan_id: analysis-001\n"
        f"change_id: {'wrong-change' if plan_fault == 'frontmatter' else 'change-001'}\n"
        "---\n\n# 分析计划\n"
    ).encode("utf-8")
    if include_plan:
        (wiki / analysis_path).parent.mkdir(parents=True, exist_ok=True)
        (wiki / analysis_path).write_bytes(analysis_bytes)
    analysis_ref = {"plan_id": "analysis-001", "path": analysis_path} if include_plan else None
    analysis_binding = (
        {
            "plan_id": "wrong-plan" if plan_fault == "id" else "analysis-001",
            "path": "wiki/other-plan.md" if plan_fault == "path" else analysis_path,
            "sha256": "0" * 64 if plan_fault == "digest" else _sha(analysis_bytes),
        }
        if include_plan else None
    )
    change = {
        "change_id": "change-001",
        "purpose": "Reader integration fixture",
        "origin": origin,
        "query_capture_path": None,
        "analysis_plan_ref": analysis_ref,
        "changed_artifact_paths": [manifest_path, map_path, page_path, change_path, "wiki/index.md", "wiki/_meta/claims/claim-001.yaml", "wiki/_meta/evidence/evidence-001.yaml"],
        "created_at": "2026-11-29T10:00:00+08:00",
        "base_wiki_commit": base,
        "candidate_wiki_commit": None,
        "diff_digest": None,
        "status": "draft",
        "changed_pages": [{"page_id": "knowledge.overview", "path": page_path}],
        "changed_claim_ids": ["claim-001"],
        "source_manifest": {"version": 4, "digest": _sha(manifest_bytes)},
        "relevant_source_revisions": [{"source_id": "source-demo", "revision_id": source_commit}],
        "impact": {"dependent_pages": []},
        "supersedes_change_id": None,
        "snapshot_binding_ref": binding_ref,
        "snapshot_binding_sha256": None,
        "publication_record_ref": None,
        "publication": {"authorized": False, "published_commit": None},
    }
    if include_plan and plan_fault != "unlisted":
        change["changed_artifact_paths"].append(analysis_path)
    change_bytes = _write_yaml(wiki / change_path, change)
    index_path = "wiki/index.md"
    index_bytes = b"# Demo Wiki\n"
    (wiki / index_path).write_bytes(index_bytes)
    content_commit = _commit(wiki, "frozen candidate")
    candidate_tree = _git(wiki, "rev-parse", f"{content_commit}^{{tree}}")
    patch = subprocess.check_output([
        "git", "-C", str(wiki), "diff", "--binary", "--no-ext-diff", "--no-renames", base, content_commit
    ])

    plan = {
        "schema_version": 1,
        "plan_id": "plan-001",
        "change_id": "change-001",
        "target": {"repository_id": "wiki", "branch": "main", "expected_commit": base},
        "transitions": [],
        "artifacts": [],
    }
    plan_bytes = _write_yaml(registry / "bindings/binding-001/publication-plan.yaml", plan)
    (registry / "bindings/binding-001/candidate.patch").write_bytes(patch)
    _write_yaml(registry / "registry.yaml", {
        "schema_version": 1,
        "registry_id": "records",
        "wiki_repository_id": "wiki",
    })

    binding = {
        "schema_version": 1,
        "binding_id": "binding-001",
        "change_id": "change-001",
        "created_at": "2026-11-29T10:00:00+08:00",
        "wiki_repository_id": "wiki",
        "base_wiki_commit": base,
        "candidate_wiki_commit": content_commit,
        "candidate_tree_oid": candidate_tree,
        "patch": {"path": "candidate.patch", "sha256": _sha(patch)},
        "source_manifest": {
            "path": manifest_path,
            "version": 4,
            "sha256": _sha(manifest_bytes),
        },
        "source_revisions": [{"source_id": "source-demo", "revision_id": source_commit}],
        "changed_page_ids": ["knowledge.overview"],
        "changed_claim_ids": ["claim-001"],
        "files": [
            {"path": manifest_path, "before": None, "after": {"mode": "100644", "sha256": _sha(manifest_bytes)}},
            {"path": map_path, "before": None, "after": {"mode": "100644", "sha256": _sha(map_bytes)}},
            {"path": page_path, "before": None, "after": {"mode": "100644", "sha256": _sha(page_bytes)}},
            {"path": claim_path, "before": None, "after": {"mode": "100644", "sha256": _sha(claim_bytes)}},
            {"path": evidence_path, "before": None, "after": {"mode": "100644", "sha256": _sha(evidence_bytes)}},
            {"path": change_path, "before": None, "after": {"mode": "100644", "sha256": _sha(change_bytes)}},
            {"path": index_path, "before": None, "after": {"mode": "100644", "sha256": _sha(index_bytes)}},
        ],
        "analysis_plan": analysis_binding,
        "publication_plan": {"path": "publication-plan.yaml", "sha256": _sha(plan_bytes)},
    }
    if include_plan and plan_fault != "unlisted":
        binding["files"].append({
            "path": analysis_path,
            "before": None,
            "after": {"mode": "100644", "sha256": "0" * 64 if plan_fault == "file_digest" else _sha(analysis_bytes)},
        })
    if plan_fault == "change_digest":
        next(record for record in binding["files"] if record["path"] == change_path)["after"]["sha256"] = "0" * 64
    binding_bytes = _write_yaml(registry / "bindings/binding-001/binding.yaml", binding)
    binding_digest = _sha(binding_bytes)

    lint_report_id = "lint-001"
    lint_report_ref = "changes/change-001/lint-report.md"
    lint_report_bytes = (
        f"Lint Report ID: {lint_report_id}\\n"
        f"Change ID: change-001\\n"
        f"Snapshot Binding SHA256: {binding_digest}\\n"
        "Overall quality gate: PASS\\n"
        "AI Review execution status: COMPLETED\\n"
        "AI Review decision: PASS\\n"
    ).encode("utf-8")
    lint_report_path = registry / lint_report_ref
    lint_report_path.parent.mkdir(parents=True, exist_ok=True)
    lint_report_path.write_bytes(lint_report_bytes)

    decision_ref = "changes/change-001/human-decision.yaml"
    decision = {
        "human_decision_id": "decision-001",
        "change_id": "change-001",
        "decision": "approve",
        "reviewer": "Test Reviewer",
        "timestamp": "2026-11-29T10:00:30+08:00",
        "snapshot_binding_ref": binding_ref,
        "snapshot_binding_sha256": binding_digest,
        "lint_report_id": lint_report_id,
        "lint_report_digest": _sha(lint_report_bytes),
        "base_wiki_commit": base,
        "candidate_wiki_commit": content_commit,
        "diff_digest": _sha(patch),
        "changed_page_ids": ["knowledge.overview"],
        "source_manifest_version": 4,
        "source_manifest_digest": _sha(manifest_bytes),
        "source_revisions": [{"source_id": "source-demo", "revision_id": source_commit}],
    }
    decision_bytes = _write_yaml(registry / decision_ref, decision)
    _write_yaml(registry / "changes/change-001/progress.yaml", {
        "schema_version": 1,
        "change_id": "change-001",
        "snapshot_binding_ref": binding_ref,
        "snapshot_binding_sha256": binding_digest,
        "sequence": 5,
        "status": "published",
        "deterministic_checkpoint": None,
        "lint_report": {"path": lint_report_ref, "sha256": _sha(lint_report_bytes)},
        "human_decision": {"path": decision_ref, "sha256": _sha(decision_bytes)},
        "publication_record_ref": publication_ref,
        "updated_at": "2026-11-29T10:01:00+08:00",
    })

    authorization_ref = "publications/publish-001/authorization.yaml"
    authorization = {
        "schema_version": 1,
        "authorization_id": "authorization-001",
        "change_id": "change-001",
        "human_authorizer": "Test Reviewer",
        "authorized_at": "2026-11-29T10:00:45+08:00",
        "snapshot_binding_ref": binding_ref,
        "snapshot_binding_sha256": binding_digest,
        "human_decision_ref": decision_ref,
        "human_decision_sha256": _sha(decision_bytes),
        "plan_sha256": _sha(plan_bytes),
        "target": {"repository_id": "wiki", "branch": "main", "expected_commit": base},
    }
    authorization_bytes = _write_yaml(registry / authorization_ref, authorization)

    # Publication finalization changes only published metadata, not the frozen candidate.
    page_frontmatter["content_status"] = "accepted"
    page_bytes = (
        b"---\n"
        + yaml.safe_dump(page_frontmatter, sort_keys=False, allow_unicode=True).encode("utf-8")
        + "---\n\n# 知识库概览\n\n这是已发布页面正文。\n".encode("utf-8")
    )
    page_file.write_bytes(page_bytes)
    page_map["pages"][0]["content_status"] = "accepted"
    _write_yaml(wiki / map_path, page_map)
    change["candidate_wiki_commit"] = content_commit
    change["diff_digest"] = _sha(patch)
    change["snapshot_binding_sha256"] = binding_digest
    change["publication_record_ref"] = publication_ref
    change["status"] = "published"
    change["publication"] = {"authorized": True, "published_commit": content_commit}
    _write_yaml(wiki / change_path, change)
    final_commit = _commit(wiki, "publication metadata finalization")

    progress = {
        "schema_version": 1,
        "publication_id": "publish-001",
        "change_id": "change-001",
        "snapshot_binding_ref": binding_ref,
        "snapshot_binding_sha256": binding_digest,
        "plan_ref": "publication-plan.yaml",
        "plan_sha256": _sha(plan_bytes),
        "human_decision_ref": decision_ref,
        "human_decision_sha256": _sha(decision_bytes),
        "publication_authorization_ref": authorization_ref,
        "publication_authorization_sha256": _sha(authorization_bytes),
        "target": {
            "repository_id": "wiki",
            "branch": "main",
            "expected_start_commit": base,
        },
        "prepared_content_commit": content_commit,
        "observed_content_commit": content_commit,
        "prepared_finalization_commit": final_commit,
        "observed_finalization_commit": final_commit,
        "last_verified_target_commit": final_commit,
        "event_id": "publish-001.publish",
        "event_ref": "publications/publish-001/publish-event.yaml",
        "event_written": True,
        "completed": True,
        "attempt_report_refs": [],
        "updated_at": "2026-11-29T10:01:00+08:00",
    }
    _write_yaml(registry / publication_ref["record_path"], progress)
    _write_yaml(registry / progress["event_ref"], {
        "event_id": progress["event_id"],
        "publication_id": "publish-001",
        "change_id": "change-001",
        "observed_finalization_commit": final_commit,
        "run_outcome": "PASS",
    })

    kb = KnowledgeBase.model_validate({
        "knowledge_base_id": "demo",
        "display_name": "Demo Wiki",
        "wiki": {
            "repository": "knowledge/wiki",
            "target_branch": "main",
            "registry": "knowledge/records",
        },
        "skill": {
            "repository": "engineer-llm-wiki",
            "commit_sha": "a" * 40,
        },
        "sources": [{
            "source_binding_id": "demo-source",
            "adapter": "git",
            "repository": "sources/demo",
            "revision_selector": "refs/heads/main",
            "source_id": "source-demo",
            "access": "read_only",
        }],
    })
    return workspace, kb, final_commit


def test_reader_returns_only_a_fully_verified_published_page(tmp_path: Path):
    workspace, kb, final_commit = _make_workspace(tmp_path)

    snapshot = read_published_snapshot(kb, workspace)
    page = read_published_page(kb, workspace, "knowledge.overview")

    assert snapshot["wiki_commit_sha"] == final_commit
    assert snapshot["page_count"] == 1
    assert snapshot["hidden_page_count"] == 0
    assert page["title"] == "知识库概览"
    assert "这是已发布页面正文" in page["markdown"]
    assert page["claims"][0]["status"] == "verified"
    assert page["evidence"][0]["source_id"] == "source-demo"
    assert page["evidence"][0]["revision_id"]


def test_reader_uses_committed_snapshot_not_uncommitted_worktree(tmp_path: Path):
    workspace, kb, final_commit = _make_workspace(tmp_path)
    page_path = workspace / "knowledge/wiki/wiki/knowledge/overview.md"
    page_path.write_text("uncommitted content must not be shown\n", encoding="utf-8")

    page = read_published_page(kb, workspace, "knowledge.overview")

    assert page["wiki_commit_sha"] == final_commit
    assert "uncommitted content" not in page["markdown"]


def test_invalid_publication_hides_page_without_invalidating_snapshot(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    event = workspace / "knowledge/records/publications/publish-001/publish-event.yaml"
    event.write_text("event_id: tampered\n", encoding="utf-8")

    snapshot = read_published_snapshot(kb, workspace)

    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1
    assert any("页面已隐藏" in warning["message"] for warning in snapshot["warnings"])


def test_missing_or_unsupported_manifest_blocks_snapshot(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    wiki = workspace / "knowledge/wiki"
    manifest_path = wiki / "wiki/_meta/source-manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["schema_version"] = 3
    _write_yaml(manifest_path, manifest)
    _commit(wiki, "unsupported manifest schema")

    with pytest.raises(ReaderError, match="schema_version 必须为 4"):
        read_published_snapshot(kb, workspace)


def test_candidate_page_is_not_exposed(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    wiki = workspace / "knowledge/wiki"
    page_path = wiki / "wiki/knowledge/overview.md"
    page_text = page_path.read_text(encoding="utf-8").replace("content_status: accepted", "content_status: candidate")
    page_path.write_text(page_text, encoding="utf-8")
    _commit(wiki, "candidate-only page")

    snapshot = read_published_snapshot(kb, workspace)

    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1



def test_reader_hides_page_if_finalization_changes_candidate_content(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    wiki = workspace / "knowledge/wiki"
    page_path = wiki / "wiki/knowledge/overview.md"
    page_path.write_text(
        page_path.read_text(encoding="utf-8").replace("这是已发布页面正文", "最终化阶段被修改的内容"),
        encoding="utf-8",
    )
    _commit(wiki, "unexpected page content mutation")

    snapshot = read_published_snapshot(kb, workspace)

    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1
    assert any("Candidate 页面" in warning["message"] for warning in snapshot["warnings"])



@pytest.mark.parametrize("path", ["C:/outside/file.yaml", "C:relative.yaml", "../outside.yaml", "/etc/passwd"])
def test_reader_rejects_absolute_and_traversal_record_paths(path: str):
    with pytest.raises(ReaderError):
        _safe_relative_path(path, "test record path")



def test_reader_rejects_candidate_patch_that_does_not_match_content_commit(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    patch_path = workspace / "knowledge/records/bindings/binding-001/candidate.patch"
    with patch_path.open("ab") as stream:
        stream.write(b"\n# tampered patch\n")

    snapshot = read_published_snapshot(kb, workspace)

    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1
    assert any("patch 摘要" in warning["message"] for warning in snapshot["warnings"])



def test_reader_internal_snapshot_data_is_not_exposed_by_public_snapshot(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)

    internal = load_published_snapshot_data(kb, workspace)
    public = read_published_snapshot(kb, workspace)

    assert set(internal["page_details"]) == {"knowledge.overview"}
    assert internal["page_details"]["knowledge.overview"]["claims"]
    assert internal["page_details"]["knowledge.overview"]["evidence"]
    assert "page_details" not in public


def test_snapshot_id_changes_when_a_validated_publication_record_changes(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path)
    first = load_published_snapshot_data(kb, workspace)

    progress_path = workspace / "knowledge/records/publications/publish-001/progress.yaml"
    progress = yaml.safe_load(progress_path.read_text(encoding="utf-8"))
    progress["updated_at"] = "2026-11-29T10:02:00+08:00"
    _write_yaml(progress_path, progress)

    second = load_published_snapshot_data(kb, workspace)

    assert first["wiki_commit_sha"] == second["wiki_commit_sha"]
    assert first["snapshot_id"] != second["snapshot_id"]


@pytest.mark.parametrize("fault", ["missing", "id", "path", "digest", "frontmatter", "unlisted", "file_digest", "change_digest"])
def test_reader_hides_page_with_invalid_frozen_analysis_plan(tmp_path: Path, fault: str):
    workspace, kb, _ = _make_workspace(tmp_path, plan_fault=fault)

    snapshot = read_published_snapshot(kb, workspace)

    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1
    assert any(
        "analysis_plan" in warning["message"] or "Analysis Plan" in warning["message"]
        or "Candidate 文件" in warning["message"] or "binding.files" in warning["message"]
        for warning in snapshot["warnings"]
    )


def test_reader_accepts_non_ingest_without_analysis_plan(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path, origin="source_update")
    assert read_published_snapshot(kb, workspace)["page_count"] == 1


def test_reader_rejects_analysis_plan_for_non_ingest(tmp_path: Path):
    workspace, kb, _ = _make_workspace(tmp_path, origin="source_update", plan_fault="unexpected")
    assert read_published_snapshot(kb, workspace)["hidden_page_count"] == 1


@pytest.mark.parametrize("fault", ["missing", "mismatch"])
def test_reader_requires_change_progress_publication_reference(tmp_path: Path, fault: str):
    workspace, kb, _ = _make_workspace(tmp_path)
    path = workspace / "knowledge/records/changes/change-001/progress.yaml"
    progress = yaml.safe_load(path.read_text(encoding="utf-8"))
    if fault == "missing":
        del progress["publication_record_ref"]
    else:
        progress["publication_record_ref"]["publication_id"] = "publish-other"
        progress["publication_record_ref"]["record_path"] = "publications/publish-other/progress.yaml"
    _write_yaml(path, progress)

    snapshot = read_published_snapshot(kb, workspace)
    assert snapshot["page_count"] == 0
    assert snapshot["hidden_page_count"] == 1
    assert any(
        "publication_record_ref" in warning["message"] or "Publication Record" in warning["message"]
        for warning in snapshot["warnings"]
    )
