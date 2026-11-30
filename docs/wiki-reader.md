# Wiki Reader 实现契约

## 1. 范围

Wiki Reader 是只读的 Published Snapshot 浏览器。它读取 Knowledge Base 配置绑定的 Wiki Git 仓库和 Records Registry，不执行 Ingest、Update、Lint、Human Review、Approval 或 Publication。

Reader 只展示页面内容状态为 \`accepted\` / \`stale\`，所属 Change Set 为 \`published\`，且发布回执通过完整性验证的页面。候选、未发布、已 superseded 或发布校验失败的页面不进入普通阅读导航。

## 2. 快照固定

每次请求先解析配置中的本地 Wiki target branch，并固定到完整 commit SHA。所有 Wiki 文件都通过 Git 对象读取：

- 使用 Git tree 枚举精确 commit 的文件。
- 通过 blob OID 读取文件内容。
- 不读取工作区未提交内容。
- 不执行 fetch、checkout、reset、commit 或任何 Git 写操作。

\`repository_head_sha\` 仅用于诊断当前检出 HEAD；页面、Manifest、Map 和 Change Set 均来自 \`wiki_commit_sha\`。

## 3. 全局快照门禁

以下任一情况会使整个 Snapshot 不可用：

- Wiki 仓库、目标 branch 或 Registry 不可读取。
- \`wiki/_meta/source-manifest.yaml\` 缺失、不是有效 YAML 或不是 Schema v4。
- \`wiki/_meta/page-source-map.yaml\` 缺失、不是有效 YAML 或不是 Schema v2。
- Manifest / Map 存在重复 ID、非法路径或无法解析的必需结构。
- Registry 身份文件缺失、Schema 不受支持或缺少稳定的 \`registry_id\` / \`wiki_repository_id\`。

不支持自动迁移、旧 Schema 回退或自动修复。

## 4. 每个 Change Set 的发布门禁

Reader 对每个页面所属 Change Set 独立验证。发布验证失败只隐藏该 Change Set 拥有的页面，不影响其他已验证发布的页面。

校验链包括：

1. Change Set 状态为 \`published\`，并且存在规范的 Snapshot Binding / Publication Record 引用。
2. Registry ID、Wiki Repository ID、Binding ID、Change ID 和记录路径一致。
3. Binding 文件、候选 patch、Publication Plan 的 SHA-256 与记录相符；候选 patch 必须与 base commit 到 observed content commit 的精确 Git Diff 字节一致。
4. Change Set、Snapshot Binding、Human Decision 的 Source Manifest 版本、摘要、Source Revision 范围、changed page / claim 范围一致。
5. Candidate tree、Candidate 页面、Page-Source Map 与冻结 Change Set 的知识内容一致；发布最终化只能修改允许的状态 / 发布元数据，不能改写页面正文、Claim 范围或来源映射。
6. Change Progress（\`changes/<change-id>/progress.yaml\`）状态为 \`published\`，并验证其 Binding、Lint Report 和 Human Decision 引用及摘要。
7. Human Decision 必须是针对相同 Binding 的 \`approve\`；Publication Authorization 的决策引用、摘要、Plan 摘要和目标必须一致。
8. Publication Progress 的 Binding / Plan 引用与摘要匹配，且 \`completed: true\`、\`event_written: true\`。
9. Publication 目标仓库 ID、branch 和 expected start commit 与 Plan、授权及 Knowledge Base 配置一致；content / finalization commit 必须处于目标 Git 历史中。
10. Publication Event 的 ID、Change ID、finalization commit 和 \`run_outcome: PASS\` 与 Progress 一致。

任一必需记录缺失、摘要不匹配、目标历史不匹配或发布未完成，均视为该 Change Set 未通过发布验证。

### 上游候选绑定契约（PR #58 / #60）

Reader 从已观察到的候选 Git tree 验证 Change Set 的规范路径、Binding 文件清单、文件模式和精确字节摘要。对于 `origin: ingest`，必须存在规范 Analysis Plan（`wiki/_meta/changes/<change-id>/analysis-plan.md`），且 Change Set 引用、Binding 的路径 / Plan ID / SHA-256、文件清单和 Plan frontmatter（schema_version 1、plan_id、change_id）一致。非 Ingest 不得绑定 Analysis Plan。Reader 不解释 Plan 的任务语义或重新执行 Lint。

Change Progress 必须为 published，并与 Change Set 引用同一个 Publication Record。上述验证失败仅隐藏对应 Change Set 的页面，Search / Graph 复用这一结果，不做兼容性回退或自动迁移。

上游依据：[Change Progress](https://github.com/SwartzMss/engineer-llm-wiki/blob/c2cae562a78afb0cbbc2c23debdf108ec5903a4b/references/change-progress-template.md)、[Snapshot Binding](https://github.com/SwartzMss/engineer-llm-wiki/blob/c2cae562a78afb0cbbc2c23debdf108ec5903a4b/docs/snapshot-binding.md)。

## 5. 页面与溯源

页面必须：

- 位于 \`wiki/\` 下且为普通 Markdown blob，不允许通过符号链接读取；管理文件不作为知识页面展示。
- 包含 YAML frontmatter，且 \`id\`、\`type\`、\`content_status\` 与 Page-Source Map 一致。
- 使用 \`source_manifest_version: 4\`。
- 通过 \`change_id\` 关联到已验证发布的 Change Set。
- 同时出现在所属 Snapshot Binding 的 \`changed_page_ids\` / \`files\` 范围内。
- 其 \`source_revisions\` 与 Page-Source Map、Source Manifest 和 Snapshot Binding 的 Source / Revision 对一致。

Claims 从 \`wiki/_meta/claims/<claim-id>.yaml\` 读取；Evidence 从 \`wiki/_meta/evidence/<evidence-id>.yaml\` 读取，并要求 Evidence Schema v2。Reader 返回 Claim 状态、Evidence 状态、Source ID、不可变 Revision ID 和 Adapter Locator。

Stale / contradicted Claim 和非 valid Evidence 不会被改写为有效状态；页面仍可见时会明确展示其原始状态和提醒。结构损坏或引用缺失的 Claim / Evidence 会作为溯源提醒返回，不会被伪装成有效证据。

## 6. HTTP API

### GET /api/v1/knowledge-bases/{knowledge_base_id}/snapshot

返回：

- \`snapshot_id\`：由 Knowledge Base、Wiki Repository ID、精确 commit、已验证发布集合和可见页面确定的快照标识。
- \`wiki_commit_sha\`：本次读取固定的完整 commit SHA。
- \`pages[]\`：已验证且可见的页面摘要。
- \`hidden_page_count\` / \`warnings[]\`：候选、superseded、元数据无效或发布验证失败而隐藏的页面及提醒。

必需 Manifest / Map 无效时返回 HTTP 409；Knowledge Base 配置不可用时返回 HTTP 503；不存在的 Knowledge Base 返回 HTTP 404。

### GET /api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id}

返回单个已验证页面的 Markdown 正文、frontmatter 摘要、Claims、Evidence 和 Source Revision。只有该页面出现在当前 Published Snapshot 时才返回内容，否则返回 HTTP 404。

前端不接受 Wiki 路径或 Registry 路径作为请求参数。页面定位只使用稳定的 \`page_id\`；所有真实路径都从服务端配置和经过验证的 Wiki 元数据中解析。

## 7. 前端行为与安全

- Markdown 使用 GFM 扩展渲染；不启用原始 HTML 注入，并通过 sanitize 规则过滤危险节点 / 属性。
- 相对 Markdown 链接只有在目标属于当前可见 Published Snapshot 时才可跳转。
- 指向候选、隐藏或不存在页面的链接显示为不可用，不会绕过 Reader 门禁。
- 外部 HTTP(S) / mailto 链接在新窗口打开。
- 当前 Reader 展示 Evidence 的原生 Locator、Source ID 和 Revision ID；跨仓库源文件内容 / 行级预览和图片资产服务尚未实现。
- 全文搜索和页面关系图已经接入 Reader，并与 Reader 共用同一 Published Snapshot；请求参数、响应结构、索引一致性和链接解析规则见 [Published Snapshot 搜索与导航契约](search-and-navigation.md)。
