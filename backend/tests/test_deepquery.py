from __future__ import annotations

import pytest

from engineer_wiki_web.deepquery import deepquery_status, inspect_raw_sources
from engineer_wiki_web.models import KnowledgeBase


def _kb(*sources):
    return KnowledgeBase(
        knowledge_base_id="demo",
        display_name="Demo",
        path="knowledge/wiki",
        raw_sources=list(sources),
    )


def test_unconfigured_sources_do_not_make_deepquery_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "engineer_wiki_web.deepquery.discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )

    result = deepquery_status(_kb(), tmp_path)

    assert result["status"] == "unconfigured"
    assert result["ready"] is False
    assert result["raw_sources"] == []
    assert result["revision_state"] == "not_pinned"


def test_filesystem_source_is_available_only_when_explicitly_configured(tmp_path):
    (tmp_path / "design").mkdir()
    kb = _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"})

    result = inspect_raw_sources(kb, tmp_path)

    assert result == [{
        "id": "design-docs",
        "adapter": "filesystem",
        "location": "design",
        "ref": None,
        "status": "available",
        "message": "路径已授权且可读取；Revision 将在实际 DeepQuery 执行时固定",
    }]


def test_git_source_requires_repository_marker(tmp_path):
    (tmp_path / "product").mkdir()
    kb = _kb({"id": "product-code", "adapter": "git", "location": "product", "ref": "main"})

    result = inspect_raw_sources(kb, tmp_path)

    assert result[0]["status"] == "invalid"
    assert "Git 仓库标记无效" in result[0]["message"]


def test_git_source_accepts_git_directory_or_worktree_file(tmp_path):
    repository = tmp_path / "product"
    repository.mkdir()
    (repository / ".git").mkdir()
    kb = _kb({"id": "product-code", "adapter": "git", "location": "product"})

    result = inspect_raw_sources(kb, tmp_path)

    assert result[0]["status"] == "available"


def test_raw_source_symlink_is_rejected(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    try:
        (tmp_path / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("当前测试环境不允许创建目录符号链接")
    kb = _kb({"id": "linked-docs", "adapter": "filesystem", "location": "linked"})
    result = inspect_raw_sources(kb, tmp_path)

    assert result[0]["status"] == "invalid"
    assert "符号链接" in result[0]["message"]


def test_deepquery_requires_both_skill_and_authorized_source(tmp_path, monkeypatch):
    (tmp_path / "design").mkdir()
    monkeypatch.setattr(
        "engineer_wiki_web.deepquery.discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "missing"}]},
    )

    result = deepquery_status(
        _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"}),
        tmp_path,
    )

    assert result["status"] == "skill_missing"
    assert result["ready"] is False


def test_deepquery_fails_closed_when_any_configured_source_is_invalid(tmp_path, monkeypatch):
    (tmp_path / "design").mkdir()
    monkeypatch.setattr(
        "engineer_wiki_web.deepquery.discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )

    result = deepquery_status(
        _kb(
            {"id": "design-docs", "adapter": "filesystem", "location": "design"},
            {"id": "missing-code", "adapter": "filesystem", "location": "missing"},
        ),
        tmp_path,
    )

    assert result["status"] == "invalid"
    assert result["ready"] is False


def test_deepquery_ready_does_not_claim_revision_or_agent_load(tmp_path, monkeypatch):
    (tmp_path / "design").mkdir()
    monkeypatch.setattr(
        "engineer_wiki_web.deepquery.discover_skills",
        lambda: {"skills": [{"name": "wiki-deepquery", "status": "available"}]},
    )

    result = deepquery_status(
        _kb({"id": "design-docs", "adapter": "filesystem", "location": "design"}),
        tmp_path,
    )

    assert result["status"] == "ready"
    assert result["ready"] is True
    assert result["revision_state"] == "not_pinned"
    assert "不会读取来源内容" in result["note"]



def test_absolute_raw_source_outside_workspace_is_available(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = tmp_path / "external-project"
    external.mkdir()
    kb = _kb({"id": "external-docs", "adapter": "filesystem", "location": str(external)})

    result = inspect_raw_sources(kb, workspace)

    assert result[0]["status"] == "available"
