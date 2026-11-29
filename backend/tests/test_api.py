from fastapi.testclient import TestClient

from engineer_wiki_web.main import app


def test_health_endpoint():
    client = TestClient(app)
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_missing_config_does_not_crash(tmp_path, monkeypatch):
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    client = TestClient(app)

    response = client.get("/api/v1/knowledge-bases")
    body = response.json()

    assert response.status_code == 200
    assert body["config_status"] == "missing"
    assert body["knowledge_bases"] == []
    assert "runtime/config/knowledge-bases.yaml" in body["config_file"]


def test_invalid_config_is_reported_without_crashing(tmp_path, monkeypatch):
    config_path = tmp_path / "runtime/config/knowledge-bases.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("schema_version: 99\nknowledge_bases: []\n", encoding="utf-8")
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    client = TestClient(app)

    response = client.get("/api/v1/knowledge-bases")
    body = response.json()

    assert response.status_code == 200
    assert body["config_status"] == "invalid"
    assert body["knowledge_bases"] == []
    assert body["errors"]


def _write_search_config(tmp_path):
    import yaml

    config_path = tmp_path / "runtime/config/knowledge-bases.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "knowledge_bases": [
                    {
                        "knowledge_base_id": "demo",
                        "display_name": "Demo Wiki",
                        "wiki": {
                            "repository": "knowledge/wiki",
                            "target_branch": "main",
                            "registry": "knowledge/records",
                        },
                        "skill": {
                            "repository": "skills/engineer-llm-wiki",
                            "commit_sha": "a" * 40,
                        },
                        "sources": [
                            {
                                "source_binding_id": "demo-source",
                                "adapter": "git",
                                "repository": "sources/demo",
                                "revision_selector": "refs/heads/main",
                                "source_id": "source-demo",
                                "access": "read_only",
                            }
                        ],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def test_search_endpoint_returns_results_from_reader_snapshot(tmp_path, monkeypatch):
    import engineer_wiki_web.main as main_module

    _write_search_config(tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    monkeypatch.setattr(
        main_module,
        "load_published_snapshot_data",
        lambda knowledge_base, workspace_root: {
            "knowledge_base_id": "demo",
            "wiki_repository_id": "wiki",
            "snapshot_id": "snapshot-current",
            "wiki_commit_sha": "b" * 40,
            "page_details": {
                "runtime.startup": {
                    "page_id": "runtime.startup",
                    "title": "系统启动时序",
                    "page_type": "process",
                    "path": "wiki/processes/startup.md",
                    "content_status": "accepted",
                    "change_id": "change-001",
                    "markdown": "The startup sequence begins here.",
                    "claims": [],
                    "evidence": [],
                    "source_revisions": [
                        {"source_id": "source-demo", "revision_id": "c" * 40}
                    ],
                }
            },
        },
    )

    response = TestClient(app).get(
        "/api/v1/knowledge-bases/demo/search",
        params={"q": "startup", "source_id": "source-demo"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_id"] == "snapshot-current"
    assert body["total"] == 1
    assert body["results"][0]["page_id"] == "runtime.startup"
    assert body["results"][0]["source_ids"] == ["source-demo"]
    assert body["results"][0]["matched_fields"] == ["body"]


def test_search_endpoint_rejects_a_changed_snapshot(tmp_path, monkeypatch):
    import engineer_wiki_web.main as main_module

    _write_search_config(tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    monkeypatch.setattr(
        main_module,
        "load_published_snapshot_data",
        lambda knowledge_base, workspace_root: {
            "knowledge_base_id": "demo",
            "wiki_repository_id": "wiki",
            "snapshot_id": "snapshot-current",
            "wiki_commit_sha": "b" * 40,
            "page_details": {},
        },
    )

    response = TestClient(app).get(
        "/api/v1/knowledge-bases/demo/search",
        params={"q": "startup", "snapshot_id": "snapshot-old"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "snapshot_changed"


def test_search_endpoint_rejects_blank_queries(tmp_path, monkeypatch):
    import engineer_wiki_web.main as main_module

    _write_search_config(tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    monkeypatch.setattr(
        main_module,
        "load_published_snapshot_data",
        lambda knowledge_base, workspace_root: {
            "knowledge_base_id": "demo",
            "wiki_repository_id": "wiki",
            "snapshot_id": "snapshot-current",
            "wiki_commit_sha": "b" * 40,
            "page_details": {},
        },
    )

    response = TestClient(app).get(
        "/api/v1/knowledge-bases/demo/search",
        params={"q": "   "},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_query"



def _graph_snapshot():
    return {
        "knowledge_base_id": "demo",
        "wiki_repository_id": "wiki",
        "snapshot_id": "snapshot-current",
        "wiki_commit_sha": "b" * 40,
        "page_details": {
            "runtime.startup": {
                "page_id": "runtime.startup",
                "title": "系统启动时序",
                "page_type": "process",
                "path": "wiki/processes/startup.md",
                "content_status": "accepted",
                "change_id": "change-001",
                "markdown": "[电源管理](../power/power.md#startup)",
            },
            "runtime.power": {
                "page_id": "runtime.power",
                "title": "电源管理",
                "page_type": "module",
                "path": "wiki/power/power.md",
                "content_status": "accepted",
                "change_id": "change-001",
                "markdown": "[启动流程](../processes/startup.md)",
            },
        },
    }


def _prepare_graph_endpoint(tmp_path, monkeypatch):
    import engineer_wiki_web.main as main_module

    _write_search_config(tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    monkeypatch.setattr(
        main_module,
        "load_published_snapshot_data",
        lambda knowledge_base, workspace_root: _graph_snapshot(),
    )


def test_graph_endpoint_returns_reader_snapshot_relationships(tmp_path, monkeypatch):
    _prepare_graph_endpoint(tmp_path, monkeypatch)

    response = TestClient(app).get(
        "/api/v1/knowledge-bases/demo/graph",
        params={
            "page_id": "runtime.startup",
            "direction": "outgoing",
            "depth": 1,
            "snapshot_id": "snapshot-current",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_id"] == "snapshot-current"
    assert body["wiki_commit_sha"] == "b" * 40
    assert [node["page_id"] for node in body["nodes"]] == [
        "runtime.power",
        "runtime.startup",
    ]
    assert body["edges"] == [
        {
            "source_page_id": "runtime.startup",
            "target_page_id": "runtime.power",
            "link_text": "电源管理",
            "target_path": "../power/power.md",
            "anchor": "startup",
        }
    ]
    assert body["truncated"] is False


def test_graph_endpoint_rejects_a_changed_snapshot(tmp_path, monkeypatch):
    _prepare_graph_endpoint(tmp_path, monkeypatch)

    response = TestClient(app).get(
        "/api/v1/knowledge-bases/demo/graph",
        params={"snapshot_id": "snapshot-old"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "snapshot_changed"


def test_graph_endpoint_validates_direction_depth_and_page_id(tmp_path, monkeypatch):
    _prepare_graph_endpoint(tmp_path, monkeypatch)
    client = TestClient(app)

    invalid_direction = client.get(
        "/api/v1/knowledge-bases/demo/graph",
        params={"direction": "sideways"},
    )
    invalid_depth = client.get(
        "/api/v1/knowledge-bases/demo/graph",
        params={"depth": 3},
    )
    missing_page = client.get(
        "/api/v1/knowledge-bases/demo/graph",
        params={"page_id": "not-visible"},
    )
    invalid_page_id = client.get(
        "/api/v1/knowledge-bases/demo/graph",
        params={"page_id": "../startup"},
    )

    assert invalid_direction.status_code == 422
    assert invalid_depth.status_code == 422
    assert missing_page.status_code == 404
    assert missing_page.json()["detail"]["code"] == "page_not_found"
    assert invalid_page_id.status_code == 422


def test_graph_endpoint_returns_404_for_unknown_knowledge_base(tmp_path, monkeypatch):
    _prepare_graph_endpoint(tmp_path, monkeypatch)

    response = TestClient(app).get("/api/v1/knowledge-bases/missing/graph")

    assert response.status_code == 404
