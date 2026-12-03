# 架构与职责

默认接入普通 Markdown 目录，Reader、Search、Graph 共用目录快照；详见 [目录模式](directory-reader.md)。以下 Git 发布架构为 ACP 迁移前暂时保留的旧模式，不是新知识库的前置条件。

Web 是已发布工程知识的消费端。知识生产、审核和发布由 Engineer LLM Wiki Skills 在 Web 外执行。Wiki 和 Records Registry 是权威数据；Web 不维护第二套知识模型或生产状态。

## 组件关系

```mermaid
flowchart LR
    Skills["Engineer LLM Wiki Skills"] -->|发布| Git["Wiki / Records Registry"]
    Git --> Reader["Published Snapshot Reader"]
    Reader --> Search["Search"]
    Reader --> Graph["Graph"]
    Reader --> Query["Query Worker"]
    Reader --> UI["Web UI"]
    Search --> UI
    Graph --> UI
    UI -->|问题| Store["Run Store"]
    Store --> Query
    Query <-->|JSON| Adapter["External Adapter"]
    Query -->|答案与引用| Store
    Store --> UI
```

| 组件 | 职责 |
|---|---|
| Catalog / API | 加载知识库配置、校验本地资源、提供 HTTP 接口 |
| Reader | 从固定 Git commit 读取并验证已发布页面及溯源信息 |
| Search / Graph | 消费 Reader 的可见页面，提供全文检索和链接关系导航 |
| Query Worker | 固定快照与 Skill，调用外部 Adapter，验证引用并管理问答运行状态 |
| Web UI | 知识库选择、阅读、搜索、图谱、问答和引用跳转 |

## 一致性与边界

- 所有知识消费功能共用 Reader 的发布门禁和快照身份，不读取未发布候选或工作区未提交内容。
- 知识库配置限定仓库路径和版本；浏览器不能指定任意文件、命令、模型地址或凭据。
- 搜索索引可重建；问答结果绑定 Wiki commit、snapshot_id 和 Skill commit。快照变化后不混用引用。
- Web 不修改知识正文、来源或发布记录。Query 会创建固定版本的只读 Git Worktree（涉及 Git 管理元数据），不创建写入候选。
- Query 是唯一运行类型。外部 Adapter 由部署方负责隔离、认证和网络权限；Web 不实现通用 Agent Runtime。

## 本地运行数据

| 路径（相对于授权工作区） | 用途 |
|---|---|
| runtime/config/knowledge-bases.yaml | 知识库配置 |
| runtime/search-index/ | 可重建全文索引 |
| runtime/state/runs.sqlite3 | 问答请求、事件、状态和结果 |
| runtime/workspaces/ | Query 固定版本工作区 |

代码位置：`backend/engineer_wiki_web/`、`frontend/src/`、`backend/tests/`。

接口以 FastAPI 的 `/docs` 和各模块契约为准：[Reader](wiki-reader.md)、[Search / Graph](search-and-navigation.md)、[Query](query-worker.md)。
