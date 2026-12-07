# 架构与职责

Engineer Wiki Web 是只读 Markdown Wiki 消费端，不参与知识生产、蒸馏、更新、审核或发布。知识可以来自 Engineer LLM Wiki、人工编写或其他工具。

```mermaid
flowchart LR
    Raw["Raw Source / 原始资料"] --> Producer["知识生产工具 / Skill"]
    Producer --> Wiki["Markdown Wiki"]
    Wiki --> Reader["Reader · 页面与内容快照"]
    Reader --> Search["全文搜索"]
    Reader --> Graph["页面链接图谱"]
    Reader --> Worker["ACP Query Worker"]
    Search --> UI["Web 工作台"]
    Graph --> UI
    UI <-->|Chat / Turn| Store["SQLite"]
    Store <--> Worker
    Worker --> View["只读 Markdown 查询视图"]
    Worker <-->|ACP v1| Agent["TRAE Agent"]
    View --> Agent
```

| 组件 | 职责 |
|---|---|
| Catalog / API | 加载目录配置、校验路径、提供 HTTP 接口 |
| Reader | 递归读取 Markdown，生成页面目录、内容摘要和固定快照；按需安全提供 Wiki 内图片 |
| Search | 检索 Markdown 标题与正文；索引是可重建的派生数据 |
| Graph | 只解析 Markdown 显式页面链接，不推断代码调用或语义关系 |
| Query Worker | 从固定快照重建只读 Markdown 视图，管理 ACP 会话、取消及页面引用绑定 |
| Web UI | 阅读 Markdown、搜索、展示页面图谱及多轮 Chat |
| SQLite | 保存匿名身份、Chat 历史、轮次、运行状态和事件 |

## 核心边界

- **Markdown 是 Web 唯一的知识输入。** Web 不要求特定目录结构、页面类型、Frontmatter、Claim / Evidence Schema 或生产端 _meta。
- **Raw 不由 Web 直接读取。** 原始代码、设计资料和其他来源由生产端按需调查；Wiki 页面可以保留 Source、Revision、Locator、文件路径和行号等溯源信息。Web 只展示页面中实际写入的内容，不重新访问或验证 Raw。
- **Chat 引用分层。** `answer` 是模型生成的回答正文；其中意外出现的 Footnotes / References 段落仍是模型生成内容，UI 默认折叠并标注未经独立验证。`citations` 是独立字段，后端校验引用页面属于当前快照并去重，前端单独展示可点击入口；这不构成 claim-level evidence verification。
- **关系只来自显式链接。** 图谱展示 Markdown 页面之间的链接，不根据文字内容推断模块依赖、调用关系或架构语义。
- **图片只来自 Wiki 内部。** Reader 仅按当前页面与快照解析相对图片路径，限制为常见栅格格式和 10 MiB 单文件上限；拒绝远程 URL、SVG、符号链接、挂载点和目录穿越。Reader 与 Chat 共用 Markdown 渲染组件，Mermaid 围栏代码在浏览器端按需渲染，SVG 输出经 DOMPurify 清理。
- **引用绑定到快照。** Reader、Search、Graph 和 Chat 使用同一套页面 ID 与 snapshot_id。页面变化后，旧搜索结果和 Chat 不能混入新快照。
- **安全边界不等于 Agent 沙箱。** Web 限制其自身读取范围；ACP Agent 的实际文件和网络权限仍取决于 TRAE CLI、操作系统及本机配置。

## 本地数据

| 路径 | 用途 |
|---|---|
| config.yaml（Web 仓库根目录） | 工作区边界及知识库目录配置 |
| runtime/search-index/（相对于授权工作区） | 可重建的 Markdown 搜索索引 |
| runtime/state/runs.sqlite3（相对于授权工作区） | Chat、轮次、状态、事件和回答 |
| runtime/state/chat-views/（相对于授权工作区） | 每轮重建的只读 Markdown 查询视图，正常结束后清理 |

Web 不在 Wiki 目录中写入索引、状态或临时文件。Reader 的进程内缓存只用于加速读取，不作为知识事实来源。

## 升级

SQLite RunStore 的 schema 版本和迁移规则独立于 Wiki 内容格式。升级前停止后端及 Worker 并备份数据库；搜索索引可删除后自动重建。Wiki 不需要执行数据迁移，也不需要生成或维护 Web 专用元数据。

## 匿名浏览器会话（Schema v6）

- 首次使用 Chat / DeepQuery 时，前端通过 `GET /api/v1/session` 初始化 HttpOnly Cookie；后续请求必须携带有效 Cookie。服务端只保存随机 256-bit Token 的 SHA-256 摘要。默认 180 天，初始化时续期。
- `chat_sessions.owner_id` 与 `runs.owner_id` 关联 `browser_identities`；幂等键按 (owner_id, knowledge_base_id, idempotency_key) 唯一。普通 Query、DeepQuery 父链、Run、事件和证据预览统一检查归属。不属于当前身份的记录返回 404。
- v5 及更早支持版本升级后，旧记录归属没有可访问凭据的 legacy 身份；未结束旧任务中断。不会将旧数据自动分配给任意浏览器。升级前停止 API / Workers 并备份 SQLite；旧历史仅可由受授权管理员离线处理。
- 生产环境必须采用同源 HTTPS，反向代理保留 Host 并正确传递可信的 HTTPS scheme；后端仅回环监听。HTTP Cookie 只用于回环开发。状态修改校验 Origin / Fetch Metadata，私有 API 禁止缓存。
- 匿名隔离仅针对会话数据，不代替真实认证、知识库 ACL、Agent 沙箱或访问审计。浏览器清除 Cookie 后无法自动找回历史。生产入口应限制在受信任网络。
