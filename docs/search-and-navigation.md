# Published Snapshot 搜索与导航契约

> 文档状态：Phase 3 已实现功能契约  
> 适用范围：已发布 Wiki 的全文搜索与页面交叉引用导航  
> 上游知识模型：[Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki)
>
> 实现状态：全文搜索和页面关系图已接入 Reader；本文定义当前实现遵循的 API、快照一致性和解析契约。

## 1. 目标与边界

Phase 3 将 Wiki Reader 从“按目录阅读”扩展为“搜索和关系导航”。搜索、阅读和关系导航必须使用同一个 Published Snapshot。

本阶段分为两个独立交付：

1. **全文搜索**：对当前 Published Snapshot 中可见页面进行字面全文检索，并提供页面类型、内容状态和 Source 筛选。
2. **页面关系导航**：从已发布 Markdown 页面中的内部链接构建可点击的页面关系图。

明确不做：

- Embedding、向量数据库、语义检索、RAG 或 AI 问答；
- 搜索 Source Repository 原始文件或未发布 Candidate；
- 将 Claim / Evidence 复制为 Web 层新的知识事实；
- 把代码调用、运行时通信、依赖或概念关联推断成页面链接；
- 独立搜索服务或云端索引服务。

## 2. 共同约束：Published Snapshot 是唯一输入

搜索和图谱不得自行扫描 Wiki 工作区、读取 Registry 中未发布的候选，或重新实现发布验证。

Backend 必须复用 Reader 的发布校验结果。为避免 Search / Graph 模块导入 Reader 私有函数，实施时应将 Reader 内部结果整理为稳定的内部 Snapshot 数据结构：

- Snapshot 元数据：knowledge_base_id、snapshot_id、wiki_repository_id、target_branch、wiki_commit_sha；
- 已验证可见页面：page_id、title、page_type、path、content_status、change_id、Markdown 正文、Source Revision、Claims 和 Evidence；
- 页面集合仅包含 Reader 已验证且允许展示的页面。

现有公开 Snapshot API 仍只返回页面摘要，不得把内部完整页面对象或本机路径序列化给浏览器。

### 2.1 Snapshot 身份

索引和图谱至少绑定：

| 字段 | 含义 |
|---|---|
| knowledge_base_id | Web 层知识库 ID |
| wiki_repository_id | Wiki 仓库稳定身份 |
| wiki_commit_sha | 本次读取固定的完整 Git commit |
| snapshot_id | Reader 计算的已验证快照标识，包含发布记录集合和可见页面集合 |
| index_version | Search / Graph 派生索引结构版本 |
| built_at | 索引构建时间，使用带时区的 ISO 8601 |

不能只用 branch 名或 commit SHA 作为唯一缓存键：同一个 Wiki commit 下，Registry 发布验证结果也可能影响可见页面集合。

### 2.2 一致性与失效

- 每次搜索 / 图谱请求先解析并验证当前 Published Snapshot，再检查派生索引是否匹配。
- 索引的 snapshot_id、仓库身份、commit 或 index_version 任一不匹配，索引不得用于当前请求。
- 索引缺失或失效时，按当前已验证 Snapshot 重建；重建完成后再查询。
- 请求携带 snapshot_id 时，若与当前快照不同，返回 409 SNAPSHOT_CHANGED，客户端应刷新快照并重新查询，不能混用不同快照的分页结果。
- 索引只存储派生数据，可删除并重建；Wiki Git Repository 和 Records Registry 才是事实来源。
- 重建过程必须事务化：失败时保留上一份已提交索引，不得暴露半成品。

## 3. 全文搜索设计

### 3.1 索引技术

首版采用 Python 标准库 sqlite3 和 SQLite FTS5，不引入新的 Python / Node 依赖，也不部署独立搜索服务。

采用 FTS5 trigram tokenizer，而不是只使用 unicode61：工程 Wiki 同时包含中文、英文、缩写、路径和标识符，三字符 n-gram 更适合中英文混合内容的字面子串检索。

运行环境可能使用未启用 FTS5 或不支持 trigram tokenizer 的 SQLite 构建，因此必须在初始化时探测能力：

- 支持 FTS5 trigram：使用 FTS5 加速检索；
- 不支持：使用同一 SQLite 文件中的普通文档表和 instr() 字面子串扫描，保证功能正确性；
- 1～2 个 Unicode 字符的查询使用字面子串扫描，避免 trigram 对短查询无法产生匹配的问题。

索引和查询文本统一执行 Unicode NFKC 规范化及 case-fold；查询作为字面短语处理，不向用户暴露 FTS5 查询语法。所有 SQL 使用参数绑定。

### 3.2 索引存储

每个 Knowledge Base 使用独立的 SQLite 文件：

**<workspace-root>/runtime/search-index/<knowledge_base_id>.sqlite3**

runtime/ 已由仓库 .gitignore 排除，不提交索引文件。写入前仍须验证目录位于授权 Workspace 内，不允许符号链接逃逸或越界挂载。

