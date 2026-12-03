# TRAE ACP 问答

Web 直接使用 ACP v1 与本地 TRAE Agent 通信，不需要模型 API、外部 JSON Adapter 或 engineer-llm-wiki Skill 仓库。Python SDK 固定为 agent-client-protocol 1.1.0，与 Kestra Lite ACP 分支保持一致。

## 启动

安装并登录 TRAE CLI，确认 traecli 位于 Worker 的 PATH。启动 Web 后，另开终端（使用相同 Python 环境与 ENGINEER_WIKI_WORKSPACE_ROOT）：

```bash
python -m engineer_wiki_web.query_worker --external-isolation-confirmed
```

--timeout 默认 300 秒，支持 1–3600 秒；--once 只执行一次领取。无需手动启动 ACP Server。Worker 自动运行：

```text
traecli --sandbox read-only --permission-mode default acp serve
```

参数参考 [TRAE ACP 文档](https://docs.trae.cn/cli_agent-client-protocol) 和 [CLI 参数](https://docs.trae.cn/cli_command-line-parameters)。ACP 文档没有单独确认 --sandbox 在 ACP 模式下的支持，真实安装版本必须实机验证；不支持时直接失败，不去掉安全参数重试。

**安全边界**：管理员须先确认进程运行在实际隔离环境（专用账号/容器、仅允许读取该轮查询视图及运行 TRAE 所需资源），并验证 TRAE 的权限和网络配置、登录数据及用户配置中的 MCP/插件/Hooks。--external-isolation-confirmed 是管理员声明，不是隔离证明。cwd、只读文件属性、Prompt、默认 permission-mode 均不是完整沙箱。Worker 继承管理员进程环境；不要在其中放无关凭据。Web 不提供任意执行命令或扩大权限的接口。

## 运行流程

1. 浏览器提交知识库 ID、问题、当前 snapshot_id；Run Store 持久化请求。若执行时内容变化则失败，前端可刷新重试。
2. Reader 提供同一可见快照，Worker 在系统临时目录生成仅包含可见 Markdown 正文及页面索引的查询视图。不传递原始目录路径、隐藏页面、Git 元数据、源仓库、Skill 或 Registry，也不把全量页面打包进 Prompt。
3. ACP 初始化、新建会话、Prompt，Agent 按需读取视图；平台拒绝额外 permission 请求，不声明客户端文件写入或终端能力。
4. 只接受 end_turn 且最终单个业务 JSON 对象。答案包含 outcome、answer、citations；PASS 必须有页面引用，引用归属由 Web 对固定快照校验（不证明答案语义正确）。返回结果绑定 snapshot_id，普通目录的 wiki_commit_sha 为 null。
5. 取消或超时先尝试 ACP cancel，再终止进程树；正常结束也关闭进程。Windows 使用 Job Object，POSIX 使用进程组。不能确认进程停止时不确认取消，不发布答案，停止 Worker 并保留视图供管理员清理。正常视图清理；Worker 被强制终止后可能遗留系统临时目录，须按部署保留策略清理。

本阶段每个问题独立 ACP Session，前端仍按 Run 状态轮询；多轮会话、流式展示及旧 Git Reader/Workspace 清理将后续完成。已有 Git 发布知识库也可以通过同一个 ACP Worker 问答，读取范围仍由其 Reader 门禁决定。新结果不绑定 Skill commit；旧结果记录不改写。

## 验收

模拟 ACP Server 验证 initialize/new/prompt、消息分片、额外权限拒绝、异常停止、超时和取消；Worker 集成测试验证目录视图、引用、快照变化、只读源及清理。实际 TRAE 的启动参数、只读隔离、文件搜索和登录在 Linux / Windows 的行为仍需实机验证，不能将模拟测试视为真实 TRAE 验收。
