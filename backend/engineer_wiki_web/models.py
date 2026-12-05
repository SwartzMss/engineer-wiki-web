from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
        raise ValueError("不能将授权工作区根目录本身作为知识库路径")
    return value

def validate_raw_source_locator(value: str) -> str:
    """Accept an explicit absolute Raw Source path or a workspace-relative path."""
    value = value.strip()
    if not value or "\\x00" in value:
        raise ValueError("Raw Source 必须填写非空路径")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute():
        parts = posix.parts if posix.is_absolute() else windows.parts
        if any(part == ".." for part in parts):
            raise ValueError("Raw Source 绝对路径不能包含 ..")
        if len(parts) <= 1:
            raise ValueError("不能将磁盘根目录或文件系统根目录作为 Raw Source")
        return value
    if windows.drive:
        raise ValueError("Raw Source 路径不能使用不完整的盘符路径")
    if "\\\\" in value:
        raise ValueError("Raw Source 相对路径必须使用正斜杠")
    parts = posix.parts
    if not parts or any(part in {"..", ""} for part in parts):
        raise ValueError("Raw Source 相对路径不能包含 .. 或空路径段")
    if value == ".":
        raise ValueError("不能将 workspace_root 本身作为 Raw Source")
    return value


class RawSource(StrictModel):
    """A user-authorized Raw Source, independent of the Wiki workspace boundary."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    adapter: Literal["git", "filesystem"]
    location: str
    ref: str | None = Field(default=None, min_length=1, max_length=256)

    _location_locator = field_validator("location")(validate_raw_source_locator)

    @model_validator(mode="after")
    def validate_ref(self) -> "RawSource":
        if self.adapter == "filesystem" and self.ref is not None:
            raise ValueError("filesystem Raw Source 不支持 ref")
        if self.ref is not None:
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,254}", self.ref)
                    or ".." in self.ref or "//" in self.ref or "@{" in self.ref
                    or self.ref.endswith(("/", ".")) or any(part.endswith(".lock") for part in self.ref.split("/"))):
                raise ValueError("Git Raw Source ref 格式无效")
        return self


class KnowledgeBase(StrictModel):
    """A read-only Markdown directory, independent of knowledge production."""

    knowledge_base_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=120)
    path: str
    raw_sources: list[RawSource] = Field(default_factory=list, max_length=20)

    _path_locator = field_validator("path")(validate_workspace_locator)

    @model_validator(mode="after")
    def validate_raw_source_ids(self) -> "KnowledgeBase":
        ids = [source.id for source in self.raw_sources]
        if len(ids) != len(set(ids)):
            raise ValueError("Raw Source id 不能重复")
        return self


class KnowledgeBaseConfig(StrictModel):
    schema_version: Literal[1]
    workspace_root: str = ".."
    knowledge_bases: list[KnowledgeBase]

    @field_validator("workspace_root")
    @classmethod
    def validate_workspace_root(cls, value: str) -> str:
        if not value or "\x00" in value:
            raise ValueError("workspace_root 必须是非空目录路径")
        return value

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
