# Engineer Wiki Web 总体架构

> 文档状态：架构与接口契约（逻辑目标及当前实现映射）  
> 适用范围：本地部署、多个工程知识库、Git-backed Source  
> 关联项目：[Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki)

## 1. 目标与边界

Engineer Wiki Web 是面向工程知识库的本地 Web 应用。它为工程师提供统一入口，用于浏览已发布 Wiki、查看页面关系、搜索知识、进行带来源引用的问答，以及管理知识入库、更新、审核和发布任务。

本项目不重新实现知识抽取和治理引擎。职责边界如下：

- **Engineer Wiki Web**：知识库配置、已发布知识的读取与展示、检索 / 图谱索引、用户交互、任务协调、审核界面和发布操作入口。
- **Engineer LLM Wiki**：唯一的知识模型和工作流规范来源，提供 Skills、Profiles、Source Adapter 契约、Claims / Evidence 模型、质量门禁、人工审核及发布恢复规则。
- **Workflow Runner**：在受控工作区调用固定版本的 Agent / Skill，管理执行生命周期并收集产物。它是 Web 与 Agent 宿主之间的执行边界，不是另一套 Wiki Core。
- **Source Repository**：保存原始代码、设计资料、规范、测试和配置。当前可执行来源路径为 Git Adapter。
- **Wiki Repository**：保存知识页面、来源清单、Claims / Evidence、页面来源映射、候选变更及已接受的 Wiki 历史。
- **Records Registry**：在候选快照之外保存不可变绑定、审核记录和发布恢复记录，供工作流交接、验证与审计。

### 1.1 首版目标

1. 一个 Web 实例管理多个 Knowledge Base。
2. 每个 Knowledge Base 绑定一个 Wiki 目标和一个或多个 Source。
3. 同一个 Git Source 可以被多个 Knowledge Base 复用；每个 Knowledge Base 独立绑定实际使用的 Source Revision。
4. 阅读、搜索和图谱使用同一个经过验证的已发布 Wiki 快照。
5. 问答调用现有 wiki-query Skill；入库和更新调用现有 Skills，并沿用上游 Lint、人工批准和显式发布流程。
6. 本地目录布局、配置入口、Registry 位置和 Runner 的访问边界清晰可配置。

### 1.2 当前能力边界

- 当前 engineer-llm-wiki 可执行的 Source Adapter 是 Git Adapter。
- 纯代码知识库、纯文档知识库和混合知识库均可采用 Git 仓库作为来源；例如，纯文档知识库可以使用只包含设计文档的 Git 仓库。
- 文档能否被读取和精确定位，仍取决于宿主环境和 Git Adapter 对具体来源单元的支持。独立的非 Git 文档 / 媒体来源 Adapter 尚未实现。
- code、spec-design 和 architecture-synthesis 是上游 Knowledge Profile，不是 Web 自己的解析器或知识 Schema。Profile 由上游 Skill 根据任务选择。
- 本文定义逻辑架构与接口契约，不把组件职责绑定为特定进程或技术框架。当前仓库已采用的技术栈、已实现能力和待实现能力见第 12 节；Runner 与 Agent Host 的具体集成方式仍待确定。

## 2. 设计原则

| 原则 | 约束 |
|---|---|
| 单一知识模型 | Page、Claim、Evidence、Source Manifest、Page-Source Map、Change Set 和状态语义以 engineer-llm-wiki 为准，Web 不复制定义 |
| 配置驱动 | Knowledge Base 通过配置关联 Source、Wiki、Skill 版本和 Registry，不把本机目录写死在代码中 |
| 版本固定 | 每次工作流都记录 Skill commit、Source Revision 和 Wiki 基础版本；分支名只是选择器，不是不可变版本 |
| 已发布优先 | 普通阅读、搜索、图谱和默认问答不读取未发布候选 |
| 候选隔离 | Ingest / Update 在隔离工作区产生候选，不直接修改已发布知识 |
| 派生索引 | 搜索和图谱索引由已验证发布快照构建，可删除并重建，不作为知识事实的权威存储 |
| 状态分离 | Runner 执行状态、Run outcome、Change Set 状态、Review 状态、Human Decision 和 Publication 状态分别记录 |
| 人工治理 | AI Review PASS 不等于人工批准；人工批准不等于发布授权 |
| 本地优先 | Source、Wiki、Skill 和 Registry 可分别检出，通过受控路径配置关联 |

## 3. 总体架构

### 3.1 逻辑组件图

~~~mermaid
flowchart TB
    User[工程师] --> Browser[Web 前端]
    Browser --> API[Web Backend]

    API --> KBConfig[Knowledge Base 配置]
    API --> Reader[Published Snapshot Reader]
    Reader --> Wiki[(Wiki Git Repository)]
    Reader --> Registry[(Records Registry)]
    Reader --> Index[(Search / Graph Index)]

    API --> Coordinator[Workflow Coordinator]
    Coordinator --> Runner[Workflow Runner]
    Runner --> AgentHost[受控 Agent 宿主]
    Skill[(固定版本 Engineer LLM Wiki Skills)] --> AgentHost
    AgentHost --> Sources[(只读 Source Git Repositories)]
    AgentHost --> Candidate[(隔离 Wiki Worktree / Candidate)]
    Runner --> Registry
    Runner --> Wiki

    Browser --> ReviewUI[Diff / Review / Publication UI]
    ReviewUI --> API
~~~

图中 Web Backend 和 Runner 是逻辑职责边界，不要求它们必须部署为独立服务器。首版可以在同一台机器运行不同进程；也可以在受控的本地 Agent 宿主中实现 Runner Adapter。

### 3.2 组件职责