逻辑表：

- index_meta：Knowledge Base ID、Wiki Repository ID、Snapshot ID、Wiki commit、Index Version、Built At、Document Count、实际索引模式；
- search_documents：页面 ID、标题、类型、路径、内容状态、Change ID、原始检索文本和 Source ID / Revision 关联；
- page_sources：页面到 Source ID / Revision ID 的多对多映射，用于精确 Source 筛选；
- page_fts：可选 FTS5 虚拟表，索引标题、正文、Claims 和 Evidence 文本。

每个可见页面对应一条 Search Document。检索文本范围：

| 字段 | 内容 | 默认权重 |
|---|---|---:|
| title | 页面标题 | 10 |
| claims | Claim statement、reasoning、limitations | 5 |
| body | Markdown 正文 | 2 |
| evidence | Evidence excerpt、Source 名称 | 1 |

不索引隐藏页面、候选内容、未发布 Claim / Evidence 或 Source 仓库原始内容。Source ID、Revision ID、页面类型和内容状态作为过滤元数据，不作为全文匹配内容。

### 3.3 排序与摘要

- FTS5 模式按加权相关性排序：标题高于 Claims，Claims 高于正文，正文高于 Evidence。
- 扫描回退模式采用相同字段优先级；相同优先级下按匹配位置和 page_id 稳定排序。
- 最终排序必须有稳定的 page_id tie-breaker，保证分页结果可重复。
- 每条结果返回不超过 180 个字符的纯文本摘要，优先使用命中字段；同时返回 matched_fields。
- 摘要是普通文本，不返回可执行 HTML。前端负责安全地高亮查询词。
- 返回 content_status，明确区分 accepted 与 stale；默认包含当前 Snapshot 中 Reader 允许展示的两种状态，不把 stale 内容伪装为当前事实。

### 3.4 筛选

首版支持：

- page_type：精确匹配页面类型；
- content_status：accepted 或 stale；
- source_id：页面 source_revisions 中的精确 Source ID。

所有筛选均在当前 Snapshot 的可见页面集合内执行。筛选不能让隐藏页面重新进入结果。

## 4. 全文搜索 HTTP API

### 4.1 请求

**GET /api/v1/knowledge-bases/{knowledge_base_id}/search**

| 参数 | 必需 | 规则 |
|---|---:|---|
| q | 是 | 去除首尾空白后 1～200 个 Unicode 字符；字面子串查询 |
| limit | 否 | 默认 20，范围 1～100 |
| offset | 否 | 默认 0，非负整数 |
| page_type | 否 | 精确页面类型筛选 |
| content_status | 否 | accepted / stale |
| source_id | 否 | 精确 Source ID 筛选 |
| snapshot_id | 否 | 分页时用于固定快照；不匹配返回 409 |

首版不提供任意排序表达式、正则、通配符、布尔查询语法或跨 Knowledge Base 搜索。

### 4.2 成功响应

HTTP 200：

~~~json
{
  "knowledge_base_id": "qnx",
  "snapshot_id": "<snapshot-id>",
  "wiki_commit_sha": "<40-char-commit>",
  "query": "启动时序",
  "total": 12,
  "limit": 20,
  "offset": 0,
  "results": [
    {
      "page_id": "runtime.startup",
      "title": "系统启动时序",
      "page_type": "process",
      "path": "wiki/processes/startup.md",
      "content_status": "accepted",
      "change_id": "change-001",
      "snippet": "……启动时序由 boot service 负责协调……",
      "matched_fields": ["title", "body", "claims"],
      "source_ids": ["qnx-platform"]
    }
  ]
}
~~~

结果只返回页面摘要，不内嵌完整 Markdown、Claim 或 Evidence。点击结果后，前端使用现有 GET /pages/{page_id} 获取正文；页面响应中的 snapshot_id 必须与搜索响应一致，否则刷新当前快照。

### 4.3 错误响应

| HTTP | code | 含义 |
|---:|---|---|
| 404 | knowledge_base_not_found | Knowledge Base 不存在 |
| 409 | snapshot_invalid | 当前 Published Snapshot 无法通过 Reader 校验 |
| 409 | snapshot_changed | 分页请求绑定的 Snapshot 已变化 |
| 422 | invalid_query | 查询为空、过长或筛选参数无效 |
| 503 | search_index_unavailable | 索引目录不可写或 SQLite 索引无法使用 |

响应使用现有 FastAPI 错误 envelope：detail.code 和 detail.message。不得向客户端返回本机绝对路径或 SQLite 原始异常。

## 5. 页面关系导航设计

页面关系图是独立交付，不与全文搜索耦合，但必须消费相同的内部 Published Snapshot 数据结构和 snapshot_id。

### 5.1 关系范围

首版只构建 Markdown 内部页面链接关系：

- 节点：当前 Snapshot 中 Reader 已验证可见的页面；
- 有向边：页面正文中解析成功的内部 Markdown 链接；
- 边属性：来源 page_id、目标 page_id、链接文本、原始相对目标和可选锚点；
- 同一页面间的多个不同链接可以保留为多条边；
- 指向不存在、隐藏页面或无法解析路径的链接只产生 warning，不创建虚构节点或边。

