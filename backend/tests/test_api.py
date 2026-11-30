import pytest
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


def _prepare_run_api(tmp_path, monkeypatch):
    _write_search_config(tmp_path)
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
    return TestClient(app)


def _query_run_payload(idempotency_key="run-request-001"):
    return {
        "contract_version": "1",
        "idempotency_key": idempotency_key,
        "knowledge_base_id": "demo",
        "operation": "query",
        "input": {"question": "梳理启动主流程"},
    }


def test_create_query_persists_a_read_only_run(tmp_path, monkeypatch):
    client = _prepare_run_api(tmp_path, monkeypatch)
    response = client.post("/api/v1/runs", json=_query_run_payload())

    assert response.status_code == 202
    body = response.json()
    assert body["operation"] == "query"
    assert body["execution_status"] == "queued"
    assert body["stage"] == "awaiting_runner"
    assert body["runner_available"] is False
    assert "Query Worker" in body["message"]
    assert body["query_result"] is None
    assert "agent_host" not in body
    assert "review" not in body
    assert (tmp_path / "runtime/state/runs.sqlite3").is_file()

    loaded = client.get(f"/api/v1/runs/{body['run_id']}")
    assert loaded.status_code == 200
    assert loaded.json()["run_id"] == body["run_id"]
    assert loaded.json()["request"]["input"]["question"] == "梳理启动主流程"


def test_create_query_is_idempotent_and_detects_conflicting_payloads(tmp_path, monkeypatch):
    client = _prepare_run_api(tmp_path, monkeypatch)
    payload = _query_run_payload()
    first = client.post("/api/v1/runs", json=payload)
    repeated = client.post("/api/v1/runs", json=payload)
    changed = _query_run_payload()
    changed["input"]["question"] = "另一个问题"
    conflict = client.post("/api/v1/runs", json=changed)

    assert first.status_code == 202
    assert repeated.status_code == 202
    assert repeated.json()["created"] is False
    assert repeated.json()["run_id"] == first.json()["run_id"]
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize("operation", ["init", "ingest", "update", "lint"])
def test_web_rejects_knowledge_production_runs(tmp_path, monkeypatch, operation):
    client = _prepare_run_api(tmp_path, monkeypatch)
    payload = _query_run_payload()
    payload["operation"] = operation
    response = client.post("/api/v1/runs", json=payload)
    assert response.status_code == 422


def test_run_events_are_cursor_based_and_cancel_is_idempotent(tmp_path, monkeypatch):
    client = _prepare_run_api(tmp_path, monkeypatch)
    created = client.post("/api/v1/runs", json=_query_run_payload()).json()

    first_page = client.get(
        f"/api/v1/runs/{created['run_id']}/events",
        params={"cursor": 0, "limit": 1},
    )
    cancelled = client.post(f"/api/v1/runs/{created['run_id']}/cancel")
    repeated = client.post(f"/api/v1/runs/{created['run_id']}/cancel")
    second_page = client.get(
        f"/api/v1/runs/{created['run_id']}/events",
        params={"cursor": first_page.json()["next_cursor"], "limit": 1},
    )

    assert first_page.status_code == 200
    assert first_page.json()["events"][0]["cursor"] == 1
    assert cancelled.json()["execution_status"] == "cancelled"
    assert repeated.json()["execution_status"] == "cancelled"
    assert second_page.json()["events"][0]["cursor"] == 2


def test_run_endpoints_return_not_found_for_unknown_run(tmp_path, monkeypatch):
    client = _prepare_run_api(tmp_path, monkeypatch)
    response = client.get("/api/v1/runs/run_missing")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RUN_NOT_FOUND"


def test_query_creation_rejects_unbounded_or_unknown_input(tmp_path, monkeypatch):
    client = _prepare_run_api(tmp_path, monkeypatch)
    payload = _query_run_payload()
    payload["input"]["question"] = "x" * 4001
    assert client.post("/api/v1/runs", json=payload).status_code == 422

    payload = _query_run_payload()
    payload["input"]["goal"] = "修改知识"
    assert client.post("/api/v1/runs", json=payload).status_code == 422


def test_idempotent_retry_uses_original_run_after_kb_config_changes(tmp_path, monkeypatch):
    import yaml

    client = _prepare_run_api(tmp_path, monkeypatch)
    payload = _query_run_payload()
    first = client.post("/api/v1/runs", json=payload)
    config_path = tmp_path / "runtime/config/knowledge-bases.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["knowledge_bases"][0]["display_name"] = "Renamed Wiki"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

    repeated = client.post("/api/v1/runs", json=payload)
    assert first.status_code == 202
    assert repeated.status_code == 202
    assert repeated.json()["created"] is False
    assert repeated.json()["run_id"] == first.json()["run_id"]


def test_query_worker_heartbeat_controls_query_availability(tmp_path, monkeypatch):
    from engineer_wiki_web.run_store import RunStore

    client = _prepare_run_api(tmp_path, monkeypatch)
    store = RunStore.for_workspace(tmp_path)
    query = client.post("/api/v1/runs", json=_query_run_payload()).json()
    assert query["runner_available"] is False
    assert query["execution_status"] == "queued"
    assert query["query_result"] is None

    store.announce_query_worker("test-worker")
    assert client.get(f"/api/v1/runs/{query['run_id']}").json()["runner_available"] is True
    store.withdraw_query_worker("test-worker")
    assert client.get(f"/api/v1/runs/{query['run_id']}").json()["runner_available"] is False
