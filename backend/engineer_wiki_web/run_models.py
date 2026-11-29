from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_KB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_BINDING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_CHANGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class RunModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _validate_repo_relative_path(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 256 or "\x00" in value or "\\" in value:
        raise ValueError("Source 路径必须是非空的仓库相对路径")
    if any(ord(char) < 32 for char in value):
        raise ValueError("Source 路径不能包含控制字符")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute() or windows.drive:
        raise ValueError("Source 路径不能是绝对路径")
    raw_parts = value.rstrip("/").split("/")
    if not raw_parts or any(part in {"", ".", ".."} for part in raw_parts):
        raise ValueError("Source 路径不能包含空路径段、. 或 ..")
    return value


class SourceScope(RunModel):
    source_binding_id: str = Field(min_length=1, max_length=128)
    paths: list[str] = Field(min_length=1, max_length=64)

    @field_validator("source_binding_id")
    @classmethod
    def validate_source_binding_id(cls, value: str) -> str:
        if not _BINDING_ID_RE.fullmatch(value):
            raise ValueError("source_binding_id 格式无效")
        return value

    @field_validator("paths")
    @classmethod
    def validate_paths(cls, values: list[str]) -> list[str]:
        validated = [_validate_repo_relative_path(value) for value in values]
        if len(validated) != len(set(validated)):
            raise ValueError("同一 Source 范围内 paths 不能重复")
        return validated


class RunInput(RunModel):
    question: str | None = Field(default=None, min_length=1, max_length=4000)
    goal: str | None = Field(default=None, min_length=1, max_length=4000)
    source_binding_ids: list[str] | None = Field(default=None, min_length=1, max_length=32)
    source_scope: list[SourceScope] | None = Field(default=None, min_length=1, max_length=32)
    stop_after: Literal["candidate"] | None = None
    change_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("source_binding_ids")
    @classmethod
    def validate_source_binding_ids(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        if any(not _BINDING_ID_RE.fullmatch(value) for value in values):
            raise ValueError("source_binding_ids 中包含无效 ID")
        if len(values) != len(set(values)):
            raise ValueError("source_binding_ids 不能重复")
        return values

    @field_validator("change_id")
    @classmethod
    def validate_change_id(cls, value: str | None) -> str | None:
        if value is not None and not _CHANGE_ID_RE.fullmatch(value):
            raise ValueError("change_id 格式无效")
        return value

    @model_validator(mode="after")
    def validate_unique_scope_sources(self) -> "RunInput":
        if self.source_scope is not None:
            ids = [item.source_binding_id for item in self.source_scope]
            if len(ids) != len(set(ids)):
                raise ValueError("source_scope 中的 source_binding_id 不能重复")
        return self


class RunCreateRequest(RunModel):
    contract_version: Literal["1"]
    idempotency_key: str = Field(min_length=1, max_length=128)
    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    operation: Literal["init", "query", "ingest", "update", "lint"]
    input: RunInput = Field(default_factory=RunInput)

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str) -> str:
        if not _KEY_RE.fullmatch(value):
            raise ValueError("idempotency_key 仅允许字母、数字、点、下划线、冒号和连字符")
        return value

    @model_validator(mode="after")
    def validate_operation_input(self) -> "RunCreateRequest":
        allowed = {
            "init": {"source_binding_ids"},
            "query": {"question", "source_binding_ids"},
            "ingest": {"goal", "source_scope", "stop_after"},
            "update": {"goal", "source_scope", "stop_after"},
            "lint": {"change_id"},
        }
        required = {
            "init": set(),
            "query": {"question"},
            "ingest": {"goal", "source_scope"},
            "update": {"goal", "source_scope"},
            "lint": {"change_id"},
        }
        provided = {
            name
            for name in self.input.model_fields_set
            if getattr(self.input, name) is not None
        }
        unexpected = provided - allowed[self.operation]
        missing = required[self.operation] - provided
        if unexpected:
            raise ValueError(
                f"{self.operation} 不接受这些 input 字段：{', '.join(sorted(unexpected))}"
            )
        if missing:
            raise ValueError(
                f"{self.operation} 缺少必需 input 字段：{', '.join(sorted(missing))}"
            )
        return self
