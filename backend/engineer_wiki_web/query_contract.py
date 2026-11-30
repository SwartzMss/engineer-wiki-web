from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class QueryCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str = Field(min_length=1, max_length=256)
    evidence_id: str | None = Field(default=None, max_length=256)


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
        if len({(c.page_id, c.evidence_id) for c in self.citations}) != len(self.citations):
            raise ValueError("引用不能重复")
        return self


class QueryResult(HostAnswer):
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    wiki_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    skill_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")


def bind_answer(raw: dict, snapshot: dict, skill_commit: str) -> QueryResult:
    answer = HostAnswer.model_validate(raw)
    for citation in answer.citations:
        page = snapshot["page_details"].get(citation.page_id)
        if page is None:
            raise ValueError("引用的页面不在固定 Published Snapshot")
        if citation.evidence_id is not None and not any(
            item["evidence_id"] == citation.evidence_id for item in page["evidence"]
        ):
            raise ValueError("Evidence 不属于引用页面")
    return QueryResult(
        **answer.model_dump(), snapshot_id=snapshot["snapshot_id"],
        wiki_commit_sha=snapshot["wiki_commit_sha"], skill_commit_sha=skill_commit,
    )
