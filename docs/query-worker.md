# Web Knowledge Query

## 范围

Web 只提供已发布 Wiki 的只读问答。知识生产与更新由 Engineer LLM Wiki Skills 在 Web 之外执行。

当前 Query 链路：

`Web → Run Store → Query Worker → External JSON Adapter → 引用校验 → Web`

## 请求与结果

前端只提交：

- `knowledge_base_id`
- `question`
- `idempotency_key`

Worker 固定当前 Knowledge Base 配置、Published Snapshot 和 Skill commit。Adapter 通过标准输入接收 JSON 请求，并通过标准输出返回一个 JSON 对象：

```json
{
  "outcome": "PASS",
  "answer": "基于已发布 Wiki 的中文答案",
  "citations": [
    {
      "page_id": "runtime.startup",
      "evidence_id": "evidence-001"
    }
  ]
}
```

`outcome` 为 `PASS` 时必须至少包含一个页面引用。Backend 会检查页面是否属于固定快照，以及 Evidence 是否属于该页面。无效引用会导致 Run 失败，不会保存为有效答案。

## Adapter 边界

- Adapter 是管理员配置的可执行文件，不是 Web 内置 Agent。
- 输入包含固定 Skill 指令、问题、快照 ID、Wiki commit 和 Reader 已验证页面。
- 不传入任意本机路径、原始 Source、Git remote、Shell 命令或凭据。
- 输入上限 4 MiB，输出上限 512 KiB。
- Worker 管理超时、进程组停止、租约、取消和结果持久化。
- 外部 Adapter 的 OS 隔离、模型凭据和网络访问由部署方负责；`--external-isolation-confirmed` 只是管理员确认，不是沙箱证明。

可以在未来由一个很薄的外部 Adapter 包装 Codex CLI 或 TRAE CLI，但 Web 不直接管理这些 CLI 的安装、登录、会话或模型配置。先验证真实 CLI 能否稳定接收任务并返回结构化 Query 结果，再决定是否提供官方包装器。

## 启动

在 Linux / POSIX 部署环境中：

```bash
export ENGINEER_WIKI_WORKSPACE_ROOT=/path/to/authorized/workspace
python -m engineer_wiki_web.query_worker \
  --adapter /absolute/path/to/query-adapter \
  --external-isolation-confirmed
```

可选参数：

- `--timeout`：单次 Adapter 超时秒数，默认 300，范围 1–3600。
- `--once`：只消费一个 Query 后退出。

Web 服务默认不启动 Worker。若没有 Worker，问题仍会持久化为 queued，前端会显示 Worker 尚未就绪。

## 当前限制

- 仅 Wiki-only Query，不支持 Source 辅助查询。
- 当前将已发布页面放入一次请求上下文，4 MiB 上限外的 Wiki 返回 BLOCKED；尚无分段检索。
- 未内置 Codex CLI 或 TRAE CLI Adapter。
- 外部 Adapter 不是强制 OS 沙箱。
- Web 不提供 Init / Ingest / Update / Lint / Review / Publish。
