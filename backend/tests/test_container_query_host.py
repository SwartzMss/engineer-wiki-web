import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest
import yaml

from engineer_wiki_web.container_query_host import ContainerQueryHost
from engineer_wiki_web.query_worker import HostStopUnconfirmed, QueryCancelled, QueryWorker
from test_model_agent import agent
from test_query_worker import _setup, _enqueue
from test_reader import _commit


def fake_host():
    host = object.__new__(ContainerQueryHost)
    host.docker = "/usr/bin/docker"
    host.socket = Path("/var/run/docker.sock")
    host.image = "sha256:" + "a" * 64
    host.network_id = "b" * 64
    host.timeout = 30
    host.model_env = {"WIKI_MODEL_API_KEY": "test-secret"}
    return host


def test_container_args_do_not_mount_workspace_or_expand_secrets():
    args = fake_host()._create_args("test")
    assert "--mount" not in args and "--volume" not in args and "-v" not in args
    assert "--privileged" not in args and "--read-only" in args
    assert args[args.index("--user") + 1] == "65532:65532"
    assert args[args.index("--cap-drop") + 1] == "ALL"
    assert args[args.index("--network") + 1] == "b" * 64
    assert "no-new-privileges" in args
    assert "test-secret" not in args
    assert args[args.index("--env") + 1] == "WIKI_MODEL_API_KEY"


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_container_cancel_requires_confirmed_removal(monkeypatch, cleanup_fails):
    host = fake_host()
    operations = []

    def call(prefix, args, extra=None):
        operations.append(args[0])
        if args[0] == "rm" and cleanup_fails:
            raise RuntimeError("unavailable daemon")
        return subprocess.CompletedProcess(args, 0, stdout="c" * 64, stderr="")

    monkeypatch.setattr(host, "_call", call)

    def exchange(*args):
        raise QueryCancelled()

    monkeypatch.setattr("engineer_wiki_web.container_query_host.exchange_json", exchange)
    with pytest.raises(HostStopUnconfirmed if cleanup_fails else QueryCancelled):
        host.execute({}, lambda: None)
    assert operations == ["create", "rm"]


def test_unconfirmed_host_stop_does_not_commit_cancel(tmp_path):
    root, kb, store = _setup(tmp_path)
    run = _enqueue(store, kb, "uncertain")

    class UncertainHost:
        def execute(self, request, checkpoint):
            store.request_cancel(run["run_id"])
            raise HostStopUnconfirmed("unknown")

    with pytest.raises(HostStopUnconfirmed):
        QueryWorker(root, store, UncertainHost(), "test-worker").run_once()
    record = store.get_run(run["run_id"])
    assert record["execution_status"] == "cancel_requested"
    assert record["query_result"] is None


