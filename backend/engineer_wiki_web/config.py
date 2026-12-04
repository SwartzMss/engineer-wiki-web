from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from .models import KnowledgeBaseConfig
from .settings import Settings


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as error:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark,
                    "found an unhashable key", key_node.start_mark,
                ) from error
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark,
                    f"duplicate key {key!r}", key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


@dataclass(frozen=True)
class ConfigLoadResult:
    status: Literal["loaded", "missing", "invalid"]
    config: KnowledgeBaseConfig | None
    errors: list[str]


def _format_validation_error(error: ValidationError) -> list[str]:
    messages: list[str] = []
    for item in error.errors(include_url=False):
        location = ".".join(str(part) for part in item.get("loc", ())) or "配置"
        messages.append(f"{location}: {item.get('msg', '配置无效')}")
    return messages


def load_config(settings: Settings) -> ConfigLoadResult:
    path: Path = settings.config_path
    if not path.exists():
        return ConfigLoadResult(
            status="missing",
            config=None,
            errors=[f"配置文件不存在：{settings.config_display_path}"],
        )
    if not path.is_file():
        return ConfigLoadResult(
            status="invalid",
            config=None,
            errors=[f"配置路径不是普通文件：{settings.config_display_path}"],
        )

    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        return ConfigLoadResult(
            status="invalid",
            config=None,
            errors=[f"无法读取 YAML 配置：{type(error).__name__}: {error}"],
        )

    try:
        config = KnowledgeBaseConfig.model_validate(raw)
    except ValidationError as error:
        return ConfigLoadResult(
            status="invalid",
            config=None,
            errors=_format_validation_error(error),
        )
    except (TypeError, ValueError) as error:
        return ConfigLoadResult(status="invalid", config=None, errors=[str(error)])

    try:
        configured_root = Path(config.workspace_root).expanduser()
        if not configured_root.is_absolute():
            configured_root = path.parent / configured_root
        configured_root = configured_root.resolve()
        if configured_root != settings.workspace_root.resolve():
            return ConfigLoadResult(
                status="invalid",
                config=None,
                errors=["workspace_root 与当前运行配置不一致，请重新加载配置。"],
            )
    except (OSError, RuntimeError, ValueError) as error:
        return ConfigLoadResult(
            status="invalid",
            config=None,
            errors=[f"workspace_root 无法解析：{error}"],
        )

    return ConfigLoadResult(status="loaded", config=config, errors=[])
