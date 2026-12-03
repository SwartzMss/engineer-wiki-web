# Wiki Reader

本文描述迁移阶段保留的 Git 发布模式。默认普通目录模式见 [目录 Reader](directory-reader.md)。

Reader 从 Knowledge Base 绑定的 Wiki 和 Records Registry 读取已发布知识。Search、Graph、Query 均使用同一套可见性规则。

## 快照与全局门禁

每次读取将 Wiki 目标分支解析为完整 commit SHA，通过 Git tree 和 blob 读取文件，不使用未提交的工作区内容。repository_head_sha 仅用于诊断当前 checkout。

以下问题使整个快照不可用：

- Wiki 仓库、目标分支或 Registry 不可读取。
- `wiki/_meta/source-manifest.yaml` 缺失、无效或不是 Schema v4。
- `wiki/_meta/page-source-map.yaml` 缺失、无效或不是 Schema v2。
- Manifest / Map 存在重复 ID、非法路径或无效必需结构。
- Registry 身份文件缺失、Schema 不受支持或稳定 registry_id / wiki_repository_id 无效。

不进行旧 Schema 回退、自动迁移或自动修复。

## 发布验证

仅展示 accepted / stale 页面，其所属 Change Set 必须为 published 且通过以下发布门禁。单个 Change Set 验证失败时隐藏其页面，不影响其他通过验证的 Change Set。

1. Change Set 的 Snapshot Binding / Publication Record 引用有效；Registry、Wiki Repository、Binding、Change ID 和记录路径一致。
2. Binding 文件、候选 patch、Publication Plan 的 SHA-256 与记录一致；patch 必须与 base commit 至 observed content commit 的精确 Git Diff 字节相同。
3. Change Set、Binding、Human Decision 的 Manifest 版本和摘要、Source Revision、changed page / claim 范围一致。
4. 候选 Git tree、页面及 Page-Source Map 与冻结 Change Set 的知识内容一致；最终化仅允许改变规定的状态 / 发布元数据。
5. `changes/<change-id>/progress.yaml` 状态为 published；Binding、Lint Report、Human Decision 引用和摘要有效，并与 Change Set 引用同一 Publication Record。
6. Human Decision 为针对同一 Binding 的 approve；Publication Authorization 的决策引用、摘要、Plan 摘要和目标一致。
7. Publication Progress 的 Binding / Plan 引用及摘要一致，completed 和 event_written 均为 true。
8. Publication 目标仓库 ID、branch、expected start commit 与 Plan、授权和配置一致；content / finalization commit 位于目标 Git 历史中。
9. Publication Event 的 ID、Change ID、finalization commit 和 run_outcome=PASS 与 Progress 一致。

Reader 验证候选 Git tree 中 Change Set 的规范路径、Binding 文件清单、文件模式和精确字节摘要。origin=ingest 时必须绑定 `wiki/_meta/changes/<change-id>/analysis-plan.md`，引用的 Plan ID、路径、SHA-256、文件清单及 frontmatter（schema_version=1、plan_id、change_id）一致；非 Ingest 不得绑定 Analysis Plan。Reader 不解释 Plan 任务语义或重新执行 Lint。

上游格式依据：[Change Progress](https://github.com/SwartzMss/engineer-llm-wiki/blob/c2cae562a78afb0cbbc2c23debdf108ec5903a4b/references/change-progress-template.md)、[Snapshot Binding](https://github.com/SwartzMss/engineer-llm-wiki/blob/c2cae562a78afb0cbbc2c23debdf108ec5903a4b/docs/snapshot-binding.md)。

## 页面与溯源

- 页面位于 wiki/ 下，是普通 Markdown blob（不读取符号链接或管理文件）。
- frontmatter 的 id、type、content_status 与 Page-Source Map 一致，source_manifest_version=4。
- change_id 指向通过验证的 Change Set，页面位于 Binding 的 changed_page_ids / files 范围内。
- source_revisions 与 Map、Manifest 和 Binding 的 Source / Revision 一致。
- Claims 来自 `wiki/_meta/claims/<claim-id>.yaml`；Evidence 来自 `wiki/_meta/evidence/<evidence-id>.yaml`（Schema v2），保留状态、Source ID、Revision ID 和 Locator。
- 过时、矛盾、无效或缺失的证据不被伪装成有效内容；保留状态和溯源提醒。

## HTTP API

| 接口 | 返回 |
|---|---|
| GET /api/v1/knowledge-bases/{knowledge_base_id}/snapshot | 快照身份、Wiki commit、可见页面摘要、隐藏数量及 warnings |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id} | 单页 Markdown、frontmatter 摘要、Claims、Evidence、Source Revision |

snapshot_id 绑定知识库、Wiki 仓库身份、精确 commit、已验证发布集合和可见页面。无效快照返回 409；配置不可用返回 503；知识库或页面不存在返回 404。浏览器只使用稳定 ID，不指定本机文件路径。

## 展示边界

Markdown 使用 GFM 和 sanitize，禁用原始 HTML；相对页面链接仅允许跳转到当前快照可见页面，外部 HTTP(S) / mailto 链接在新窗口打开。Evidence 展示元数据，不提供原始 Source 内容 / 行级预览或图片资产服务。