@pytest.mark.skipif(not os.environ.get("WIKI_TEST_DOCKER_IMAGE"), reason="Docker integration opt-in")
def test_real_container_and_http_query_roundtrip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from engineer_wiki_web.main import app

    image = os.environ["WIKI_TEST_DOCKER_IMAGE"]
    network = "wiki-test-" + uuid.uuid4().hex
    server = network + "-model"

    def docker(*args):
        return subprocess.check_output(["docker", *args], text=True, timeout=45).strip()

    # This server uses the actual Chat Completions wire shape, but makes no AI
    # inference. It is reachable only via the test bridge network.
    model_code = """
import json
from http.server import HTTPServer, BaseHTTPRequestHandler
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        assert self.headers['Authorization'] == 'Bearer test-only-key'
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert data['model'] == 'test-model'
        assert 'test-only-key' not in json.dumps(data)
        if any(m['role'] == 'tool' for m in data['messages']):
            assert any('knowledge.overview' in (m.get('content') or '') for m in data['messages'] if m['role'] == 'tool')
            msg = {'content': json.dumps({'outcome':'PASS','answer':'Container roundtrip','citations':[{'page_id':'knowledge.overview','evidence_id':'evidence-001'}]})}
            reason = 'stop'
        else:
            calls = [('read_skill',{'path':'docs/knowledge-profiles.md'}),('read_skill',{'path':'profiles/code.md'}),('read_page',{'page_id':'knowledge.overview'})]
            msg = {'content':None,'tool_calls':[{'id':str(i),'type':'function','function':{'name':n,'arguments':json.dumps(a)}} for i,(n,a) in enumerate(calls)]}
            reason = 'tool_calls'
        body = json.dumps({'choices':[{'finish_reason':reason,'message':msg}]}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
HTTPServer(('0.0.0.0', 8000), Handler).serve_forever()
"""
    docker("network", "create", "--internal", network)
    try:
        docker("run", "-d", "--name", server, "--network", network, "--network-alias", "model",
               "--entrypoint", "/usr/local/bin/python", image, "-c", model_code)
        for attempt in range(20):
            try:
                docker("exec", server, "/usr/local/bin/python", "-c",
                       "import socket; socket.create_connection(('127.0.0.1',8000),1).close()")
                break
            except subprocess.CalledProcessError:
                time.sleep(.25)
        else:
            pytest.fail("mock model did not start")

        root, kb, store = _setup(tmp_path)
        skill = root / kb.skill.repository
        for relative in agent.REQUIRED:
            target = skill / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# Pinned test reference", encoding="utf-8")
        sha = _commit(skill, "reference fixtures")
        kb = kb.model_copy(update={"skill": kb.skill.model_copy(update={"commit_sha": sha})})
        config = root / "runtime/config/knowledge-bases.yaml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(yaml.safe_dump({"schema_version": 1, "knowledge_bases": [kb.model_dump(mode="json")]}), encoding="utf-8")
        monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(root))
        monkeypatch.delenv("ENGINEER_WIKI_CONFIG", raising=False)
        monkeypatch.setenv("WIKI_MODEL_BASE_URL", "http://model:8000/v1")
        monkeypatch.setenv("WIKI_MODEL_NAME", "test-model")
        monkeypatch.setenv("WIKI_MODEL_API_KEY", "test-only-key")
        client = TestClient(app)
        created = client.post("/api/v1/runs", json={
            "contract_version": "1", "idempotency_key": "container-query",
            "knowledge_base_id": kb.knowledge_base_id, "operation": "query",
            "input": {"question": "介绍模块"},
        })
        assert created.status_code == 202, created.text
        run_id = created.json()["run_id"]
        host = ContainerQueryHost(image, network, "/var/run/docker.sock", timeout=45)
        original_call = host._call
        def check_created_container(prefix, args, extra=None):
            created = original_call(prefix, args, extra)
            if args[0] == "create":
                actual = json.loads(docker("inspect", created.stdout.strip()))[0]
                config = actual["HostConfig"]
                assert config["ReadonlyRootfs"] is True
                assert config["Privileged"] is False
                assert not config.get("Binds")
                assert all(mount["Type"] == "tmpfs" for mount in actual["Mounts"])
                assert actual["Config"]["User"] == "65532:65532"
                assert "ALL" in config["CapDrop"]
            return created
        monkeypatch.setattr(host, "_call", check_created_container)
        before = docker("ps", "-aq", "--filter", "label=engineer-wiki.component=query-adapter")
        result = QueryWorker(root, store, host, "container-test").run_once()
        assert result["execution_status"] == "completed", result
        loaded = client.get(f"/api/v1/runs/{run_id}").json()
        assert loaded["query_result"]["answer"] == "Container roundtrip"
        assert loaded["query_result"]["skill_commit_sha"] == sha
        assert loaded["query_result"]["citations"][0]["evidence_id"] == "evidence-001"
        assert docker("ps", "-aq", "--filter", "label=engineer-wiki.component=query-adapter") == before
    finally:
        subprocess.run(["docker", "rm", "-f", server], check=False, capture_output=True, timeout=30)
        docker("network", "rm", network)
