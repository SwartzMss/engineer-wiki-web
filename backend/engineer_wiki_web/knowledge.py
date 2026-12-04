from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
import math
import re
from typing import Any, Callable

import yaml

from .config import _UniqueKeyLoader

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MAX_METADATA_BYTES = 1024 * 1024
_MAX_RECORD_FILES = 10_000
_CLAIM_STATUSES = {"verified", "inferred", "unknown", "stale", "contradicted"}
_EVIDENCE_STATUSES = {"valid", "unverified", "stale", "inaccessible", "conflicting", "redacted"}
_EVIDENCE_RELATIONS = {"supports", "contradicts", "qualifies"}
_SOURCE_ACCESS = {"accessible", "inaccessible", "unknown"}
_REVISION_STATUSES = {"selected", "historical", "inaccessible", "mismatch"}
_MAP_STATUSES = {"candidate", "accepted", "stale", "superseded"}


def _nonempty(value: Any, *, limit: int = 512, allow_newlines: bool = False) -> bool:
    allowed = "\t\n\r" if allow_newlines else ""
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and not any(ord(ch) < 32 and ch not in allowed for ch in value)


def _json_value(value: Any, depth: int = 0) -> bool:
    if depth > 8:
        return False
    if value is None or type(value) in {bool, int}:
        return True
    if type(value) is float:
        return math.isfinite(value)
    if isinstance(value, str):
        return len(value) <= 4096 and not any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value)
    if isinstance(value, list):
        return len(value) <= 256 and all(_json_value(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return len(value) <= 256 and all(
            isinstance(key, str) and len(key) <= 128 and _json_value(item, depth + 1)
            for key, item in value.items()
        )
    return False


def _parse_yaml(raw: bytes, label: str) -> dict[str, Any]:
    if len(raw) > _MAX_METADATA_BYTES:
        raise ValueError("元数据文件超过 1 MiB")
    value = yaml.load(raw.decode("utf-8-sig"), Loader=_UniqueKeyLoader)
    if not isinstance(value, dict):
        raise ValueError("YAML 顶层必须是 mapping")
    return value


def _version_one(document: dict[str, Any]) -> bool:
    value = document.get("schema_version")
    return type(value) is int and value == 1


def _warning(warnings: list[dict[str, str]], path: str, reason: str) -> None:
    warnings.append({"path": path, "message": reason})


def _load_document(
    path: str,
    read_file: Callable[[str], bytes | None],
    files: list[tuple[str, str]],
    warnings: list[dict[str, str]],
    *,
    required: bool = False,
) -> dict[str, Any] | None:
    try:
        raw = read_file(path)
    except (OSError, ValueError, RuntimeError):
        _warning(warnings, path, "文件不可安全读取")
        return None
    if raw is None:
        if required:
            _warning(warnings, path, "缺少必需的知识元数据文件")
        return None
    files.append((path, hashlib.sha256(raw).hexdigest()))
    try:
        return _parse_yaml(raw, path)
    except (UnicodeError, yaml.YAMLError, ValueError, RecursionError):
        _warning(warnings, path, "YAML 格式无效或超过允许大小")
        return None


def _list_documents(
    directory: str,
    list_files: Callable[[str], list[str]],
    warnings: list[dict[str, str]],
) -> list[str]:
    try:
        paths = list_files(directory)
    except (OSError, ValueError, RuntimeError):
        _warning(warnings, directory, "元数据目录不可安全读取")
        return []
    if len(paths) > _MAX_RECORD_FILES:
        _warning(warnings, directory, "记录文件数量超过安全上限，仅处理前 10000 条")
        paths = sorted(paths)[:_MAX_RECORD_FILES]
    return sorted(paths)


def _load_records(
    paths: list[str],
    read_file: Callable[[str], bytes | None],
    files: list[tuple[str, str]],
    warnings: list[dict[str, str]],
    *,
    kind: str,
) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for path in paths:
        filename = path.rsplit("/", 1)[-1]
        stem = filename.rsplit(".", 1)[0] if "." in filename else ""
        if not _ID.fullmatch(stem):
            _warning(warnings, path, f"{kind} 文件名不是有效 ID")
            continue
        document = _load_document(path, read_file, files, warnings)
        if document is None:
            continue
        record_id = document.get("claim_id" if kind == "Claim" else "evidence_id")
        if record_id != stem:
            _warning(warnings, path, f"{kind} ID 与文件名不一致")
            continue
        if record_id in records:
            _warning(warnings, path, f"重复的 {kind} ID")
            continue
        records[record_id] = document
    return records


def _parse_manifest(
    document: dict[str, Any] | None,
    warnings: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], bool]:
    if document is None:
        return {}, [], False
    if not _version_one(document):
        _warning(warnings, "_meta/source-manifest.yaml", "Source Manifest 必须使用 schema_version: 1")
        return {}, [], False
    generated_at = document.get("generated_at")
    valid_generated_at = _nonempty(generated_at, limit=128) or isinstance(generated_at, (date, datetime))
    if not _nonempty(document.get("manifest_id")) or not valid_generated_at:
        _warning(warnings, "_meta/source-manifest.yaml", "Manifest 缺少有效的 manifest_id 或 generated_at")
        return {}, [], False
    raw_sources = document.get("sources")
    if not isinstance(raw_sources, list):
        _warning(warnings, "_meta/source-manifest.yaml", "sources 必须是列表")
        return {}, [], False

    sources: dict[str, dict[str, Any]] = {}
    public_sources: list[dict[str, Any]] = []
    valid = True
    for item in raw_sources:
        if not isinstance(item, dict):
            valid = False
            _warning(warnings, "_meta/source-manifest.yaml", "存在无效的 Source 条目")
            continue
        source_id = item.get("id")
        revisions = item.get("revisions")
        access_status = item.get("access_status")
        if (
            not isinstance(source_id, str) or not _ID.fullmatch(source_id)
            or not _nonempty(item.get("name")) or not _nonempty(item.get("adapter"))
            or not isinstance(access_status, str) or access_status not in _SOURCE_ACCESS
            or not isinstance(revisions, list)
        ):
            valid = False
            _warning(warnings, "_meta/source-manifest.yaml", "存在字段不完整的 Source 条目")
            continue
        if source_id in sources:
            valid = False
            _warning(warnings, "_meta/source-manifest.yaml", f"Source ID 重复：{source_id}")
            continue
        revision_map: dict[str, str] = {}
        public_revisions: list[dict[str, str]] = []
        for revision in revisions:
            if (
                not isinstance(revision, dict)
                or not _nonempty(revision.get("id"))
                or not isinstance(revision.get("status"), str)
                or revision.get("status") not in _REVISION_STATUSES
            ):
                valid = False
                _warning(warnings, "_meta/source-manifest.yaml", f"Source {source_id} 包含无效 Revision")
                continue
            revision_id = revision["id"]
            if revision_id in revision_map:
                valid = False
                _warning(warnings, "_meta/source-manifest.yaml", f"Source {source_id} 的 Revision ID 重复")
                continue
            revision_map[revision_id] = revision["status"]
            public_revision = {"revision_id": revision_id, "status": revision["status"]}
            if _nonempty(revision.get("display_ref"), limit=512):
                public_revision["display_ref"] = revision["display_ref"]
            public_revisions.append(public_revision)
        source = {
            "source_id": source_id,
            "name": item["name"].strip(),
            "adapter": item["adapter"].strip(),
            "access_status": access_status,
            "revisions": revision_map,
        }
        sources[source_id] = source
        public_sources.append({
            "source_id": source_id,
            "name": source["name"],
            "adapter": source["adapter"],
            "access_status": access_status,
            "revisions": public_revisions,
        })
    return sources, public_sources, valid


def _parse_claims(
    records: dict[str, dict[str, Any]],
    warnings: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    claims: dict[str, dict[str, Any]] = {}
    for claim_id, item in records.items():
        status = item.get("status")
        refs = item.get("evidence_refs")
        if (
            not _nonempty(item.get("statement"), limit=10000, allow_newlines=True)
            or not _nonempty(item.get("scope_type"), limit=128)
            or not _nonempty(item.get("scope_id"))
            or not isinstance(status, str) or status not in _CLAIM_STATUSES
            or not isinstance(refs, list)
        ):
            _warning(warnings, f"_meta/claims/{claim_id}.yaml", "Claim 字段不完整或状态无效")
            continue
        if status == "inferred" and not _nonempty(item.get("reasoning"), limit=10000, allow_newlines=True):
            _warning(warnings, f"_meta/claims/{claim_id}.yaml", "推断型 Claim 缺少 reasoning")
            continue
        if status != "unknown" and not refs:
            _warning(warnings, f"_meta/claims/{claim_id}.yaml", "非 Unknown Claim 必须关联 Evidence")
            continue
        normalized_refs = []
        references_valid = True
        for ref in refs:
            if (
                isinstance(ref, dict)
                and _nonempty(ref.get("evidence_id"))
                and isinstance(ref.get("relation"), str)
                and ref.get("relation") in _EVIDENCE_RELATIONS
            ):
                normalized_refs.append({
                    "evidence_id": ref["evidence_id"],
                    "relation": ref["relation"],
                })
            else:
                references_valid = False
                _warning(warnings, f"_meta/claims/{claim_id}.yaml", "Claim 包含无效 Evidence 引用")
        claim = {
            "claim_id": claim_id,
            "statement": item["statement"].strip(),
            "scope_type": item["scope_type"].strip(),
            "scope_id": item["scope_id"].strip(),
            "status": status,
            "evidence_refs": normalized_refs,
            "evidence_integrity": "complete" if references_valid else "incomplete",
        }
        for field in ("reasoning", "limitations", "last_verified_at"):
            if _nonempty(item.get(field), limit=10000, allow_newlines=True):
                claim[field] = item[field].strip()
        assumptions = item.get("assumptions")
        if isinstance(assumptions, list) and all(isinstance(value, str) for value in assumptions):
            claim["assumptions"] = assumptions[:100]
        claims[claim_id] = claim
    return claims


def _parse_evidence(
    records: dict[str, dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    warnings: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    evidence: dict[str, dict[str, Any]] = {}
    for evidence_id, item in records.items():
        locator = item.get("locator")
        source_id = item.get("source_id")
        revision_id = item.get("revision_id")
        status = item.get("status")
        if (
            not _version_one(item)
            or not _nonempty(source_id)
            or not _nonempty(revision_id)
            or not isinstance(locator, dict)
            or not _nonempty(locator.get("type"), limit=128)
            or "value" not in locator
            or not _json_value(locator.get("value"))
            or not _nonempty(item.get("evidence_type"), limit=128)
            or not isinstance(status, str) or status not in _EVIDENCE_STATUSES
        ):
            _warning(warnings, f"_meta/evidence/{evidence_id}.yaml", "Evidence 字段不完整、Schema 版本不支持或状态无效")
            continue
        source = sources.get(source_id)
        if source is None or revision_id not in source["revisions"]:
            _warning(warnings, f"_meta/evidence/{evidence_id}.yaml", "Evidence 引用的 Source / Revision 不存在于 Manifest")
            continue
        normalized = {
            "evidence_id": evidence_id,
            "source_id": source_id,
            "revision_id": revision_id,
            "locator": {"type": locator["type"], "value": locator["value"]},
            "evidence_type": item["evidence_type"].strip(),
            "status": status,
            "source_name": source["name"],
            "revision_status": source["revisions"][revision_id],
        }
        if _nonempty(item.get("checked_at"), limit=128):
            normalized["checked_at"] = item["checked_at"]
        if _nonempty(item.get("excerpt"), limit=2000, allow_newlines=True):
            normalized["excerpt"] = item["excerpt"]
        evidence[evidence_id] = normalized
    return evidence


def load_knowledge_metadata(
    visible_pages: dict[str, dict[str, Any]],
    read_file: Callable[[str], bytes | None],
    list_files: Callable[[str], list[str]],
    *,
    wiki_root_relative: str = "",
) -> dict[str, Any]:
    """Read only the producer's structured knowledge records; never read original Sources."""
    warnings: list[dict[str, str]] = []
    files: list[tuple[str, str]] = []
    wiki_prefix = wiki_root_relative.replace("\\", "/").strip("/")
    while wiki_prefix.startswith("./"):
        wiki_prefix = wiki_prefix[2:]
    if wiki_prefix == ".":
        wiki_prefix = ""
    manifest = _load_document(
        "_meta/source-manifest.yaml", read_file, files, warnings, required=False
    )
    page_map = _load_document(
        "_meta/page-source-map.yaml", read_file, files, warnings, required=False
    )
    claim_paths = _list_documents("_meta/claims", list_files, warnings)
    evidence_paths = _list_documents("_meta/evidence", list_files, warnings)
    if len(claim_paths) + len(evidence_paths) > _MAX_RECORD_FILES:
        _warning(warnings, "_meta", "Claim / Evidence 记录总数超过 10000 条，仅处理有界子集")
        claim_limit = _MAX_RECORD_FILES // 2
        claim_paths = claim_paths[:claim_limit]
        evidence_paths = evidence_paths[:_MAX_RECORD_FILES - len(claim_paths)]
    metadata_present = bool(files or claim_paths or evidence_paths or warnings)

    if not metadata_present:
        return {
            "status": "not_present",
            "summary": {
                "status": "not_present", "source_count": 0, "claim_count": 0,
                "evidence_count": 0, "mapped_page_count": 0, "warning_count": 0,
            },
            "warnings": [],
            "page_details": {},
            "fingerprint": hashlib.sha256(b"").hexdigest(),
        }

    if manifest is None:
        _warning(warnings, "_meta/source-manifest.yaml", "缺少或无法解析 Source Manifest")
    if page_map is None:
        _warning(warnings, "_meta/page-source-map.yaml", "缺少或无法解析 Page-Source Map")

    claim_records = _load_records(claim_paths, read_file, files, warnings, kind="Claim")
    evidence_records = _load_records(evidence_paths, read_file, files, warnings, kind="Evidence")
    sources, public_sources, manifest_valid = _parse_manifest(manifest, warnings)
    claims = _parse_claims(claim_records, warnings)
    evidence = _parse_evidence(evidence_records, sources, warnings)

    for claim_id, claim in list(claims.items()):
        valid_refs = []
        for ref in claim["evidence_refs"]:
            if ref["evidence_id"] not in evidence:
                _warning(warnings, f"_meta/claims/{claim_id}.yaml", f"Evidence 不存在或无效：{ref['evidence_id']}")
            else:
                valid_refs.append(ref)
        original_ref_count = len(claim["evidence_refs"])
        claim["evidence_refs"] = valid_refs
        claim["evidence_integrity"] = "complete" if len(valid_refs) == original_ref_count and claim.get("evidence_integrity") != "incomplete" else "incomplete"

    map_valid = False
    page_details: dict[str, dict[str, Any]] = {}
    if page_map is not None:
        if not _version_one(page_map) or not isinstance(page_map.get("pages"), list):
            _warning(warnings, "_meta/page-source-map.yaml", "Page-Source Map 必须使用 schema_version: 1 且 pages 必须是列表")
        else:
            map_valid = True
            seen_pages: set[str] = set()
            for item in page_map["pages"]:
                if not isinstance(item, dict):
                    map_valid = False
                    _warning(warnings, "_meta/page-source-map.yaml", "存在无效的页面映射条目")
                    continue
                page_id = item.get("page_id")
                path = item.get("path")
                page_type = item.get("page_type")
                status = item.get("content_status")
                claim_ids = item.get("claim_ids")
                source_refs = item.get("source_refs")
                if (
                    not _nonempty(page_id) or not _nonempty(path, limit=2048)
                    or not _nonempty(page_type, limit=128)
                    or not isinstance(status, str) or status not in _MAP_STATUSES
                    or not isinstance(claim_ids, list) or not isinstance(source_refs, list)
                ):
                    map_valid = False
                    _warning(warnings, "_meta/page-source-map.yaml", "页面映射条目字段不完整")
                    continue
                if page_id in seen_pages:
                    map_valid = False
                    _warning(warnings, "_meta/page-source-map.yaml", f"页面映射重复：{page_id}")
                    continue
                seen_pages.add(page_id)
                page = visible_pages.get(page_id)
                if page is None and status in {"candidate", "superseded"}:
                    continue
                if page is None:
                    _warning(warnings, "_meta/page-source-map.yaml", f"映射页面当前不可见，已忽略：{page_id}")
                    continue
                expected_paths = {page["path"]}
                if wiki_prefix:
                    expected_paths.add(f"{wiki_prefix}/{page['path']}")
                page_type_explicit = page.get("_page_type_explicit", True)
                if (
                    path not in expected_paths
                    or page_type_explicit and page["page_type"] != page_type
                    or page["content_status"] in {"accepted", "stale"} and status != page["content_status"]
                    or status not in {"accepted", "stale"}
                ):
                    map_valid = False
                    _warning(warnings, "_meta/page-source-map.yaml", f"页面映射与实际页面不一致：{page_id}")
                    continue
                if not page_type_explicit:
                    page["page_type"] = page_type

                valid_claim_ids = []
                for claim_id in claim_ids:
                    if isinstance(claim_id, str) and claim_id in claims:
                        valid_claim_ids.append(claim_id)
                    else:
                        _warning(warnings, "_meta/page-source-map.yaml", f"页面 {page_id} 引用了无效 Claim")
                valid_sources = []
                source_revisions = []
                evidence_ids: set[str] = set()
                for source_ref in source_refs:
                    if not isinstance(source_ref, dict):
                        _warning(warnings, "_meta/page-source-map.yaml", f"页面 {page_id} 包含无效来源引用")
                        continue
                    source_id = source_ref.get("source_id")
                    revision_id = source_ref.get("revision_id")
                    refs = source_ref.get("evidence_ids")
                    source = sources.get(source_id) if isinstance(source_id, str) else None
                    if (
                        source is None or not _nonempty(revision_id)
                        or revision_id not in source["revisions"] or not isinstance(refs, list)
                    ):
                        _warning(warnings, "_meta/page-source-map.yaml", f"页面 {page_id} 的 Source / Revision 引用无效")
                        continue
                    valid_evidence_ids = []
                    for evidence_id in refs:
                        record = evidence.get(evidence_id) if isinstance(evidence_id, str) else None
                        if record is None or record["source_id"] != source_id or record["revision_id"] != revision_id:
                            _warning(warnings, "_meta/page-source-map.yaml", f"页面 {page_id} 的 Evidence 与 Source / Revision 不匹配")
                            continue
                        valid_evidence_ids.append(evidence_id)
                        evidence_ids.add(evidence_id)
                    valid_sources.append({
                        "source_id": source_id,
                        "revision_id": revision_id,
                        "evidence_ids": valid_evidence_ids,
                    })
                    source_revisions.append({"source_id": source_id, "revision_id": revision_id})
                for claim_id in valid_claim_ids:
                    for ref in claims[claim_id]["evidence_refs"]:
                        evidence_ids.add(ref["evidence_id"])
                page_details[page_id] = {
                    "claims": [claims[claim_id] for claim_id in valid_claim_ids],
                    "evidence": [evidence[evidence_id] for evidence_id in sorted(evidence_ids)],
                    "sources": [
                        {
                            "source_id": source_id,
                            "name": sources[source_id]["name"],
                            "adapter": sources[source_id]["adapter"],
                            "access_status": sources[source_id]["access_status"],
                        }
                        for source_id in sorted({item["source_id"] for item in valid_sources})
                    ],
                    "source_revisions": source_revisions,
                }

    for page_id, details in page_details.items():
        page = visible_pages[page_id]
        merged = list(page.get("source_revisions", []))
        for revision in details["source_revisions"]:
            if revision not in merged:
                merged.append(revision)
        page["source_revisions"] = merged
        page["source_count"] = len({item["source_id"] for item in merged})
        page["knowledge"] = details
        page["claim_count"] = len(details["claims"])
        page["evidence_count"] = len(details["evidence"])

    warnings.sort(key=lambda item: (item["path"], item["message"]))
    status = "complete" if manifest_valid and map_valid and not warnings else "partial"
    if not manifest_valid and not map_valid and not sources and not claims and not evidence and not page_details:
        status = "invalid"
    file_fingerprint = hashlib.sha256(json.dumps(
        {"files": sorted(files), "status": status, "warnings": warnings},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    summary = {
        "status": status,
        "source_count": len(sources),
        "claim_count": len(claims),
        "evidence_count": len(evidence),
        "mapped_page_count": len(page_details),
        "warning_count": len(warnings),
    }
    return {
        "status": status,
        "summary": summary,
        "warnings": warnings,
        "page_details": page_details,
        "sources": public_sources,
        "fingerprint": file_fingerprint,
    }
