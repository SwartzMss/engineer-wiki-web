# Workflow Runner 执行契约

> 文档状态：执行架构设计基线；Run Control Plane 已实现，Workspace Manager 与内部准备生命周期已实现，通用 Agent Worker 及 Wiki-only Query 外部 JSON Adapter 已实现，CLI 宿主与完整 Skill 执行尚未实现  
> 适用范围：本地 Engineer Wiki Web、多个 Knowledge Base、固定版本 Engineer LLM Wiki Skills  
> 上游规范：[Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki)

## 1. 目标与边界

Workflow Runner 负责把一次用户任务转换为受控、可追踪、可恢复的 Skill 执行。它是 Web 与 Agent Host 之间的执行边界，不是第二套 Wiki Core。

Runner 负责：

- 校验 Backend 解析后的任务上下文，并确认 Skill commit、Source Revision、Wiki 基础版本和 Registry 身份；
- 为每次执行准备隔离工作区，保证 Source 只读、Wiki 候选与用户当前工作区隔离；
- 调用固定版本的 Engineer LLM Wiki Skills；
- 记录 Run 状态、阶段事件、日志引用和产物摘要；
- 管理并发、协作式取消、超时、中断恢复和幂等重试；
- 将上游 Change Set、Lint Report、Human Decision 和 Publication Record 作为权威产物引用，不复制其状态机。

Runner 不负责：

- 实现 Ingest、Query、Update、Lint 的知识逻辑；
- 自行推断 Profile、Claim、Evidence 或页面 Schema；
- 将 AI Review PASS 转换为人工批准；
- 将人工批准转换为发布授权；
- 向浏览器暴露任意 Shell、命令、工作目录或本机绝对路径。

Web Backend 不直接调用模型 API，也不在自身代码中重新实现 Agent Runtime。模型凭据由所选 Agent Host 的既有凭据机制管理，不进入 Knowledge Base 配置、Run Prompt 或日志。

## 2. 组件边界

| 组件 | 职责 |
|---|---|
| Web Backend | 校验用户请求、解析 Knowledge Base 配置、固定版本、创建 Run、查询状态和执行权限检查 |
| Workflow Coordinator | 将任务路由到指定 Skill，编排 Ingest / Update 后的必需质量门禁 |
| Workflow Runner | 管理执行生命周期、隔离工作区、并发、事件、产物和恢复 |
| Agent Host Adapter | 将 Runner 的标准任务上下文映射到具体 Agent Host；管理会话、Skill 调用、事件、取消和产物回收 |
| Workspace Manager | 创建和清理每次 Run 的隔离工作区，维护只读 / 可写边界 |
| Run Store | 持久化 Run、幂等键、事件游标、执行租约和工作区引用 |
| Publication Executor | 独立执行已获明确授权的发布操作；不属于普通 Skill Run |

Runner 与 Backend 可以同机部署，也可以作为独立本地进程。Query 已提供外部 JSON Adapter 传输；后续优先接入 Codex CLI，再接入 TRAE CLI；必须通过 Adapter 隔离，不得让 Web API 依赖某个 Agent CLI 的命令行参数。

## 3. Skill 路由与任务边界

Skill 名称和路径由服务端固定映射，不接受客户端传入 Skill 路径或命令。

| Run operation | 固定 Skill | 执行边界 |
|---|---|---|
| `init` | `wiki-init` | 一次性初始化受支持的 Git Source 与 Wiki 元数据；初始化结果先留在隔离工作区，进入目标 Wiki 前必须经过明确的初始化确认 |
| `query` | `wiki-query` | 默认只读；读取已发布 Wiki，必要时按授权核验固定来源版本 |
| `ingest` | `wiki-ingest` | 在隔离 Wiki 候选中生成新知识 |
| `update` | `wiki-update` | 在隔离 Wiki 候选中更新受影响知识 |
| `lint` | `wiki-lint` | 对精确冻结候选执行确定性检查和同上下文 AI Review |

**Publication 不是普通 Run operation，也不是 Skill 的自动后处理。** 它必须通过独立发布接口发起，并验证精确 Binding、Lint Report、Human Decision、Publication Plan、独立授权和目标 Git 历史。

### 3.1 Ingest / Update 与 Lint 的关系

Ingest / Update 默认执行到质量门禁完成：

