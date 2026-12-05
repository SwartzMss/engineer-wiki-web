from __future__ import annotations

import pytest

from engineer_wiki_web.skill_discovery import discover_skills


def _install(home, root, name="wiki-query", *, description="只在 Wiki 中查询"):
    directory = home / root / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n只读查询。\n",
        encoding="utf-8",
    )
    return directory / "SKILL.md"


def test_discovery_reports_missing_skills_without_claiming_agent_load(tmp_path):
    result = discover_skills(tmp_path)

    assert result["runtime"] == "trae-acp"
    assert result["agent_load_state"] == "unknown"
    assert [item["name"] for item in result["skills"]] == ["wiki-query", "wiki-deepquery"]
    assert all(item["status"] == "missing" for item in result["skills"])
    assert all(item["installed"] is False for item in result["skills"])


def test_discovery_accepts_valid_trae_cn_global_skill(tmp_path):
    _install(tmp_path, ".trae-cn/skills")

    result = discover_skills(tmp_path)
    query = result["skills"][0]

    assert query["status"] == "available"
    assert query["installed"] is True
    assert query["scopes"] == ["trae-cn-global"]
    assert len(query["fingerprint"]) == 64
    assert result["agent_load_state"] == "unknown"


def test_discovery_supports_trae_global_skill_directory(tmp_path):
    _install(tmp_path, ".trae/skills")

    query = discover_skills(tmp_path)["skills"][0]

    assert query["status"] == "available"
    assert query["scopes"] == ["trae-global"]


@pytest.mark.parametrize(
    "content",
    [
        "# missing frontmatter",
        "---\nname: other\ndescription: mismatch\n---\n\nbody",
        "---\nname: wiki-query\n---\n\nbody",
        "---\nname: wiki-query\ndescription: valid\n---\n",
    ],
)
def test_discovery_rejects_invalid_skill_frontmatter(tmp_path, content):
    directory = tmp_path / ".trae/skills/wiki-query"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(content, encoding="utf-8")

    query = discover_skills(tmp_path)["skills"][0]

    assert query["status"] == "invalid"
    assert query["installed"] is False
    assert query["message"]


def test_discovery_rejects_skill_that_disables_model_invocation(tmp_path):
    directory = tmp_path / ".trae-cn/skills/wiki-query"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        "---\\nname: wiki-query\\ndescription: 只在 Wiki 中查询\\ndisable-model-invocation: true\\n---\\n\\nbody",
        encoding="utf-8",
    )

    query = discover_skills(tmp_path)["skills"][0]

    assert query["status"] == "invalid"
    assert query["installed"] is False
    assert "禁止模型主动调用" in query["message"]


def test_discovery_reports_conflicting_global_copies(tmp_path):
    _install(tmp_path, ".trae-cn/skills", description="版本 A")
    _install(tmp_path, ".trae/skills", description="版本 B")

    query = discover_skills(tmp_path)["skills"][0]

    assert query["status"] == "conflict"
    assert query["installed"] is False
    assert query["fingerprint"] is None


def test_discovery_does_not_follow_symlinked_skill_directory(tmp_path):
    real = tmp_path / "outside/wiki-query"
    real.mkdir(parents=True)
    (real / "SKILL.md").write_text(
        "---\nname: wiki-query\ndescription: external\n---\n\nbody",
        encoding="utf-8",
    )
    root = tmp_path / ".trae/skills"
    root.mkdir(parents=True)
    try:
        (root / "wiki-query").symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("当前测试环境不允许创建目录符号链接")

    query = discover_skills(tmp_path)["skills"][0]

    assert query["status"] == "invalid"
    assert "符号链接" in query["message"]
