import re
import sys

import pytest

from engineer_wiki_web import acp_probe
from engineer_wiki_web.acp_client import HostStopUnconfirmed
from engineer_wiki_web.query_worker import QueryFailure


class ProbeHost:
    def __init__(self, *, lose_memory=False, uncertain=False):
        self.calls = []
        self.lose_memory = lose_memory
        self.uncertain = uncertain
        self.memory = None

    def execute_chat(self, view, prompt, checkpoint, expected_session, on_preview):
        self.calls.append((view, expected_session))
        if self.uncertain:
            raise HostStopUnconfirmed("stop not confirmed")
        assert (view / "index.md").is_file()
        token = re.search(r"校验码：([0-9a-f]+)", (view / "index.md").read_text(encoding="utf-8"))[1]
        if expected_session is None:
            self.memory = re.search(r"会话记忆码 ([0-9a-f]+)", prompt)[1]
            assert self.memory not in (view / "index.md").read_text(encoding="utf-8")
            answer = token
        else:
            assert expected_session == "probe-session"
            assert self.memory not in prompt
            answer = ("wrong" if self.lose_memory else self.memory) + " " + token
        return {"outcome": "PASS", "answer": answer, "citations": [{"page_id": "probe"}]}, "probe-session"


def test_probe_checks_cross_process_session_and_cleans_view():
    host = ProbeHost()
    messages = []
    acp_probe.probe(host, messages.append)
    assert len(host.calls) == 2
    assert host.calls[0][0] == host.calls[1][0]
    assert host.calls[1][1] == "probe-session"
    assert not host.calls[0][0].exists()
    assert any("PASS" in line for line in messages)


def test_probe_rejects_lost_context():
    host = ProbeHost(lose_memory=True)
    with pytest.raises(QueryFailure, match="历史上下文"):
        acp_probe.probe(host, lambda _: None)
    assert not host.calls[0][0].exists()


def test_probe_retains_view_if_stop_unconfirmed():
    host = ProbeHost(uncertain=True)
    try:
        with pytest.raises(HostStopUnconfirmed):
            acp_probe.probe(host, lambda _: None)
        assert host.calls[0][0].exists()
    finally:
        if host.calls:
            acp_probe.cleanup_view(host.calls[0][0])


def test_probe_cli_runs_without_extra_flags(monkeypatch):
    host = ProbeHost()
    monkeypatch.setattr(acp_probe, "TraeAcpHost", lambda _: host)
    monkeypatch.setattr(sys, "argv", ["acp_probe"])
    acp_probe.main()
    assert len(host.calls) == 2