解析行为必须与 Reader 的相对链接解析规则一致，支持 CommonMark inline link 和 reference link；不解析或执行原始 HTML。不能把图片资源、外部 URL、mailto 链接识别为页面边。

Backend 使用 `markdown-it-py` 4.x CommonMark AST（依赖范围 `>=4.0,<5.0`），并关闭原始 HTML 解析。使用 AST 是为了可靠区分 inline / reference link、图片、代码和 HTML 内容，避免用单一正则表达式误识别链接。

### 5.2 图谱 API

**GET /api/v1/knowledge-bases/{knowledge_base_id}/graph**

| 参数 | 必需 | 规则 |
|---|---:|---|
| page_id | 否 | 指定中心页面；缺省返回受限规模的全图摘要 |
| direction | 否 | outgoing / incoming / both，默认 both |
| depth | 否 | 默认 1，首版最大 2 |
| limit | 否 | 默认 100，最大 200 个节点 |
| snapshot_id | 否 | 固定导航快照；不匹配返回 409 |

成功响应：

~~~json
{
  "knowledge_base_id": "qnx",
  "snapshot_id": "<snapshot-id>",
  "wiki_commit_sha": "<40-char-commit>",
  "nodes": [
    {
      "page_id": "runtime.startup",
      "title": "系统启动时序",
      "page_type": "process",
      "content_status": "accepted"
    }
  ],
  "edges": [
    {
      "source_page_id": "runtime.startup",
      "target_page_id": "runtime.power",
      "link_text": "电源管理流程",
      "target_path": "wiki/processes/power.md",
      "anchor": null
    }
  ],
  "warnings": [],
  "truncated": false
}
~~~

当 page_id 缺省时，按 page_id 稳定排序后最多返回 limit 个节点；有中心页面时按 direction / depth 做有界遍历，邻接节点按 page_id 稳定排序。只返回两个端点都包含在 nodes 中的边。达到 limit 且仍有未返回节点时 truncated=true，并在 warnings 中说明截断；不能静默丢失关系。

首版不生成语义关系，不自动推断调用、依赖、流程先后或概念包含关系。后续如需展示这些关系，必须由上游 Wiki 提供明确关系类型、端点和 Evidence。

## 6. 前端交互约束

### 搜索
- Reader 侧栏提供搜索输入和结果列表，不替换现有页面目录能力。
- 输入防抖；取消过期请求；加载、空结果、错误状态明确区分。
- 支持页面类型、内容状态和 Source 筛选。
- 搜索结果显示标题、摘要、类型、状态和 Source 提示。
- 点击结果后使用现有页面 API 打开；若 Snapshot 不一致则刷新并提示重新搜索。
- 前端使用文本节点高亮，不通过 dangerouslySetInnerHTML 渲染摘要。

### 关系导航
- 页面内提供“关联页面”入口或独立图谱视图。
- 点击节点打开现有 Reader 页面。
- 图谱节点和边必须显示当前 Snapshot 标识；不能与旧页面内容混用。
- 图谱为空、断链和节点数量受限时应给出说明，不伪造关系。

## 7. 测试与验收

### 全文搜索
- 仅索引 Reader 已验证可见页面；隐藏页面、候选页面和发布校验失败页面不可搜索。
- 同一 Wiki commit 但发布回执集合 / 可见页面变化时，索引必须失效。
- Wiki target branch 前进后，旧索引不能返回旧快照结果。
- FTS5 trigram 与扫描回退模式的结果语义一致。
- 中文、英文、大小写、标点、路径片段和 1～2 字符短查询可正确匹配。
- 标题 / Claim / 正文 / Evidence 命中字段、权重、摘要和稳定排序符合契约。
- page_type、content_status、source_id 过滤准确。
- 分页绑定 snapshot_id；快照变化返回 409。
- 重建中途异常不会破坏上一份已提交索引。
- 多 Knowledge Base 索引互相隔离；路径越界、符号链接和 SQL 注入测试通过。

### 页面关系导航
- 只生成可见页面之间的内部链接边。
- inline link、reference link、相对路径、锚点和 URL 编码按 Reader 规则解析。
- 外部链接、图片、隐藏页面、断链和恶意路径不产生边。
- 节点、边和搜索 / Reader 使用相同 snapshot_id。
- depth、direction 和 limit 的边界行为有测试。

## 8. 实施拆分

| 交付 | 范围 | Issue |
|---|---|---|
| Search | Reader 内部 Snapshot 数据接口、SQLite 派生索引、搜索 API、Reader 搜索 UI | 独立 Issue |
| Graph | Markdown 链接提取、关系 API、Reader 页面关系 UI | 独立 Issue |

先完成 Search 并验证索引失效 / 重建，再实现 Graph。两个交付均不修改上游 Wiki Schema 或发布流程。
