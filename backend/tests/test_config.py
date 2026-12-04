from pathlib import Path

from engineer_wiki_web.config import load_config
from engineer_wiki_web.settings import Settings


def _settings(root: Path, config_path: Path) -> Settings:
    return Settings(
        workspace_root=root,
        config_path=config_path,
        config_display_path="config.yaml",
    )


def test_missing_config_is_a_supported_state(tmp_path: Path):
    result = load_config(_settings(tmp_path, tmp_path / "missing.yaml"))

    assert result.status == "missing"
    assert result.config is None


def test_valid_yaml_is_loaded(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "schema_version: 1\nworkspace_root: .\nknowledge_bases: []\n",
        encoding="utf-8",
    )

    result = load_config(_settings(tmp_path, path))

    assert result.status == "loaded"
    assert result.config is not None
    assert result.config.knowledge_bases == []


def test_invalid_yaml_is_reported(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("schema_version: [\n", encoding="utf-8")

    result = load_config(_settings(tmp_path, path))

    assert result.status == "invalid"
    assert result.config is None
    assert result.errors


def test_duplicate_yaml_keys_are_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("schema_version: 1\nschema_version: 1\nknowledge_bases: []\n", encoding="utf-8")

    result = load_config(_settings(tmp_path, path))

    assert result.status == "invalid"
    assert any("duplicate key" in error for error in result.errors)



def test_settings_read_workspace_root_from_project_config(tmp_path: Path, monkeypatch):
    import engineer_wiki_web.settings as settings_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tmp_path / "config.yaml").write_text(
        "schema_version: 1\nworkspace_root: workspace\nknowledge_bases: []\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_module, "PROJECT_ROOT", tmp_path)

    settings = Settings.from_project()

    assert settings.workspace_root == workspace.resolve()
    assert settings.config_path == tmp_path / "config.yaml"
    assert settings.config_display_path == "config.yaml"


def test_settings_do_not_accept_duplicate_workspace_root(tmp_path: Path, monkeypatch):
    import engineer_wiki_web.settings as settings_module

    (tmp_path / "config.yaml").write_text(
        "schema_version: 1\nworkspace_root: first\nworkspace_root: second\nknowledge_bases: []\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_module, "PROJECT_ROOT", tmp_path)

    settings = Settings.from_project()

    assert settings.workspace_root == tmp_path.parent.resolve()


def test_config_rejects_workspace_root_changed_after_settings_load(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "schema_version: 1\\nworkspace_root: other\\nknowledge_bases: []\\n",
        encoding="utf-8",
    )

    result = load_config(_settings(tmp_path, path))

    assert result.status == "invalid"
    assert result.config is None
    assert any("workspace_root" in error for error in result.errors)