1. 调用对应 Skill 生成候选；
2. 冻结精确候选，并按上游 `snapshot-binding.md` 创建候选外的不可变 Binding；
3. 调用 `wiki-lint`，执行确定性检查和同上下文 AI Review；
4. 保存统一 Lint Report 与进度引用，返回候选摘要和审核所需产物。

用户明确要求仅生成候选时，可以设置 `stop_after: candidate`。此时不得自动执行 Lint、批准或发布，并必须明确标记质量门禁尚未完成。

显式 `lint` Run 只能针对已冻结且可验证的候选执行。候选内容、Binding 或来源版本变化后，旧 Lint 结果不得复用。

Agent Host Adapter 必须保证 `wiki-lint` 的确定性检查与 AI Review 在上游要求的同一 Agent 上下文中完成，不得拆成第二个对话或独立 LLM Review。若一次 Run 需要连续调用多个 Skill，Adapter 还必须按该工作流要求保留会话上下文。

## 4. 任务请求与执行上下文

浏览器只提交业务参数，不提交真实仓库路径、Git remote、Skill 路径、Shell 命令、环境变量或任意工作目录。

Run 请求至少包含：

- `knowledge_base_id`；
- `operation`；
- `idempotency_key`；
- 有界任务输入，例如 `goal`、允许的 `source_binding_id` 和仓库相对路径范围；
- 仅 Ingest / Update 可选的 `stop_after`。

Backend 根据服务端配置解析并固定：

- Knowledge Base、Wiki Repository 和 Records Registry 身份；
- Skill Repository 与完整 `commit_sha`；
- 每个 Source 的实际不可变 `revision_id`；已完成 Init 的来源还必须解析稳定 `source_id`。首次 Init 允许配置中的 `source_id` 尚未生成，由 `wiki-init` 按上游契约建立；
- Wiki 目标分支及本次任务的基础 commit；
- 授权工作区范围、操作权限和候选 worktree 引用。

Runner 接收解析后的内部执行上下文。传给 Agent Host 的任务上下文必须包含稳定 ID、固定版本、任务目标、允许范围和工作区句柄；本机绝对路径只允许存在于受控执行环境内部，不得返回浏览器或写入 Wiki / Registry 的可移植记录。

客户端不能覆盖 Knowledge Base 配置中的 Source、Wiki、Skill、Registry、revision selector 或权限边界。Source Revision 必须在执行前解析为完整 commit SHA；无法解析时 Run 进入阻断结果，不允许静默 fetch 或回退到其他版本。

## 5. Run 状态与上游状态分离

Run 至少分别记录以下字段：

| 字段 | 含义 | 规则 |
|---|---|---|
| `execution_status` | Runner 生命周期 | 使用 `queued`、`starting`、`running`、`cancel_requested`、`completed`、`failed`、`cancelled`、`interrupted` |
| `stage` | 当前执行阶段 | 仅用于进度展示，不是上游知识状态 |
| `outcome` | 本次执行结果 | 只使用上游 `PASS`、`PARTIAL`、`BLOCKED`、`FAIL`；未产生有效结果前为 null |
| `change_id` | 上游候选变更身份 | 只引用上游 Change Set，不由 Web 另建状态机 |
| `change_status` | 上游 Change 状态 | 从已验证 Change Set / Change Progress 读取 |
| `review_execution_status` | AI Review 执行状态 | 使用上游定义的 `NOT_RUN`、`RUNNING`、`COMPLETED`、`INVALID` |
| `review_decision` | AI Review 决策 | 仅使用 `PASS`、`REVISE`、`REJECT`；不能代替人工决策 |
| `human_decision_ref` | 人工决策引用 | 只有实际产生并验证记录后才设置 |
| `publication_ref` | 发布回执引用 | 只有独立发布流程完成并验证后才设置 |

Run 的终态不能推导 Change Set 已批准或已发布。尤其是 `execution_status=completed`、`outcome=PASS` 和 `review_decision=PASS` 都不代表知识已发布。

## 6. 事件、日志与产物

每个 Run 的事件采用追加写入和单调递增游标。事件至少包含：

- `run_id`、`cursor`、事件 ID 和带时区时间戳；
- 事件类型、阶段、级别和面向用户的简短说明；
- 可选的 Artifact ID、稳定 Locator 和内容摘要。

事件可表达排队、阶段开始 / 完成、进度、警告、错误、取消请求和产物就绪。日志与事件不得包含 Token、私钥、完整凭据环境、无权访问的来源摘录或不受控本机路径。

