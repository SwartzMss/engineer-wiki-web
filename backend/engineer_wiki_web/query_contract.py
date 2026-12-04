from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EvidenceRelation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(min_length=1, max_length=128)
    relation: Literal["supports", "contradicts", "qualifies"]


class QueryCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str = Field(min_length=1, max_length=256)
    claim_ids: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check_ids(self):
        if any(not value or len(value) > 128 for value in [*self.claim_ids, *self.evidence_ids]):
            raise ValueError("Claim / Evidence ID 无效")
        if len(set(self.claim_ids)) != len(self.claim_ids):
            raise ValueError("Claim 引用不能重复")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Evidence 引用不能重复")
        return self


class HostAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["PASS", "PARTIAL", "BLOCKED", "FAIL"]
    answer: str = Field(min_length=1, max_length=40000)
    citations: list[QueryCitation] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def check_citations(self):
        if not self.answer.strip():
            raise ValueError("答案不能为空")
        if self.outcome == "PASS" and not self.citations:
            raise ValueError("PASS 必须包含可核对的页面引用")
        if len({c.page_id for c in self.citations}) != len(self.citations):
            raise ValueError("引用不能重复")
        return self


class ClaimCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: str
    statement: str
    scope_type: str
    scope_id: str
    status: str
    evidence_integrity: str
    evidence_refs: list[EvidenceRelation] = Field(default_factory=list)
    reasoning: str | None = None
    limitations: str | None = None
    assumptions: list[str] = Field(default_factory=list)


class EvidenceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str
    evidence_type: str
    status: str
    source_id: str
    source_name: str | None = None
    source_access_status: str | None = None
    revision_id: str
    revision_status: str
    excerpt: str | None = None
    checked_at: str | None = None


class BoundQueryCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str
    claim_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    claims: list[ClaimCitation] = Field(default_factory=list)
    evidence: list[EvidenceCitation] = Field(default_factory=list)


class QueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["PASS", "PARTIAL", "BLOCKED", "FAIL"]
    answer: str = Field(min_length=1, max_length=40000)
    citations: list[BoundQueryCitation] = Field(default_factory=list, max_length=100)
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")


def _normalize_page_path(identifier: str) -> str | None:
    value = identifier.strip().replace("\\", "/")
    if not value or value.startswith("/"):
        return None
    if len(value) >= 2 and value[0].isalpha() and value[1] == ":":
        return None
    while value.startswith("./"):
        value = value[2:]
    parts = value.split("/")
    if not value or any(part in {"", ".", ".."} for part in parts):
        return None
    return PurePosixPath(value).as_posix()


def _resolve_page(snapshot: dict, identifier: str) -> tuple[str | None, dict | None]:
    pages = snapshot["page_details"]
    page = pages.get(identifier)
    if page is not None:
        return identifier, page

    normalized = _normalize_page_path(identifier)
    if normalized is None:
        return None, None

    path_matches = []
    stem_matches = []
    basename_matches = []
    for page_id, candidate in pages.items():
        candidate_path = _normalize_page_path(str(candidate.get("path", "")))
        if candidate_path is None:
            continue
        if candidate_path == normalized:
            path_matches.append((page_id, candidate))
            continue
        candidate_path_obj = PurePosixPath(candidate_path)
        if candidate_path_obj.with_suffix("").as_posix() == normalized:
            stem_matches.append((page_id, candidate))
        if "/" not in normalized and (
            candidate_path_obj.name == normalized
            or candidate_path_obj.stem == normalized
        ):
            basename_matches.append((page_id, candidate))

    for matches in (path_matches, stem_matches, basename_matches):
        if matches:
            return matches[0] if len(matches) == 1 else (None, None)
    return None, None


def bind_answer(raw: dict, snapshot: dict) -> QueryResult:
    answer = HostAnswer.model_validate(raw)
    bound_citations = []
    bound_page_ids = set()
    for citation in answer.citations:
        page_id, page = _resolve_page(snapshot, citation.page_id)
        if page is None or page_id is None:
            raise ValueError("引用的页面不在固定 Wiki 快照，或页面路径存在歧义")
        if page_id in bound_page_ids:
            raise ValueError("引用不能重复")
        bound_page_ids.add(page_id)
        knowledge = page.get("knowledge") or {}
        claims_by_id = {
            item["claim_id"]: item for item in knowledge.get("claims", [])
            if isinstance(item, dict) and isinstance(item.get("claim_id"), str)
        }
        evidence_by_id = {
            item["evidence_id"]: item for item in knowledge.get("evidence", [])
            if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
        }
        sources_by_id = {
            item["source_id"]: item for item in knowledge.get("sources", [])
            if isinstance(item, dict) and isinstance(item.get("source_id"), str)
        }
        if any(claim_id not in claims_by_id for claim_id in citation.claim_ids):
            raise ValueError("引用的 Claim 不属于该页面的固定快照")
        if any(evidence_id not in evidence_by_id for evidence_id in citation.evidence_ids):
            raise ValueError("引用的 Evidence 不属于该页面的固定快照")

        linked_evidence: set[str] = set()
        for claim_id in citation.claim_ids:
            claim_evidence = {
                ref["evidence_id"]
                for ref in claims_by_id[claim_id].get("evidence_refs", [])
                if isinstance(ref, dict) and isinstance(ref.get("evidence_id"), str)
            }
            linked_evidence.update(claim_evidence)
            if claim_evidence and not claim_evidence.intersection(citation.evidence_ids):
                raise ValueError("引用的 Claim 缺少关联 Evidence")
        if citation.claim_ids and any(
            evidence_id not in linked_evidence for evidence_id in citation.evidence_ids
        ):
            raise ValueError("Evidence 与所引用 Claim 的关系不匹配")

        claims = []
        for claim_id in citation.claim_ids:
            item = claims_by_id[claim_id]
            claims.append(ClaimCitation(
                claim_id=claim_id,
                statement=item["statement"],
                scope_type=item["scope_type"],
                scope_id=item["scope_id"],
                status=item["status"],
                evidence_integrity=item.get("evidence_integrity", "incomplete"),
                evidence_refs=item.get("evidence_refs", []),
                reasoning=item.get("reasoning"),
                limitations=item.get("limitations"),
                assumptions=item.get("assumptions", []),
            ))
        evidence = []
        for evidence_id in citation.evidence_ids:
            item = evidence_by_id[evidence_id]
            # Explicit allowlist: never serialize locator or producer-private fields.
            evidence.append(EvidenceCitation(
                evidence_id=evidence_id,
                evidence_type=item["evidence_type"],
                status=item["status"],
                source_id=item["source_id"],
                source_name=item.get("source_name"),
                source_access_status=sources_by_id.get(item["source_id"], {}).get("access_status"),
                revision_id=item["revision_id"],
                revision_status=item.get("revision_status", "unknown"),
                excerpt=item.get("excerpt"),
                checked_at=item.get("checked_at"),
            ))
        bound_citations.append(BoundQueryCitation(
            page_id=page_id,
            claim_ids=citation.claim_ids,
            evidence_ids=citation.evidence_ids,
            claims=claims,
            evidence=evidence,
        ))
    return QueryResult(
        outcome=answer.outcome,
        answer=answer.answer,
        citations=bound_citations,
        snapshot_id=snapshot["snapshot_id"],
    )
