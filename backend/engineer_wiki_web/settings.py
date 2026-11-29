from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    workspace_root: Path
    config_path: Path
    config_display_path: str

    @classmethod
    def from_env(cls) -> "Settings":
        root_value = os.environ.get("ENGINEER_WIKI_WORKSPACE_ROOT", ".")
        workspace_root = Path(root_value).expanduser().resolve()

        config_value = os.environ.get("ENGINEER_WIKI_CONFIG")
        if config_value:
            config_path = Path(config_value).expanduser()
            if not config_path.is_absolute():
                config_path = workspace_root / config_path
            config_path = config_path.resolve()
        else:
            config_path = (workspace_root / "runtime/config/knowledge-bases.yaml").resolve()

        try:
            display_path = config_path.relative_to(workspace_root).as_posix()
        except ValueError:
            display_path = f"<external-config>/{config_path.name}"

        return cls(
            workspace_root=workspace_root,
            config_path=config_path,
            config_display_path=display_path,
        )
