"""ACP v1 client with optional durable session recovery and provisional reply previews."""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time

from acp import Client, connect_to_agent
from acp.schema import ClientCapabilities, DeniedOutcome, RequestPermissionResponse, TextContentBlock

from .acp_process import AgentProcess

MAX_TURN_TEXT = 512 * 1024


class QueryCancelled(Exception):
    pass


class HostStopUnconfirmed(RuntimeError):
    """Do not acknowledge cancellation if process-tree termination failed."""


def answer_preview(text: str) -> str:
    """Decode a provisional answer only from the required JSON field order."""
    match = re.match(r'^\s*\{\s*"outcome"\s*:\s*"(?:PASS|PARTIAL|BLOCKED|FAIL)"\s*,\s*"answer"\s*:\s*"', text)
    if not match:
        return ""
    rest = text[match.end():]
    parts = []
    i = 0
    while i < len(rest) and len(parts) < 40000:
        ch = rest[i]
        if ch == '"':
            break
        if ch == "\\":
            n = 6 if rest[i:i+2] == "\\u" else 2
            if i+n > len(rest):
                break
            try:
                decoded = json.loads('"' + rest[i:i+n] + '"')
                if any(0xD800 <= ord(v) <= 0xDFFF for v in decoded):
                    if n == 6 and i+12 <= len(rest):
                        decoded = json.loads('"' + rest[i:i+12] + '"')
                        if any(0xD800 <= ord(v) <= 0xDFFF for v in decoded):
                            break
                        n = 12
                    else:
                        break
                parts.append(decoded)
            except (ValueError, UnicodeError):
                break
            i += n
        elif ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF:
            break
        else:
            parts.append(ch)
            i += 1
    return "".join(parts)


class WikiClient(Client):
    def __init__(self, on_preview=None):
        self.on_preview = on_preview
        self.preview_at = 0.0
        self.last_preview = ""
        self.session_id = None
        self.prompting = False
        self.parts = []
        self.size = 0
        self.final_start = 0
        self.error = None
        self.permission_denied = False

    def flush_preview(self, force=False):
        if self.on_preview is None or not self.prompting:
            return
        now = time.monotonic()
        if not force and now - self.preview_at < 0.4:
            return
        preview = answer_preview("".join(self.parts[self.final_start:]))
        if preview != self.last_preview:
            self.on_preview(preview)
            self.last_preview = preview
        self.preview_at = now

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        self.permission_denied = True
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def session_update(self, session_id, update, **kwargs):
        if self.session_id is not None and session_id != self.session_id:
            self.error = "ACP 返回了不匹配的会话"
            return
        if not self.prompting:
            return
        data = update.model_dump(mode="json", by_alias=True, exclude_none=True)
        kind = data.get("sessionUpdate")
        if kind == "tool_call":
            self.final_start = len(self.parts)
            self.flush_preview(force=True)
        elif kind == "agent_message_chunk":
            block = data.get("content", {})
            if block.get("type") == "text":
                text = block.get("text", "")
                self.size += len(text)
                if self.size > MAX_TURN_TEXT:
                    self.error = "ACP 回复超过安全上限"
                else:
                    self.parts.append(text)
        # Do not expose thoughts, tool input/output or stderr to the Web.


async def _discard_stderr(stream):
    while await stream.read(8192):
        pass


async def _request(awaitable, *, checkpoint, deadline, owner, client, stderr_task, conn=None):
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            checkpoint()
            client.flush_preview()
            if time.monotonic() >= deadline:
                raise TimeoutError("ACP 请求超时")
            if client.error:
                raise RuntimeError(client.error)
            if stderr_task.done():
                stderr_task.result()
            if owner.proc.returncode is not None:
                raise RuntimeError("TRAE ACP 进程提前退出")
            done, _ = await asyncio.wait({task}, timeout=0.2)
            if done:
                if client.error:
                    raise RuntimeError(client.error)
                return task.result()
    except (QueryCancelled, TimeoutError):
        if conn is not None and client.session_id:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(conn.cancel(session_id=client.session_id), 2)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(task), 2)
        raise
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


async def run_turn(command, *, workspace, env, prompt, checkpoint, timeout,
                   chat=False, expected_session=None, on_preview=None):
    client = WikiClient(on_preview)
    deadline = time.monotonic() + timeout
    checkpoint()
    owner = await AgentProcess.start(command, cwd=workspace, env=env)
    proc = owner.proc
    stderr_task = asyncio.create_task(_discard_stderr(proc.stderr))
    conn = None
    successful = False
    try:
        conn = connect_to_agent(client, proc.stdin, proc.stdout)

        async def request(awaitable, setup=False):
            limit = min(deadline, time.monotonic() + 30) if setup else deadline
            return await _request(awaitable, checkpoint=checkpoint, deadline=limit,
                                  owner=owner, client=client, stderr_task=stderr_task, conn=conn)

        init = await request(conn.initialize(protocol_version=1, client_capabilities=ClientCapabilities()), setup=True)
        if init.protocol_version != 1:
            raise RuntimeError("TRAE 未协商 ACP v1")
        capabilities = init.model_dump(mode="json", by_alias=True).get("agentCapabilities") or {}
        if chat and not capabilities.get("loadSession"):
            raise RuntimeError("TRAE ACP 不支持 session/load，不能建立可恢复会话")
        if expected_session:
            client.session_id = expected_session
            await request(conn.load_session(session_id=expected_session, cwd=workspace, mcp_servers=[]), setup=True)
        else:
            session = await request(conn.new_session(cwd=workspace, mcp_servers=[]), setup=True)
            if (not isinstance(session.session_id, str) or not 0 < len(session.session_id) <= 1024
                    or any(ord(ch) < 32 for ch in session.session_id)):
                raise RuntimeError("ACP Session ID 无效")
            client.session_id = session.session_id
        client.prompting = True
        result = await request(conn.prompt(session_id=client.session_id,
                                           prompt=[TextContentBlock(text=prompt)]))
        client.flush_preview(force=True)
        client.prompting = False
        checkpoint()
        if client.error or client.permission_denied or result.stop_reason != "end_turn":
            raise RuntimeError(client.error or ("ACP 请求额外权限，已拒绝" if client.permission_denied
                                                else "ACP 未正常结束本轮"))
        output = "".join(client.parts[client.final_start:]).strip()
        if not output:
            raise RuntimeError("ACP 未返回最终答案")
        successful = True
        return (output, client.session_id) if chat else output
    finally:
        # Chat resumes only after a clean process exit, never silently starts a new session.
        try:
            await owner.stop(graceful=chat and successful)
        except Exception as error:
            raise HostStopUnconfirmed("无法确认 ACP 进程树已停止") from error
        finally:
            try:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(conn.close(), 2)
            finally:
                stderr_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await stderr_task
