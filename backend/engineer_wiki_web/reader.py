from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Any

import yaml

from .git import GitValidationError, inspect_repository
from .models import DirectoryKnowledgeBase, KnowledgeBase
from .paths import PathPolicyError, resolve_workspace_path

MANIFEST_PATH = "wiki/_meta/source-manifest.yaml"
PAGE_MAP_PATH = "wiki/_meta/page-source-map.yaml"
REGISTRY_FILE = "registry.yaml"
MAX_METADATA_BYTES = 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_EVIDENCE_STATUSES = {
    "valid", "unverified", "stale", "inaccessible", "conflicting", "redacted"
}
_CLAIM_STATUSES = {"verified", "inferred", "unknown", "stale", "contradicted"}


class ReaderError(ValueError):
    """A snapshot-level error that prevents the selected Wiki revision being read."""

    def __init__(self, message: str, code: str = "snapshot_invalid"):
        super().__init__(message)
        self.code = code


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as error:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found an unhashable key",
                    key_node.start_mark,
                ) from error
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"duplicate key {key!r}",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def _parse_yaml(data: bytes, label: str) -> dict[str, Any]:
    if len(data) > MAX_METADATA_BYTES:
        raise ReaderError(f"{label} 超过允许的元数据大小")
    try:
        value = yaml.load(data.decode("utf-8"), Loader=_UniqueKeyLoader)
    except (UnicodeError, yaml.YAMLError) as error:
        raise ReaderError(f"{label} 不是有效的 UTF-8 YAML：{error}") from error
    if not isinstance(value, dict):
        raise ReaderError(f"{label} 必须是 YAML mapping")
    return value


def _require_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReaderError(f"{label} 必须是 mapping")
    return value


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReaderError(f"{label} 缺失或不是有效字符串")
    return value.strip()


def _require_schema(value: dict[str, Any], expected: int, label: str) -> None:
    version = value.get("schema_version")
    if type(version) is not int or version != expected:
        raise ReaderError(f"{label} schema_version 必须为 {expected}")


def _safe_relative_path(value: Any, label: str) -> str:
    path = _require_string(value, label)
    if "\\" in path or "\x00" in path or path.startswith("/") or PureWindowsPath(path).drive:
        raise ReaderError(f"{label} 必须是安全的相对路径")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ReaderError(f"{label} 包含非法路径段")
    if any(ord(char) < 32 for char in path):
        raise ReaderError(f"{label} 包含控制字符")
    return path


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_matches(value: Any, label: str) -> str:
    digest = _require_string(value, label).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ReaderError(f"{label} 必须是完整 SHA-256")
    return digest


def _run_git(repository: Path, *args: str, timeout: int = 15) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(repository), *args],
            check=False,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except FileNotFoundError as error:
        raise ReaderError("未找到 Git，请安装 Git 并确保其位于 PATH 中", "git_unavailable") from error
    except subprocess.TimeoutExpired as error:
        raise ReaderError("读取 Wiki Git 对象超时", "git_timeout") from error
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ReaderError(f"Git 只读操作失败：{detail[:300] or 'unknown error'}", "git_read_failed")
    return result.stdout


