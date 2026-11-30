import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_ADAPTER = Path(__file__).resolve().parents[2] / "runtime-adapter/model_agent.py"
_spec = importlib.util.spec_from_file_location("wiki_model_agent", _ADAPTER)
agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent)


def make_request():
    return {
        "contract_version": "1", "operation": "query", "mode": "wiki_only",
        "question": "介绍模块",
        "skill_instructions": {path: "# Fixed reference" for path in agent.REQUIRED | {agent.ROOT, agent.QUERY}},
        "pages": [{"page_id": "visible", "title": "模块", "content_status": "accepted",
                   "markdown": "模块说明", "evidence": [{"evidence_id": "ev-1"}]}],
    }


def calls(*specs):
    return {"content": None, "tool_calls": [
        {"id": f"call-{idx}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}
        for idx, (name, args) in enumerate(specs)
    ]}


def answer(page="visible"):
    return {"content": json.dumps({"outcome": "PASS", "answer": "模块说明",
                                   "citations": [{"page_id": page, "evidence_id": "ev-1"}]})}


class Client:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.messages = []

    def complete(self, messages, tools):
        self.messages.append(json.loads(json.dumps(messages)))
        assert {tool["function"]["name"] for tool in tools} == {
            "list_pages", "read_page", "list_skill_files", "read_skill"
        }
        return next(self.replies)


def test_model_agent_reads_only_exact_visible_pages_and_pinned_skill():
    client = Client(calls(
        ("read_skill", {"path": "docs/knowledge-profiles.md"}),
        ("read_skill", {"path": "profiles/code.md"}),
        ("read_page", {"page_id": "visible"}),
        ("read_page", {"page_id": "hidden"}),
        ("read_skill", {"path": "/etc/passwd"}),
        ("shell", {"command": "ls"}),
    ), answer())
    result = agent.run_agent(make_request(), client)
    assert result["outcome"] == "PASS"
    tool_results = [json.loads(m["content"]) for m in client.messages[1] if m["role"] == "tool"]
    assert tool_results[2]["page_id"] == "visible"
    assert all("error" in entry for entry in tool_results[3:])
    assert len(client.messages) == 2


def test_model_agent_blocks_without_profile_and_missing_skill():
    assert agent.run_agent(make_request(), Client(answer()))["outcome"] == "BLOCKED"
    request = make_request()
    del request["skill_instructions"]["profiles/code.md"]
    assert agent.run_agent(request, Client())["outcome"] == "BLOCKED"


def test_model_agent_rejects_unread_page():
    client = Client(calls(
        ("read_skill", {"path": "docs/knowledge-profiles.md"}),
        ("read_skill", {"path": "profiles/code.md"}),
    ), answer("hidden"))
    with pytest.raises(ValueError, match="not read"):
        agent.run_agent(make_request(), client)


def test_model_agent_context_limit_is_fail_closed():
    request = make_request()
    request["skill_instructions"][agent.ROOT] = "x" * 40000
    assert agent.run_agent(request, Client(), context_limit=32768)["outcome"] == "BLOCKED"


def test_openai_compatible_http_client_uses_exact_endpoint_and_separate_key():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["path"] = self.path
            observed["auth"] = self.headers["Authorization"]
            observed["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"choices": [{"finish_reason": "stop", "message": answer()}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = agent.ChatClient(f"http://127.0.0.1:{server.server_port}/v1", "test-model", "test-key")
        assert client.complete([{"role": "user", "content": "hello"}], agent.TOOLS) == answer()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert observed["path"] == "/v1/chat/completions"
    assert observed["auth"] == "Bearer test-key"
    assert observed["body"]["model"] == "test-model"
    assert observed["body"]["tool_choice"] == "auto"
    assert "test-key" not in json.dumps(observed["body"])