产物通过稳定 `artifact_id` 引用，并记录类型、Registry / Artifact Locator、SHA-256 和必要的大小 / 媒体类型。读取产物时重新检查归属和摘要；不能仅凭客户端传入的路径读取文件。

## 7. 工作区隔离与并发

每次写入型 Run 使用独立、可丢弃的工作区：

- Skill checkout 固定到配置的 commit，并以只读方式提供给 Agent Host；
- Source checkout 固定到实际 Revision，Agent Host 只能读取；
- Init 使用独立 bootstrap worktree；初始化产物在明确确认前不得写入目标 Wiki；初始化确认只允许建立必要的 Wiki 元数据，不等同于知识 Publication；
- Ingest / Update 使用独立 Wiki candidate worktree，不修改用户当前 checkout、目标分支或未提交文件；
- Registry 写入限制在当前 Run 允许的记录和产物范围；
- 普通 Run 不拥有目标 Wiki 分支的发布写权限。

同一 Wiki 目标的候选写入必须串行或使用等效互斥，避免基于同一旧基础版本覆盖候选。Query 和对不可变快照的读取可以并行。Lint 只读取已经冻结的候选快照，不与候选写入共享可变工作区。

Workspace Manager 必须验证路径规范化结果、符号链接和挂载边界。所有清理操作只能删除 Runner 明确创建且登记归属的临时目录，不得按用户传入路径递归删除。

## 8. Agent Host Adapter 契约

完整工作流的 Agent Host 尚未确定。Adapter 至少需要提供以下逻辑能力：

| 能力 | 说明 |
|---|---|
| `capabilities()` | 声明支持的 Skill 调用、会话保持、事件读取、取消和产物回收能力 |
| `start_session(context)` | 使用固定 Skill checkout 和隔离工作区创建一次执行会话 |
| `invoke_skill(session, skill_id, input)` | 调用服务端允许的 Skill ID；不接受任意命令或文件路径 |
| `read_events(session, cursor)` | 返回增量执行事件和下一游标 |
| `cancel(session)` | 请求协作式取消，并报告宿主是否确认 |
| `collect_artifacts(session)` | 返回已授权产物引用和摘要 |
| `close_session(session)` | 完成会话清理；保留需要恢复的工作区和记录 |

Adapter 必须验证实际加载的 Skill 版本与配置 commit 一致。若宿主无法证明固定版本加载、无法保持必要会话上下文或不能提供可恢复的执行标识，则不能用于对应工作流。

Runner 不暴露通用 `execute(command)` 接口。具体 CLI / SDK 的参数拼装、输出解析和进程管理只能存在于 Adapter 内部，并通过固定参数映射完成。

### 8.1 宿主选型与能力边界

Model Provider 是模型服务（如 vLLM / OpenAI-compatible API）；Agent Host 是负责工具调用、上下文、文件操作与 Skill 执行的运行时（如 Codex CLI、TRAE CLI）。二者不是同一抽象。Web 不直接调用模型服务，也不负责实现通用 Coding Agent；模型配置、认证和工具调用由 CLI 宿主负责。

| Adapter | 当前状态 | MVP 路径 |
| --- | --- | --- |
| Codex CLI | 未接入 | 首选完整文件型 Skill Runtime POC，使用非交互 exec |
| TRAE CLI 2.0（traecli） | 未接入 | 第二个完整文件型 Skill Runtime POC，验证对应部署版本 |
| External JSON Adapter | 已实现 Query 传输 | 保留部署方扩展入口；不等同于通用写入执行契约 |

