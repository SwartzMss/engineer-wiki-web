# 架构与职责

默认接入普通 Markdown 目录，Reader、Search、Graph、ACP 问答共用目录快照；详见 [目录模式](directory-reader.md)。Git 发布 Reader 暂保留，不是新知识库的前置条件。

Web 是工程知识的消费端。知识生产、审核和发布由 Engineer LLM Wiki Skills 在 Web 外执行。Wiki 目录是消费数据；Git 发布模式仍验证 Records Registry；Web 不维护第二套知识模型或生产状态。

## 组件关系

```mermaid
flowchart LR
    Skills["Engineer LLM Wiki / 人工文档"] --> Wiki["Wiki 目录"]
    Wiki --> Reader["Wiki Reader"]
    Git["Git 发布库（暂留）"] --> Reader
    Reader --> Search["Search"]
    Reader --> Graph["Graph"]
    Reader --> Query["Query Worker"]
    Reader --> UI["Web UI"]
    Search --> UI
    Graph --> UI
    UI -->|问题| Store["Run Store"]
    Store --> Query
    Query --> View["只读可见页面视图"]
    Query <-->|ACP v1| Agent["TRAE Agent"]
    View --> Agent
    Query -->|答案与引用| Store
    Store --> UI
```

| 组件 | 职责 |
|---|---|
| Catalog / API | 加载知识库配置、校验本地资源、提供 HTTP 接口 |
| Reader | 读取目录快照；旧 Git 发布模式仍验证发布页面 |
| Search / Graph | 消费 Reader 的可见页面，提供全文检索和链接关系导航 |
| Query Worker | 固定快照、构建查询视图，使用 TRAE ACP，验证引用并管理问答运行状态 |
| Web UI | 知识库选择、阅读、搜索、图谱、问答和引用跳转 |

## 一致性与边界

- 所有知识消费功能共用 Reader 可见性规则和快照身份；目录模式由管理员选择可供消费的目录。
- 知识库配置限定目录路径或旧 Git 发布配置；浏览器不能指定任意文件、命令、模型地址或凭据。
- 搜索索引可重建；问答结果绑定 snapshot_id（Git 模式附带 Wiki commit）。快照变化后不混用引用。
- Web 不修改知识正文、来源或发布记录。Query 创建仅含可见页面的临时视图，不创建 Git Worktree。
- Query 是唯一运行类型。TRAE Agent 由部署方负责实际隔离、认证和网络权限；Web 不实现通用 Agent Runtime。

## 本地运行数据

| 路径（相对于授权工作区） | 用途 |
|---|---|
| runtime/config/knowledge-bases.yaml | 知识库配置 |
| runtime/search-index/ | 可重建全文索引 |
| runtime/state/runs.sqlite3 | 问答请求、事件、状态、结果及 Chat 会话 |
| runtime/state/chat-views/ | Chat 每轮在固定 cwd 重建可见页面视图；正常结束后清理 |
| 系统临时目录 | 旧单轮 API 可见页面视图；正常结束后清理 |

代码位置：`backend/engineer_wiki_web/`、`frontend/src/`、`backend/tests/`。

接口以 FastAPI 的 `/docs` 和各模块契约为准：[Reader](wiki-reader.md)、[Search / Graph](search-and-navigation.md)、[Query](query-worker.md)。
