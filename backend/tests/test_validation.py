import subprocess
from pathlib import Path

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.validation import validate_knowledge_base


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _repo(path: Path) -> str:
    path.mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / "README.md").write_text("fixture\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


def _knowledge_base(skill_sha: str) -> KnowledgeBase:
    return KnowledgeBase.model_validate(
        {
            "knowledge_base_id": "demo",
            "display_name": "Demo 知识库",
            "wiki": {
                "repository": "knowledge/wiki",
                "target_branch": "refs/heads/main",
                "registry": "knowledge/records",
            },
            "skill": {"repository": "engineer-llm-wiki", "commit_sha": skill_sha},
            "sources": [
                {
                    "source_binding_id": "demo-source",
                    "adapter": "git",
                    "repository": "sources/demo",
                    "revision_selector": "refs/heads/main",
                    "source_id": None,
                    "access": "read_only",
                }
            ],
        }
    )


def test_knowledge_base_validation_checks_all_resources(tmp_path: Path):
    (tmp_path / "knowledge").mkdir()
    wiki_sha = _repo(tmp_path / "knowledge/wiki")
    skill_sha = _repo(tmp_path / "engineer-llm-wiki")
    _repo(tmp_path / "sources/demo")
    registry = tmp_path / "knowledge/records"
    registry.mkdir()
    (registry / "registry.yaml").write_text("registry_id: demo\n", encoding="utf-8")

    result = validate_knowledge_base(_knowledge_base(skill_sha), tmp_path)

    assert result.status == "ready"
    assert result.error_count == 0
    assert result.warning_count == 0
    assert result.checks[0].resolved_commit_sha == wiki_sha
    assert result.checks[2].access_mode == "read_only"


def test_uninitialized_registry_is_a_warning(tmp_path: Path):
    (tmp_path / "knowledge").mkdir()
    _repo(tmp_path / "knowledge/wiki")
    skill_sha = _repo(tmp_path / "engineer-llm-wiki")
    _repo(tmp_path / "sources/demo")
    (tmp_path / "knowledge/records").mkdir()

    result = validate_knowledge_base(_knowledge_base(skill_sha), tmp_path)

    assert result.status == "attention"
    assert result.error_count == 0
    assert result.warning_count == 1


def test_registry_symlink_escape_is_rejected(tmp_path: Path):
    (tmp_path / "knowledge").mkdir()
    _repo(tmp_path / "knowledge/wiki")
    skill_sha = _repo(tmp_path / "engineer-llm-wiki")
    _repo(tmp_path / "sources/demo")
    outside = tmp_path.parent / f"{tmp_path.name}-outside-registry"
    outside.mkdir()
    (outside / "registry.yaml").write_text("registry_id: outside\n", encoding="utf-8")
    (tmp_path / "knowledge/records").symlink_to(outside, target_is_directory=True)

    result = validate_knowledge_base(_knowledge_base(skill_sha), tmp_path)

    assert result.status == "attention"
    assert result.error_count == 1
    assert "超出授权工作区" in result.checks[-1].message
