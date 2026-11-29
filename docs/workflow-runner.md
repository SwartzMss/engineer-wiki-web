# Workflow Runner 执行契约

> 文档状态：执行架构设计基线；Run Control Plane 已实现，Agent Host、Workspace Manager 和 Skill 执行尚未实现  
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

Runner 与 Backend 可以同机部署，也可以作为独立本地进程。Agent Host 的具体产品、调用协议和进程模型尚未选定；必须通过 Adapter 隔离，不得让 Web API 依赖某个 Agent CLI 的命令行参数。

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

具体 Agent Host 未确定。Adapter 至少需要提供以下逻辑能力：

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

- SQLite Run Store 位于授权工作区的 `runtime/state/runs.sqlite3`，使用 schema version 2；POSIX 环境下数据库文件权限限制为 0600；支持从 schema version 1 原地迁移，其他不支持的版本或不完整数据库结构会失败关闭。
- `POST /api/v1/runs` 校验 operation-specific input、Knowledge Base 存在性和 Source Binding 引用，并保存请求及提交时的 Knowledge Base 配置快照。
- 同一 Knowledge Base 下，相同幂等键和请求摘要返回原 Run；相同幂等键对应不同请求时返回 `IDEMPOTENCY_CONFLICT`。
- `GET /api/v1/runs/{run_id}` 查询 Run；事件接口使用每个 Run 独立的递增 cursor 和 limit 分页。
- queued Run 可立即取消；starting / running Run 只记录 `cancel_requested`，必须由持有有效执行租约的 Runner 在安全检查点确认。
- Store 已提供 claim、heartbeat、progress、complete、fail、cancel acknowledgement 和过期租约中断标记；RunWorkspaceCoordinator 通过这些能力管理工作区生命周期。
- **当前没有常驻 Worker 消费队列，也没有 Agent Host**。新建 Run 保持 `queued / awaiting_runner`，API 明确返回 `runner_available: false`，不得将其描述为已经开始执行。

### 11.2 已实现：Workspace Manager 与 Run 生命周期集成

- `WorkspaceManager.prepare()` 为单个 Run 创建独立目录 `runtime/workspaces/<run_id>/`，拒绝复用已存在目录。
- Skill checkout 固定到配置的完整 commit SHA；Source、Wiki 和 Registry 必须由调用方传入已解析的完整 commit SHA，不在准备阶段追随可变 branch / tag。
- 每个仓库使用独立 detached Git Worktree；Source / Skill 通过只读文件权限位准备，Wiki / Registry 使用独立候选 Worktree。
- 每个 Run 写入 manifest，记录仓库角色、配置 Locator、相对目录、固定 commit 和访问模式；清理只接受符合 Run ID 的目录和 manifest 中白名单相对路径。
- 清理前检查符号链接，并通过原始仓库的 `git worktree remove` 移除登记的 Worktree；不接受浏览器传入清理路径。
- `WorkspaceManager.resolve_execution_plan()` 在 Claim 后将 Source selector、Wiki target branch 和 Registry HEAD 解析为完整 commit SHA；后续准备和恢复只使用这份固定计划，不重新追随分支。
- `RunStore` schema version 2 持久化 Execution Context、Workspace 状态、工作区相对路径、manifest SHA-256、清理状态和清理租约；不向 API 暴露本机绝对路径。
- 支持 `not_created → preparing → ready` 状态流转；manifest 生成后、SQLite ready 引用写入前发生进程中断时，可验证现有 manifest 和 Worktree 后补齐引用。
- `RunWorkspaceCoordinator.claim_next_run()` 将 Claim、固定 Revision、Workspace 准备、引用持久化和 Run running 串成一个 Worker 入口；重复轮询不会再次 Claim 同一个 Run。
- `recover_interrupted_run()` 只允许恢复拥有 ready Workspace 和 manifest 摘要的 Run；恢复时验证摘要、Knowledge Base / operation、仓库身份、固定 commit 和访问模式，复用原工作区，不重新解析 branch / tag。
- Run 完成、失败或确认取消后进入 `cleanup_pending`；独立清理租约支持超时接管和重试。清理失败会保留引用和错误，不会静默删除未知路径。
- Workspace Coordinator 暂时只 Claim `init`、`query`、`ingest`、`update`；Lint 需要绑定已冻结候选，当前继续留在队列中等待后续 Candidate / Lint 契约接入。
- 当前已实现的是 Worker 可调用的生命周期协调模块，不是后台 Worker 进程；Run API 不会自动 Claim，仍返回 `runner_available: false`。

**重要边界：** POSIX 只读权限位是基础防误写措施，不是对同一操作系统账户运行的恶意进程的安全隔离。Agent Host 接入前，必须再用独立低权限账户、容器 / mount namespace 或等效 OS sandbox 强制执行只读 Source / Skill 和候选写入边界。当前不宣称已经具备强隔离。

### 11.3 后续实施

1. **Worker 生命周期**：实现常驻 / 可启动的 Worker 进程，启动时调用待清理工作区重试，定期心跳并支持受控停机；当前只有可调用的 Coordinator。Coordinator 的 Claim 默认租约为 300 秒，执行期间 Worker 仍必须持续调用 heartbeat。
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
