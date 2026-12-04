# 普通 Wiki 目录模式

所有配置集中在 Web 仓库根目录的 `config.yaml`。其中 `workspace_root` 相对于项目根目录解析（也可使用绝对路径），用于限定允许读取的目录范围；每个知识库的 `path` 相对于该工作区根目录。

每个知识库只需要三个字段（无需 Git、Skill、Registry 或 Source）：

```yaml
schema_version: 1
workspace_root: ..
knowledge_bases:
  - knowledge_base_id: qnx
    display_name: QNX 知识库
    path: knowledge/qnx-wiki
```

path 相对于配置文件中的 workspace_root。若工程 Wiki 产物的 Markdown 位于仓库内的 wiki/ 子目录，可直接指定 knowledge/qnx-wiki/wiki。管理员负责选择允许用户读取的最终知识目录；目录模式不执行发布审核，不证明来源元数据有效，也不自动识别任意未标注的草稿。不要直接接入含有保密内容或未授权候选的生产工作区。index.md 原样保留以供导航，不解析生产端表格或过滤其中候选摘要；管理员应提供不含未授权摘要的最终索引。

## 接入示例

内置演示：项目根目录的默认 `config.yaml` 已指向 `engineer-wiki-web/examples/wiki`，包含两个可见页面、候选页及管理记录，适合验证过滤和导航。

真实 Engineer LLM Wiki 产物（以下为路径示例，非实际业务内容）：

```text
knowledge/project-wiki/
├── AGENTS.md
└── wiki/
    ├── index.md
    ├── log.md
    ├── _meta/
    └── modules/overview.md
```

```yaml
schema_version: 1
workspace_root: ..
knowledge_bases:
  - knowledge_base_id: project
    display_name: 项目工程知识库
    path: knowledge/project-wiki/wiki
```

只指向最终知识页面目录，不指向生产端 Skill 仓库或包含原始源码的工作区。无需执行 ingest 或 Git 操作。页面可携带生产端 frontmatter；Web 只消费目录和可见页面，不执行发布审核。管理员先确认 index.md 不包含未授权候选摘要。

## 读取规则

- 递归读取 UTF-8 Markdown（.md），以目录为根解析相对链接。无需 frontmatter；有 frontmatter 时可识别 id、title、type、content_status、change_id 和 source_revisions。无有效 ID 时使用路径摘要。
- 无状态页面标记 unreviewed；accepted / stale 是来源标注，不代表 Web 审核。显式 candidate / superseded 隐藏；根级 log.md（维护日志）排除，子目录 log.md 仍可作为普通知识页面；无效 frontmatter 或不安全文件会产生警告。重复页面 ID 阻止快照。
- 排除隐藏条目、_meta、AGENTS.md / CLAUDE.md / GEMINI.md、符号链接、重解析点和内部挂载点。不读取非 Markdown 文件，不跟随页面中的链接读取任意本地路径。Reader 与 ACP 使用同一相对路径规则，排除 Windows 保留名称、不可移植字符、尾部空格/点和控制字符；支持中文和普通空格。内部名称对应的目录同样排除。
- 单页最大 2 MiB，读取总量最大 64 MiB，目录条目最多 50000，Markdown 文件最多 10000。达到总量限制会拒绝快照，避免误报完整结果。
- 快照 ID 是目录相对路径、文件内容摘要及可见性信息的 SHA-256；不是 Git commit，也不提供历史恢复。文件变化后刷新快照；Search / Graph 继续拒绝不匹配的快照 ID。管理员应避免在读取时并发改写目录；这不是事务性文件系统快照或对抗恶意本地写入者的沙箱。
- Reader 会显式读取 Wiki `_meta/` 中的 Source Manifest、Claim、Evidence 和 Page-Source Map；不会遍历或展示其他管理记录。普通 Markdown Wiki 不需要这些文件，缺少全部结构化元数据时状态为 `not_present`。

## 结构化知识元数据

