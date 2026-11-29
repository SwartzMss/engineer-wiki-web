import os
import stat
import subprocess
from pathlib import Path

import pytest

from engineer_wiki_web.models import KnowledgeBase
from engineer_wiki_web.workspace import WorkspaceError, WorkspaceManager


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _make_repo(path: Path, filename: str = "README.md") -> str:
    path.mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Workspace Test")
    _git(path, "config", "user.email", "workspace-test@example.invalid")
    (path / filename).write_text("initial\n", encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-m", "initial")
    return _git(path, "rev-parse", "HEAD")


def _knowledge_base(root: Path) -> tuple[KnowledgeBase, dict[str, str]]:
    skill = _make_repo(root / "skills" / "wiki-skills")
    source = _make_repo(root / "sources" / "demo-source", "source.txt")
    wiki = _make_repo(root / "knowledge" / "wiki")
    registry = _make_repo(root / "knowledge" / "records")
    config = KnowledgeBase.model_validate(
        {
            "knowledge_base_id": "demo",
            "display_name": "Demo",
            "wiki": {
                "repository": "knowledge/wiki",
                "target_branch": "main",
                "registry": "knowledge/records",
            },
            "skill": {
                "repository": "skills/wiki-skills",
                "commit_sha": skill,
            },
            "sources": [
                {
                    "source_binding_id": "demo-source",
                    "adapter": "git",
                    "repository": "sources/demo-source",
                    "revision_selector": "refs/heads/main",
                    "source_id": "demo",
                    "access": "read_only",
                }
            ],
        }
    )
    return config, {
        "demo-source": source,
        "wiki": wiki,
        "registry": registry,
    }


def test_prepare_creates_pinned_isolated_worktrees_and_cleanup(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    run_id = "run_" + "a" * 32

    prepared = manager.prepare(
        run_id=run_id,
        knowledge_base=kb,
        operation="ingest",
        source_revisions={"demo-source": commits["demo-source"]},
        wiki_base_commit=commits["wiki"],
        registry_base_commit=commits["registry"],
    )

    roles = {item.role: item for item in prepared.repositories}
    assert roles["skill"].commit_sha == kb.skill.commit_sha
    assert roles["source:demo-source"].commit_sha == commits["demo-source"]
    assert roles["wiki"].commit_sha == commits["wiki"]
    assert roles["wiki"].access == "candidate"
    assert roles["registry"].access == "candidate"
    assert (prepared.manifest_path).is_file()
    assert _git(tmp_path / "knowledge/wiki", "status", "--porcelain") == ""

    manager.cleanup(run_id)

    assert not prepared.root.exists()
    assert _git(tmp_path / "knowledge/wiki", "worktree", "list", "--porcelain").count("worktree ") == 1


def test_source_and_skill_worktrees_are_marked_read_only_on_posix(tmp_path: Path):
    if os.name != "posix":
        pytest.skip("POSIX permission assertion")
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    prepared = manager.prepare(
        run_id="run_" + "b" * 32,
        knowledge_base=kb,
        operation="ingest",
        source_revisions={"demo-source": commits["demo-source"]},
        wiki_base_commit=commits["wiki"],
        registry_base_commit=commits["registry"],
    )

    roles = {item.role: item for item in prepared.repositories}
    assert stat.S_IMODE(roles["skill"].path.stat().st_mode) == 0o555
    assert stat.S_IMODE(roles["source:demo-source"].path.stat().st_mode) == 0o555
    manager.cleanup(prepared.run_id)


def test_prepare_rejects_unpinned_or_unknown_source_revisions(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)

    with pytest.raises(WorkspaceError, match="Source Revision"):
        manager.prepare(
            run_id="run_" + "c" * 32,
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"unknown-source": commits["demo-source"]},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )

    with pytest.raises(WorkspaceError, match="完整 40 位 SHA"):
        manager.prepare(
            run_id="run_" + "d" * 32,
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"demo-source": "main"},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )


def test_prepare_rejects_invalid_run_id_and_unsupported_operation(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)

    with pytest.raises(WorkspaceError, match="run_id"):
        manager.prepare(
            run_id="../escape",
            knowledge_base=kb,
            operation="ingest",
            source_revisions={"demo-source": commits["demo-source"]},
            wiki_base_commit=commits["wiki"],
            registry_base_commit=commits["registry"],
        )

    with pytest.raises(WorkspaceError, match="不支持"):
        manager.prepare(
            run_id="run_" + "e" * 32,
            knowledge_base=kb,
            operation="lint",
            source_revisions={},
            wiki_base_commit=commits["wiki"],
        )


def test_cleanup_refuses_symlinked_workspace_root(tmp_path: Path):
    kb, commits = _knowledge_base(tmp_path)
    manager = WorkspaceManager(tmp_path)
    prepared = manager.prepare(
        run_id="run_" + "f" * 32,
        knowledge_base=kb,
        operation="query",
        source_revisions={},
        wiki_base_commit=commits["wiki"],
    )
    (prepared.root / "tampered").symlink_to(tmp_path.parent, target_is_directory=True)

    with pytest.raises(WorkspaceError, match="符号链接"):
        manager.cleanup(prepared.run_id)


def test_manager_rejects_runtime_symlink_escape(tmp_path: Path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (workspace / "runtime").symlink_to(outside, target_is_directory=True)

    with pytest.raises(WorkspaceError, match="runtime"):
        WorkspaceManager(workspace)

    assert list(outside.iterdir()) == []
