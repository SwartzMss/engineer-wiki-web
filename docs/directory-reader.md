# 普通 Wiki 目录模式

知识库只需要三个字段（无需 Git、Skill、Registry 或 Source）：

```yaml
schema_version: 1
knowledge_bases:
  - knowledge_base_id: qnx
    display_name: QNX 知识库
    path: knowledge/qnx-wiki
```

path 相对于 ENGINEER_WIKI_WORKSPACE_ROOT。若工程 Wiki 产物的 Markdown 位于仓库内的 wiki/ 子目录，可直接指定 knowledge/qnx-wiki/wiki。管理员负责选择允许用户读取的最终知识目录；目录模式不执行发布审核，不证明来源元数据有效，也不自动识别任意未标注的草稿。不要直接接入含有保密内容或未授权候选的生产工作区。

## 读取规则

- 递归读取 UTF-8 Markdown（.md），以目录为根解析相对链接。无需 frontmatter；有 frontmatter 时可识别 id、title、type、content_status、change_id 和 source_revisions。无有效 ID 时使用路径摘要。
- 无状态页面标记 unreviewed；accepted / stale 是来源标注，不代表 Web 审核。显式 candidate / superseded 隐藏；无效 frontmatter 或不安全文件会产生警告。重复页面 ID 阻止快照。
- 排除隐藏条目、_meta、AGENTS.md、符号链接、重解析点和内部挂载点。不读取非 Markdown 文件，不跟随页面中的链接读取任意本地路径。
- 单页最大 2 MiB，读取总量最大 64 MiB，目录条目最多 50000，Markdown 文件最多 10000。达到总量限制会拒绝快照，避免误报完整结果。
- 快照 ID 是目录相对路径、文件内容摘要及可见性信息的 SHA-256；不是 Git commit，也不提供历史恢复。文件变化后刷新快照；Search / Graph 继续拒绝不匹配的快照 ID。管理员应避免在读取时并发改写目录；这不是事务性文件系统快照或对抗恶意本地写入者的沙箱。
- 目录模式暂不读取独立 Claims / Evidence 元数据文件；已有 frontmatter 中来源版本可展示和搜索。完整 Git 发布模式继续使用原 Reader。

## 问答

普通目录和已有 Git 发布 Reader 均可使用 [TRAE ACP 问答](query-worker.md)。Worker 将当前可见页面构建为临时只读查询视图，Agent 按需读取，不创建 Git Worktree 或依赖 Skill。支持持久化多轮 Chat，同一会话绑定一个 Wiki 快照。快照变化后新建会话。
