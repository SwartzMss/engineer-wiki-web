"""Start and supervise the local Engineer Wiki workbench."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, suppress
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from .acp_client import AcpFailure, HostStopUnconfirmed
from .acp_probe import probe
from .acp_process import SessionPersistenceError
from .config import load_config
from .query_worker import QueryFailure, TraeAcpHost
from .run_store import RunStoreError, web_run_store
from .settings import Settings


HOST = "127.0.0.1"
API_PORT = 8000
HTTP = build_opener(ProxyHandler({}))


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口必须在 1–65535 之间")
    return port


def _check_port(port: int) -> None:
    with socket.socket() as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, port))
        except OSError as error:
            raise RuntimeError(f"端口 {port} 被占用或无法绑定。请为该服务选择其他端口。") from error


def _find_trae() -> None:
    if shutil.which("traecli"):
        return
    local_app_data = os.environ.get("LOCALAPPDATA")
    if os.name == "nt" and local_app_data:
        bin_dir = Path(local_app_data) / "Programs" / "TraeCLI" / "bin"
        if (bin_dir / "traecli.cmd").is_file() or (bin_dir / "traecli.exe").is_file():
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            return
    raise RuntimeError("找不到 traecli。请安装并登录 TRAE CLI，并确保当前进程能找到它。")


def _start(command: list[str], cwd: Path, cleanup: ExitStack) -> subprocess.Popen:
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt" else {"start_new_session": True}
    )
    process = subprocess.Popen(command, cwd=cwd, **options)
    cleanup.callback(_stop, process)
    return process


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
    except OSError:
        with suppress(ProcessLookupError):
            process.terminate()
    try:
        process.wait(timeout=12)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            process.kill()
        process.wait()


def _check_processes(processes: dict[str, subprocess.Popen]) -> None:
    for name, process in processes.items():
        code = process.poll()
        if code is not None:
            raise RuntimeError(f"{name} 已退出（退出码 {code}）。请检查上方日志。")


def _wait_for(ready, description: str, processes: dict[str, subprocess.Popen]) -> None:
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        _check_processes(processes)
        if ready():
            return
        time.sleep(0.2)
    raise RuntimeError(f"等待{description}超时。请检查上方日志。")


def _web_ready(web_url: str) -> bool:
    try:
        with HTTP.open(web_url, timeout=1) as page:
            if page.status != 200:
                return False
        with HTTP.open(web_url + "/api/v1/health", timeout=1) as response:
            return json.load(response).get("service") == "engineer-wiki-web"
    except (URLError, OSError, ValueError):
        return False


def run(args: argparse.Namespace) -> None:
    project = Path(__file__).resolve().parents[2]
    frontend = project / "frontend"
    vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
    node = shutil.which("node")
    if not node or not vite.is_file():
        raise RuntimeError("请安装 Node.js，并在 frontend/ 下运行 npm ci。")
    if API_PORT == args.frontend_port:
        raise RuntimeError("API 和前端必须使用不同的端口。")
    _check_port(API_PORT)
    _check_port(args.frontend_port)

    settings = Settings.from_project()
    config = load_config(settings)
    if config.config is None:
        detail = "；".join(config.errors)
        raise RuntimeError(f"无法加载知识库配置 {settings.config_display_path}。{detail}")

    store = None
    worker_id = None
    deepquery_worker_id = None
    deepquery_enabled = False
    if not args.web_only:
        _find_trae()
        print("正在验证 TRAE ACP。诊断使用合成 Wiki，包含两轮问答。", flush=True)
        try:
            probe(TraeAcpHost(timeout=120))
        except (AcpFailure, QueryFailure, SessionPersistenceError, HostStopUnconfirmed, TimeoutError) as error:
            raise RuntimeError(f"TRAE ACP 预检失败：{error}") from error
        store = web_run_store(settings.workspace_root)
        worker_id = "acp-" + uuid.uuid4().hex
        deepquery_enabled = any(item.raw_sources for item in config.config.knowledge_bases)
        if deepquery_enabled:
            deepquery_worker_id = "deepquery-" + uuid.uuid4().hex

    url = f"http://{HOST}:{args.frontend_port}"
    processes: dict[str, subprocess.Popen] = {}
    with ExitStack() as cleanup:
        processes["Web API"] = _start([
            sys.executable, "-m", "uvicorn", "engineer_wiki_web.main:app",
            "--host", HOST, "--port", str(API_PORT),
        ], project, cleanup)
        processes["Web 前端"] = _start([
            node, str(vite), "--host", HOST, "--port", str(args.frontend_port), "--strictPort",
        ], frontend, cleanup)
        _wait_for(lambda: _web_ready(url), "工作台", processes)
        if store is not None and worker_id is not None:
            processes["TRAE Query Worker"] = _start([
                sys.executable, "-m", "engineer_wiki_web.query_worker",
                "--worker-id", worker_id,
            ], project, cleanup)
            _wait_for(lambda: store.query_worker_available(worker_id), "问答 Worker 心跳", processes)
            if deepquery_enabled and deepquery_worker_id is not None:
                processes["TRAE DeepQuery Worker"] = _start([
                    sys.executable, "-m", "engineer_wiki_web.deepquery_worker",
                    "--worker-id", deepquery_worker_id,
                ], project, cleanup)
                _wait_for(
                    lambda: store.deepquery_worker_available(deepquery_worker_id),
                    "DeepQuery Worker 心跳", processes,
                )
        mode = "知识图谱、Query 与 DeepQuery" if deepquery_enabled else (
            "知识图谱与 Query" if store is not None else "仅 Web"
        )
        print(f"工作台已就绪（{mode}） {url}。按 Ctrl+C 停止。", flush=True)
        while True:
            _check_processes(processes)
            time.sleep(0.5)


def main() -> int:
    parser = argparse.ArgumentParser(description="启动 Engineer Wiki 知识图谱与对话")
    parser.add_argument("--frontend-port", type=_port, default=5173)
    parser.add_argument("--web-only", action="store_true", help="仅启动前端和 API，不启动问答")
    parser.add_argument("--external-isolation-confirmed", action="store_true", help=argparse.SUPPRESS)
    try:
        run(parser.parse_args())
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, RunStoreError, sqlite3.Error) as error:
        print(f"启动失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
