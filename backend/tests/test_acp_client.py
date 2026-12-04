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
        elif mode in {"permission-reject", "permission-reject-always", "permission-cancel"}:
            options = [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}]
            expected_outcome = {"outcome": "cancelled"}
            if mode == "permission-reject":
                options.extend([
                    {"optionId": "reject-always", "name": "Reject always", "kind": "reject_always"},
                    {"optionId": "reject-once", "name": "Reject once", "kind": "reject_once"},
                ])
                expected_outcome = {"outcome": "selected", "optionId": "reject-once"}
            elif mode == "permission-reject-always":
                options.append({
                    "optionId": "reject-always",
                    "name": "Reject always",
                    "kind": "reject_always",
                })
                expected_outcome = {"outcome": "selected", "optionId": "reject-always"}
            send({"id": 10000, "method": "session/request_permission", "params": {
                "sessionId": "test-session", "toolCall": {"toolCallId": "t1", "title": "Write"},
                "options": options
            }})
            reply = json.loads(sys.stdin.readline())
            if reply.get("result", {}).get("outcome", {}) != expected_outcome:
                sys.exit(3)
        sid = "other-session" if mode == "wrong-session" else "test-session"
        update(sid, '{"outcome":"BLOCKED",')
        update(sid, '"answer":"test","citations":[]}')
        stop_reason = "cancelled" if mode == "permission-cancel" else (
            "max_tokens" if mode == "truncated" else "end_turn"
        )
        send({"id": msg["id"], "result": {"stopReason": stop_reason}})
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


@pytest.mark.parametrize("mode", ["permission-reject", "permission-reject-always"])
def test_acp_rejects_permission_and_keeps_completed_turn(tmp_path, mode):
    assert _run(tmp_path, mode) == (
        '{"outcome":"BLOCKED","answer":"test","citations":[]}',
        "test-session",
    )


def test_acp_falls_back_to_cancelled_when_no_reject_option_exists(tmp_path):
    with pytest.raises(RuntimeError):
        _run(tmp_path, "permission-cancel")


@pytest.mark.parametrize("mode", ["wrong-session", "truncated"])
def test_acp_rejects_invalid_turns(tmp_path, mode):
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


@pytest.mark.parametrize("text", [
    '{"outcome":"PASS","answer":"ok","citations":[{"page_id":"p"}]}',
    '正在检查\n{"outcome":"PASS","answer":"ok","citations":[{"page_id":"p"}]}',
    '\x60\x60\x60json\n{"outcome":"PASS","answer":"ok","citations":[{"page_id":"p"}]}\n\x60\x60\x60',
    '正在检查\n\x60\x60\x60JSON\n{"outcome":"PASS","answer":"ok","citations":[{"page_id":"p"}]}\n\x60\x60\x60',
])
def test_bounded_final_answer_formats(text):
    from engineer_wiki_web.acp_client import parse_final_answer, answer_preview

    assert parse_final_answer(text) == {
        "outcome": "PASS", "answer": "ok", "citations": [{"page_id": "p"}],
    }
    assert answer_preview(text) == "ok"


@pytest.mark.parametrize("text", [
    '{"answer":"one"}\n{"answer":"two"}',
    '{"answer":"one","answer":"two"}',
    '{"citations":[{"page_id":"a","page_id":"b"}]}',
    '{"answer":NaN}',
    '{"answer":"ok"}\n解释',
    '{"answer":"ok"}\n\x60\x60\x60',
    '\x60\x60\x60json\n{"answer":"ok"}',
    '\x60\x60\x60json\n{"answer":"ok"}\n\x60\x60\x60\nother',
    'prefix {"answer":"ok"}',
    'progress [1]\n{"answer":"ok"}',
    'x' * 513 + '\n{"answer":"ok"}',
    'one\ntwo\nthree\nfour\nfive\n{"answer":"ok"}',
    '[{"answer":"ok"}]',
])
def test_final_answer_rejects_ambiguous_or_invalid_json(text):
    from engineer_wiki_web.acp_client import parse_final_answer

    with pytest.raises(ValueError):
        parse_final_answer(text)


CANCEL_AGENT = r'''
import json
import pathlib
import subprocess
import sys
import time

root = pathlib.Path.cwd()
mode = sys.argv[1]

def send(obj):
    print(json.dumps({"jsonrpc": "2.0", **obj}), flush=True)

for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        send({"id": msg["id"], "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"id": msg["id"], "result": {"sessionId": "cancel-session"}})
    elif method == "session/prompt":
        if mode == "ignore":
            # Child lives for at most 12s even if the test uncovers a process leak.
            code = """import time, pathlib
p = pathlib.Path('heartbeat')
deadline = time.monotonic() + 12
while time.monotonic() < deadline:
    with p.open('ab') as f:
        f.write(b'x')
    time.sleep(.1)
"""
            subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            until = time.monotonic() + 5
            while not (root / "heartbeat").exists() and time.monotonic() < until:
                time.sleep(.05)
        (root / "prompt-started").touch()
        # Wait for the actual protocol cancel notification, not a local mock.
        cancel = json.loads(sys.stdin.readline())
        if cancel.get("method") != "session/cancel" or cancel["params"]["sessionId"] != "cancel-session":
            sys.exit(3)
        (root / "cancel-received").touch()
        if mode == "ignore":
            time.sleep(12)
        else:
            send({"id": msg["id"], "result": {"stopReason": "cancelled"}})
'''


@pytest.mark.parametrize("mode", ["cooperate", "ignore"])
def test_cancel_during_prompt_sends_notification_and_reaps_descendants(tmp_path, mode):
    import time

    script = tmp_path / "cancel_agent.py"
    script.write_text(CANCEL_AGENT, encoding="utf-8")

    def checkpoint():
        if (tmp_path / "prompt-started").exists():
            raise QueryCancelled()

    with pytest.raises(QueryCancelled):
        asyncio.run(run_turn(
            [sys.executable, str(script), mode], workspace=str(tmp_path),
            env=os.environ.copy(), prompt="test", checkpoint=checkpoint, timeout=20,
        ))
    assert (tmp_path / "cancel-received").exists()
    if mode == "ignore":
        heartbeat = tmp_path / "heartbeat"
        assert heartbeat.exists()
        # The child writes independently of the parent and holds no ACP pipes.
        # If only the parent were killed, heartbeat would continue growing.
        size = heartbeat.stat().st_size
        time.sleep(.6)
        assert heartbeat.stat().st_size == size