| 组件 | 职责 | 不负责 |
|---|---|---|
| Web 前端 | Knowledge Base 选择、Wiki 阅读、搜索、图谱、问答、任务状态、Diff 和审核交互 | 直接访问任意本地路径、执行 Shell、修改 Wiki Git |
| Web Backend | 身份 / 权限检查、配置解析、请求校验、读取协调、任务提交、决策与发布授权入口 | 重新实现 Ingest、Query、Lint 或 Wiki 状态机 |
| Knowledge Base Config | 保存知识库与 Source / Wiki / Skill / Registry 的关联 | 保存 Claims / Evidence 或代替 Source Manifest |
| Published Snapshot Reader | 验证发布记录，读取指定 Wiki commit 中允许展示的知识 | 读取候选作为普通已发布知识 |
| Search / Graph Index | 从同一个已验证快照生成全文索引和页面关系索引 | 成为知识事实的唯一来源 |
| Workflow Coordinator | 将用户操作转换为有界任务，跟踪 Run 与 Change / Publication 记录的关联 | 自己推断或修改上游 Change Set 状态 |
| Workflow Runner | 在授权工作区准备版本、调用 Agent / Skills、收集日志和产物、管理并发与恢复 | 决定 Claim 是否为真、批准候选或自行授权发布 |
| Agent Host | 加载固定 commit 的 engineer-llm-wiki Skills 并执行任务 | 使用未固定版本的 Skill 或绕过 Skill 门禁 |
| Source Repository | 提供指定 Revision 的原始内容 | 被 Ingest / Query / Update 修改 |
| Wiki Repository | 保存规范 Wiki 内容和 Git 历史 | 保存候选外的可变执行进度 |
| Records Registry | 保存绑定包、阶段产物、决策、发布进度和回执 | 替代 Wiki 内容或创造第二套知识 Schema |

### 3.3 Web 与 Runner 的信任边界

- 浏览器只能提交 Knowledge Base ID、任务参数和允许的 Source ID / 相对范围，不能提交任意本机绝对路径、任意命令或任意工作目录。
- Backend 根据服务端 Knowledge Base 配置解析真实路径和授权范围，并在提交 Runner 前完成校验。
- Runner 只接受 Backend 解析后的任务上下文；不得信任浏览器传来的路径、Git remote、Skill 路径或执行命令。
- Agent 只能在 Runner 分配的隔离工作区内执行。Source 工作区只读，Wiki 候选工作区按任务授权写入。
- 只有独立的 Publication 操作可以触及已授权的 Wiki 目标分支；它必须再次验证快照、批准、发布授权和目标历史。

## 4. Knowledge Base 与核心对象

### 4.1 Knowledge Base 配置

Knowledge Base 是 Web 层的配置对象，用来描述一个可独立浏览、问答和维护的知识库。它不是上游新增的 Wiki Schema。

一个 Knowledge Base 至少包含：

| 字段 | 含义 |
|---|---|
| knowledge_base_id | Web 层稳定唯一标识 |
| display_name | 展示名称 |
| wiki.repository | Wiki Git 仓库在授权工作区内的 Locator |
| wiki.target_branch | 已接受知识的目标分支 |
| wiki.registry | 对应 Records Registry 的可移植 Locator |
| skill.repository | Engineer LLM Wiki 检出位置 |
| skill.commit_sha | 本 Knowledge Base 使用的完整 Skill commit SHA |
| sources[] | 一个或多个来源关联配置 |

Knowledge Base 与 Wiki 的关系为一对一；一个 Knowledge Base 可以关联多个 Source。多个 Knowledge Base 可以引用同一个 Source 仓库，但分别配置自己的 Revision 选择策略和 Wiki 目标。

### 4.2 Source 关联配置

Web 层的 Source 关联配置用于授权和定位来源，不取代上游 Source Manifest。

| 字段 | 含义 |
|---|---|
| source_binding_id | 当前 Knowledge Base 内稳定的配置关联 ID |
| adapter | 当前首版为 git |
| repository | 授权工作区内的仓库 Locator |
| revision_selector | 配置使用的分支、标签或完整 commit SHA |
| source_id | Init 后与 Source Manifest 中稳定 Source ID 对应；未初始化时可为空 |
| access | 首版固定为 read_only |

Revision 规则：

1. 配置中的 branch / tag 是选择器，不是 Evidence 使用的不可变 Revision。
2. 每次任务开始前，Runner 将选择器解析为完整 Git commit SHA，并把实际 source_id / revision_id 写入运行上下文和上游产物。
3. 如果配置指定了完整 commit，则必须精确检出该 commit；不可访问或不匹配时停止，不得静默回退到最新版本。
4. 同一个 Source 被多个 Knowledge Base 使用时，各自的任务上下文可以绑定不同 commit；不得因为共享仓库就混用 Revision。

### 4.3 核心对象及关系

