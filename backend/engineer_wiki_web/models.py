from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_KB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def validate_workspace_locator(value: str) -> str:
    value = value.strip()
    if not value or "\x00" in value or "\\" in value:
        raise ValueError("必须填写非空的工作区相对路径，并使用正斜杠")
    if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute() or PureWindowsPath(value).drive:
        raise ValueError("不允许使用绝对路径")
    parts = PurePosixPath(value).parts
    if not parts or any(part in {"..", ""} for part in parts):
        raise ValueError("路径不能包含 .. 或空路径段")
    if value == ".":
        raise ValueError("不能将授权工作区根目录本身作为仓库路径")
    return value


class WikiConfig(StrictModel):
    repository: str
    target_branch: str = Field(min_length=1)
    registry: str

    _repository_locator = field_validator("repository")(validate_workspace_locator)
    _registry_locator = field_validator("registry")(validate_workspace_locator)


class SkillConfig(StrictModel):
    repository: str
    commit_sha: str = Field(pattern=r"^[0-9a-fA-F]{40}$")

    _repository_locator = field_validator("repository")(validate_workspace_locator)


class SourceBinding(StrictModel):
    source_binding_id: str = Field(min_length=1, max_length=128)
    adapter: Literal["git"]
    repository: str
    revision_selector: str = Field(min_length=1, max_length=256)
    source_id: str | None = None
    access: Literal["read_only"] = "read_only"

    _repository_locator = field_validator("repository")(validate_workspace_locator)

    @field_validator("revision_selector")
    @classmethod
    def validate_revision_selector(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("Revision selector 不能包含控制字符")
        if value.startswith("-"):
            raise ValueError("Revision selector 不能以 - 开头")
        return value


class KnowledgeBase(StrictModel):
    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=120)
    wiki: WikiConfig
    skill: SkillConfig
    sources: list[SourceBinding] = Field(min_length=1)

    @field_validator("knowledge_base_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not _KB_ID_RE.fullmatch(value):
            raise ValueError("Knowledge Base ID 仅允许小写字母、数字和连字符")
        return value

    @model_validator(mode="after")
    def validate_unique_source_bindings(self) -> "KnowledgeBase":
        ids = [source.source_binding_id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("同一个 Knowledge Base 内 source_binding_id 不能重复")
        return self


class DirectoryKnowledgeBase(StrictModel):
    """A read-only Markdown directory, independent of knowledge production."""

    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=120)
    path: str

    _path_locator = field_validator("path")(validate_workspace_locator)


class KnowledgeBaseConfig(StrictModel):
    schema_version: Literal[1]
    knowledge_bases: list[DirectoryKnowledgeBase | KnowledgeBase]

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("schema_version 必须是整数 1")
        return value

    @model_validator(mode="after")
    def validate_unique_knowledge_bases(self) -> "KnowledgeBaseConfig":
        ids = [kb.knowledge_base_id for kb in self.knowledge_bases]
        if len(ids) != len(set(ids)):
            raise ValueError("knowledge_base_id 不能重复")
        return self
