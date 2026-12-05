from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class RunModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RunInput(RunModel):
    question: str = Field(min_length=1, max_length=4000)
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    chat_id: str = Field(pattern=r"^chat_[0-9a-f]{32}$")


class ChatCreateRequest(RunModel):
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class DeepQueryRunInput(RunModel):
    question: str = Field(min_length=1, max_length=4000)
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_run_id: str | None = Field(default=None, pattern=r"^run_[0-9a-f]{32}$")


class DeepQueryRunCreateRequest(RunModel):
    """A standalone, separately authorized Raw Source investigation."""

    contract_version: Literal["1"]
    idempotency_key: str = Field(min_length=1, max_length=128)
    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    operation: Literal["deepquery"]
    input: DeepQueryRunInput

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str) -> str:
        if not _KEY_RE.fullmatch(value):
            raise ValueError("idempotency_key 仅允许字母、数字、点、下划线、冒号和连字符")
        return value


class RunCreateRequest(RunModel):
    """The Web creates read-only Wiki Q&A runs only."""

    contract_version: Literal["1"]
    idempotency_key: str = Field(min_length=1, max_length=128)
    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    operation: Literal["query"]
    input: RunInput

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str) -> str:
        if not _KEY_RE.fullmatch(value):
            raise ValueError("idempotency_key 仅允许字母、数字、点、下划线、冒号和连字符")
        return value
