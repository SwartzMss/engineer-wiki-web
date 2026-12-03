"""Exercise the SDK transport against a local scripted ACP peer (not real TRAE)."""
import asyncio
import os
import sys

import pytest

from engineer_wiki_web.acp_client import AcpFailure, QueryCancelled, StderrDiagnostics, run_turn
from engineer_wiki_web.acp_process import SessionPersistenceError


AGENT = r'''
import json
import sys
import time

mode = sys.argv[1]

def send(obj):
    print(json.dumps({"jsonrpc": "2.0", **obj}), flush=True)

def update(sid, text):
    send({"method": "session/update", "params": {
        "sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk",
                                      "content": {"type": "text", "text": text}}
    }})

for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        if mode == "startup-error":
            print("unexpected argument --sandbox; token=SECRET", file=sys.stderr, flush=True)
            time.sleep(0.5)
            sys.exit(2)
        send({"id": msg["id"], "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"id": msg["id"], "result": {"sessionId": "test-session"}})
    elif method == "session/prompt":
        if mode == "timeout":
            time.sleep(60)
        elif mode == "permission":
            send({"id": 10000, "method": "session/request_permission", "params": {
                "sessionId": "test-session", "toolCall": {"toolCallId": "t1", "title": "Write"},
                "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}]
            }})
            reply = json.loads(sys.stdin.readline())
            if reply.get("result", {}).get("outcome", {}).get("outcome") != "cancelled":
                sys.exit(3)
        sid = "other-session" if mode == "wrong-session" else "test-session"
        update(sid, '{"outcome":"BLOCKED",')
        update(sid, '"answer":"test","citations":[]}')
        send({"id": msg["id"], "result": {"stopReason": "max_tokens" if mode == "truncated" else "end_turn"}})
if mode == "nonzero-close":
    sys.exit(2)
'''


def _run(tmp_path, mode, checkpoint=lambda: None, timeout=10):
    script = tmp_path / "agent.py"
    script.write_text(AGENT, encoding="utf-8")
    return asyncio.run(run_turn(
        [sys.executable, str(script), mode], workspace=str(tmp_path), env=os.environ.copy(),
        prompt="test", checkpoint=checkpoint, timeout=timeout,
    ))


def test_acp_handshake_and_message_chunks(tmp_path):
    assert _run(tmp_path, "ok") == ('{"outcome":"BLOCKED","answer":"test","citations":[]}', "test-session")


@pytest.mark.parametrize("mode", ["permission", "wrong-session", "truncated"])
def test_acp_rejects_permission_and_invalid_turns(tmp_path, mode):
    with pytest.raises(RuntimeError):
        _run(tmp_path, mode)


def test_acp_timeout_cleans_up(tmp_path):
    with pytest.raises(TimeoutError):
        _run(tmp_path, "timeout", timeout=1)


def test_acp_cancel_before_launch(tmp_path):
    def cancel():
        raise QueryCancelled()
    with pytest.raises(QueryCancelled):
        _run(tmp_path, "ok", checkpoint=cancel)


def test_acp_chat_loads_same_session_without_history_replay(tmp_path):
    script = tmp_path / "chat_agent.py"
    agent = AGENT.replace(
        '    elif method == "session/prompt":',
        '''    elif method == "session/load":
        assert msg["params"]["sessionId"] == "test-session"
        update("test-session", "history replay")
        send({"id": msg["id"], "result": {}})
    elif method == "session/prompt":
        assert msg["params"]["sessionId"] == "test-session"'''
    )
    script.write_text(agent, encoding="utf-8")
    previews = []
    def turn(expected=None):
        return asyncio.run(run_turn(
            [sys.executable, str(script), "ok"], workspace=str(tmp_path),
            env=os.environ.copy(), prompt="test", checkpoint=lambda: None, timeout=10,
            expected_session=expected, on_preview=previews.append,
        ))
    output, session = turn()
    assert session == "test-session"
    assert turn(session) == (output, session)
    assert previews and all("history replay" not in value for value in previews)


def test_acp_chat_refuses_missing_load_capability(tmp_path):
    script = tmp_path / "no_load.py"
    script.write_text(AGENT.replace('"loadSession": True', '"loadSession": False'), encoding="utf-8")
    with pytest.raises(RuntimeError, match="session/load"):
        asyncio.run(run_turn(
            [sys.executable, str(script), "ok"], workspace=str(tmp_path),
            env=os.environ.copy(), prompt="test", checkpoint=lambda: None,
            timeout=10,
        ))


def test_nonzero_graceful_exit_is_not_unconfirmed_stop(tmp_path):
    with pytest.raises(SessionPersistenceError):
        _run(tmp_path, "nonzero-close")


def test_startup_failure_reports_safe_diagnostic(tmp_path):
    with pytest.raises(AcpFailure, match="initialize") as error:
        _run(tmp_path, "startup-error")
    assert "启动参数" in str(error.value)
    assert "SECRET" not in str(error.value)


def test_stderr_diagnostics_are_bounded_and_do_not_disclose_raw_data():
    diag = StderrDiagnostics()
    diag.feed(b"token=SECRET " + b"x" * 20000 + b"authenti")
    diag.feed(b"cation failed")
    assert len(diag.tail) <= 128
    assert "认证" in diag.summary()
    assert "SECRET" not in diag.summary()
