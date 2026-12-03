# Query Worker

本文仅适用于 ACP 迁移前保留的 Git 发布模式。普通目录知识库暂不使用旧 Query Worker，见 [目录 Reader](directory-reader.md)。

Query 是 Web 唯一的运行类型，只对已发布 Wiki 提问。执行链路：Web → Run Store → Query Worker → External JSON Adapter → 引用校验 → Web。

## 启用

默认不启动 Worker。部署方准备好可信、已隔离的可执行 Adapter 后，在 POSIX 环境中使用后端 Python 环境执行：

```bash
export ENGINEER_WIKI_WORKSPACE_ROOT=/path/to/authorized/workspace
python -m engineer_wiki_web.query_worker \
  --adapter /absolute/path/to/query-adapter \
  --external-isolation-confirmed
```

`--timeout` 默认 300 秒（1～3600）；`--once` 处理至多一个 Query 后退出。没有 Worker 时问题保存在队列中，可取消。

## HTTP API

`POST /api/v1/runs` 接收：

```json
{
  "contract_version": "1",
  "idempotency_key": "request-001",
  "knowledge_base_id": "qnx",
  "operation": "query",
  "input": {"question": "系统如何启动？"}
}
```

问题长度 1～4000 字符，不支持 Source 范围或任意执行参数。相同知识库、幂等键及请求返回原 Run；不同请求复用同一键返回 409。

- `GET /api/v1/runs/{run_id}`：状态和 query_result。
- `GET /api/v1/runs/{run_id}/events`：按 cursor 分页读取事件。
- `POST /api/v1/runs/{run_id}/cancel`：取消排队任务或请求执行中的任务取消。

Run Store 使用 SQLite，记录请求、配置快照、租约、事件及结果。runner_available 仅表示近期 Worker 心跳，不保证真实宿主可用。过期租约标记中断，不自动重试；旧数据库中的非 Query 任务不会被领取。

## Adapter 协议

Worker 准备固定 Skill / Wiki 版本的只读工作区，校验 Published Snapshot 后调用管理员配置的可执行文件。标准输入为单个 JSON 对象，含：

- contract_version、operation=query、mode=wiki_only、question、knowledge_base_id；
- snapshot_id、wiki_commit_sha、skill_commit_sha；
- skill_instructions（固定 Skill Markdown 文件内容）、pages（Reader 已验证页面及其 Claims / Evidence）。

标准输出仅返回一个 JSON 对象：

```json
{
  "outcome": "PASS",
  "answer": "基于已发布 Wiki 的答案",
  "citations": [{"page_id": "runtime.startup", "evidence_id": "evidence-001"}]
}
```

outcome 支持 PASS / PARTIAL / BLOCKED / FAIL。PASS 至少包含一条页面引用；evidence_id 可省略。Worker 校验页面在固定快照中、Evidence 属于该页面且引用不重复。校验成功后将答案与快照及 Skill 版本绑定保存；这不等同于独立语义审核。

## 边界与限制

- 不传入原始 Source、任意本机路径、命令或凭据；仅支持 Wiki-only Query。
- 输入上限 4 MiB，输出上限 512 KiB；空知识库或输入超限返回 BLOCKED，暂无分段检索。
- Worker 管理超时、进程组终止、取消和租约。无法确认宿主停止时不得确认取消成功。
- Adapter 必须由部署方隔离并管理凭据、网络访问；确认参数并非 OS 沙箱证明。
- 当前没有内置 Codex CLI / TRAE CLI Adapter，不代表完整上游 Skill Runtime 已接入。
- 只读 Worktree 不会自动清理；安全终态可通过内部 WorkspaceLifecycle 显式清理。
