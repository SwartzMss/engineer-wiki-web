# Engineer Wiki Web 架构

## 1. 产品定位

Engineer Wiki Web 是一个**只读的工程知识浏览与问答入口**，不负责知识生产。

用户通过 Web 完成三件事：

1. 浏览已发布 Wiki 页面及 Claims / Evidence。
2. 搜索知识，并通过页面关系图导航。
3. 针对当前已发布知识库提问，查看答案和可核对引用。

知识生产由独立的 Engineer LLM Wiki Skills 完成。用户可以在本地 IDE、Codex CLI、TRAE CLI 或其他已批准的 Agent 环境中执行 Init、Ingest、Update、Lint、Review 和 Publish。发布结果进入 Git 后，Web 读取新的已发布快照。Web 不启动这些工作流，也不维护它们的状态机。

## 2. 组件

```text
Engineer Wiki Web
├── Knowledge Base Catalog
├── Published Snapshot Reader
├── Search
├── Knowledge Graph
└── Query
    └── Query Worker
        └── External JSON Adapter (optional)

Git repositories
├── Published Wiki
├── Records Registry
├── Engineer LLM Wiki Skills
└── Source repositories
```

| 组件 | 职责 |
|---|---|
| Knowledge Base Catalog | 加载本地 YAML 配置，校验 Wiki、Registry、Skill 和 Source 位置 |
| Published Snapshot Reader | 验证发布记录和 Git 历史，只读取已发布快照中的页面 |
| Search | 从 Reader 快照构建可重建的全文索引 |
| Knowledge Graph | 从可见页面的 Markdown 内部链接构建页面关系图 |
| Query | 接收问题，固定 Published Snapshot，调用只读 Query Adapter，并验证页面 / Evidence 引用 |
| Query Worker | 管理 Query 的队列、租约、取消、超时和结果持久化 |

## 3. 知识生产边界

Web 不实现或暴露以下功能：

- Init / Ingest / Update
- Lint / AI Review
- Human Review / Approval
- Publication
- Candidate Workspace / Diff 管理
- 通用 Agent Worker、通用 Operation Handler 或 Agent Session 管理

这些能力属于 Engineer LLM Wiki Skills 和用户选择的 CLI / Agent 宿主。Web 不重复实现它们。

推荐工作方式：

1. 在 IDE / CLI 中执行相应的 Wiki Skill。
2. 按上游流程完成知识生成、质量检查和人工审核。
3. 通过 Git 提交 / 合并发布后的 Wiki 和 Registry。
4. Web 重新读取并展示当前已发布快照。

Git 中的 Wiki 和 Registry 是知识事实来源；Web 的搜索索引是可删除、可重建的派生数据。

## 4. 数据读取原则

- 每次 Reader、Search、Graph 和 Query 都绑定一个已验证的 Published Snapshot。
- 页面内容从精确 Git commit 读取，不读取工作区未提交修改。
- 普通阅读和问答不读取候选或未发布页面。
- Evidence 展示保留 Source ID、Revision ID 和原生 Locator；Web 不需要读取原始 Source 文件才能展示已有证据元数据。
- Snapshot 变化时，旧搜索结果、图谱导航和问答引用不得与新快照混用。

## 5. Query 执行边界

Query 是 Web 唯一的 Agent 执行入口。

- 前端提交问题和 Knowledge Base ID，不提交命令、路径、模型 URL 或环境变量。
- Backend 根据配置固定 Skill commit 和 Published Snapshot。
- Query Worker 将固定版本的 Skill / Wiki 输入交给管理员配置的外部 JSON Adapter。
- Adapter 返回答案及页面 / Evidence 引用；Backend 再验证引用确实属于当前快照。
- Worker 负责 Run 状态、幂等、事件、租约、取消和结果持久化。

Web 不自行实现模型 API、Tool Calling、通用 Coding Agent 或 CLI 会话框架。Codex CLI / TRAE CLI 可以在未来由外部 Adapter 包装；只有在真实环境验证后才宣称支持。

外部 Adapter 必须由部署方在受控环境中运行并负责 OS 隔离、凭据和网络策略。当前 Worker 的进程管理不是安全沙箱。

## 6. 本地数据布局

```text
engineering-wiki/
├── engineer-wiki-web/
├── engineer-llm-wiki/
├── sources/
├── knowledge/
│   ├── <wiki-repository>/
│   └── <records-registry>/
└── runtime/
    ├── config/knowledge-bases.yaml
    ├── state/runs.sqlite3
    └── workspaces/<run-id>/   # 只读 Query 输入
```

目录由 Knowledge Base 配置关联。所有仓库必须位于授权 Workspace 根目录内。Query Workspace 只包含固定版本的 Skill 和 Wiki 只读 Worktree，不创建 Source / Registry 候选，也不写回知识仓库。

## 7. 主要 API

| API | 用途 |
|---|---|
| `GET /api/v1/knowledge-bases` | 知识库列表 |
| `GET /api/v1/knowledge-bases/{id}/snapshot` | 当前已发布快照 |
| `GET /api/v1/knowledge-bases/{id}/pages/{page_id}` | 页面与 Evidence |
| `GET /api/v1/knowledge-bases/{id}/search` | 全文搜索 |
| `GET /api/v1/knowledge-bases/{id}/graph` | 页面关系图 |
| `POST /api/v1/runs` | 创建只读 Query |
| `GET /api/v1/runs/{run_id}` | 查询问答状态和结果 |
| `GET /api/v1/runs/{run_id}/events` | 问答事件 |
| `POST /api/v1/runs/{run_id}/cancel` | 取消问答 |

Run API 只接受 `operation=query`。历史数据库中遗留的其他 operation 记录不会被新 Worker 消费；新的写入型 Run 会被 API 拒绝。

## 8. 明确不做

- 不在 Web 中实现知识编辑器或知识生产工作流。
- 不直接执行 Ingest / Update / Lint / Publish。
- 不保存第二份 Claims / Evidence / Change Set 权威数据。
- 不接入 OpenAI-compatible Model API 作为内置 Agent Runtime。
- 不维护 Codex / TRAE 的通用会话或账号系统。
- 不引入 RAG、Embedding 或向量数据库作为 MVP 前提。

## 9. 验收标准

- 多个 Knowledge Base 可配置并独立浏览。
- Reader、Search、Graph 使用同一个已验证 Published Snapshot。
- 图谱只展示可见页面之间真实存在的内部链接。
- 问答只使用已发布 Wiki，答案引用可验证到页面和 Evidence。
- Web API 不能创建 Init / Ingest / Update / Lint 等写入型 Run。
- Web 对 Wiki、Registry 和 Source 不执行写操作。
