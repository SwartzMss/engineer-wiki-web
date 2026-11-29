from pathlib import Path

from engineer_wiki_web.config import load_config
from engineer_wiki_web.settings import Settings


def _settings(root: Path, config_path: Path) -> Settings:
    return Settings(
        workspace_root=root,
        config_path=config_path,
        config_display_path="runtime/config/knowledge-bases.yaml",
    )


def test_missing_config_is_a_supported_state(tmp_path: Path):
    result = load_config(_settings(tmp_path, tmp_path / "missing.yaml"))

    assert result.status == "missing"
    assert result.config is None


def test_valid_yaml_is_loaded(tmp_path: Path):
    path = tmp_path / "knowledge-bases.yaml"
    path.write_text(
        "schema_version: 1\nknowledge_bases: []\n",
        encoding="utf-8",
    )

    result = load_config(_settings(tmp_path, path))

    assert result.status == "loaded"
    assert result.config is not None
    assert result.config.knowledge_bases == []


def test_invalid_yaml_is_reported(tmp_path: Path):
    path = tmp_path / "knowledge-bases.yaml"
    path.write_text("schema_version: [\n", encoding="utf-8")

    result = load_config(_settings(tmp_path, path))

    assert result.status == "invalid"
    assert result.config is None
    assert result.errors


def test_duplicate_yaml_keys_are_rejected(tmp_path: Path):
    path = tmp_path / "knowledge-bases.yaml"
    path.write_text("schema_version: 1\nschema_version: 1\nknowledge_bases: []\n", encoding="utf-8")

    result = load_config(_settings(tmp_path, path))

    assert result.status == "invalid"
    assert any("duplicate key" in error for error in result.errors)