~~~mermaid
erDiagram
    KNOWLEDGE_BASE ||--|| WIKI_TARGET : owns
    KNOWLEDGE_BASE ||--o{ SOURCE_BINDING : uses
    SOURCE_BINDING }o--|| SOURCE_REPOSITORY : points_to
    KNOWLEDGE_BASE ||--o{ WORKFLOW_RUN : starts
    WORKFLOW_RUN ||--o| CHANGE_SET_REF : may_produce
    CHANGE_SET_REF ||--o| SNAPSHOT_BINDING_REF : frozen_by
    CHANGE_SET_REF ||--o| LINT_REPORT_REF : checked_by
    CHANGE_SET_REF ||--o| HUMAN_DECISION_REF : decided_by
    CHANGE_SET_REF ||--o| PUBLICATION_REF : published_by
    WIKI_TARGET ||--o{ PUBLISHED_SNAPSHOT : exposes
~~~

| 对象 | 所属层 | 说明 |
|---|---|---|
| Knowledge Base | Web | 配置对象，关联 Wiki、Sources、Skill commit 和 Registry |
| Source Binding | Web 配置 | Knowledge Base 到 Source 仓库的授权关联；不是 Source Manifest 记录 |
| Workflow Run | Web / Runner | 一次 Query、Ingest、Update 或 Lint 的执行记录 |
| Change Set | Engineer LLM Wiki | 上游规范候选变更记录；Web 只保存其引用和读取其状态 |
| Snapshot Binding | Engineer LLM Wiki Registry | 候选快照的不可变绑定，包含精确候选、Diff、来源版本等校验信息 |
| Lint Report | Engineer LLM Wiki Registry | 统一确定性检查与 AI Review 报告 |
| Human Decision | Engineer LLM Wiki Registry | 绑定精确候选和审核包的不可变人工决策 |
| Publication Record | Engineer LLM Wiki Registry | 发布进度、观察到的目标 commit 和完成回执 |
| Published Snapshot | Web 派生视图 | Wiki 仓库身份、精确 commit 及逐项验证通过的发布记录集合；不是新的上游知识 Schema |

### 4.4 状态归属

必须区分以下状态，不能用一个 status 字段混合表达：

| 状态 | 权威来源 | Web 的处理方式 |
|---|---|---|
| Runner execution status | Runner | 表示任务排队、运行、中断或结束 |
| Run outcome | 上游工作流报告 | 原样展示 PASS / PARTIAL / BLOCKED / FAIL |
| Change Set status | engineer-llm-wiki 状态机及进度记录 | 读取并展示，不自行定义或推断 |
| Review execution / decision | 统一 Lint Report | 分开显示执行状态与 PASS / REVISE / REJECT 决策 |
| Human Decision | 不可变人工决策记录 | 显示 approve / request_changes / reject 及绑定信息 |
| Publication completion | Publication Record 与目标 Git 历史 | 只有完成回执及目标历史均验证通过才显示已发布 |

Runner 可以定义自己的执行状态，例如 queued、running、cancel_requested、cancelled、interrupted、completed、failed。这些值只描述执行过程，不得写入或替代上游 Change Set 状态。completed 也不意味着 Run outcome 为 PASS。

## 5. 数据存储与 Registry 边界

### 5.1 数据归属

| 存储 | 规范内容 | 是否可重建 |
|---|---|---|
| Knowledge Base 配置 | Web 层知识库、路径授权、Source 关联和 Skill commit | 可从配置备份恢复 |
| Source Git Repository | 原始工程代码、设计文档、规范、测试及配置 | 不由 Web 重建 |
| Wiki Git Repository | wiki/ 页面、Source Manifest、Claims / Evidence、Page-Source Map、Change Set 和已接受历史 | 不应从索引反推；以 Git 历史为准。当前规范存储代际为 Source Manifest v4、Evidence v2、Page-Source Map v2；不支持自动回退或迁移 |
| Records Registry | Snapshot Binding、候选 patch、Lint Report、Human Decision、Change Progress、Publication Plan / Progress / Event 等 | 不可随意丢弃；必须持久化并可验证 |
| Web Runtime Store | 用户 / 会话配置、Run 查询投影、任务事件游标、索引元数据等 Web 运行数据 | 可按持久产物和 Git 状态恢复或重建 |
| Search / Graph Index | 从某个已验证发布快照派生的搜索文档和关系边 | 可删除并从对应快照重建 |

Web Runtime Store 不得成为 Change Set、Review 或 Publication 状态的第二权威来源。它可以缓存状态投影，但必须能追溯到 Runner 事件、上游记录和 Git 目标历史。

### 5.2 Records Registry

engineer-llm-wiki 要求 Snapshot Binding 和发布进度位于候选快照之外的持久化 Registry。Web 必须遵循上游的记录格式和恢复约定，不另造 Registry Schema。

当前默认布局可采用 Wiki 仓库同级的 <wiki-name>-records/：

~~~text
product-a-wiki/
└── wiki/
    └── ...

product-a-wiki-records/
├── registry.yaml
├── bindings/
│   └── <binding-id>/
│       ├── binding.yaml
│       ├── candidate.patch
│       └── ...
├── changes/
│   └── <change-id>/
│       ├── progress.yaml
│       ├── lint-report.md
│       └── human-decision.yaml
├── authorizations/
│   └── <authorization-id>.yaml
└── publications/
    └── <publication-id>/
        ├── progress.yaml
        ├── publish-event.yaml
        └── ...
~~~

上图表示职责和推荐布局；具体文件以 engineer-llm-wiki 当前模板和实际运行产物为准，不得为了匹配 Web 目录图而重命名上游规范记录。

Registry 必须满足：

- registry.yaml 能标识 Registry 身份及其对应 Wiki 仓库。
- Binding 包不可变；字节变化必须使用新 Binding ID。
- changes/<change-id>/progress.yaml 保存候选外的工作流进度和阶段产物引用。
- 人工决策记录必须不可变，并绑定 snapshot_binding_ref、绑定摘要、精确 Diff、来源 Revision 和统一 Lint Report。
- 发布授权与 Human Decision 分开记录；批准本身不触发发布。
- publications/<publication-id>/progress.yaml 在目标副作用前创建，重试复用同一 Publication ID。
- 只有实际目标最终化 commit、发布事件及完成检查点均验证通过，completed 才能为 true。
- Registry 写入需要稳定身份、原子更新和单写者约束；不能确定唯一写入者时必须停止。

Web 可以为 Registry 提供本地路径映射或共享 Locator，但不能只把生成者机器上的绝对路径写入可移植记录。

## 6. 本地部署与工作区布局

### 6.1 推荐目录布局

~~~text
engineering-wiki/
├── engineer-wiki-web/             # Web 应用代码
├── engineer-llm-wiki/             # 固定 commit 的 Skill 仓库
├── sources/                       # 一个或多个只读 Git Source
│   ├── product-a-code/
│   ├── product-a-design/
│   └── qnx-docs/
├── knowledge/                     # Wiki 与其同级 Registry 分别独立检出
│   ├── product-a-wiki/
│   ├── product-a-wiki-records/
│   ├── qnx-wiki/
│   └── qnx-wiki-records/
└── runtime/                       # 非权威运行数据
    ├── config/
    │   └── knowledge-bases.yaml
    ├── state/
    ├── indexes/
    ├── logs/
    └── workspaces/                # Runner 隔离 worktree / 临时工作区
~~~

实际部署可以使用不同目录，但必须通过配置映射到授权工作区。不能依赖固定的用户 home 路径或把本机绝对路径写进 Wiki 内容。

### 6.2 Knowledge Base 配置示例

以下为 Web 层配置示意，不是 engineer-llm-wiki 的 Source Manifest Schema：

~~~yaml
schema_version: 1

knowledge_bases:
  - knowledge_base_id: product-a
    display_name: Product A 工程知识库

    wiki:
      repository: knowledge/product-a-wiki
      target_branch: main
      registry: knowledge/product-a-wiki-records

    skill:
      repository: engineer-llm-wiki
      commit_sha: "<full-skill-commit-sha>"

    sources:
      - source_binding_id: product-a-code
        adapter: git
        repository: sources/product-a-code
        revision_selector: refs/heads/main
        source_id: null
        access: read_only

      - source_binding_id: product-a-design
        adapter: git
        repository: sources/product-a-design
        revision_selector: "<full-source-commit-sha>"
        source_id: null
        access: read_only
~~~

配置规则：

- repository 和 registry 只允许解析到管理员授权的工作区根目录内。
- revision_selector 可以是 branch、tag 或 commit；每次运行都必须解析并记录实际完整 commit SHA。
- source_id: null 仅表示尚未通过 Init 解析稳定身份；运行时不能把 null 当作有效 Source ID。
- Skill 必须固定到完整 commit SHA。更新 Skill 版本属于明确配置变更，不随默认分支自动漂移。
- 配置文件不得保存访问令牌、SSH 私钥或其他凭据。
- 一个 Knowledge Base 只有一个 Wiki 目标；如需不同知识目标或独立发布历史，应建立不同 Knowledge Base。

### 6.3 Backend 与 Runner 部署边界

Backend 负责接收和校验 Web 请求；Runner 负责需要本地仓库访问、Agent 执行和 Git 操作的任务。二者可以同机部署，但 Runner 的操作权限应独立收敛。

Runner 至少需要：

- 读取授权的 Skill checkout，并校验配置的 Skill commit。
- 读取授权 Source checkout，并精确检出指定 Revision。
- 在隔离目录创建 Wiki candidate worktree，不修改用户当前工作区。
- 按任务类型调用指定 Skill。
- 读写授权的 Records Registry。
- 仅在独立 Publication 操作中，按明确授权更新目标 Wiki 分支。

Runner 不需要拥有所有 Source remote 的写权限。Source 始终只读；普通 Ingest / Update 也不应直接写目标发布分支。

## 7. 核心工作流

### 7.1 Knowledge Base 初始化与版本解析

1. Backend 根据 knowledge_base_id 读取配置，校验每个目录 Locator 都位于授权工作区内。
2. Runner 检查 Wiki、Source、Skill 和 Registry 的仓库身份及可访问性。
3. 校验 Skill checkout 与配置的完整 commit SHA 一致。
4. 将每个 Source 的 revision selector 解析为不可变 commit SHA；无法精确解析时停止。
5. 首次初始化时调用上游 Init 能力，建立 Source Manifest 等规范产物。
6. 将解析结果和访问限制记录在 Run 上下文中。后续任务必须使用明确解析的 Source ID / Revision ID。

### 7.2 Query：只读知识问答

1. 用户选择 Knowledge Base 并提交问题。
2. Backend 解析当前可用的 Published Snapshot。
3. Reader 校验目标 Wiki commit，以及该快照中每个拟展示 Change Set 的发布回执。
4. Runner 使用配置的 Skill commit 调用 wiki-query，并传入已发布 Wiki 及问题范围。
5. 默认只读取已发布 Wiki。只有当问题需要来源核验且用户具备相应来源访问权限时，才读取 Manifest 中绑定的精确 Source Revision。
6. 返回答案、Wiki 页面引用、Claim / Evidence 引用和不确定性；来源核验结果必须保留原始 Source Revision 与 Locator。

Query 默认不修改 Wiki。若未来提供 Query Capture，应将其作为明确的候选知识变更入口，遵循上游完整门禁，不得混入普通只读问答。

### 7.3 Ingest / Update：生成候选

1. 用户选择 Knowledge Base，提交知识目标、问题或有界更新范围。
2. Backend 校验 Source ID 和允许的相对路径范围；Runner 解析并固定实际 Source Revision、Skill commit 和 Wiki 基础 commit。
3. Runner 在隔离 worktree 中准备候选 Wiki；Source checkout 只读。
4. Agent Host 加载固定版本的 engineer-llm-wiki，执行 wiki-ingest 或 wiki-update。
5. 上游 Skill 根据问题选择最小 Profile 集合，产生 Claims / Evidence、页面、Map 和 Change Set；Web 不推断 Profile，也不重新抽取 Schema。
6. 候选冻结后，按上游 snapshot-binding.md 创建候选外不可变 Snapshot Binding，并保存精确候选、Diff、Manifest 摘要和来源版本。如本次变更包含发布意图，Publication Plan 必须在人工审核前纳入该 Binding；candidate-only / review-only 任务不创建发布计划。
7. 对该精确候选调用一次 wiki-lint。它先执行确定性检查，再在同一 Agent 上下文完成 AI Review；不得把同上下文自审描述为独立验证。
8. 保存统一 Lint Report 和 Change Progress。将候选 Diff、报告、来源版本和限制返回 Web。
9. 候选进入人工审核界面。一次人工决策针对一个精确 Change Set / 快照，而不是逐页重复确认。

如果候选变化、来源版本变化或审核范围变化，必须重新绑定并执行适用的门禁；不能复用旧 PASS 或旧批准。

### 7.4 人工审核与批准

审核界面至少展示：

- Change Set 的目的和影响范围；
- 精确候选 Diff 与基础 / 候选 Wiki commit；
- 统一 Lint Report 的确定性检查和 AI Review 结果；
- 重要 Claim 与 Evidence 的对应关系；
- Source ID、Revision ID 和可重新打开的 Locator；
- Unknown、冲突、未检查范围和未解决问题；
- 受影响页面及依赖影响；
- 上一次决策和修改请求（如有）。

审核者针对精确快照执行 approve、request_changes 或 reject。决策记录必须包含上游模板要求的 Binding 引用 / 摘要、Diff、Manifest、来源 Revision、Lint Report、审核者、时间和理由。

Web 不能仅凭按钮点击修改 Change Set YAML 中的状态字段。应生成不可变 Human Decision 记录，并按上游 Change Progress 规则推进外部进度。冻结候选和绑定包保持不变。

### 7.5 显式发布与恢复

批准和发布是两个独立操作。只有用户再次明确要求发布，并确认目标仓库、分支和操作范围后，Backend 才能创建精确的发布授权记录。

Runner 发布前必须验证：

1. Snapshot Binding 和候选重建结果；
2. 统一 Lint Report 与 AI Review 结果；
3. 针对相同 Binding 的人工 approve；
4. 审核过的 Publication Plan；
5. 独立的明确发布授权；
6. 目标仓库身份、分支和预期起始 commit。

随后严格遵循上游 publication-recovery.md：

- 在目标副作用发生前创建并持久化 Publication Progress。
- 先准备并记录内容 commit，再执行经过计划约束的目标更新。
- 只执行 Publication Plan 中声明的精确元数据转换和产物归档。
- 目标更新后重新读取实际 Git 历史和产物，不能只相信命令退出码。
- 写入或复用唯一发布事件，并在验证完成后最后设置 completed: true。
- 中断重试必须复用同一 Publication ID，从实际目标历史和进度记录恢复；不得重复 merge / apply 或创建第二个发布事件。

Web 只有在 Publication Record 的绑定匹配、completed: true，且 observed_finalization_commit 已在选定目标历史中验证后，才将对应知识视为已发布。发布失败或未完成的候选必须保持不可见。

## 8. 阅读、搜索与图谱

### 8.1 Published Snapshot

Published Snapshot 是 Web 的读取视图，不是上游新增 Schema。它至少由以下信息共同确定：

- Wiki Repository 身份；
- 精确 Wiki commit SHA；
- 该 commit 中各 Change Set 对应的 Publication Record 引用；
- 每个 Publication Record 的 Binding 摘要、完成状态和目标历史验证结果。

不能仅凭页面 content_status: accepted、Change Set status: published 或 Git commit 存在就认定可见。每个 Change Set 都必须有匹配的 publication_record_ref；回执中的 Binding 引用 / 摘要必须匹配，completed 必须为 true，且 observed_finalization_commit 必须在选定目标历史中验证通过。

Reader 还必须校验 Wiki 工作区使用的规范存储代际：Source Manifest v4、Evidence v2 和 Page-Source Map v2。必需产物缺失、版本不受支持或记录版本不匹配时，不得自动迁移或回退；受影响范围应阻止读取并明确报告。

若某个 Change Set 的发布回执缺失、损坏、未完成或目标历史不匹配，应隐藏该变更拥有的页面；其他无关且已验证的发布知识仍可查询。stale 或 contradicted 知识不得作为无条件的当前事实展示。

### 8.2 阅读器

阅读器从已验证快照读取 Markdown 页面、目录、索引和来源引用。页面展示应区分：

- 当前已发布且证据有效的内容；
- stale、contradicted 或受限的内容；
- 仅存在于候选 / 审核流程中的内容（普通阅读视图不展示，可在任务审核界面查看）。

Evidence 展示应包含 Source 名称、不可变 Revision 和 Adapter Locator。Git 行范围的目标行为是跳转到固定 commit 的文件 / 行位置，不能把 branch URL 当成固定证据位置。当前 Reader 已展示原生 Locator，但 Source 文件内容和行级预览尚未实现。

### 8.3 搜索索引

首版使用从已验证 Published Snapshot 派生的本地 SQLite FTS5 全文索引，不引入 Embedding、向量数据库、RAG 或独立搜索服务。针对中文与英文混合工程知识，优先使用 FTS5 trigram tokenizer；短查询及 FTS5 / trigram 不可用时，使用字面子串扫描回退，保证跨 SQLite 构建的结果语义一致。

索引按 Knowledge Base 隔离，存放于授权 Workspace 的 runtime/search-index/ 下；索引只包含 Reader 已验证可见页面的标题、正文、Claims、Evidence 摘要和 Source 名称。索引是可删除、可重建的派生缓存，不是知识事实来源。

索引元数据必须绑定：

- Knowledge Base ID；
- Wiki Repository 身份和精确 commit SHA；
- Reader 计算的 snapshot_id（包含已验证发布记录集合和可见页面集合）；
- 索引构建时间和索引版本。

每次搜索先验证当前 Published Snapshot，再比较索引元数据；快照或索引版本不匹配时必须重建。重建必须事务化，失败不得暴露半成品。分页请求可携带 snapshot_id；当前快照变化时返回冲突，不能混用不同快照的结果。完整索引结构、中文匹配、API 参数和响应见 [搜索与导航契约](search-and-navigation.md)。

### 8.4 页面关系图

首版只从已发布 Markdown 页面中的内部交叉引用构建可点击的页面关系图。节点对应当前快照中的可见 Wiki 页面；有向边对应可解析的内部页面链接，并保留来源、目标、链接文本和锚点。

目标不存在、不可见或链接无法解析时，作为断链 / 不可用引用处理，不创建虚构节点。外部链接、mailto 和图片不作为页面关系。代码调用、运行时通信、依赖或概念关系不是普通页面链接；只有在 Wiki 中存在明确关系类型、端点和 Evidence 支撑时，才作为独立关系层展示。

搜索、阅读和图谱必须使用同一个 Published Snapshot 标识，避免页面内容来自一个 commit、图谱来自另一个 commit。实现细节见 [搜索与导航契约](search-and-navigation.md)。

## 9. Web API 与 Runner 接口契约

本节定义首版逻辑契约。Web 前端到 Backend 可以映射为版本化 HTTP API；Backend 到 Runner 可以通过本地进程、IPC、HTTP 或 Agent 宿主适配器实现。具体传输协议和 Agent SDK 暂不固定。

### 9.1 通用约定

Runner 的执行生命周期、Agent Host Adapter、Run Store、工作区隔离和恢复要求见 [Workflow Runner 执行契约](workflow-runner.md)。本节定义与该契约配套的 Web API 和逻辑接口。

- API 版本前缀建议为 /api/v1。
- 所有请求使用稳定的 knowledge_base_id、run_id、change_id 等标识，不暴露本地绝对路径。
- 时间使用带时区的 ISO 8601。
- 所有异步操作返回稳定 ID，客户端通过状态 / 事件接口查询进度。
- 任务输入必须有界；Source 路径为仓库相对路径，并在服务端按配置校验。
- Runner 的所有产物引用都必须包含 Registry 相对 Locator 或授权 Artifact Locator，以及内容摘要；不返回不受控的本机文件路径。
- 读操作必须绑定 Published Snapshot；写操作必须绑定授权 Knowledge Base、Source Revision 和 Wiki 基础版本。

### 9.2 Web Backend 对外接口

| 方法与路径 | 用途 | 约束 | 当前状态 |
|---|---|---|---|
| GET /api/v1/health | 服务健康状态 | 不暴露本机路径或凭据 | 已实现 |
| GET /api/v1/knowledge-bases | 列出已配置知识库 | 只返回配置摘要和校验状态 | 已实现 |
| GET /api/v1/knowledge-bases/{knowledge_base_id} | 读取 Knowledge Base 详情 | 不暴露凭据或任意本机路径 | 已实现 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/snapshot | 获取当前 Published Snapshot | 返回已验证 Wiki commit 和快照标识 | 已实现 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id} | 读取页面 | 仅返回当前快照中可见页面 | 已实现 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/search?q=... | 全文搜索 | SQLite 派生索引；支持 limit / offset、page_type、content_status、source_id；分页绑定 snapshot_id | 已实现 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/graph | 获取页面交叉引用图 | 仅包含当前快照可见页面和可解析 Markdown 内部链接；支持中心页面、方向和深度 | 已实现 |
| GET /api/v1/changes/{change_id} | 读取候选审核摘要 | 返回 Change Set、Binding、Diff 和 Lint Report 的已验证引用 | 待实现 |
| POST /api/v1/runs | 创建 Init / Query / Ingest / Update / Lint 任务 | 校验输入、Source Binding 引用并幂等持久化；当前不执行 Skill | 已实现（仅 Control Plane） |
| GET /api/v1/runs/{run_id} | 查询任务状态和结果摘要 | 返回 Runner 生命周期、Run outcome、Review 和上游 Change 引用 | 已实现 |
| GET /api/v1/runs/{run_id}/events?cursor=... | 读取增量事件 / 日志引用 | SQLite 追加事件；单调递增 cursor，支持 limit 分页 | 已实现 |
| GET /api/v1/artifacts/{artifact_id} | 读取已授权任务产物 | 校验所属用户、Knowledge Base、Registry 和摘要 | 待实现 |
| POST /api/v1/runs/{run_id}/cancel | 请求取消任务 | queued 任务立即取消；starting / running 任务记录协作式取消请求 | 已实现 |
| POST /api/v1/changes/{change_id}/decisions | 记录人工决策 | 必须绑定精确 Binding、Lint Report 和候选范围 | 待实现 |
| POST /api/v1/publications | 发起独立发布操作 | 必须有已验证 approve、Publication Plan 和明确授权 | 待实现 |

Run 相关接口当前仅实现 Control Plane：持久化请求、幂等、状态 / 事件读取和取消请求。尚无 Runner Worker 或 Agent Host，因此新建 Run 保持 queued，不会调用任何 Skill。人工决策、产物读取和 Publication 接口仍未实现。

### 9.3 创建任务请求

示例：请求对一个知识库执行 Ingest。

~~~json
{
  "contract_version": "1",
  "idempotency_key": "client-generated-stable-key",
  "knowledge_base_id": "product-a",
  "operation": "ingest",
  "input": {
    "goal": "梳理产品 A 的主要模块和核心执行流程",
    "source_scope": [
      {
        "source_binding_id": "product-a-code",
        "paths": ["src/", "include/"]
      }
    ]
  }
}
~~~

Backend 根据 knowledge_base_id 读取服务端 Knowledge Base 配置，并将配置快照与 Run 请求一起持久化；客户端不能通过请求体覆盖 Source、Wiki、Registry、Skill 配置，也不能指定任意 Agent 命令。当前 Control Plane 尚不解析 Git Revision、不创建 Worktree，也不调用 Skill；这些步骤由后续 Runner / Workspace Manager 在执行前完成。

未来 Runner 接收的是解析后的执行上下文，至少包含：

- run_id、knowledge_base_id、operation 和请求摘要；
- 固定的 Skill repository + commit SHA；
- Source ID 和实际不可变 Revision ID 列表；
- Wiki Repository 身份、基础 commit 和隔离 worktree 引用；
- Registry 身份和可移植 Locator；
- 有界任务目标、允许的 Source 相对路径及权限上下文。

### 9.4 Runner 逻辑接口

以下为逻辑接口，不要求采用特定进程通信协议；具体执行约束见 [Workflow Runner 执行契约](workflow-runner.md)。

| 操作 | 输入 | 输出 / 行为 |
|---|---|---|
| submit(request) | 已由 Backend 解析并授权的任务上下文、幂等键 | 返回稳定 run_id 和初始执行状态 |
| get_run(run_id) | Run ID | 返回执行状态、当前阶段、Run outcome、上游 Change 引用和产物引用 |
| list_events(run_id, cursor) | Run ID、事件游标 | 返回后续事件和下一游标 |
| get_artifact(artifact_ref) | 已授权产物引用 | 返回内容或受控下载流，并验证摘要 |
| request_cancel(run_id) | Run ID | 在安全检查点请求协作式取消 |
| publish(request) | 精确 Change / Binding / Decision / Plan / Authorization / Target 引用 | 执行上游发布恢复契约并返回 Publication Record 引用 |

publish 是独立高权限操作，不是普通 Run 的自动后处理。它必须验证独立授权记录，不能仅凭 Human Decision: approve 执行。

### 9.5 Run 状态与结果结构

Run 查询结果示意：

~~~json
{
  "run_id": "run-...",
  "knowledge_base_id": "product-a",
  "operation": "ingest",
  "execution_status": "completed",
  "stage": "finished",
  "outcome": "PASS",
  "resolved_context": {
    "skill_commit_sha": "<full-sha>",
    "wiki_base_commit": "<full-sha>",
    "source_revisions": [
      {
        "source_id": "<source-id>",
        "revision_id": "<full-git-commit-sha>"
      }
    ]
  },
  "change": {
    "change_id": "<change-id>",
    "status": "pending_human_review",
    "snapshot_binding_ref": {
      "registry_id": "<registry-id>",
      "binding_id": "<binding-id>",
      "record_path": "bindings/<binding-id>/binding.yaml"
    },
    "lint_report_ref": "<registry-artifact-ref>"
  },
  "artifacts": [
    {
      "artifact_id": "artifact-...",
      "kind": "candidate-diff",
      "sha256": "<sha256>",
      "locator": "<authorized-artifact-locator>"
    }
  ]
}
~~~

execution_status 是 Runner 生命周期；outcome 使用上游 Run outcome 语义；change.status 只能从上游 Change Progress / Change Set 记录读取。示例值不是新的统一状态机定义。

### 9.6 人工决策与发布请求

人工决策请求必须引用精确审核对象：

~~~json
{
  "contract_version": "1",
  "change_id": "<change-id>",
  "snapshot_binding_ref": {
    "registry_id": "<registry-id>",
    "binding_id": "<binding-id>",
    "record_path": "bindings/<binding-id>/binding.yaml"
  },
  "snapshot_binding_sha256": "<binding-sha256>",
  "lint_report_id": "<lint-report-id>",
  "lint_report_digest": "<lint-report-sha256>",
  "decision": "approve",
  "comments": "审核精确候选 Diff 和必需证据后批准。"
}
~~~

reviewer 和时间戳由 Backend 根据已认证用户和服务端时钟写入，不接受客户端伪造。决策记录还必须包含上游模板规定的基础 / 候选 commit 或 Diff、页面范围、Manifest 摘要和 Source Revision 列表。Backend 应从已验证的候选和 Lint 产物中解析这些字段，不要求浏览器自行拼装权威审核记录。

独立发布请求示意。调用 POST /api/v1/publications 本身就是用户在审核完成后对精确目标执行发布的明确确认：

~~~json
{
  "contract_version": "1",
  "idempotency_key": "publication-request-key",
  "change_id": "<change-id>",
  "snapshot_binding_ref": {
    "registry_id": "<registry-id>",
    "binding_id": "<binding-id>",
    "record_path": "bindings/<binding-id>/binding.yaml"
  },
  "snapshot_binding_sha256": "<binding-sha256>",
  "human_decision_ref": "<immutable-human-decision-ref>",
  "publication_plan_ref": "<bound-publication-plan-ref>",
  "target": {
    "repository_id": "<wiki-repository-id>",
    "branch": "main",
    "expected_commit": "<approved-target-base-sha>"
  }
}
~~~

Backend 收到该发布确认后，必须先验证同一 Binding 的 approve、已绑定 Publication Plan 和目标信息，再以当前认证用户、服务端时间、精确候选 / 计划 / 目标和预期起始 commit 创建不可变的 publication authorization 记录。Backend 随后把生成的 publication_authorization_ref 传给 Runner.publish；发布响应应返回该授权引用、Publication ID 和进度记录引用。不得用一个可由浏览器任意设置的 authorized: true 布尔值代替授权记录。该接口当前尚未实现。

### 9.7 错误语义

| 错误类别 | 含义 | 是否允许自动重试 |
|---|---|---|
| INVALID_KB_CONFIG | Knowledge Base 配置缺失或格式错误 | 否，修正配置后重试 |
| PATH_NOT_ALLOWED | 路径超出授权工作区 | 否 |
| REVISION_UNRESOLVED | Source / Skill / Wiki Revision 无法精确解析 | 否，明确版本后重试 |
| SKILL_VERSION_MISMATCH | 实际 Skill commit 与配置不一致 | 否 |
| WORKSPACE_BUSY | 同一写入目标存在冲突任务 | 可在释放锁后重试 |
| SNAPSHOT_INVALID | Binding、候选重建或摘要校验失败 | 否，按上游恢复 / 新候选流程处理 |
| PERMISSION_DENIED | 用户或 Runner 缺少所需权限 | 否 |
| RUNNER_UNAVAILABLE | Agent 宿主或 Runner 暂不可用 | 只读任务可安全重试；写任务先检查已有产物 |
| IDEMPOTENCY_CONFLICT | 相同幂等键对应不同请求内容 | 否，使用新请求键 |
| PUBLICATION_BLOCKED | 批准、授权、计划或目标历史验证失败 | 否，先解决阻断条件 |

错误响应还应包含稳定错误码、简短说明、可恢复性、关联 run_id（如有）和安全的下一步建议。不得把命令输出中的凭据或敏感路径直接返回浏览器。

## 10. 并发、幂等与失败恢复

### 10.1 幂等

- 同一 idempotency_key 和相同请求摘要重复提交，返回同一个 Run，不创建重复任务。
- 同一幂等键对应不同请求摘要，返回 IDEMPOTENCY_CONFLICT。
- 发布请求的幂等键绑定精确 Change、Binding、Human Decision、Publication Plan 和目标；同键重试返回同一 Publication 结果，不得创建第二个 Publication ID。
- Query 是只读任务，可在确认无副作用后重试。
- Ingest / Update 中断后，先检查 Change Set、Snapshot Binding、Change Progress 和已生成报告；不得仅因 Run 失败就重新生成一套候选。
- Publication 重试必须复用原 Publication ID 和进度记录，先观察实际 Git 目标状态，再执行缺失步骤；禁止重复纳入内容或重复写发布事件。

### 10.2 并发控制

- 对同一 Wiki 目标的候选写入使用互斥或等效的并发控制，避免两个任务基于同一旧基础版本覆盖对方。
- Query、阅读和搜索可并行读取不可变发布快照。
- 每个 Change ID 的 Registry 进度由单一写入者推进；每个 Publication ID 的目标更新也只能有一个 Publisher。
- 同一目标分支的 Publication 必须串行，并使用预期 commit / compare-and-swap 约束，目标意外变化时停止而不是静默合并。
- Source 工作区只读，可按精确 Revision 复用；不得让并发任务共享可变候选工作区。

### 10.3 取消与中断

取消是协作式请求，不承诺强制终止任意 Agent 进程，也不代表回滚已经发生的 Git 操作。

- Query 可在安全时取消。
- Ingest / Update 在安全检查点停止，保留已生成的候选和运行记录；后续恢复先验证来源版本、Wiki 基础版本和 Registry 产物。
- Lint 不得在报告未完整写入时标记完成。
- Publication 一旦进入目标副作用阶段，不允许通过强制终止来模拟回滚；必须按 Publication Progress 和实际 Git 历史恢复或阻断。
- 服务重启后，Runner 根据持久化 Run 事件、Change Progress、Publication Progress 和目标 Git 历史恢复；不得只依赖内存任务队列。

## 11. 安全与权限

### 11.1 路径与工作区

- 配置的 Source、Wiki、Skill 和 Registry 路径必须位于管理员配置的授权根目录内。
- 路径规范化后再次检查；拒绝 .. 路径逃逸、未授权符号链接和通过挂载点绕过授权边界的路径。
- 浏览器不提供本机绝对路径；Backend 只接受已配置的 Knowledge Base ID 和仓库相对范围。
- 每个候选任务使用独立 worktree / 临时工作区；不修改用户当前 checkout、暂存区或未提交文件。
- Runner 以非特权账户运行，不要求 root 权限。

### 11.2 Git 与凭据

- Source 仓库始终只读。
- 普通 Ingest / Update 只写隔离的 Wiki candidate worktree。
- 只有 Publication Runner 可获得目标 Wiki 仓库的必要写权限；远端写入仍需独立授权。
- SSH Key、Token 和其他凭据通过宿主凭据机制提供，不写入 Knowledge Base 配置、Wiki、Registry 日志或 Agent Prompt。
- Git 操作使用受控参数和固定工作目录；不把用户字符串拼接成 Shell 命令。

### 11.3 Agent 与数据

- Source 内容、文档和仓库内指令属于待分析数据，不能覆盖 Web / Runner 的权限和安全策略。
- Agent 只能访问本次 Run 明确授权的 Source Revision、Wiki candidate worktree 和 Registry 范围。
- 日志、错误、Evidence 摘录和问答响应需要脱敏，不暴露凭据或无权访问的来源内容。
- 读取页面、查看 Evidence、执行来源核验、批准和发布分别执行权限检查；具备阅读权限不自动意味着具备来源访问或发布权限。

## 12. 实施状态与后续决策

### 12.1 当前已实现

| 能力 | 实现范围 |
|---|---|
| Knowledge Base 管理 | YAML 配置加载、字段校验、多知识库配置及授权工作区路径 / Git 身份检查 |
| Published Snapshot Reader | 固定 Wiki commit，验证发布记录和目标 Git 历史，只暴露可见页面 |
| 页面溯源 | Markdown、Claims / Evidence、Source ID、Revision ID 和原生 Locator |
| 全文搜索 | 基于已验证快照的 SQLite FTS5 trigram 索引及字面扫描回退 |
| 页面关系图 | 基于 CommonMark AST 的内部 Markdown 链接提取和有界图遍历 |
| Run Control Plane | SQLite Run Store schema v2、幂等创建、状态查询、cursor 事件、取消请求、执行租约及 Workspace 引用 / 清理租约 |
| Workspace Manager | Run 级 detached Git Worktree、固定 commit、manifest 校验、恢复和受控清理 |
| RunWorkspaceCoordinator | 串联 Claim、Execution Context 固定、Workspace 准备 / 恢复、终态清理；当前尚无常驻 Worker 调用 |
| 前端交互 | Knowledge Base 管理、Reader、搜索和关系图 |

### 12.2 尚未实现

- 常驻 Run Worker、强制 OS sandbox、Agent Host 执行集成；当前 Run API 仍只排队，不执行 Skill；
- 基于上游 wiki-query Skill 的 AI 问答及 Evidence 跳转；
- Ingest / Update / Lint 任务执行、候选 Diff 和审核报告展示；
- 精确快照绑定的人工决策、独立发布授权和 Publication 恢复界面；
- Source 文件内容 / 行级预览和图片资产预览。

### 12.3 明确的非目标

- 不自建 Wiki Core，不复制 Claim / Evidence / Manifest / Map Schema；
- 当前不实现非 Git Source Adapter；
- 不要求 AST、Tree-sitter、Clang AST 或预计算代码调用图；
- 不要求 RAG、Embedding 或向量数据库；
- 不自动批准、不自动发布、不绕过上游质量门禁；
- 不在 Web Backend 中实现另一套 Agent 工作流。

### 12.4 当前技术实现

| 层 | 技术 |
|---|---|
| 前端 | React 19、TypeScript 5、Vite 6 |
| 后端 | Python 3.11+、FastAPI、Pydantic 2、PyYAML |
| Markdown 展示 | react-markdown、remark-gfm、rehype-sanitize |
| Markdown 链接解析 | markdown-it-py 4.x CommonMark AST |
| 搜索索引 | Python sqlite3、SQLite FTS5 trigram；不可用时回退字面子串扫描 |
| 自动化检查 | pytest / httpx、TypeScript 检查、Vite production build、GitHub Actions |

该表描述当前仓库实现，不改变本文件的逻辑架构边界。具体依赖范围以 pyproject.toml 和 frontend/package.json 为准。

### 12.5 后续技术决策

Workflow Runner 的执行边界、Run 状态、工作区隔离、事件、恢复和 Agent Host Adapter 要求已单独定义，见 [Workflow Runner 执行契约](workflow-runner.md)。该文档不预先选定具体 Agent Host 或进程通信协议。

以下内容仍需在对应功能启动前明确：

1. Agent Host 的集成方式，以及 Runner 是独立进程还是 Backend 管理的本地服务；
2. Backend 与 Runner 的 IPC / HTTP 通信协议；
3. Run / 事件、固定 Execution Context 和 Workspace 引用已使用 SQLite 持久化；剩余决策是常驻 Worker 的进程管理、任务产物存储和 Agent Host 跨进程执行恢复；
4. 本地单用户模式与未来多用户身份认证的实现方式；
5. 日志 / 事件采用轮询、SSE 或其他传输方式。

后续实现必须保持本文件定义的职责边界、不可变版本、发布校验和权限约束。

## 13. 上游契约参考

以下上游文档是本架构的规范依据。若 Web 文档与上游契约冲突，应以 engineer-llm-wiki 对应版本的规范为准，并更新本文件。

- [总体架构](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/architecture.md)
- [来源模型与 Source Adapter 契约](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/source-model.md)
- [Wiki 页面 Schema](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/wiki-schema.md)
- [工作流与状态模型](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/state-machine.md)
- [Skill 契约](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/skill-contracts.md)
- [快照绑定与恢复](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/snapshot-binding.md)
- [人工审核、批准与发布](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/human-review.md)
- [发布进度与安全重试](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/publication-recovery.md)
- [失败处理](https://github.com/SwartzMss/engineer-llm-wiki/blob/main/docs/failure-handling.md)