当 Wiki 包含 Engineer LLM Wiki 的结构化记录时，Reader 额外读取以下固定路径：

- `_meta/source-manifest.yaml`：Source、不可变 Revision 和访问状态。
- `_meta/claims/<claim-id>.yaml`：Claim 陈述、状态及 Evidence 关系。
- `_meta/evidence/<evidence-id>.yaml`：Evidence 的 Source / Revision、Adapter Locator、状态和可选摘录。
- `_meta/page-source-map.yaml`：将可见页面关联到 Claim、Evidence 和 Source Revision。

读取规则：

- Source Manifest、Evidence 和 Page-Source Map 必须使用 Schema v1；Claim 按共享 Claim 契约解析。
- 元数据只接受普通文件，不跟随符号链接 / 挂载点；单文件最大 1 MiB，元数据总读取量最大 32 MiB，Claim 与 Evidence 记录合计最多处理 10000 条。
- 结构化元数据是可选能力，不改变普通 Markdown Wiki 的接入方式。
- 全部元数据缺失时返回 `not_present`；元数据不完整、版本不支持或引用无法解析时返回 `partial` / `invalid` 并产生警告，不因此隐藏原本可见的 Markdown 页面。
- `complete` 仅表示本次读取的结构化记录通过格式和引用校验且没有警告，不代表 Wiki 的知识覆盖度、深度或内容质量已经达标；这些仍属于 Lint / 质量评估职责。
- 只展示能解析到当前可见页面的映射；Claim / Evidence 引用必须能在本次快照的记录中解析。Evidence 还必须能对应到 Manifest 中的 Source Revision。
- Page-Source Map 的 `path` 可使用工作区相对路径（例如 `wiki/knowledge/module.md`）或 Wiki 根目录相对路径；Reader 会结合当前知识库配置路径解析。若页面 frontmatter 未声明 `type`，则使用 Map 中的 `page_type`；两者都显式声明且不一致时拒绝该映射并产生警告。
- Manifest 的 `reference` 和 Adapter 私有元数据不会暴露给浏览器。Locator 作为结构化数据展示，Web 不解释 Adapter 语义，也不重新打开原始 Source。
- 结构化元数据文件的内容摘要纳入 Wiki `snapshot_id`。即使 Markdown 未变化，只要 Manifest、Claim、Evidence 或 Map 发生变化，旧 Search / Graph / Chat 快照也会失效。
- Reader 页面详情展示 Claim 和其关联 Evidence；Search 检索 Markdown 标题 / 正文及 Claim、Evidence；知识图谱同时展示 Markdown 页面链接和 Reader 已校验的 Page、Claim、Evidence、Revision、Source 关系。Chat 仍只向 Agent 提供 Markdown 页面，后续阶段再接入 Evidence-aware Chat。

## 增量缓存

Reader 使用进程内文件级 LRU 缓存（按原始文件大小计最多 64 MiB、10000 条记录）。页面读取、Search、Graph 仍重新枚举目录并校验文件身份、大小、时间戳、权限及路径边界，仅复用未变化文件的正文、解析结果与 SHA-256。新增、删除、普通修改和重命名会反映到下一次快照；非法或读取失败的文件不会被缓存。缓存命中不等同于重新校验所有字节，例如保留时间戳的 Windows 文件修改可能需要显式刷新。点击刷新快照会强制重新读取并更新缓存，ACP Worker 每轮绕过缓存重新计算内容摘要。缓存不落盘、不提供历史版本，不保证面对恶意并发写入者的事务一致性。64 MiB / 10000 文件的单快照限制仍保留。

## 问答

普通目录可使用 [TRAE ACP 问答](query-worker.md)。Worker 将当前可见页面构建为临时只读查询视图，Agent 按需读取，不创建 Git Worktree 或依赖 Skill。支持持久化多轮 Chat，同一会话绑定一个 Wiki 快照。快照变化后新建会话。
