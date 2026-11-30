# Query Worker 与 Adapter

Query 通过通用 Agent Worker 和 QueryOperation Handler 接通 Web → Run Store → Worker → 外部 JSON Adapter → Run Store → Web 的执行和结果链路。只支持 Wiki-only Query；不是完整 wiki-query Skill 执行器，也不实现 Init、Ingest、Update、Lint 或 Publication。

## 启动边界

Web 服务默认不启动 Worker。管理员可在已建立 OS 隔离的 POSIX 环境中单独启动 Worker，并指定受信任的外部 Adapter 包装程序：

```bash
export ENGINEER_WIKI_WORKSPACE_ROOT=/path/to/authorized/workspace
python -m engineer_wiki_web.query_worker --adapter /absolute/path/to/isolated-query-adapter --external-isolation-confirmed
```

`--external-isolation-confirmed` 仅记录管理员已确认外部隔离，并不是运行时安全验证；缺少此参数时拒绝启动。使用 `--once` 只尝试消费一次，`--timeout` 设置 Adapter 超时（秒）。该程序必须由部署方实现并审核；不能直接把 Codex、Claude Code 等任意 CLI 当作 JSON Adapter。当前没有内置 CLI 执行器或强制 OS 隔离；外部程序必须自行建立强制隔离、凭据和网络策略；进程组终止、只读权限位和独立临时目录均不是安全沙箱。未完成宿主 POC 和隔离验证时，只应使用可信测试 Adapter，不应执行真实 Agent。

## 输入与输出

Adapter 不接收浏览器提供的命令或路径。进程以 JSON stdin/stdout 通信，输入上限 4 MiB，输出上限 512 KiB。输入包含 contract_version=1、operation=query、mode=wiki_only、question、knowledge_base_id、snapshot_id、wiki_commit_sha、skill_commit_sha、固定版本的根 Skill、wiki-query Skill、docs/profiles 下 Markdown 规范和 Reader 已验证的 page details。Adapter 不接收工作区的路径、Git 对象、隐藏页面或原始 Source。此有限上下文尚不足以执行完整上游 Skill 的所有引用和工具操作。

输出严格遵循以下结构：

```json
{
  "outcome": "PASS",
  "answer": "根据已发布知识给出的答案",
  "citations": [
    {"page_id": "knowledge.overview", "evidence_id": "evidence-001"}
  ]
}
```

outcome 支持 PASS / PARTIAL / BLOCKED / FAIL；PASS 必须带页面引用，Evidence ID 可为 null。Worker 校验引用是否属于固定快照和对应页面，但不把引用存在等同于答案语义正确。快照变更时拒绝返回结果；超过上下文上限、没有已发布页面或请求明确 Source 辅助查询时返回 BLOCKED，不静默截断或降级。

## 生命周期

- SQLite schema 3 自动迁移 schema 1/2，保存 Query Result 和短时 Worker 心跳。
- Worker 仅 claim 已注册且宿主支持的 query。其他 operation 继续排队，等待隔离与各自执行器。
- 固定宿主 ID/版本声明/能力写入 Workspace 计划，Run API 的 agent_host 返回绑定信息；外部 JSON Adapter 声明的是 contract-v1，而非已验证的 CLI 版本。
- 固定 Snapshot ID、Wiki commit 和 Skill commit，准备工作区后再执行；租约续期、取消与超时由独立 Worker 控制。
- Query result 与 completed 状态在同一个事务中写入。GET /api/v1/runs/{run_id} 返回 query_result。
- runner_available 表示最近 30 秒内有 Query Worker 心跳，不证明真实模型宿主可用，也不是强制健康检查。
- 失败、中断和完成的工作区均保留；不自动重跑，不自动清理。管理员在确认宿主停止后，可按现有 Workspace 生命周期进行只读清理。
- 前端 Reader 提供提问、状态轮询、取消、答案与引用跳转；快照不同时禁用跳转。

## 后续验收

按通用 Agent Host 契约建立文件型执行与隔离边界，优先验证 Codex CLI 的真实 Skill 加载、结构化结果、认证、取消及停止证明；再支持有界 Source 核验、长 Wiki 检索和写入类工作流。当前仅有外部 JSON Adapter 传输测试，不代表真实 CLI 已验收。
