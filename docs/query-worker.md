# TRAE ACP 问答

Web 直接使用 ACP v1 与本地 TRAE Agent 通信，不需要模型 API、外部 JSON Adapter 或 engineer-llm-wiki Skill 仓库。Python SDK 固定为 agent-client-protocol 1.1.0。

## 启动

安装并登录 TRAE CLI 后，运行 `python -m engineer_wiki_web.launch`。启动器先做 ACP 诊断，再启动 Web 与 Worker。若需要单独调试 Worker，先运行下文的诊断，再从与 Web 相同的 Python 环境和工作区运行：

```bash
python -m engineer_wiki_web.query_worker
```

--timeout 默认 300 秒，支持 1–3600 秒；--once 只执行一次领取。无需手动启动 ACP Server。Worker 自动运行：

```text
traecli --sandbox read-only --permission-mode default acp serve
```

参数参考 [TRAE ACP 文档](https://docs.trae.cn/cli_agent-client-protocol) 和 [CLI 参数](https://docs.trae.cn/cli_command-line-parameters)。ACP 文档没有单独确认 --sandbox 在 ACP 模式下的支持，真实安装版本必须实机验证；不支持时直接失败，不去掉安全参数重试。

**运行边界**：Web 和 Worker 按可信本机单用户模式运行。Worker 使用 TRAE 的只读参数和默认权限模式，ACP 客户端通过 reject 选项拒绝额外授权；Prompt 也要求 Agent 不运行 shell / 终端命令，但这只是模型行为约束，不构成安全边界。TRAE 实际可访问的目录和网络由本机 CLI、操作系统以及用户配置决定。查询工作目录与只读参数无法保证 Agent 只读取当前查询视图。请核对本机 TRAE 的 MCP、插件和 Hooks，只接入授权给当前 TRAE 账号处理的 Wiki。需要强隔离时，应在完成外部隔离验证的环境中运行。

## 实机诊断

从与 Worker 相同的环境运行：

```bash
python -m engineer_wiki_web.acp_probe
```

诊断使用随机校验码的临时合成 Wiki，不访问业务知识库或 RunStore；按实际启动参数执行两轮（首次读取文件，第二次跨进程 session/load 并回忆上轮记忆码）。检查 ACP v1、loadSession、答案与引用、正常退出。失败返回非零退出码；不输出原始 Agent 回复或凭据。会话仍由 TRAE 自身管理。通过不证明实际权限、网络、沙箱隔离有效。诊断需要登录并可能产生两轮模型调用。

## 运行流程

1. 浏览器提交知识库 ID、chat_id、问题及当前 snapshot_id；Run Store 持久化请求。Worker 在读取、启动 Agent 和提交结果前核对当前知识库配置；删除或目录变更后拒绝继续。已在执行的 Agent 不会因配置变更立即终止；提交结果前再次检查。内容快照变化则失败，前端需刷新并新建会话。
2. Reader 绕过 Web 增量缓存，重新读取字节计算可见快照；Worker 在 runtime/state/chat-views/<chat_id> 生成可见 Markdown 正文、页面索引，以及 `.wiki-knowledge-index.json` 和 `.wiki-knowledge/<hash>.json` sidecar。Sidecar 按页面映射输出 Claim、Evidence、Source、Revision 的安全字段，显式排除 Adapter Locator、Manifest 原始内容和私有元数据；Agent 按需搜索 sidecar 中的 Claim 陈述、Reasoning 和 Evidence 摘录，再读取命中页面的完整记录；不把全部结构化记录打包进 Prompt。普通 Markdown Wiki 生成 `not_present` 索引并保持原有行为。不传递原始目录路径、隐藏页面、根级 log.md、Git 元数据、源仓库、Skill 或 Registry。
3. ACP 初始化、新建会话、Prompt，Agent 按需读取视图；客户端优先选择 `reject_once` 拒绝额外权限，其次选择 `reject_always`，没有 reject 选项时回退到 `cancelled`。拒绝后若 Agent 仍以 `end_turn` 正常结束，则继续校验答案；若本轮被取消或异常终止则失败。不声明客户端文件写入或终端能力。
4. 只接受 `end_turn` 且唯一最终业务 JSON 对象。容忍 JSON 代码围栏或最多四行、每行最多 512 字符且无括号/围栏的普通进度前缀；拒绝多个对象、重复键、非标准常量和尾随正文。若最终 JSON 的语法/唯一性解析失败，最多在同一 ACP Session 中发起一次格式修复轮次；修复指令要求保留原 `answer`、`outcome` 及所有 `page_id`、`claim_ids`、`evidence_ids`，不重新分析或生成引用。修复后仍只解析一次，不循环重试。该重试只修复 JSON 语法，不处理字段 schema 错误或后续引用绑定错误；后者继续由严格校验拒绝。答案包含 outcome、answer、citations；每条 citation 包含 page_id，可选 claim_ids / evidence_ids。Web 对固定快照校验页面归属、Claim / Evidence 映射及 Claim-Evidence 关系，再从 Reader 数据补全权威陈述、状态、证据摘录、Source 和 Revision 信息；响应不包含 Locator。PASS 必须有页面引用。该校验只证明引用存在及关系匹配，不证明答案语义正确。返回结果绑定 snapshot_id。
5. 取消或超时先尝试 ACP cancel，再终止进程树；正常结束也关闭进程；多轮 Chat 要求正常退出以保证 Session 持久化。Windows 使用 Job Object，POSIX 使用进程组。不能确认进程停止时不确认取消，不发布答案，停止 Worker 并保留视图供管理员清理；若进程已停止但未正常退出，仅失败当前轮次，不停止 Worker。正常视图清理；Worker 被强制终止后可能遗留查询视图目录及 POSIX Agent 进程组，须由管理员先确认外部进程停止，再按部署保留策略清理；不得根据租约过期直接删除。

Chat 会话持久化在 Run Store，每轮只允许一个活动请求。首次建立 ACP Session，追问通过 session/load 恢复原 Session（必须声明 loadSession）；历史重放不计入新回答。每轮复建同一受控 cwd 的可见页面视图，清理后才提交结果；不自动复用遗留目录。Wiki 快照变化、会话恢复失败、取消或中断后必须新建会话，不静默降级到新 ACP Session。前端通过轮询展示暂定的 JSON answer 文本片段（最多每 400ms 持久化），暂定及最终答案均使用安全 Markdown 渲染（支持表格、代码块和标题，不执行原始 HTML，不加载图片）；终态只显示校验后的答案。提交/取消期间暂停轮询并使旧响应失效，POST 成功后直接更新状态，随后由轮询同步完整记录。初次打开或切换会话加载完整记录，后续 `GET /api/v1/chats/{chat_id}?after_turn=N` 只返回已确认终态轮次之后的后缀；响应包含 `after_turn`、`turn_count` 和当前会话状态。客户端校验游标并合并已结束历史，异常时重新全量读取。每个会话最多 100 轮，最近 100 个会话可选。Run API 仅创建关联有效 chat_id 和 snapshot_id 的会话轮次。

## 故障诊断与恢复

Worker 每 5 秒续约，租约 120 秒；读取目录和构建查询视图也检查取消与租约。Web 查询 Chat / Run 状态时会回收过期租约，无需新 Worker 启动；中断状态不代表外部进程已停止。错误事件和 Chat 界面提供安全的故障阶段及分类提示。stderr 持续消费，仅保留固定诊断分类和有限匹配窗口，不保存或展示原始内容、凭据或 Agent 工具输出。查询视图清理失败时保留遗留目录并提示管理员，不因单次清理失败停止 Worker。

## 验收

前端 `npm test` 验证请求门控、取消和旧轮询响应的竞争、幂等重试、提交后状态更新以及 Markdown 服务端渲染（含 HTML、链接和图片安全测试）；Chromium 浏览器回归测试使用模拟 HTTP API，验证实际界面导航、问答、取消和快照变化；完整真实 Agent 端到端仍需按[验收清单](acceptance.md)执行。

模拟 ACP Server 验证 initialize/new/prompt、消息分片、`reject_once` / `reject_always` 拒绝、无 reject 选项时的 cancelled 回退、异常停止、超时和取消；Worker 单元测试验证 JSON 语法失败后最多在原 Session 修复一次，并确认 Claim / Evidence 引用 ID 保留。Worker 集成测试验证目录视图、引用、快照变化、只读源及清理。实际 TRAE 的启动参数、只读隔离、文件搜索、跨进程 Session 恢复和登录在 Linux / Windows 的行为仍需实机验证，不能将模拟测试视为真实 TRAE 验收。
