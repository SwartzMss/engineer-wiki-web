import hashlib
import sqlite3

from fastapi.testclient import TestClient

from engineer_wiki_web.main import app
from engineer_wiki_web.run_store import RunStore
from test_api import _prepare_run_api, _query_run_payload


def _other():
    client = TestClient(app, base_url="https://testserver")
    assert client.get("/api/v1/session").status_code == 200
    return client


def test_identity_and_query_isolation(tmp_path, monkeypatch):
    a = _prepare_run_api(tmp_path, monkeypatch)
    b = _other()
    base = "/api/v1/knowledge-bases/demo"
    token_a = a.cookies.get("__Host-ewid")
    assert token_a and token_a != b.cookies.get("__Host-ewid")
    response = a.get("/api/v1/session")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert a.cookies.get("__Host-ewid") == token_a
    payload = _query_run_payload(a, "same-key")
    run = a.post("/api/v1/runs", json=payload).json()
    rid = run["run_id"]
    cid = payload["input"]["chat_id"]
    assert a.get(base + "/chats").json()["chats"][0]["chat_id"] == cid
    assert b.get(base + "/chats").json()["chats"] == []
    assert b.get("/api/v1/chats/" + cid).status_code == 404
    assert b.get("/api/v1/runs/" + rid).status_code == 404
    assert b.get("/api/v1/runs/" + rid + "/events").status_code == 404
    assert b.get("/api/v1/runs/" + rid + "/evidence/" + "a" * 64).status_code == 404
    assert b.post("/api/v1/runs/" + rid + "/cancel").status_code == 404
    assert b.post("/api/v1/runs", json=payload).status_code == 404
    other = b.post("/api/v1/runs", json=_query_run_payload(b, "same-key"))
    assert other.status_code == 202 and other.json()["run_id"] != rid
    assert a.post("/api/v1/runs", json=payload).json()["run_id"] == rid
    assert a.get("/api/v1/runs/" + rid).json()["execution_status"] == "queued"
    assert a.get("/api/v1/runs/" + rid).headers["cache-control"] == "no-store"
    assert a.post("/api/v1/runs/" + rid + "/cancel", headers={"Origin": "https://evil.example"}).status_code == 403
    assert a.post("/api/v1/runs/" + rid + "/cancel").status_code == 200
    # No raw credential in SQLite.
    db = RunStore.for_workspace(tmp_path).database_path
    with sqlite3.connect(db) as conn:
        hashes = {row[0] for row in conn.execute("SELECT token_hash FROM browser_identities")}
    assert token_a not in hashes
    assert hashlib.sha256(token_a.encode()).hexdigest() in hashes
    c = TestClient(app, base_url="https://testserver")
    assert c.get(base + "/chats").status_code == 401
    c.cookies.set("__Host-ewid", "x" * 43)
    assert c.get(base + "/chats").status_code == 401
    assert c.get("/api/v1/session").status_code == 200
    assert c.get(base + "/chats").json()["chats"] == []


def test_deepquery_owner_chain_and_legacy_invisibility(tmp_path, monkeypatch):
    from engineer_wiki_web.run_models import DeepQueryRunCreateRequest
    from engineer_wiki_web.run_store import RunNotFound
    import pytest

    a = _prepare_run_api(tmp_path, monkeypatch)
    b = _other()
    base = "/api/v1/knowledge-bases/demo"
    store = RunStore.for_workspace(tmp_path)
    oa = store.browser_owner(a.cookies.get("__Host-ewid"))
    ob = store.browser_owner(b.cookies.get("__Host-ewid"))
    assert oa and ob and oa != ob
    snap = a.get(base + "/snapshot").json()["snapshot_id"]
    store.create_chat("demo", snap)
    assert a.get(base + "/chats").json()["chats"] == []
    def req(key, parent=None):
        return DeepQueryRunCreateRequest.model_validate({
            "contract_version": "1", "idempotency_key": key,
            "knowledge_base_id": "demo", "operation": "deepquery",
            "input": {"question": "private investigation", "snapshot_id": snap,
                      **({"parent_run_id": parent} if parent else {})},
        })
    run, _ = store.create_deepquery_run(req("same"), {}, owner_id=oa)
    rid = run["run_id"]
    store.create_deepquery_run(req("same"), {}, owner_id=ob)
    store.create_deepquery_run(req("legacy"), {})
    assert len(a.get(base + "/deepquery-sessions").json()["sessions"]) == 1
    assert len(b.get(base + "/deepquery-sessions").json()["sessions"]) == 1
    assert b.get(base + "/deepquery-sessions/" + rid).status_code == 404
    assert b.get("/api/v1/runs/" + rid + "/events").status_code == 404
    assert a.get(base + "/deepquery-sessions/" + rid).status_code == 200
    with pytest.raises(RunNotFound):
        store.create_deepquery_run(req("cross", rid), {}, owner_id=ob)


def test_browser_token_expiry(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    token = store.open_browser_identity(None)
    owner = store.browser_owner(token)
    assert owner
    with sqlite3.connect(store.database_path) as conn:
        conn.execute("UPDATE browser_identities SET expires_at='2000-01-01T00:00:00.000Z' WHERE owner_id=?", (owner,))
    assert store.browser_owner(token) is None
    replacement = store.open_browser_identity(token)
    assert replacement != token and store.browser_owner(replacement) != owner
