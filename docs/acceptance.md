# MVP v0.1.0 实机验收

本清单是发布门槛，不是已经通过的测试报告。自动化测试与实机验收分开记录。只使用演示资料或经授权的测试 Wiki；不要用真实凭据或机密文件验证隔离。

## 环境记录

| 项目 | 实际记录 |
|---|---|
| Web commit | 待填写 |
| OS / Python / Node | 待填写 |
| TRAE CLI 版本及登录状态 | 待填写 |
| Wiki 路径及快照 ID | 待填写 |
| 本机账号和 TRAE 权限配置 | 待填写 |
| 验收日期及执行人 | 待填写 |

Windows 和 Linux 分别记录；真实 TRAE 未验证的平台不得标记为已支持 Chat。

## 1. 启动和 Wiki 消费

使用 README 的演示配置，随后换成真实 Engineer LLM Wiki 已授权发布目录。

| ID | 操作 | 通过标准 |
|---|---|---|
| R01 | 启动后端及前端 | 健康接口返回 ok；页面显示知识库配置就绪 |
| R02 | 打开演示 Wiki | 两个可见页面，根级 log.md、_meta、候选页面不显示 |
| R03 | 搜索“启动流程” | 返回模块页面，点击进入对应 Markdown |
| R04 | 点击页面内部链接和关联页面 | 导航正确；Graph 的节点、边与实际 Markdown 链接一致 |
| R05 | 修改测试 Wiki 后重新验证快照 | 新摘要生效；搜索、图谱和正文一致 |
| R06 | 接入真实 Wiki 的 wiki/ 目录 | 正文、来源版本、可见性符合管理员选定的最终目录；索引不含未授权摘要 |
| R07 | 接入含 Schema v1 的结构化 Wiki | Reader 展示 Source / Claim / Evidence 计数；打开页面可查看关联 Claim、Evidence 和 Locator |
| R08 | 修改 Claim 或 Evidence，但不修改 Markdown | snapshot_id 变化；旧快照的搜索、图谱和 Chat 请求按原规则失效 |
| R09 | 接入缺少或版本错误的结构化元数据 | Markdown 页面仍可阅读；知识状态显示 partial / invalid 并提供警告，不把无效引用展示为有效证据 |
| R10 | 搜索只存在于 Claim 陈述 / Reasoning 或 Evidence 摘录中的词 | 返回对应 Wiki 页面；结果标注命中类型和 Claim / Evidence ID、状态；点击后打开对应页面 |
| R11 | 使用旧版 v4 Search SQLite 索引接入结构化 Wiki | 自动重建 v5 索引；结构化知识检索结果正确，不要求手动删除 runtime 索引 |
| R12 | 接入含 Claim / Evidence / Source / Revision 的结构化 Wiki 并打开知识图谱 | 同一张图展示 Page → Claim → Evidence → Revision → Source；支持 supports / contradicts / qualifies 关系；共享节点去重；点击 Page 打开正文，点击其他节点展示详情 |
| R13 | 接入普通 Markdown Wiki 或存在 partial / invalid 元数据的 Wiki | 无元数据时保留原有页面链接图；结构化元数据异常时只展示 Reader 校验通过的记录，并显示警告，不展示 Locator payload 或私有元数据 |

## 2. ACP 实机诊断及安全边界

| ID | 操作 | 通过标准 |
|---|---|---|
| A01 | 检查本机信任范围、网络和权限 | Wiki 已授权给当前 TRAE 账号；ACP 拒绝额外授权；核对已启用的 MCP、插件和 Hooks |
| A02 | 运行 acp_probe | 退出码 0，两轮读取和跨进程上下文恢复通过 |
| A03 | 停止诊断并检查进程、临时目录 | 正常结束无遗留查询视图；异常停止按管理员流程检查，不凭租约删除目录 |

A02 验证实际问答传输和跨进程会话。需要强隔离的环境应另行验证文件和网络边界。不支持当前启动参数或 session/load 时记录错误并停止 Chat 验收。

## 3. 真实浏览器 + TRAE

| ID | 操作 | 通过标准 |
|---|---|---|
| C01 | 启动 Worker，询问演示模块的启动流程 | 回答基于正文、有页面引用，引用点击打开正确页面 |
| C02 | 继续追问“刚才的模块先做什么？” | 保持原会话上下文，不静默新建 ACP Session |
| C03 | 生成较长回答时停止生成 | 请求最终取消或明确失败，不发布取消后的答案；确认进程回收 |
| C04 | 重新进入知识库、重启后端及 Worker | 已完成历史保留，可靠完成的会话可继续追问 |
| C05 | 在测试 Wiki 修改后刷新 | 旧 Chat 标记为历史，不允许继续；新 Chat 使用新快照 |
| C06 | 停止 Worker 后提交，再重新启动 Worker | 排队状态清晰，重启后领取；无重复问题或答案 |
| C07 | 模拟异常退出（专用测试环境） | 租约过期后页面显示中断，不伪报取消完成；管理员确认遗留 Agent 已停止 |
| C08 | 使用含结构化知识的 Wiki 提问并查看引用 | 回答引用实际 Claim / Evidence ID；UI 展示 Reader 绑定的陈述、状态、摘录、Source 和 Revision；伪造、跨页或不匹配的引用被拒绝；响应及查询视图不包含 Locator payload |
| C09 | 使用普通 Markdown Wiki 提问 | 不要求 Claim / Evidence；仍按原有页面引用契约回答，UI 不出现空的知识依据面板 |

记录实际结果、失败步骤与脱敏诊断信息。不要把 Agent 正常退出、模拟测试或引用归属校验当作内容真实性证明。

## 发布门槛

- [ ] 最新 main 的 Ubuntu、Windows 后端及前端 CI 全通过。
- [ ] R01–R13 通过。
- [ ] 目标平台 A01–A03 与 C01–C09 实机通过。
- [ ] README 和安装命令从干净工作区验证。
- [ ] 未解决问题、适用平台及限制已记录。

全部满足后再发布对应 MVP；未执行的验收保持待验证。
