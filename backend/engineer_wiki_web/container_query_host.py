"""Run the read-only model adapter in a fresh local Linux Docker container."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from .query_worker import HostStopUnconfirmed, exchange_json

_IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{64}")
_NETWORK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_MODEL_ENV = (
    "WIKI_MODEL_BASE_URL", "WIKI_MODEL_NAME", "WIKI_MODEL_API_KEY",
    "WIKI_MODEL_MAX_TOKENS", "WIKI_MODEL_CONTEXT_BYTES",
)


class ContainerQueryHost:
    """Trusted immutable image; no Source, Wiki, registry, or Docker socket mounts.

    Docker isolates the adapter process; the administrator must separately limit
    network egress and trust the local Docker daemon and image.
    """

    def __init__(self, image: str, network: str, socket: str, timeout: float = 300):
        if sys.platform != "linux":
            raise ValueError("内置容器 Adapter 当前仅支持 Linux")
        if not _IMAGE.fullmatch(image):
            raise ValueError("必须指定本地不可变 Docker image ID")
        if not _NETWORK.fullmatch(network) or network in {"host", "bridge", "none", "default"}:
            raise ValueError("必须指定管理员准备的专用 Docker bridge network")
        if not 1 <= timeout <= 3600:
            raise ValueError("Adapter timeout 必须在 1 到 3600 秒之间")
        path = Path(socket)
        if not path.is_absolute() or not path.is_socket():
            raise ValueError("Docker 必须通过本地 Unix socket 连接")
        docker = shutil.which("docker")
        if docker is None:
            raise ValueError("未找到 Docker CLI")
        self.docker = str(Path(docker).resolve(strict=True))
        self.socket = path.resolve(strict=True)
        self.image = image
        self.timeout = timeout
        self.network = network
        self.model_env = {key: os.environ[key] for key in _MODEL_ENV if key in os.environ}
        base = urlsplit(self.model_env.get("WIKI_MODEL_BASE_URL", ""))
        if (base.scheme not in {"http", "https"} or not base.hostname
                or base.username or base.password or base.query or base.fragment
                or not self.model_env.get("WIKI_MODEL_NAME", "").strip()):
            raise ValueError("必须配置有效的 WIKI_MODEL_BASE_URL 和 WIKI_MODEL_NAME")
        with tempfile.TemporaryDirectory(prefix="wiki-docker-config-") as config:
            prefix = self._prefix(config)
            if self._call(prefix, ["info", "--format", "{{.OSType}}"]).stdout.strip() != "linux":
                raise ValueError("仅支持 Linux Docker daemon")
            info = json.loads(self._call(prefix, ["image", "inspect", self.image]).stdout)[0]
            if (info.get("Id") != self.image or info.get("Os") != "linux"
                    or (info.get("Config") or {}).get("Volumes")):
                raise ValueError("镜像身份无效或声明了自动 Volume")
            net = json.loads(self._call(prefix, ["network", "inspect", self.network]).stdout)[0]
            if (net.get("Driver") != "bridge" or net.get("Scope") != "local"
                    or not _ID.fullmatch(net.get("Id", ""))):
                raise ValueError("仅支持专用本地 Docker bridge network")
            self.network_id = net["Id"]

    def _prefix(self, config: str) -> list[str]:
        return [self.docker, "--config", config, "--host", "unix://" + str(self.socket)]

    @staticmethod
    def _environment(extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"PATH": os.defpath, "LANG": "C.UTF-8", **(extra or {})}

    def _call(self, prefix: list[str], args: list[str], extra=None) -> subprocess.CompletedProcess:
        result = subprocess.run(
            prefix + args, env=self._environment(extra),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
        )
        if result.returncode != 0:
            # Never leak daemon output, environment values, or model credentials.
            raise RuntimeError("Docker 操作失败")
        return result

    def _create_args(self, name: str) -> list[str]:
        flags = [
            "create", "--name", name, "--pull", "never", "--interactive",
            "--label", "engineer-wiki.component=query-adapter",
            "--network", self.network_id, "--restart", "no", "--ipc", "private", "--no-healthcheck",
            "--read-only", "--user", "65532:65532", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--pids-limit", "64",
            "--memory", "256m", "--memory-swap", "256m", "--cpus", "1",
            "--log-driver", "none", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--entrypoint", "/usr/local/bin/python",
        ]
        for key in sorted(self.model_env):
            flags.extend(["--env", key])
        return flags + [self.image, "-I", "-B", "/app/model_agent.py"]

    def execute(self, request: dict, checkpoint: Callable[[], None]) -> dict:
        name = "engineer-wiki-query-" + uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix="wiki-docker-config-") as config:
            prefix = self._prefix(config)
            checkpoint()
            # Create separately so cancellation of the attached client cannot
            # be mistaken for a stopped container.
            try:
                created = self._call(prefix, self._create_args(name), self.model_env)
            except (OSError, subprocess.TimeoutExpired) as error:
                # A daemon-side create may outlive a lost CLI request.
                try:
                    self._call(prefix, ["rm", "-f", name])
                except Exception as cleanup_error:
                    raise HostStopUnconfirmed("无法确认容器创建/停止状态") from cleanup_error
                raise RuntimeError("Docker 创建超时或不可用") from error
            try:
                if not _ID.fullmatch(created.stdout.strip()):
                    raise RuntimeError("Docker 容器 ID 无效")
                checkpoint()
                return exchange_json(
                    prefix + ["start", "--attach", "--interactive", name],
                    request, checkpoint, self.timeout, self._environment(),
                )
            finally:
                try:
                    self._call(prefix, ["rm", "-f", name])
                except Exception as error:
                    raise HostStopUnconfirmed("无法确认 Query 容器已停止") from error
