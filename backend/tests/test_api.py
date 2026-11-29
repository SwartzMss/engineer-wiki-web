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