def _resolve_target_branch(repository: Path, configured_branch: str) -> tuple[str, str]:
    branch = configured_branch.strip()
    if branch.startswith("refs/heads/"):
        branch = branch[len("refs/heads/"):]
    if not branch or branch.startswith("refs/") or branch.startswith("-"):
        raise ReaderError("Wiki target_branch 必须指向本地 branch", "invalid_target_branch")
    checked = _run_git(repository, "check-ref-format", "--branch", branch).decode().strip()
    if checked != branch:
        raise ReaderError("Wiki target_branch 格式无效", "invalid_target_branch")
    ref = f"refs/heads/{branch}"
    try:
        commit = _run_git(repository, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip().lower()
    except ReaderError as error:
        raise ReaderError("Wiki target_branch 在本地仓库中不存在", "target_branch_missing") from error
    if not _SHA_RE.fullmatch(commit):
        raise ReaderError("无法将 Wiki target_branch 解析为完整 commit SHA")
    return branch, commit


def _tree_entries(repository: Path, commit: str) -> dict[str, tuple[str, str, str]]:
    raw = _run_git(repository, "ls-tree", "-r", "-z", "--full-tree", commit)
    entries: dict[str, tuple[str, str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split(b"\t", 1)
            mode, object_type, oid = metadata.decode("ascii").split()
            path = raw_path.decode("utf-8")
        except (ValueError, UnicodeError) as error:
            raise ReaderError("Wiki Git tree 包含无法解析的路径或元数据") from error
        if path in entries:
            raise ReaderError("Wiki Git tree 存在重复路径")
        entries[path] = (mode, object_type, oid)
    return entries


def _read_git_blob(
    repository: Path,
    entries: dict[str, tuple[str, str, str]],
    path: str,
    *,
    limit: int = MAX_METADATA_BYTES,
) -> bytes:
    entry = entries.get(path)
    if entry is None:
        raise ReaderError(f"必需文件不存在：{path}", "required_artifact_missing")
    mode, object_type, oid = entry
    if object_type != "blob" or mode not in {"100644", "100755"}:
        raise ReaderError(f"拒绝读取非普通文件：{path}")
    size_raw = _run_git(repository, "cat-file", "-s", oid).decode().strip()
    try:
        size = int(size_raw)
    except ValueError as error:
        raise ReaderError(f"无法解析文件大小：{path}") from error
    if size > limit:
        raise ReaderError(f"文件超过允许大小：{path}")
    return _run_git(repository, "cat-file", "blob", oid)


def _read_registry_file(registry_root: Path, relative_path: str, *, limit: int = MAX_METADATA_BYTES) -> bytes:
    safe_path = _safe_relative_path(relative_path, "Registry record path")
    candidate = registry_root
    for part in safe_path.split("/"):
        candidate = candidate / part
        if candidate.is_symlink():
            raise ReaderError("Registry 记录路径不允许经过符号链接")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise ReaderError(f"Registry 记录不存在或无法解析：{safe_path}") from error
    root = registry_root.resolve()
    if not resolved.is_relative_to(root):
        raise ReaderError("Registry 记录解析后超出 Registry 目录")
    current = resolved.parent
    while current != root:
        if current.is_mount():
            raise ReaderError("Registry 记录路径经过挂载点")
        current = current.parent
    if not resolved.is_file():
        raise ReaderError("Registry 记录不是普通文件")
    if resolved.stat().st_size > limit:
        raise ReaderError("Registry 记录超过允许大小")
    try:
        return resolved.read_bytes()
    except OSError as error:
        raise ReaderError("无法读取 Registry 记录") from error


def _registry_record(
    registry_root: Path,
    relative_path: str,
    label: str,
) -> tuple[dict[str, Any], bytes]:
    raw = _read_registry_file(registry_root, relative_path)
    return _parse_yaml(raw, label), raw


def _publication_ref(value: Any, registry_id: str, change_id: str) -> tuple[str, str]:
    ref = _require_mapping(value, "publication_record_ref")
    if ref.get("registry_id") != registry_id:
        raise ReaderError("Publication Record 的 registry_id 不匹配")
    publication_id = _require_string(ref.get("publication_id"), "publication_id")
    if not _ID_RE.fullmatch(publication_id):
        raise ReaderError("publication_id 格式无效")
    expected_path = f"publications/{publication_id}/progress.yaml"
    path = _safe_relative_path(ref.get("record_path"), "publication_record_ref.record_path")
    if path != expected_path:
        raise ReaderError("publication_record_ref.record_path 不符合规范路径")
    return publication_id, path


def _binding_ref(value: Any, registry_id: str) -> tuple[str, str]:
    ref = _require_mapping(value, "snapshot_binding_ref")
    if ref.get("registry_id") != registry_id:
        raise ReaderError("Snapshot Binding 的 registry_id 不匹配")
    binding_id = _require_string(ref.get("binding_id"), "binding_id")
    if not _ID_RE.fullmatch(binding_id):
        raise ReaderError("binding_id 格式无效")
    expected_path = f"bindings/{binding_id}/binding.yaml"
    path = _safe_relative_path(ref.get("record_path"), "snapshot_binding_ref.record_path")
    if path != expected_path:
        raise ReaderError("snapshot_binding_ref.record_path 不符合规范路径")
    return binding_id, path


def _normalize_branch(value: Any) -> str:
    branch = _require_string(value, "target.branch")
    return branch.removeprefix("refs/heads/")


def _verify_commit(repository: Path, value: Any, label: str) -> str:
    commit = _require_string(value, label).lower()
    if not _SHA_RE.fullmatch(commit):
        raise ReaderError(f"{label} 必须是完整 40 位 commit SHA")
    try:
        actual = _run_git(repository, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}").decode().strip().lower()
    except ReaderError as error:
        raise ReaderError(f"{label} 在 Wiki 仓库中不可用") from error
    if actual != commit:
        raise ReaderError(f"{label} 无法精确解析")
    return commit


def _is_ancestor(repository: Path, ancestor: str, descendant: str, label: str) -> None:
    try:
        _run_git(repository, "merge-base", "--is-ancestor", ancestor, descendant)
    except ReaderError as error:
        raise ReaderError(f"{label} 不在目标 Wiki 历史中") from error


def _tree_oid(repository: Path, commit: str) -> str:
    return _run_git(repository, "rev-parse", "--verify", f"{commit}^{{tree}}").decode().strip().lower()


def _validate_publication(
    *,
    repository: Path,
    registry_root: Path,
    registry_id: str,
    wiki_repository_id: str,
    target_branch: str,
    snapshot_commit: str,
    manifest_bytes: bytes,
    manifest_sources: dict[str, dict[str, Any]],
    change_id: str,
    change: dict[str, Any],
) -> dict[str, Any]:
    if change.get("change_id") != change_id or change.get("status") != "published":
        raise ReaderError("Change Set 不是匹配的 published 记录")

    binding_id, binding_path = _binding_ref(change.get("snapshot_binding_ref"), registry_id)
    publication_id, progress_path = _publication_ref(
        change.get("publication_record_ref"), registry_id, change_id
    )

    registry, _ = _registry_record(registry_root, REGISTRY_FILE, "registry.yaml")
    _require_schema(registry, 1, "registry.yaml")
    if registry.get("registry_id") != registry_id:
        raise ReaderError("Registry 身份不匹配")
    if registry.get("wiki_repository_id") != wiki_repository_id:
        raise ReaderError("Registry Wiki Repository ID 不匹配")

    binding, binding_bytes = _registry_record(registry_root, binding_path, "Snapshot Binding")
    _require_schema(binding, 1, "Snapshot Binding")
    binding_digest = _sha256(binding_bytes)
    if binding.get("binding_id") != binding_id or binding.get("change_id") != change_id:
        raise ReaderError("Snapshot Binding ID / Change ID 不匹配")
    if binding.get("wiki_repository_id") != wiki_repository_id:
        raise ReaderError("Snapshot Binding Wiki Repository ID 不匹配")
    if change.get("snapshot_binding_sha256") not in (None, binding_digest):
        raise ReaderError("Change Set 中的 Snapshot Binding 摘要不匹配")
    change_base = _verify_commit(repository, change.get("base_wiki_commit"), "Change Set base_wiki_commit")
    binding_base = _verify_commit(repository, binding.get("base_wiki_commit"), "Binding base_wiki_commit")
    if change_base != binding_base:
        raise ReaderError("Change Set 与 Snapshot Binding 的 base commit 不匹配")
    change_manifest = _require_mapping(change.get("source_manifest"), "Change Set source_manifest")
    if (
        type(change_manifest.get("version")) is not int
        or change_manifest.get("version") != 4
        or _sha_matches(change_manifest.get("digest"), "Change Set source_manifest.digest") != _sha256(manifest_bytes)
    ):
        raise ReaderError("Change Set 的 Source Manifest 版本 / 摘要不匹配")

    manifest_binding = _require_mapping(binding.get("source_manifest"), "binding.source_manifest")
    if manifest_binding.get("path") != MANIFEST_PATH or manifest_binding.get("version") != 4:
        raise ReaderError("Snapshot Binding 的 Source Manifest 路径或版本不匹配")
    if _sha_matches(manifest_binding.get("sha256"), "binding.source_manifest.sha256") != _sha256(manifest_bytes):
        raise ReaderError("Source Manifest 摘要与 Snapshot Binding 不匹配")
    binding_sources = binding.get("source_revisions")
    if not isinstance(binding_sources, list):
        raise ReaderError("Snapshot Binding source_revisions 必须是数组")
    for source_revision in binding_sources:
        source_revision = _require_mapping(source_revision, "binding.source_revision")
        source_id = _require_string(source_revision.get("source_id"), "binding.source_revision.source_id")
        revision_id = _require_string(source_revision.get("revision_id"), "binding.source_revision.revision_id")
        if source_id not in manifest_sources or revision_id not in manifest_sources[source_id]["revisions"]:
            raise ReaderError("Snapshot Binding 引用了 Manifest 中不存在的 Source / Revision")

    patch = _require_mapping(binding.get("patch"), "binding.patch")
    patch_path = _safe_relative_path(patch.get("path"), "binding.patch.path")
    patch_bytes = _read_registry_file(registry_root, f"bindings/{binding_id}/{patch_path}", limit=16 * 1024 * 1024)
    if _sha_matches(patch.get("sha256"), "binding.patch.sha256") != _sha256(patch_bytes):
        raise ReaderError("不可变候选 patch 摘要不匹配")

    progress, progress_bytes = _registry_record(registry_root, progress_path, "Publication Progress")
    _require_schema(progress, 1, "Publication Progress")
    if progress.get("publication_id") != publication_id or progress.get("change_id") != change_id:
        raise ReaderError("Publication Progress ID / Change ID 不匹配")
    if progress.get("completed") is not True or progress.get("event_written") is not True:
        raise ReaderError("Publication 尚未完成")
    progress_binding_id, progress_binding_path = _binding_ref(progress.get("snapshot_binding_ref"), registry_id)
    if progress_binding_id != binding_id or progress_binding_path != binding_path:
        raise ReaderError("Publication Progress 引用了不同的 Snapshot Binding")
    if _sha_matches(progress.get("snapshot_binding_sha256"), "progress.snapshot_binding_sha256") != binding_digest:
        raise ReaderError("Publication Progress 的 Binding 摘要不匹配")

    change_progress_path = f"changes/{change_id}/progress.yaml"
    change_progress, change_progress_bytes = _registry_record(registry_root, change_progress_path, "Change Progress")
    _require_schema(change_progress, 1, "Change Progress")
    if change_progress.get("change_id") != change_id or change_progress.get("status") != "published":
        raise ReaderError("Change Progress 未记录该 Change Set 的 published 状态")
    change_binding_id, change_binding_path = _binding_ref(change_progress.get("snapshot_binding_ref"), registry_id)
    if change_binding_id != binding_id or change_binding_path != binding_path:
        raise ReaderError("Change Progress 引用了不同的 Snapshot Binding")
    if _sha_matches(change_progress.get("snapshot_binding_sha256"), "change_progress.snapshot_binding_sha256") != binding_digest:
        raise ReaderError("Change Progress 的 Binding 摘要不匹配")
    recorded_publication = _publication_ref(
        change_progress.get("publication_record_ref"), registry_id, change_id
    )
    if recorded_publication != (publication_id, progress_path):
        raise ReaderError("Change Progress 与 Change Set 的 Publication Record 不匹配")
    lint_report_ref = _require_mapping(change_progress.get("lint_report"), "change_progress.lint_report")
    lint_report_path = _safe_relative_path(lint_report_ref.get("path"), "change_progress.lint_report.path")
    lint_report_bytes = _read_registry_file(registry_root, lint_report_path, limit=MAX_METADATA_BYTES)
    lint_report_digest = _sha256(lint_report_bytes)
    if _sha_matches(lint_report_ref.get("sha256"), "change_progress.lint_report.sha256") != lint_report_digest:
        raise ReaderError("统一 Lint Report 摘要不匹配")

    plan_binding = _require_mapping(binding.get("publication_plan"), "binding.publication_plan")
    plan_path = _safe_relative_path(plan_binding.get("path"), "binding.publication_plan.path")
    progress_plan_path = _safe_relative_path(progress.get("plan_ref"), "progress.plan_ref")
    if progress_plan_path != plan_path:
        raise ReaderError("Publication Progress 引用的 Plan 与 Binding 不匹配")
    plan_bytes = _read_registry_file(
        registry_root, f"bindings/{binding_id}/{plan_path}", limit=MAX_METADATA_BYTES
    )
    plan_digest = _sha256(plan_bytes)
    if _sha_matches(plan_binding.get("sha256"), "binding.publication_plan.sha256") != plan_digest:
        raise ReaderError("Publication Plan 摘要与 Binding 不匹配")
    if _sha_matches(progress.get("plan_sha256"), "progress.plan_sha256") != plan_digest:
        raise ReaderError("Publication Progress 的 Plan 摘要不匹配")
    plan = _parse_yaml(plan_bytes, "Publication Plan")
    _require_schema(plan, 1, "Publication Plan")
    if plan.get("change_id") != change_id:
        raise ReaderError("Publication Plan 的 Change ID 不匹配")

    target = _require_mapping(progress.get("target"), "progress.target")
    if target.get("repository_id") != wiki_repository_id:
        raise ReaderError("Publication 目标 Wiki Repository ID 不匹配")
    if _normalize_branch(target.get("branch")) != target_branch:
        raise ReaderError("Publication 目标分支与 Knowledge Base 配置不匹配")
    expected_start = _verify_commit(repository, target.get("expected_start_commit"), "target.expected_start_commit")
    binding_base = _verify_commit(repository, binding.get("base_wiki_commit"), "binding.base_wiki_commit")
    if binding_base != expected_start:
        raise ReaderError("Snapshot Binding base commit 与 Publication 目标起始 commit 不匹配")
    plan_target = _require_mapping(plan.get("target"), "plan.target")
    if plan_target.get("repository_id") != wiki_repository_id:
        raise ReaderError("Publication Plan 的目标 Wiki Repository ID 不匹配")
    if _normalize_branch(plan_target.get("branch")) != target_branch:
        raise ReaderError("Publication Plan 的目标分支不匹配")
    if _verify_commit(repository, plan_target.get("expected_commit"), "plan.target.expected_commit") != expected_start:
        raise ReaderError("Publication Plan 与 Progress 的预期起始 commit 不匹配")
    _is_ancestor(repository, expected_start, snapshot_commit, "Publication 起始 commit")

    observed_content = _verify_commit(
        repository, progress.get("observed_content_commit"), "progress.observed_content_commit"
    )
    observed_final = _verify_commit(
        repository, progress.get("observed_finalization_commit"), "progress.observed_finalization_commit"
    )
    prepared_content = progress.get("prepared_content_commit")
    if prepared_content is not None and _verify_commit(repository, prepared_content, "progress.prepared_content_commit") != observed_content:
        raise ReaderError("Prepared content commit 与 observed content commit 不匹配")
    prepared_final = progress.get("prepared_finalization_commit")
    if prepared_final is not None and _verify_commit(repository, prepared_final, "progress.prepared_finalization_commit") != observed_final:
        raise ReaderError("Prepared finalization commit 与 observed finalization commit 不匹配")
    _is_ancestor(repository, expected_start, observed_content, "Publication content commit")
    expected_patch = _run_git(
        repository, "diff", "--binary", "--no-ext-diff", "--no-renames", expected_start, observed_content
    )
    if expected_patch != patch_bytes:
        raise ReaderError("Candidate patch 与 observed content commit 的精确 Diff 不一致")
    _is_ancestor(repository, observed_content, observed_final, "Publication content commit")
    _is_ancestor(repository, observed_final, snapshot_commit, "Publication finalization commit")

    candidate_tree = _require_string(binding.get("candidate_tree_oid"), "binding.candidate_tree_oid").lower()
    if not _SHA_RE.fullmatch(candidate_tree):
        raise ReaderError("Snapshot Binding candidate_tree_oid 格式无效")
    try:
        _run_git(repository, "cat-file", "-e", f"{candidate_tree}^{{tree}}")
    except ReaderError as error:
        raise ReaderError("Snapshot Binding candidate tree 在 Wiki 仓库中不可用") from error
    candidate_commit = binding.get("candidate_wiki_commit")
    if candidate_commit is not None:
        candidate_commit = _verify_commit(repository, candidate_commit, "binding.candidate_wiki_commit")
        if candidate_commit != observed_content:
            raise ReaderError("Commit-backed Candidate 必须复用为 observed_content_commit")
        if _tree_oid(repository, candidate_commit) != candidate_tree:
            raise ReaderError("Candidate commit 与 Snapshot Binding tree 不匹配")
        candidate_tree_commit = candidate_commit
    else:
        if _tree_oid(repository, observed_content) != candidate_tree:
            raise ReaderError("Published content commit 与 patch-backed candidate tree 不匹配")
        candidate_tree_commit = observed_content

    candidate_entries = _tree_entries(repository, candidate_tree_commit)
    candidate_manifest_bytes = _read_git_blob(repository, candidate_entries, MANIFEST_PATH)
    if _sha256(candidate_manifest_bytes) != _sha256(manifest_bytes):
        raise ReaderError("Candidate tree 的 Source Manifest 与 Published Snapshot 不一致")
    candidate_change_path = f"wiki/_meta/changes/{change_id}/change-set.yaml"
    candidate_change = _parse_yaml(
        _read_git_blob(repository, candidate_entries, candidate_change_path),
        f"Candidate Change Set {change_id}",
    )
    immutable_change_fields = (
        "change_id", "purpose", "origin", "query_capture_path", "analysis_plan_ref",
        "changed_artifact_paths", "created_at", "base_wiki_commit", "snapshot_binding_ref",
        "changed_pages",
        "changed_claim_ids", "source_manifest", "relevant_source_revisions", "impact",
        "supersedes_change_id",
    )
    candidate_change_core = {key: candidate_change.get(key) for key in immutable_change_fields}
    published_change_core = {key: change.get(key) for key in immutable_change_fields}
    if candidate_change_core != published_change_core:
        raise ReaderError("发布最终化修改了 Change Set 的冻结候选范围或来源绑定")
    changed_page_ids = binding.get("changed_page_ids")
    if not isinstance(changed_page_ids, list) or any(not isinstance(item, str) for item in changed_page_ids):
        raise ReaderError("Snapshot Binding changed_page_ids 必须是字符串数组")
    changed_paths: set[str] = set()
    file_records: dict[str, dict[str, Any]] = {}
    raw_file_records = binding.get("files")
    if not isinstance(raw_file_records, list):
        raise ReaderError("Snapshot Binding files 必须是数组")
    for raw_file_record in raw_file_records:
        file_record = _require_mapping(raw_file_record, "binding.files entry")
        file_path = _safe_relative_path(file_record.get("path"), "binding.files.path")
        if file_path in changed_paths:
            raise ReaderError("Snapshot Binding files 存在重复路径")
        changed_paths.add(file_path)
        file_records[file_path] = file_record
    change_artifact_paths = change.get("changed_artifact_paths")
    if (
        not isinstance(change_artifact_paths, list)
        or any(not isinstance(item, str) for item in change_artifact_paths)
        or len(change_artifact_paths) != len(set(change_artifact_paths))
        or set(change_artifact_paths) != changed_paths
    ):
        raise ReaderError("Change Set changed_artifact_paths 与 Snapshot Binding files 不一致")
    def verify_bound_candidate_file(path: str) -> bytes:
        record = _require_mapping(file_records.get(path), f"binding.files[{path}]")
        after = _require_mapping(record.get("after"), f"binding.files[{path}].after")
        entry = candidate_entries.get(path)
        if entry is None or entry[0] != after.get("mode"):
            raise ReaderError(f"Candidate 文件模式与 Snapshot Binding 不匹配：{path}")
        data = _read_git_blob(repository, candidate_entries, path)
        if _sha_matches(after.get("sha256"), f"binding.files[{path}].after.sha256") != _sha256(data):
            raise ReaderError(f"Candidate 文件摘要与 Snapshot Binding 不匹配：{path}")
        return data

    verify_bound_candidate_file(candidate_change_path)
    analysis_ref = candidate_change.get("analysis_plan_ref")
    analysis_binding = binding.get("analysis_plan")
    if candidate_change.get("origin") == "ingest":
        analysis_ref = _require_mapping(analysis_ref, "Change Set analysis_plan_ref")
        analysis_binding = _require_mapping(analysis_binding, "Binding analysis_plan")
        analysis_path = f"wiki/_meta/changes/{change_id}/analysis-plan.md"
        plan_id = _require_string(analysis_ref.get("plan_id"), "Analysis Plan plan_id")
        if (
            _safe_relative_path(analysis_ref.get("path"), "analysis_plan_ref.path") != analysis_path
            or _safe_relative_path(analysis_binding.get("path"), "analysis_plan.path") != analysis_path
            or analysis_binding.get("plan_id") != plan_id
        ):
            raise ReaderError("Analysis Plan 的规范路径或 Plan ID 不匹配")
        analysis_bytes = verify_bound_candidate_file(analysis_path)
        if _sha_matches(analysis_binding.get("sha256"), "analysis_plan.sha256") != _sha256(analysis_bytes):
            raise ReaderError("Analysis Plan 摘要与 Snapshot Binding 不匹配")
        analysis_metadata, _ = _parse_frontmatter(analysis_bytes, analysis_path)
        _require_schema(analysis_metadata, 1, "Analysis Plan")
        if analysis_metadata.get("plan_id") != plan_id or analysis_metadata.get("change_id") != change_id:
            raise ReaderError("Analysis Plan frontmatter 的 Plan ID / Change ID 不匹配")
    elif analysis_ref is not None or analysis_binding is not None:
        raise ReaderError("非 Ingest Change Set 不允许绑定 Analysis Plan")

    change_pages = change.get("changed_pages")
    if not isinstance(change_pages, list):
        raise ReaderError("Change Set changed_pages 必须是数组")
    changed_page_paths: dict[str, str] = {}
    for changed_page in change_pages:
        changed_page = _require_mapping(changed_page, "Change Set changed_page")
        changed_page_id = _require_string(changed_page.get("page_id"), "Change Set changed_page.page_id")
        changed_page_path = _safe_relative_path(changed_page.get("path"), "Change Set changed_page.path")
        if changed_page_id in changed_page_paths or changed_page_path not in changed_paths:
            raise ReaderError("Change Set changed_pages 与 Snapshot Binding 文件范围不匹配")
        changed_page_paths[changed_page_id] = changed_page_path
    if set(changed_page_paths) != set(changed_page_ids):
        raise ReaderError("Change Set changed_pages 与 Snapshot Binding changed_page_ids 不匹配")
    binding_source_revisions: set[tuple[str, str]] = set()
    for source_revision in binding_sources:
        binding_source_revisions.add((source_revision["source_id"], source_revision["revision_id"]))
    change_source_revisions = change.get("relevant_source_revisions")
    if not isinstance(change_source_revisions, list):
        raise ReaderError("Change Set relevant_source_revisions 必须是数组")
    change_source_pairs = set()
    for source_revision in change_source_revisions:
        source_revision = _require_mapping(source_revision, "Change Set relevant_source_revision")
        change_source_pairs.add((
            _require_string(source_revision.get("source_id"), "Change Set source_id"),
            _require_string(source_revision.get("revision_id"), "Change Set revision_id"),
        ))
    if change_source_pairs != binding_source_revisions:
        raise ReaderError("Change Set 的 Source Revision 范围与 Snapshot Binding 不匹配")
    binding_claim_ids = binding.get("changed_claim_ids")
    change_claim_ids = change.get("changed_claim_ids")
    if (
        not isinstance(binding_claim_ids, list)
        or any(not isinstance(item, str) for item in binding_claim_ids)
        or not isinstance(change_claim_ids, list)
        or any(not isinstance(item, str) for item in change_claim_ids)
        or set(binding_claim_ids) != set(change_claim_ids)
    ):
        raise ReaderError("Change Set 的 changed_claim_ids 与 Snapshot Binding 不匹配")
    if change.get("diff_digest") is not None and _sha_matches(change.get("diff_digest"), "Change Set diff_digest") != _sha_matches(patch.get("sha256"), "binding.patch.sha256"):
        raise ReaderError("Change Set 的 Diff 摘要与 Snapshot Binding 不匹配")

    change_candidate = change.get("candidate_wiki_commit")
    if change_candidate is not None:
        change_candidate = _verify_commit(repository, change_candidate, "Change Set candidate_wiki_commit")
        expected_change_candidate = candidate_commit or observed_content
        if change_candidate != expected_change_candidate:
            raise ReaderError("Change Set candidate_wiki_commit 与 Snapshot Binding / Publication 不匹配")
    publication = _require_mapping(change.get("publication"), "Change Set publication")
    if publication.get("authorized") is not True or publication.get("published_commit") != observed_content:
        raise ReaderError("Change Set 的发布字段与 Publication Progress 不匹配")

    decision_ref = _safe_relative_path(progress.get("human_decision_ref"), "progress.human_decision_ref")
    decision, decision_bytes = _registry_record(registry_root, decision_ref, "Human Decision")
    decision_digest = _sha256(decision_bytes)
    if _sha_matches(progress.get("human_decision_sha256"), "progress.human_decision_sha256") != decision_digest:
        raise ReaderError("Human Decision 摘要不匹配")
    change_progress_decision = _require_mapping(change_progress.get("human_decision"), "change_progress.human_decision")
    if _safe_relative_path(change_progress_decision.get("path"), "change_progress.human_decision.path") != decision_ref:
        raise ReaderError("Change Progress 引用的 Human Decision 与 Publication Progress 不匹配")
    if _sha_matches(change_progress_decision.get("sha256"), "change_progress.human_decision.sha256") != decision_digest:
        raise ReaderError("Change Progress 的 Human Decision 摘要不匹配")
    _require_string(decision.get("human_decision_id"), "decision.human_decision_id")
    _require_string(decision.get("reviewer"), "decision.reviewer")
    _require_string(decision.get("timestamp"), "decision.timestamp")
    if decision.get("decision") != "approve" or decision.get("change_id") != change_id:
        raise ReaderError("Human Decision 不是针对该 Change Set 的 approve")
    lint_report_id = _require_string(decision.get("lint_report_id"), "decision.lint_report_id")
    if _sha_matches(decision.get("lint_report_digest"), "decision.lint_report_digest") != lint_report_digest:
        raise ReaderError("Human Decision 未绑定当前统一 Lint Report")
    try:
        lint_report_text = lint_report_bytes.decode("utf-8")
    except UnicodeError as error:
        raise ReaderError("统一 Lint Report 不是 UTF-8 文本") from error
    if lint_report_id not in lint_report_text or change_id not in lint_report_text or binding_digest not in lint_report_text:
        raise ReaderError("统一 Lint Report 未标识匹配的 Change Set / Snapshot Binding")
    decision_base = _verify_commit(repository, decision.get("base_wiki_commit"), "decision.base_wiki_commit")
    binding_base_for_decision = _verify_commit(repository, binding.get("base_wiki_commit"), "binding.base_wiki_commit")
    if decision_base != binding_base_for_decision:
        raise ReaderError("Human Decision 的基础 Wiki commit 与 Binding 不匹配")
    expected_candidate = binding.get("candidate_wiki_commit")
    decision_candidate = decision.get("candidate_wiki_commit")
    if (decision_candidate.lower() if isinstance(decision_candidate, str) else decision_candidate) != expected_candidate:
        raise ReaderError("Human Decision 的候选 Wiki commit 与 Binding 不匹配")
    if type(decision.get("source_manifest_version")) is not int or decision.get("source_manifest_version") != 4 or _sha_matches(decision.get("source_manifest_digest"), "decision.source_manifest_digest") != _sha256(manifest_bytes):
        raise ReaderError("Human Decision 的 Source Manifest 版本 / 摘要不匹配")
    if _sha_matches(decision.get("diff_digest"), "decision.diff_digest") != _sha_matches(patch.get("sha256"), "binding.patch.sha256"):
        raise ReaderError("Human Decision 的 Diff 摘要与候选 patch 不匹配")
    decision_pages = decision.get("changed_page_ids")
    binding_pages = binding.get("changed_page_ids")
    if not isinstance(decision_pages, list) or any(not isinstance(item, str) for item in decision_pages) or not isinstance(binding_pages, list) or any(not isinstance(item, str) for item in binding_pages) or set(decision_pages) != set(binding_pages):
        raise ReaderError("Human Decision 的页面范围与 Binding 不匹配")
    decision_revisions = decision.get("source_revisions")
    if not isinstance(decision_revisions, list):
        raise ReaderError("Human Decision 缺少 Source Revision 范围")
    def revision_pairs(items: list[Any]) -> set[tuple[str, str]]:
        pairs = set()
        for item in items:
            item = _require_mapping(item, "source_revision")
            pairs.add((_require_string(item.get("source_id"), "source_revision.source_id"), _require_string(item.get("revision_id"), "source_revision.revision_id")))
        return pairs
    if revision_pairs(decision_revisions) != revision_pairs(binding.get("source_revisions", [])):
        raise ReaderError("Human Decision 的 Source Revision 范围与 Binding 不匹配")
    decision_binding_id, decision_binding_path = _binding_ref(decision.get("snapshot_binding_ref"), registry_id)
    if decision_binding_id != binding_id or decision_binding_path != binding_path:
        raise ReaderError("Human Decision 引用了不同的 Snapshot Binding")
    if _sha_matches(decision.get("snapshot_binding_sha256"), "decision.snapshot_binding_sha256") != binding_digest:
        raise ReaderError("Human Decision 的 Binding 摘要不匹配")

    authorization_ref = _safe_relative_path(
        progress.get("publication_authorization_ref"), "progress.publication_authorization_ref"
    )
    authorization, authorization_bytes = _registry_record(
        registry_root, authorization_ref, "Publication Authorization"
    )
    if _sha_matches(progress.get("publication_authorization_sha256"), "progress.publication_authorization_sha256") != _sha256(authorization_bytes):
        raise ReaderError("Publication Authorization 摘要不匹配")
    if authorization.get("change_id") != change_id:
        raise ReaderError("Publication Authorization 的 Change ID 不匹配")
    _require_string(authorization.get("human_authorizer"), "authorization.human_authorizer")
    _require_string(authorization.get("authorized_at"), "authorization.authorized_at")
    auth_binding_id, auth_binding_path = _binding_ref(authorization.get("snapshot_binding_ref"), registry_id)
    if auth_binding_id != binding_id or auth_binding_path != binding_path:
        raise ReaderError("Publication Authorization 引用了不同的 Snapshot Binding")
    if _sha_matches(authorization.get("snapshot_binding_sha256"), "authorization.snapshot_binding_sha256") != binding_digest:
        raise ReaderError("Publication Authorization 的 Binding 摘要不匹配")
    if authorization.get("human_decision_ref") != decision_ref:
        raise ReaderError("Publication Authorization 引用的 Human Decision 不匹配")
    if _sha_matches(authorization.get("human_decision_sha256"), "authorization.human_decision_sha256") != _sha256(decision_bytes):
        raise ReaderError("Publication Authorization 的 Human Decision 摘要不匹配")
    if _sha_matches(authorization.get("plan_sha256"), "authorization.plan_sha256") != plan_digest:
        raise ReaderError("Publication Authorization 的 Plan 摘要不匹配")
    auth_target = _require_mapping(authorization.get("target"), "authorization.target")
    if (
        auth_target.get("repository_id") != wiki_repository_id
        or _normalize_branch(auth_target.get("branch")) != target_branch
        or _verify_commit(repository, auth_target.get("expected_commit"), "authorization.target.expected_commit") != expected_start
    ):
        raise ReaderError("Publication Authorization 的目标与 Progress 不匹配")

    event_id = _require_string(progress.get("event_id"), "progress.event_id")
    event_ref = _safe_relative_path(progress.get("event_ref"), "progress.event_ref")
    expected_event_ref = f"publications/{publication_id}/publish-event.yaml"
    if event_id != f"{publication_id}.publish" or event_ref != expected_event_ref:
        raise ReaderError("Publication Event ID / 路径不符合规范")
    event, event_bytes = _registry_record(registry_root, event_ref, "Publication Event")
    if (
        event.get("event_id") != event_id
        or event.get("publication_id") != publication_id
        or event.get("change_id") != change_id
        or event.get("observed_finalization_commit") != observed_final
        or event.get("run_outcome") != "PASS"
    ):
        raise ReaderError("Publication Event 与已观察到的发布结果不匹配")

    fingerprint_material = json.dumps(
        {
            "binding_sha256": binding_digest,
            "progress_sha256": _sha256(progress_bytes),
            "change_progress_sha256": _sha256(change_progress_bytes),
            "lint_report_sha256": lint_report_digest,
            "plan_sha256": plan_digest,
            "human_decision_sha256": decision_digest,
            "authorization_sha256": _sha256(authorization_bytes),
            "event_sha256": _sha256(event_bytes),
            "candidate_patch_sha256": _sha256(patch_bytes),
            "observed_content_commit": observed_content,
            "observed_finalization_commit": observed_final,
        },
        sort_keys=True,
    ).encode("utf-8")

    return {
        "publication_id": publication_id,
        "fingerprint": _sha256(fingerprint_material),
        "binding_id": binding_id,
        "binding_sha256": binding_digest,
        "observed_content_commit": observed_content,
        "observed_finalization_commit": observed_final,
        "changed_page_ids": set(changed_page_ids),
        "changed_page_paths": changed_page_paths,
        "changed_paths": changed_paths,
        "file_records": file_records,
        "candidate_entries": candidate_entries,
        "source_revisions": binding_source_revisions,
    }


def _validate_manifest(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    _require_schema(manifest, 4, "Source Manifest")
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        raise ReaderError("Source Manifest sources 必须是数组")
    result: dict[str, dict[str, Any]] = {}
    for source in sources:
        source = _require_mapping(source, "Source Manifest source")
        source_id = _require_string(source.get("id"), "source.id")
        if source_id in result:
            raise ReaderError("Source Manifest 存在重复 Source ID")
        revisions = source.get("revisions")
        if not isinstance(revisions, list):
            raise ReaderError(f"Source {source_id} 的 revisions 必须是数组")
        revision_map: dict[str, dict[str, Any]] = {}
        for revision in revisions:
            revision = _require_mapping(revision, f"Source {source_id} revision")
            revision_id = _require_string(revision.get("id"), "revision.id")
            if revision_id in revision_map:
                raise ReaderError(f"Source {source_id} 存在重复 Revision ID")
            if source.get("adapter") == "git" and not _SHA_RE.fullmatch(revision_id.lower()):
                raise ReaderError(f"Git Source {source_id} 的 Revision ID 必须是完整 commit SHA")
            revision_map[revision_id] = revision
        result[source_id] = {"source": source, "revisions": revision_map}
    return result


def _parse_frontmatter(data: bytes, path: str) -> tuple[dict[str, Any], str]:
    if len(data) > MAX_PAGE_BYTES:
        raise ReaderError(f"Wiki 页面超过允许大小：{path}")
    try:
        text = data.decode("utf-8")
    except UnicodeError as error:
        raise ReaderError(f"Wiki 页面不是 UTF-8：{path}") from error
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ReaderError(f"Wiki 页面缺少 YAML frontmatter：{path}")
    try:
        end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    except StopIteration as error:
        raise ReaderError(f"Wiki 页面 frontmatter 未闭合：{path}") from error
    metadata_text = "\n".join(lines[1:end])
    metadata = _parse_yaml(metadata_text.encode("utf-8"), f"{path} frontmatter")
    body = "\n".join(lines[end + 1:])
    return metadata, body


def _page_source_pairs(value: Any, label: str) -> set[tuple[str, str]]:
    if not isinstance(value, list):
        raise ReaderError(f"{label} 必须是数组")
    pairs: set[tuple[str, str]] = set()
    for item in value:
        item = _require_mapping(item, label)
        pair = (
            _require_string(item.get("source_id"), f"{label}.source_id"),
            _require_string(item.get("revision_id"), f"{label}.revision_id"),
        )
        if pair in pairs:
            raise ReaderError(f"{label} 存在重复 Source / Revision 对")
        pairs.add(pair)
    return pairs


def _validate_map_page(row: dict[str, Any], manifest: dict[str, dict[str, Any]]) -> tuple[str, str, str]:
    page_id = _require_string(row.get("page_id"), "Page-Source Map page_id")
    if not _ID_RE.fullmatch(page_id):
        raise ReaderError("Page-Source Map page_id 格式无效")
    path = _safe_relative_path(row.get("path"), f"Page {page_id} path")
    if not path.startswith("wiki/") or not path.endswith(".md") or path in {"wiki/index.md", "wiki/log.md"}:
        raise ReaderError(f"Page {page_id} 必须是 wiki/ 下的知识 Markdown 页面，不能是管理文件")
    page_type = _require_string(row.get("page_type"), f"Page {page_id} page_type")
    content_status = _require_string(row.get("content_status"), f"Page {page_id} content_status")
    if content_status not in {"candidate", "accepted", "stale", "superseded"}:
        raise ReaderError(f"Page {page_id} content_status 无效")
    claim_ids = row.get("claim_ids")
    if not isinstance(claim_ids, list) or any(not isinstance(item, str) or not _ID_RE.fullmatch(item) for item in claim_ids):
        raise ReaderError(f"Page {page_id} claim_ids 必须是有效 ID 字符串数组")
    if len(claim_ids) != len(set(claim_ids)):
        raise ReaderError(f"Page {page_id} claim_ids 存在重复项")
    source_refs = row.get("source_refs")
    if not isinstance(source_refs, list):
        raise ReaderError(f"Page {page_id} source_refs 必须是数组")
    seen_source_revisions: set[tuple[str, str]] = set()
    for source_ref in source_refs:
        source_ref = _require_mapping(source_ref, f"Page {page_id} source_ref")
        source_id = _require_string(source_ref.get("source_id"), "source_ref.source_id")
        revision_id = _require_string(source_ref.get("revision_id"), "source_ref.revision_id")
        pair = (source_id, revision_id)
        if pair in seen_source_revisions:
            raise ReaderError(f"Page {page_id} source_refs 存在重复 Source / Revision 对")
        seen_source_revisions.add(pair)
        if source_id not in manifest or revision_id not in manifest[source_id]["revisions"]:
            raise ReaderError(f"Page {page_id} 引用了 Manifest 中不存在的 Source / Revision")
        evidence_ids = source_ref.get("evidence_ids")
        if not isinstance(evidence_ids, list) or any(not isinstance(item, str) or not _ID_RE.fullmatch(item) for item in evidence_ids):
            raise ReaderError(f"Page {page_id} evidence_ids 必须是有效 ID 字符串数组")
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ReaderError(f"Page {page_id} evidence_ids 存在重复项")
    return page_id, path, content_status


def _read_claims_and_evidence(
    *,
    repository: Path,
    entries: dict[str, tuple[str, str, str]],
    row: dict[str, Any],
    manifest: dict[str, dict[str, Any]],
    warnings: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    page_id = str(row["page_id"])
    claims: list[dict[str, Any]] = []
    evidence_ids: set[str] = set()
    map_evidence: dict[str, tuple[str, str]] = {}

    for source_ref in row.get("source_refs", []):
        pair = (source_ref["source_id"], source_ref["revision_id"])
        for evidence_id in source_ref.get("evidence_ids", []):
            evidence_ids.add(evidence_id)
            map_evidence[evidence_id] = pair

    for claim_id in row.get("claim_ids", []):
        if not isinstance(claim_id, str) or not _ID_RE.fullmatch(claim_id):
            warnings.append({"page_id": page_id, "message": "Page-Source Map 包含无效 Claim ID"})
            continue
        claim_path = f"wiki/_meta/claims/{claim_id}.yaml"
        try:
            claim = _parse_yaml(_read_git_blob(repository, entries, claim_path), f"Claim {claim_id}")
            if claim.get("claim_id") != claim_id or not isinstance(claim.get("status"), str) or claim.get("status") not in _CLAIM_STATUSES:
                raise ReaderError("Claim ID 或 status 无效")
            statement = _require_string(claim.get("statement"), "Claim statement")
            scope_type = _require_string(claim.get("scope_type"), "Claim scope_type")
            scope_id = _require_string(claim.get("scope_id"), "Claim scope_id")
            refs = claim.get("evidence_refs")
            if not isinstance(refs, list):
                raise ReaderError("Claim evidence_refs 必须是数组")
            if not refs and claim["status"] != "unknown":
                raise ReaderError("只有明确标记为 unknown 的 Claim 才允许没有 Evidence")
            if claim["status"] == "inferred" and not _require_string(claim.get("reasoning"), "inferred Claim reasoning"):
                raise ReaderError("inferred Claim 缺少 reasoning")
            normalized_refs = []
            for ref in refs:
                ref = _require_mapping(ref, "Claim evidence_ref")
                evidence_id = _require_string(ref.get("evidence_id"), "evidence_ref.evidence_id")
                relation = _require_string(ref.get("relation"), "evidence_ref.relation")
                if relation not in {"supports", "contradicts", "qualifies"}:
                    raise ReaderError("Claim Evidence relation 无效")
                evidence_ids.add(evidence_id)
                if evidence_id not in map_evidence:
                    warnings.append({"page_id": page_id, "message": f"Claim {claim_id} 的 Evidence {evidence_id} 未登记在 Page-Source Map"})
                normalized_refs.append({"evidence_id": evidence_id, "relation": relation})
            claims.append({
                "claim_id": claim_id,
                "statement": statement,
                "scope_type": scope_type,
                "scope_id": scope_id,
                "status": claim["status"],
                "reasoning": claim.get("reasoning"),
                "limitations": claim.get("limitations"),
                "evidence_refs": normalized_refs,
            })
            if claim["status"] in {"stale", "contradicted"}:
                warnings.append({"page_id": page_id, "message": f"Claim {claim_id} 状态为 {claim['status']}"})
        except (ReaderError, KeyError) as error:
            warnings.append({"page_id": page_id, "message": f"Claim {claim_id} 不可用：{error}"})

    evidence: list[dict[str, Any]] = []
    for evidence_id in sorted(evidence_ids):
        if not _ID_RE.fullmatch(evidence_id):
            warnings.append({"page_id": page_id, "message": "引用了格式无效的 Evidence ID"})
            continue
        evidence_path = f"wiki/_meta/evidence/{evidence_id}.yaml"
        try:
            item = _parse_yaml(_read_git_blob(repository, entries, evidence_path), f"Evidence {evidence_id}")
            _require_schema(item, 2, f"Evidence {evidence_id}")
            if item.get("evidence_id") != evidence_id:
                raise ReaderError("Evidence ID 不匹配")
            source_id = _require_string(item.get("source_id"), "Evidence source_id")
            revision_id = _require_string(item.get("revision_id"), "Evidence revision_id")
            if source_id not in manifest or revision_id not in manifest[source_id]["revisions"]:
                raise ReaderError("Evidence Source / Revision 不在 Source Manifest 中")
            if evidence_id in map_evidence and map_evidence[evidence_id] != (source_id, revision_id):
                raise ReaderError("Evidence 与 Page-Source Map 的 Source / Revision 对不匹配")
            locator = _require_mapping(item.get("locator"), "Evidence locator")
            locator_type = _require_string(locator.get("type"), "Evidence locator.type")
            if "value" not in locator:
                raise ReaderError("Evidence locator.value 缺失")
            locator_value = locator["value"]
            if locator_type == "git.line_range":
                line_range = _require_mapping(locator_value, "git.line_range locator")
                _safe_relative_path(line_range.get("path"), "git.line_range.path")
                start_line = line_range.get("start_line")
                end_line = line_range.get("end_line")
                if type(start_line) is not int or type(end_line) is not int or start_line < 1 or end_line < start_line:
                    raise ReaderError("git.line_range 行号范围无效")
            status = item.get("status")
            if not isinstance(status, str) or status not in _EVIDENCE_STATUSES:
                raise ReaderError("Evidence status 无效")
            evidence_type = _require_string(item.get("evidence_type"), "Evidence evidence_type")
            source = manifest[source_id]["source"]
            evidence.append({
                "evidence_id": evidence_id,
                "source_id": source_id,
                "source_name": source.get("name", source_id),
                "revision_id": revision_id,
                "locator": {"type": locator_type, "value": locator_value},
                "evidence_type": evidence_type,
                "status": status,
                "excerpt": item.get("excerpt"),
            })
            if status != "valid":
                warnings.append({"page_id": page_id, "message": f"Evidence {evidence_id} 状态为 {status}"})
        except (ReaderError, KeyError) as error:
            warnings.append({"page_id": page_id, "message": f"Evidence {evidence_id} 不可用：{error}"})

    return claims, evidence


def load_published_snapshot_data(knowledge_base: KnowledgeBase | DirectoryKnowledgeBase, workspace_root: Path) -> dict[str, Any]:
    """Return Reader-validated internal data for backend derived views.

    Search and Graph must use this interface rather than reading Wiki / Registry
    data independently. The page_details member is internal and must not be
    serialized by the public snapshot endpoint.
    """
    if isinstance(knowledge_base, DirectoryKnowledgeBase):
        from .directory_reader import load_directory_snapshot
        return load_directory_snapshot(knowledge_base, workspace_root)
    try:
        wiki_path = resolve_workspace_path(workspace_root, knowledge_base.wiki.repository)
        registry_root = resolve_workspace_path(workspace_root, knowledge_base.wiki.registry)
        info = inspect_repository(wiki_path, workspace_root=workspace_root)
    except (PathPolicyError, GitValidationError, OSError) as error:
        raise ReaderError(f"Wiki 或 Registry 路径不可用：{error}", "workspace_unavailable") from error

    branch, commit = _resolve_target_branch(wiki_path, knowledge_base.wiki.target_branch)
    entries = _tree_entries(wiki_path, commit)

    manifest_bytes = _read_git_blob(wiki_path, entries, MANIFEST_PATH)
    manifest = _parse_yaml(manifest_bytes, "Source Manifest")
    manifest_sources = _validate_manifest(manifest)
    for source_binding in knowledge_base.sources:
        if source_binding.source_id and source_binding.source_id not in manifest_sources:
            raise ReaderError(f"Knowledge Base Source ID 不存在于 Manifest：{source_binding.source_id}")

    map_bytes = _read_git_blob(wiki_path, entries, PAGE_MAP_PATH)
    page_map = _parse_yaml(map_bytes, "Page-Source Map")
    _require_schema(page_map, 2, "Page-Source Map")
    rows = page_map.get("pages")
    if not isinstance(rows, list):
        raise ReaderError("Page-Source Map pages 必须是数组")

    registry, _ = _registry_record(registry_root, REGISTRY_FILE, "registry.yaml")
    _require_schema(registry, 1, "registry.yaml")
    registry_id = _require_string(registry.get("registry_id"), "registry.registry_id")
    wiki_repository_id = _require_string(registry.get("wiki_repository_id"), "registry.wiki_repository_id")

    page_ids: set[str] = set()
    page_paths: set[str] = set()
    visible_pages: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    change_cache: dict[str, tuple[bool, str, dict[str, Any] | None]] = {}
    hidden_pages = 0

    for raw_row in rows:
        try:
            row = _require_mapping(raw_row, "Page-Source Map page")
            page_id, path, map_status = _validate_map_page(row, manifest_sources)
        except ReaderError as error:
            hidden_pages += 1
            warnings.append({"message": f"Page-Source Map 条目无效，已隐藏：{error}"})
            continue
        if page_id in page_ids or path in page_paths:
            raise ReaderError("Page-Source Map 存在重复 page_id 或 path")
        page_ids.add(page_id)
        page_paths.add(path)

        if map_status not in {"accepted", "stale"}:
            hidden_pages += 1
            continue

        try:
            page_blob = _read_git_blob(wiki_path, entries, path, limit=MAX_PAGE_BYTES)
            frontmatter, body = _parse_frontmatter(page_blob, path)
            if frontmatter.get("id") != page_id:
                raise ReaderError("页面 frontmatter id 与 Page-Source Map 不匹配")
            if frontmatter.get("type") != row.get("page_type"):
                raise ReaderError("页面 frontmatter type 与 Page-Source Map 不匹配")
            if frontmatter.get("content_status") != map_status:
                raise ReaderError("页面 frontmatter content_status 与 Page-Source Map 不匹配")
            if type(frontmatter.get("source_manifest_version")) is not int or frontmatter["source_manifest_version"] != 4:
                raise ReaderError("页面 source_manifest_version 必须为 4")
            title = _require_string(frontmatter.get("title"), "page.title")
            change_id = _require_string(frontmatter.get("change_id"), "page.change_id")
            if not _ID_RE.fullmatch(change_id):
                raise ReaderError("页面 change_id 格式无效")
            page_pairs = _page_source_pairs(frontmatter.get("source_revisions"), "page.source_revisions")
            map_pairs = {
                (item["source_id"], item["revision_id"])
                for item in row.get("source_refs", [])
            }
            if page_pairs != map_pairs:
                raise ReaderError("页面 source_revisions 与 Page-Source Map 不一致")
            if "claim_ids" in frontmatter:
                frontmatter_claim_ids = frontmatter["claim_ids"]
                if not isinstance(frontmatter_claim_ids, list) or any(not isinstance(item, str) for item in frontmatter_claim_ids):
                    raise ReaderError("页面 frontmatter claim_ids 必须是字符串数组")
                if set(frontmatter_claim_ids) != set(row.get("claim_ids", [])):
                    raise ReaderError("页面 claim_ids 与 Page-Source Map 不一致")

            if change_id not in change_cache:
                change_path = f"wiki/_meta/changes/{change_id}/change-set.yaml"
                try:
                    change = _parse_yaml(_read_git_blob(wiki_path, entries, change_path), f"Change Set {change_id}")
                    publication_info = _validate_publication(
                        repository=wiki_path,
                        registry_root=registry_root,
                        registry_id=registry_id,
                        wiki_repository_id=wiki_repository_id,
                        target_branch=branch,
                        snapshot_commit=commit,
                        manifest_bytes=manifest_bytes,
                        manifest_sources=manifest_sources,
                        change_id=change_id,
                        change=change,
                    )
                    change_cache[change_id] = (True, "", publication_info)
                except ReaderError as error:
                    change_cache[change_id] = (False, str(error), None)
            is_published, reason, publication_info = change_cache[change_id]
            if not is_published:
                hidden_pages += 1
                warnings.append({
                    "change_id": change_id,
                    "page_id": page_id,
                    "message": f"所属 Change Set 未通过发布验证，页面已隐藏：{reason}",
                })
                continue
            if publication_info is None or page_id not in publication_info["changed_page_ids"]:
                hidden_pages += 1
                warnings.append({"change_id": change_id, "page_id": page_id, "message": "页面不在所属 Snapshot Binding 的 changed_page_ids 范围内，已隐藏"})
                continue
            if publication_info["changed_page_paths"].get(page_id) != path or path not in publication_info["changed_paths"]:
                hidden_pages += 1
                warnings.append({"change_id": change_id, "page_id": page_id, "message": "页面文件不在所属 Snapshot Binding 的文件范围内，已隐藏"})
                continue
            if not page_pairs.issubset(publication_info["source_revisions"]):
                hidden_pages += 1
                warnings.append({"change_id": change_id, "page_id": page_id, "message": "页面 Source Revision 超出所属 Snapshot Binding 范围，已隐藏"})
                continue
            candidate_file = publication_info["file_records"][path]
            candidate_after = _require_mapping(candidate_file.get("after"), f"binding.files[{path}].after")
            candidate_entry = publication_info["candidate_entries"].get(path)
            if candidate_entry is None or candidate_entry[0] != candidate_after.get("mode"):
                raise ReaderError("Candidate 页面文件模式与 Snapshot Binding 不匹配")
            candidate_bytes = _read_git_blob(
                wiki_path, publication_info["candidate_entries"], path, limit=MAX_PAGE_BYTES
            )
            if _sha_matches(candidate_after.get("sha256"), f"binding.files[{path}].after.sha256") != _sha256(candidate_bytes):
                raise ReaderError("Candidate 页面文件摘要与 Snapshot Binding 不匹配")
            candidate_frontmatter, candidate_body = _parse_frontmatter(candidate_bytes, path)
            if candidate_frontmatter.get("id") != page_id or candidate_frontmatter.get("change_id") != change_id:
                raise ReaderError("Candidate 页面 ID / Change ID 与当前页面不匹配")
            candidate_frontmatter_compare = dict(candidate_frontmatter)
            current_frontmatter_compare = dict(frontmatter)
            candidate_frontmatter_compare.pop("content_status", None)
            current_frontmatter_compare.pop("content_status", None)
            candidate_frontmatter_compare.pop("last_reviewed", None)
            current_frontmatter_compare.pop("last_reviewed", None)
            if candidate_frontmatter_compare != current_frontmatter_compare or candidate_body != body:
                raise ReaderError("发布最终化修改了 Candidate 页面知识内容或非状态元数据")
            candidate_map = _parse_yaml(
                _read_git_blob(wiki_path, publication_info["candidate_entries"], PAGE_MAP_PATH),
                "Candidate Page-Source Map",
            )
            _require_schema(candidate_map, 2, "Candidate Page-Source Map")
            candidate_map_rows = candidate_map.get("pages")
            if not isinstance(candidate_map_rows, list):
                raise ReaderError("Candidate Page-Source Map pages 必须是数组")
            candidate_rows = [item for item in candidate_map_rows if isinstance(item, dict) and item.get("page_id") == page_id]
            if len(candidate_rows) != 1:
                raise ReaderError("Candidate Page-Source Map 缺少唯一页面记录")
            candidate_row = candidate_rows[0]
            if candidate_row.get("path") != path or candidate_row.get("page_type") != row.get("page_type"):
                raise ReaderError("Candidate Page-Source Map 页面身份与当前页面不匹配")
            candidate_row_compare = dict(candidate_row)
            current_row_compare = dict(row)
            candidate_row_compare.pop("content_status", None)
            current_row_compare.pop("content_status", None)
            if candidate_row_compare != current_row_compare or candidate_row.get("content_status") != candidate_frontmatter.get("content_status"):
                raise ReaderError("发布最终化修改了 Page-Source Map 的知识映射")

            claims, evidence = _read_claims_and_evidence(
                repository=wiki_path,
                entries=entries,
                row=row,
                manifest=manifest_sources,
                warnings=warnings,
            )
            visible_pages.append({
                "page_id": page_id,
                "title": title,
                "page_type": row["page_type"],
                "path": path,
                "content_status": map_status,
                "change_id": change_id,
                "claim_count": len(row.get("claim_ids", [])),
                "source_count": len(row.get("source_refs", [])),
                "markdown": body,
                "claims": claims,
                "evidence": evidence,
                "source_revisions": [
                    {"source_id": source_id, "revision_id": revision_id}
                    for source_id, revision_id in sorted(page_pairs)
                ],
            })
        except ReaderError as error:
            hidden_pages += 1
            warnings.append({"page_id": page_id, "message": f"页面元数据无效，已隐藏：{error}"})

    visible_summaries = [
        {
            "page_id": page["page_id"],
            "title": page["title"],
            "page_type": page["page_type"],
            "path": page["path"],
            "content_status": page["content_status"],
            "change_id": page["change_id"],
            "claim_count": page["claim_count"],
            "source_count": page["source_count"],
        }
        for page in visible_pages
    ]
    verified_publications = sorted(
        f'{change_id}:{details[2]["publication_id"]}:{details[2]["fingerprint"]}'
        for change_id, details in change_cache.items()
        if details[0] and details[2] is not None
    )
    snapshot_material = json.dumps(
        {
            "knowledge_base_id": knowledge_base.knowledge_base_id,
            "wiki_repository_id": wiki_repository_id,
            "commit": commit,
            "publications": verified_publications,
            "pages": [page["page_id"] for page in visible_pages],
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    return {
        "knowledge_base_id": knowledge_base.knowledge_base_id,
        "display_name": knowledge_base.display_name,
        "mode": "published",
        "snapshot_id": _sha256(snapshot_material),
        "wiki_repository_id": wiki_repository_id,
        "target_branch": branch,
        "wiki_commit_sha": commit,
        "repository_head_sha": info.head_sha,
        "page_count": len(visible_summaries),
        "hidden_page_count": hidden_pages,
        "warning_count": len(warnings),
        "pages": visible_summaries,
        "warnings": warnings,
        "page_details": {page["page_id"]: page for page in visible_pages},
    }


def read_published_snapshot(knowledge_base: KnowledgeBase | DirectoryKnowledgeBase, workspace_root: Path) -> dict[str, Any]:
    result = load_published_snapshot_data(knowledge_base, workspace_root)
    result.pop("page_details", None)
    return result


def read_published_page(
    knowledge_base: KnowledgeBase | DirectoryKnowledgeBase,
    workspace_root: Path,
    page_id: str,
) -> dict[str, Any]:
    if not _ID_RE.fullmatch(page_id):
        raise ReaderError("page_id 格式无效", "invalid_page_id")
    result = load_published_snapshot_data(knowledge_base, workspace_root)
    page = result["page_details"].get(page_id)
    if page is None:
        raise ReaderError("页面不存在或未通过 Published Snapshot 验证", "page_not_found")
    return {
        "knowledge_base_id": result["knowledge_base_id"],
        "snapshot_id": result["snapshot_id"],
        "wiki_commit_sha": result["wiki_commit_sha"],
        **page,
    }
