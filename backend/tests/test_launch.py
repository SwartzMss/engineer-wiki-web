from argparse import Namespace
from types import SimpleNamespace

import pytest

from engineer_wiki_web import launch
from engineer_wiki_web.run_store import RunStore


def test_full_launch_probes_before_starting_and_waits_for_its_own_worker(monkeypatch, tmp_path):
    args = Namespace(
        web_only=False, workspace=tmp_path,
        api_port=18000, frontend_port=15173,
    )
    events = []
    store = RunStore.for_workspace(tmp_path)
    store.announce_query_worker("unrelated-worker")
    monkeypatch.setenv("ENGINEER_WIKI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("ENGINEER_WIKI_API_ORIGIN", "")
    monkeypatch.setattr(launch, "_find_trae", lambda: None)
    monkeypatch.setattr(launch.shutil, "which", lambda _: "node")
    monkeypatch.setattr(launch.Path, "is_file", lambda _: True)
    monkeypatch.setattr(launch, "_check_port", lambda _: None)
    monkeypatch.setattr(launch, "load_config", lambda _: SimpleNamespace(config=object()))
    monkeypatch.setattr(launch, "TraeAcpHost", lambda **_: object())
    monkeypatch.setattr(launch, "probe", lambda _: events.append("probe"))
    monkeypatch.setattr(launch, "web_run_store", lambda _: store)
    monkeypatch.setattr(launch, "_web_ready", lambda _: True)
    worker_id = None

    def start(command, cwd, cleanup):
        nonlocal worker_id
        if "engineer_wiki_web.query_worker" in command:
            assert events == ["probe", "start", "start"]
            assert "--external-isolation-confirmed" not in command
            worker_id = command[command.index("--worker-id") + 1]
        events.append("start")
        cleanup.callback(events.append, "stop")
        return SimpleNamespace(poll=lambda: None)

    def wait_for(ready, description, processes):
        if worker_id is None:
            assert ready()
            return
        assert not ready()
        store.announce_query_worker(worker_id)
        assert ready()
        raise KeyboardInterrupt

    monkeypatch.setattr(launch, "_start", start)
    monkeypatch.setattr(launch, "_wait_for", wait_for)
    with pytest.raises(KeyboardInterrupt):
        launch.run(args)
    assert events == ["probe", "start", "start", "start", "stop", "stop", "stop"]
