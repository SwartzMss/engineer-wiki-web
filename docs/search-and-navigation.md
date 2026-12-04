# Search 与 Graph

Search / Graph 共用 Reader 的统一 Wiki 快照，支持 unreviewed 状态，详见 [Reader](directory-reader.md)。Search 检索 Markdown 标题 / 正文及已校验的 Claim / Evidence；Graph 联合展示 Markdown 页面链接与 Reader 已校验的 Page、Claim、Evidence、Revision、Source 关系。

Search 和 Graph 均通过 `load_snapshot_data` 获取 Reader 可见页面。它们不独立扫描工作区、不读取候选、原始 Source 或重新实现发布验证。

## 快照一致性

- 搜索索引绑定 knowledge_base_id、snapshot_id 和索引版本。
- 每次请求先通过 Reader 增量缓存核对目录和文件状态，复用未变化文件的解析与摘要；索引不匹配时事务化重建。显式刷新及 ACP 执行重新读取字节。索引是派生数据，不是知识事实来源。
- 请求携带 snapshot_id 时，若快照变化则返回 HTTP 409 / `snapshot_changed`。前端刷新快照，不混用旧分页、节点或页面。

## Search

实现：`search.py`。每个知识库使用 `runtime/search-index/<knowledge_base_id>.sqlite3`。

- FTS5 trigram 加速字面子串匹配；SQLite 不支持 trigram 时回退到子串扫描。
- 文本按 Unicode NFKC、case-fold 规范化；查询不解释为 FTS 语法，SQL 参数化。
- 检索标题、Claim、Evidence 和 Markdown 正文。Claim 覆盖陈述、范围、Reasoning、Limitations、Assumptions；Evidence 覆盖 ID、Source ID / 名称、Evidence 类型和安全摘录，不索引 Adapter Locator 载荷、Manifest reference 或 Adapter 私有元数据。
- 匹配字段优先级为标题 > Claim > Evidence > 正文；同一字段内使用 FTS5 trigram 的 BM25 相关度排序，SQLite 不支持 trigram 时使用相同字段优先级的子串扫描。1～2 字符查询也使用扫描。
- 结果的 `matched_fields` 标记命中字段；`knowledge_matches` 返回最多 5 条匹配 Claim 和 5 条匹配 Evidence 的 ID、状态及匹配文本，点击结果仍打开对应 Wiki 页面。
- 结果包含纯文本摘要（最多 180 字符）、命中字段、页面状态及来源 ID；不索引隐藏页面。
- SQLite 文件包含 index_meta、search_documents、page_sources 和可选 page_fts；结构化字段加入后索引版本为 5，旧版本自动事务化重建。路径受授权工作区限制，损坏索引可重建。

### HTTP API

`GET /api/v1/knowledge-bases/{knowledge_base_id}/search`

| 参数 | 约束 |
|---|---|
| q | 必填，去除首尾空白后 1～200 字符 |
| limit | 默认 20，范围 1～100 |
| offset | 默认 0，非负整数 |
| page_type | 可选，精确匹配 |
| content_status | 可选，accepted / stale / unreviewed |
| source_id | 可选，精确匹配 Source ID |
| snapshot_id | 可选，绑定当前快照 |

响应包含 knowledge_base_id、snapshot_id、query、total、limit、offset 和 results。每条 result 包含 page_id、title、page_type、path、content_status、change_id、snippet、matched_fields、source_ids、knowledge_matches。`knowledge_matches.claims` 和 `knowledge_matches.evidence` 仅包含本次查询实际命中的结构化记录；普通 Markdown Wiki 返回空数组，不改变原有行为。

点击结果后通过 Reader 页面接口加载正文，并验证 snapshot_id 一致。前端以文本节点高亮摘要，不插入原始 HTML。

## Graph

实现：`graph.py`。Markdown 页面链接使用 markdown-it-py CommonMark AST 解析 inline / reference link，不启用原始 HTML；结构化关系只从 Reader 已校验的 `page_details[].knowledge` 构建。