Codex CLI 与 TRAE CLI 2.0 均提供非交互执行、JSONL 事件及最终结果文件/JSON Schema 约束；参考 [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive) 与 [TRAE CLI 命令行参数](https://docs.trae.cn/cli_command-line-parameters)。TRAE 2.0 还提供 [ACP](https://docs.trae.cn/cli_agent-client-protocol)，Codex 提供 [SDK / app-server](https://developers.openai.com/blog/codex-as-a-platform)。MVP 优先使用一次性非交互命令，不引入长期协议服务。CLI 的会话恢复、组织登录、实际模型端点、技能发现、沙箱兼容性和输出事件格式必须按实际安装版本单独验收，不能仅凭参数相似认定互换。TRAE CLI 2.0 与开源 trae-agent、TRAE CLI 1.0 不视为同一实现。

### 8.2 最小可移植执行契约

沿用第 8 节的逻辑能力，不要求 MVP 引入新的插件框架或立即实现全部 session API。实现第一个文件型宿主时，将公共运行逻辑提取到 Worker，把命令行参数、配置目录、认证及事件解析留在各 Adapter。部署方选择固定宿主及版本；前端只能选择已登记的宿主 ID（如后续开放选择），不能提供 executable、CLI flags、模型 URL、环境变量或任意路径。

Run 在执行前持久化宿主 ID、已验证版本、支持的 operation 与 workspace plan；宿主能力不足时不消费该 operation，或显式 BLOCKED，不自动降级为其他宿主。一次 Run 的宿主身份、Skill commit、Source revisions 和 Wiki 基线固定；原始输出不是治理结果。

统一输入至少含 run_id、operation、由服务端映射的 skill_id、结构化用户输入、固定 Skill 及各来源/目标版本、已授权的工作区角色与相对引用。统一返回 execution outcome、经验证的产物引用、可选宿主 session ID 和终止确认；Query 保留现有 query_result 契约，写入型执行返回候选产物而非发布。标准 Run Event 是有界、脱敏的运行状态与摘要，不默认向浏览器转发完整 CLI 工具输出、模型推理、源码或凭据。CLI 退出码与最终 JSON 仅证明宿主执行状态，不能替代上游 Lint、候选校验、人工决策或 Publication。

不把已实现的 QueryHost.execute(dict, checkpoint) 生硬扩展为通用文件写入接口：Wiki-only 传输与文件型执行可以有独立 Adapter 实现，但共享 Run 生命周期、版本绑定、能力检查和产物回收边界。

### 已实现的最小运行契约

- `agent_contract.py`：HostCapabilities（固定宿主 ID、版本声明、operation 集合）、ExecutionContext（Run、Skill ID、输入和已固定的 Git 版本/Workspace）、ExecutionResult（Query 答案或未验证候选产物定位）、ExecutionControl（checkpoint / progress）。不接收浏览器提交的执行命令、路径或宿主配置。
- `agent_worker.py`：复用 Run Store 和 WorkspaceLifecycle；按宿主能力与已注册 Handler 的交集原子领取 FIFO 队列，执行前将宿主声明写入现有 workspace plan。宿主版本变化时停止，不切换宿主。Run API 附加 `agent_host`（尚未绑定的任务及历史任务为 null），不增加 SQLite schema。
- Agent Worker 负责统一租约、取消、结果 operation 校验和固定的三类 progress 事件；事件不包含原始 CLI 日志或凭据。宿主必须在返回/抛出正常错误前确认本地停止；停止无法确认时使用 HostStopUnconfirmed，停止 Worker 并保留 Run 待租约恢复。现有外部 JSON Adapter 只提供传输版本声明，不能证明真实 CLI 版本或强制隔离。
- QueryOperation 负责已发布快照、Skill 输入及答案引用校验；LegacyQueryAdapter 保持现有 stdin/stdout JSON 格式。写入型 Handler 目前被显式拒绝，CandidateArtifact 仅为待校验的相对路径声明，未实现文件回收、写入锁、宿主 session 或发布。不得把宿主返回的 PASS 当成候选审核通过。
- 具体 CLI 的超时与进程终止由 Adapter 实现；旧 JSON Adapter 仍受已有 `--timeout` 限制。通用 Worker 的 checkpoint 为协作式，不是能够强制终止任意 Python 宿主的安全机制。

### 8.3 CLI 工作区与 Skill 加载

目前 linked Git worktree 的 .git 元数据指向原仓库的 common git directory；不得直接将可写 linked worktree 及 common git directory 暴露给 CLI。文件型宿主需要独立的候选 Git checkout（可用经验证的独立 clone/bundle），不共享原仓库对象存储的可写引用、远端凭据或宿主配置。由 Worker 创建/核验，宿主只看到必要的容器内路径：

- 固定版本 Source 与 Skill：只读，包含所需 Git 定位能力；限制为显式授权来源与版本。
- Query：只暴露 Reader 已验证的页面/证据视图；不能直接暴露包含未发布页面的完整 Wiki checkout。
- Init/Ingest/Update：仅候选 Wiki、必要候选 Registry 和本 Run 的输出目录可写。生产 Wiki/Registry、Run Store、其他 Run、宿主 HOME 和 Docker socket 不可访问。Registry 写入范围必须符合具体 Skill 阶段。
- Skill 从固定 checkout 显式加载根入口及对应 `skills/wiki-*/SKILL.md`，保留 `docs/`、`profiles/`、`references/` 等相对结构与脚本依赖；不能回落到用户全局安装的同名 Skill。用真实宿主 POC 验证加载与文件访问，不预设所有 CLI 的发现目录相同。

CLI 自身的权限模式是纵深防御，外部 OS 隔离仍为执行前提。模型凭据、批准的网络目的地和 CLI 配置由部署方注入；不得将 Source 发送到未经组织批准的服务。不得自动运行安装、更新或授权命令，也不得在同一 Run 过程中切换宿主。取消/超时必须确认本地宿主终止；无法确认则保留中断状态和候选。

### 8.4 实施顺序与验收

1. 文件型执行工作区与产物回收：先用可信假宿主验证角色隔离、固定 Git 版本、产物归属、写入锁、禁止发布及失败保留。
2. Codex CLI 或部署方实际可用的 TRAE CLI 2.0：固定版本非交互 POC，验证 Skill 依赖、结构化结果、事件、终止与实际模型/认证。不得因只使用模拟进程而标为真实 CLI 已验收。
3. 在已验收宿主上执行 wiki-init → wiki-ingest，仅候选；再实现 wiki-lint 同上下文语义审核与独立人工发布。Lint 必须在同一调用/上下文中完成上游要求的两个阶段，不能用两个独立 exec 代替。
4. 第二个 CLI 复用相同工作区和治理契约，仅实现宿主差异；两个宿主通过相同的任务和产物验收测试。ACP、SDK/app-server 与长期会话管理按实际需求后置。

## 9. 取消、超时与中断恢复

- 取消是协作式请求，不代表回滚已经发生的文件或 Git 操作。
- 超时由服务端按操作配置，不接受浏览器任意放大的超时值。
- 取消或超时后保留 Run 事件、已生成产物和工作区检查点；先确认 Agent Host 是否仍在执行，再判断能否安全清理。
- Runner 启动时检查未完成 Run、执行租约和宿主会话。无法证明宿主仍在执行或已安全结束时，将 Run 标记为 `interrupted` 并要求恢复检查。
- 恢复必须复用原 `run_id`、候选、Binding 和进度记录。先检查实际 Git 历史、工作区和 Registry 产物，再决定继续、阻断或重新执行。
- Ingest / Update 不得因为 Run 失败就自动创建第二份候选。Query 等只读任务也必须先确认没有残留副作用再安全重试。
- Publication 使用自己的 Publication ID 和 Publication Progress；不能通过创建新 Run 绕过发布恢复规则。

Run Store 必须在启动外部执行前持久化任务和幂等信息，并持久化事件游标、执行租约、宿主会话标识和工作区引用。存储实现可以在开发阶段确定，但不能只依赖进程内存或易失队列。

## 10. 幂等与并发约束

- 同一 `idempotency_key` 与相同请求摘要重复提交，返回同一个 Run，不创建第二个任务。
- 同一幂等键对应不同请求摘要，返回 `IDEMPOTENCY_CONFLICT`。
- 每个写入型 Run 必须记录 Wiki 基础 commit；目标或候选基础版本变化时停止，不静默重基或合并。
- 同一 Change ID 的进度记录必须由单一写入者推进。
- Run 的事件、产物和恢复检查点使用稳定 ID；重试不得重复写入已完成产物或覆盖不可变记录。

## 11. 分阶段实施

### 11.1 已实现：Run Control Plane

- SQLite Run Store 位于授权工作区的 `runtime/state/runs.sqlite3`，使用 schema version 3（自动迁移 version 1/2）；POSIX 环境下数据库文件权限限制为 0600；不支持的版本或不完整数据库结构会失败关闭。
- `POST /api/v1/runs` 校验 operation-specific input、Knowledge Base 存在性和 Source Binding 引用，并保存请求及提交时的 Knowledge Base 配置快照。
- 同一 Knowledge Base 下，相同幂等键和请求摘要返回原 Run；相同幂等键对应不同请求时返回 `IDEMPOTENCY_CONFLICT`。
- `GET /api/v1/runs/{run_id}` 查询 Run；事件接口使用每个 Run 独立的递增 cursor 和 limit 分页。
- queued Run 可立即取消；starting / running Run 只记录 `cancel_requested`，必须由持有有效执行租约的 Runner 在安全检查点确认。
- Store 内部已提供 claim、heartbeat、progress、complete、fail、cancel acknowledgement 和过期租约中断标记能力，供后续 Runner 接入。
- **默认不启动 Worker。** 独立 Query Worker 可消费 Query；其他操作保持 `queued / awaiting_runner`。`runner_available` 对 Query 反映近期 Worker 心跳，不证明真实 CLI 宿主就绪。

### 11.2 已实现：Workspace Manager 基础模块

- `WorkspaceManager.prepare()` 为单个 Run 创建独立目录 `runtime/workspaces/<run_id>/`，拒绝复用已存在目录。
- Skill checkout 固定到配置的完整 commit SHA；Source、Wiki 和 Registry 必须由调用方传入已解析的完整 commit SHA，不在准备阶段追随可变 branch / tag。
- 每个仓库使用独立 detached Git Worktree；Source / Skill 通过只读文件权限位准备，Wiki / Registry 使用独立候选 Worktree。
- 每个 Run 写入 manifest，记录仓库角色、配置 Locator、相对目录、固定 commit 和访问模式；清理只接受符合 Run ID 的目录和 manifest 中白名单相对路径。
- 清理前检查符号链接，并通过原始仓库的 `git worktree remove` 移除登记的 Worktree；不接受浏览器传入清理路径。
- 内部 WorkspaceLifecycle 已连接 Run Store；无自动队列消费者、Agent Host 或新增 API。

**重要边界：** POSIX 只读权限位是基础防误写措施，不是对同一操作系统账户运行的恶意进程的安全隔离。Agent Host 接入前，必须再用独立低权限账户、容器 / mount namespace 或等效 OS sandbox 强制执行只读 Source / Skill 和候选写入边界。当前 Query 外部 Adapter 的隔离由部署方负责；内置 CLI 执行及候选 Workspace 强制隔离尚未实现。

### 11.3 后续实施

1. 接入实际 Worker 调度、租约续期和 OS sandbox，再验证 Agent Host。
2. **Agent Host Adapter**：先通过小型 POC 验证实际宿主能否固定 Skill commit、维持会话、提供事件和取消，再接入具体实现；不在 Web Core 中绑定某个 Agent 产品。
3. **只读 Query**：优先接入 `wiki-query`，验证端到端会话、引用和产物回收。
4. **候选工作流**：接入 Init、Ingest、Update、Lint、候选审核和进度恢复。
5. **独立 Publication**：最后接入人工批准后的显式授权、目标写入和安全恢复。

## 12. 明确不做

- 不在 Web 中重写或复制 Engineer LLM Wiki Skills；
- 不直接从 Web Backend 调用模型 API；
- 不允许浏览器提交任意 Shell、路径、Git remote 或环境变量；
- 不把 AI Review、人工批准和 Publication 混为一个状态；
- 不自动批准或自动发布；
- 不在尚未完成 Agent Host POC 前绑定 Codex、Claude Code 或其他具体宿主；
- 不实现远程多租户任务调度、非 Git Source Adapter、RAG 或向量数据库。

## Workspace 准备生命周期

内部调用 `WorkspaceLifecycle.claim_and_prepare()`：claim 后使用提交时配置解析版本，Query 必须通过 Published Snapshot 校验；SQLite 先登记准备计划，再创建 Worktree，成功标记 ready（Run 仍为 starting）。重复 claim 不会重新准备。同一 Run 已登记的 preparing / ready 状态不自动重试。`inspect()` 对照数据库、manifest、Git 身份及固定 HEAD 检查恢复元数据，不恢复 Agent 会话。仅允许显式清理已结束且已确认无活动宿主的 Query 工作区；写入候选、中断和不完整清理保留供人工核对。当前仅实现 Query 独立调度，不支持跨任务写入锁或冻结候选 Lint；未完成真实 Agent 和强制隔离验收前，不可用于真实 Agent 执行。


## Query Worker 第一阶段

已实现独立的 Wiki-only Query Worker、外部 JSON Adapter 协议、快照绑定结果持久化及 Web 问答入口。其执行范围、宿主限制、启动方式及验收要求见 [Query Worker 契约](query-worker.md)。通用外部 Adapter 保留固定规范/Profile 输入、快照绑定与引用校验。CLI 宿主、完整上游 Skill Runtime、强制 OS 隔离、Source 辅助查询和写入工作流仍待实现。
