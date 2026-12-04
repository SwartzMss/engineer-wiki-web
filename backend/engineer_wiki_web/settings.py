from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_RELATIVE_PATH = Path("config") / "knowledge-bases.yaml"


@dataclass(frozen=True)
class Settings:
    workspace_root: Path
    config_path: Path
    config_display_path: str

    @classmethod
    def from_env(cls) -> "Settings":
        root_value = os.environ.get("ENGINEER_WIKI_WORKSPACE_ROOT", ".")
        workspace_root = Path(root_value).expanduser().resolve()
        config_path = (PROJECT_ROOT / CONFIG_RELATIVE_PATH).resolve()

        return cls(
            workspace_root=workspace_root,
            config_path=config_path,
            config_display_path=CONFIG_RELATIVE_PATH.as_posix(),
        )
