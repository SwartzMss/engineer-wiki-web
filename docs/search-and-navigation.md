# Search 与 Graph

Search 与 Graph 共用 Reader 生成的 Markdown 快照，不独立扫描工作区，也不读取 Raw Source 或生产端管理元数据。

## 快照一致性

- 搜索索引绑定 knowledge_base_id、snapshot_id 和索引版本。
- 每次请求先通过 Reader 校验目录和文件状态；索引不匹配时事务化重建。
- 请求携带 snapshot_id 时，若快照变化则返回 HTTP 409 / snapshot_changed。前端刷新快照，不混用旧分页、节点或页面。

## Search

实现：search.py。每个知识库使用 runtime/search-index/<knowledge_base_id>.sqlite3。

- 只检索 Markdown 标题和正文。
- 文本按 Unicode NFKC、case-fold 规范化；查询不解释为 FTS 语法，SQL 使用参数化查询。
- SQLite 支持时使用 FTS5 trigram；不支持时回退到子串扫描。1～2 字符查询使用扫描。
- 标题命中优先于正文命中；结果包含摘要和命中字段。
- 不索引隐藏页面、Wiki 目录之外的文件、图片内容或 Raw Source。
- 索引是派生数据。当前索引版本不匹配时自动重建，损坏索引可以删除后重建。

### HTTP API

GET /api/v1/knowledge-bases/{knowledge_base_id}/search

| 参数 | 约束 |
|---|---|
| q | 必填，去除首尾空白后 1～200 字符 |
| limit | 默认 20，范围 1～100 |
| offset | 默认 0，非负整数 |
| snapshot_id | 可选，绑定当前快照 |

响应包含 knowledge_base_id、snapshot_id、query、total、limit、offset 和 results。每条结果包含 page_id、title、path、snippet 和 matched_fields。点击结果后通过 Reader 页面接口加载正文，并验证 snapshot_id 一致。

## Graph

实现：graph.py。使用 markdown-it-py CommonMark AST 解析普通 Markdown inline / reference links，不启用原始 HTML。

- 节点只代表当前快照中的 Markdown 页面。
- 有向边只代表正文中实际存在的页面链接，可保留链接文字、目标路径和锚点。
- 外部 URL、图片、隐藏页面、断链和无法安全解析的路径不生成边；异常内部链接返回 warning。
- 支持入链、出链和双向有界遍历；不从文本推断代码调用、模块依赖或语义关系。
- 关系索引按 `knowledge_base_id + snapshot_id` 建立进程内 LRU 缓存（最多保留 4 个快照）；同一快照的后续请求复用已解析的关系边、入链/出链邻接表和链接提醒。快照变化会使用新缓存键重新构建，进程重启后缓存自动清空。
- 图索引只缓存派生关系，不替代 Reader 快照校验；每次 API 请求仍先读取并校验当前 Wiki 快照，避免向旧快照返回新内容。
- 解析安全上限：单页 5,000 条链接、单快照 100,000 条链接、20,000 条有效关系边、10,000 条链接提醒。达到上限时停止相应处理并返回明确原因。
- 节点展示上限仍由请求的 `limit` 控制（默认 100，最大 200）。`truncated` 表示当前结果不完整；`truncation_reasons` 分别返回 `node_limit`、`link_limit`、`edge_limit`、`warning_limit`，不再混用一条模糊提示。
- 没有链接的页面仍作为独立节点显示。

### HTTP API

GET /api/v1/knowledge-bases/{knowledge_base_id}/graph

| 参数 | 约束 |
|---|---|
| page_id | 可选，中心页面 |
| direction | 默认 both；outgoing / incoming / both |
| depth | 默认 1，范围 1～2 |
| limit | 默认 100，范围 1～200 |
| snapshot_id | 可选，绑定当前快照 |

响应包含 knowledge_base_id、snapshot_id、nodes、edges、warnings、truncated、truncation_reasons、total_pages 和 indexed_edge_count。\`total_pages\` 是当前快照的 Wiki 页面总数；\`indexed_edge_count\` 是当前快照已建立索引的全局关系边数量（达到关系边安全上限时是已索引数量，不代表完整总量）。页面 node 包含 page_id、title、path；页面 edge 包含 source_page_id、target_page_id、link_text、target_path、anchor。
