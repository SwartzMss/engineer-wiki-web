from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_RELATIVE_PATH = Path("config.yaml")
DEFAULT_WORKSPACE_ROOT = Path("..")


@dataclass(frozen=True)
class Settings:
    workspace_root: Path
    config_path: Path
    config_display_path: str

    @classmethod
    def from_project(cls) -> "Settings":
        config_path = PROJECT_ROOT / CONFIG_RELATIVE_PATH
        workspace_root = (PROJECT_ROOT / DEFAULT_WORKSPACE_ROOT).resolve()

        # The project-root YAML is the only user-facing application config.
        # On a missing/invalid file, load_config reports the actual error;
        # this fallback keeps API diagnostics available.
        try:
            from .config import _UniqueKeyLoader

            raw = yaml.load(config_path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
            value = raw.get("workspace_root", "..") if isinstance(raw, dict) else ".."
            if isinstance(value, str) and value.strip():
                configured_root = Path(value).expanduser()
                if not configured_root.is_absolute():
                    configured_root = PROJECT_ROOT / configured_root
                workspace_root = configured_root.resolve()
        except (OSError, RuntimeError, UnicodeError, yaml.YAMLError, ValueError):
            pass

        return cls(
            workspace_root=workspace_root,
            config_path=config_path,
            config_display_path=CONFIG_RELATIVE_PATH.as_posix(),
        )