- 页面节点来自当前可见 Wiki 页面；页面链接边只表示 Markdown 中真实存在的链接，可包含锚点。
- 结构化节点包括 Claim、Evidence、Revision 和 Source；关系包括 Page → Claim / Evidence / Revision / Source、Claim → Evidence（supports / contradicts / qualifies）、Evidence → Revision、Revision → Source。共享 Claim、Evidence、Revision 和 Source 按稳定 ID 去重。
- 外部 URL、图片、隐藏页面、断链和无法安全解析的路径不生成边；异常内部链接返回 warning。
- 支持入链、出链和双向有界遍历。无中心节点时按 page_id 稳定选取节点；只返回两端均可见于结果集的边。
- API 的 `page_id` / `direction` / `depth` 控制 Markdown 页面链接的邻接页面选择；结构化知识关系随选中页面集合构建，不把 Claim / Evidence 的引用链误当成 Markdown 页面遍历深度。
- 不从 Markdown 文本推断代码调用、依赖或其他语义关系；只展示 Reader 校验通过的映射和引用。Locator payload、Manifest reference 和 Adapter 私有元数据不进入图谱响应。
- 结构化节点与关系有独立数量上限；无结构化元数据时退化为原有 Markdown 页面链接图，partial / invalid 状态只展示有效记录并提供警告。截断通过 truncated 和 warnings 提示。

### HTTP API

`GET /api/v1/knowledge-bases/{knowledge_base_id}/graph`

| 参数 | 约束 |
|---|---|
| page_id | 可选，中心页面 |
| direction | 默认 both；outgoing / incoming / both |
| depth | 默认 1，范围 1～2 |
| limit | 默认 100，范围 1～200 |
| snapshot_id | 可选，绑定当前快照 |

响应保留原有 `nodes` / `edges`（Markdown 页面节点与链接），并增加 `knowledge_graph`：包含元数据状态、统计、Claim / Evidence / Revision / Source 节点、语义关系边、元数据警告和独立截断状态。

页面 node：page_id、title、page_type、content_status、path。页面 edge：source_page_id、target_page_id、link_text、target_path、anchor。`knowledge_graph.nodes` 使用 `id`、`node_type`、`label`、`subtitle`、`status` 和相应结构化字段；`knowledge_graph.edges` 使用 `source_id`、`target_id`、`relation_type`、`label`。页面节点点击后打开 Reader 正文；Claim / Evidence / Revision / Source 节点点击后展示详情。


### 图谱交互

前端在现有知识图谱入口使用确定性力导向布局，将页面、观点、证据、版本和来源放在同一张图中；不新增独立图谱页面。节点按类型区分，关系边按语义区分颜色和样式。

- 统计区展示当前画布中的页面、Claim、Evidence、Revision、Source 和关系数量。
- 页面节点点击后打开 Markdown 正文；Claim、Evidence、Revision、Source 节点点击后在图下方展示状态、范围、摘录或来源版本详情。
- 选中节点后高亮其直接关联节点和边，弱化无关节点；页面类型筛选只影响画布，不改变 Wiki、搜索结果或底层快照。
- Markdown 页面之间的重复链接在画布中合并为一条边，悬停提示保留链接数量和部分链接文本；API 仍返回原始链接及锚点。
- 普通 Markdown Wiki 仍展示页面链接图；缺少结构化元数据时不虚构 Claim / Evidence 节点。

## 错误与验证

HTTP 404：知识库或中心页面不存在；409：目录读取失败或快照变化；422：参数无效；503：配置或索引 / 图谱不可用。模块错误使用 detail.code / detail.message；配置、框架校验等按实际 API 返回。

测试覆盖快照失效、中文与短查询、筛选、索引重建、恶意路径、Markdown 链接解析及图谱边界，见 `backend/tests/test_search.py`、`test_graph.py` 和 `test_api.py`。
