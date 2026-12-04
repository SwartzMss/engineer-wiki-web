# 架构与职责

Engineer Wiki Web 只消费管理员配置的 Markdown 知识目录，不参与知识生产、更新、审核或发布。知识可来自 Engineer LLM Wiki、人工编写或其他工具。

```mermaid
flowchart LR
    Wiki["Markdown Wiki 目录"] --> Reader["Reader · 页面与知识元数据快照"]
    Reader --> Search["Search"]
    Reader --> Graph["Graph"]
    Reader --> Worker["ACP Query Worker"]
    Reader --> UI["Web UI"]
    Search --> UI
    Graph --> UI
    UI <-->|Chat / Turn| Store["SQLite"]
    Store <--> Worker
    Worker --> View["只读可见页面视图"]
    Worker <-->|ACP v1| Agent["TRAE Agent"]
    View --> Agent
```

| 组件 | 职责 |
|---|---|
| Catalog / API | 加载目录配置、校验路径、提供 HTTP 接口 |
| Reader | 读取 Markdown、可选 frontmatter、Source Manifest、Claim、Evidence、Page-Source Map 及统一内容快照 |
| Search / Graph | 共用 Reader 可见快照；Search 检索 Markdown、Claim、Evidence，Graph 展示页面链接及结构化知识关系 |
| Query Worker | 复建只读视图与结构化证据 sidecar、ACP 会话恢复、Claim / Evidence 引用绑定及页面归属校验 |
| Web UI | 知识库、阅读、搜索、交互式知识图谱和 Chat |
| SQLite | Chat 历史、轮次、运行状态、事件和派生搜索索引 |

## 边界

- 管理员通过 `workspace_root` 指定授权工作区边界；每个知识库只配置 ID、名称和该工作区内的相对目录路径。Web 不接受浏览器指定任意文件、执行命令或模型地址。
- 管理员负责选择允许消费的内容；Web 不校验发布审核记录、不访问原始 Source。Reader 只读取 Wiki `_meta/` 中固定位置的结构化知识记录，并校验其 Schema 与内部引用关系。
- Reader / Search / Graph / Chat 使用同一可见性规则与内容快照；快照变化后不混用引用或恢复旧 Chat。
- Chat 只调用 TRAE ACP v1，拒绝额外工具授权；实际进程隔离由管理员配置验证，详见 [ACP 问答](query-worker.md)。
- 本地可信单用户部署，不提供多租户隔离。

## 本地数据

| 路径 | 用途 |
|---|---|
| `config.yaml`（Web 仓库根目录） | 工作区边界及知识库目录配置 |
| `runtime/search-index/`（相对于授权工作区） | 可重建搜索索引 |
| `runtime/state/runs.sqlite3`（相对于授权工作区） | Chat、轮次、状态、事件、回答 |
| `runtime/state/chat-views/`（相对于授权工作区） | 每轮重建的受控查询视图，正常结束后清理 |

接口见 FastAPI /docs；阅读规则见 [Reader](directory-reader.md)，索引和图谱见 [Search / Graph](search-and-navigation.md)。

Web 进程按授权数据库路径及文件身份复用 RunStore，SQLite 连接仍按操作打开和关闭；首次使用或数据库替换时初始化。数据库恢复、替换或 schema 升级应停服务进行。

## 数据升级

SQLite 当前 schema 为 v4，支持从 v3 一次性事务迁移，保留 Chat、问题、回答和事件，移除废弃工作流列并中断不应恢复的旧执行；不修改 Wiki。v1/v2 必须先升级到 v3。配置仅接受目录字段。升级前停止后端及 Worker，备份数据库；索引可重建。
