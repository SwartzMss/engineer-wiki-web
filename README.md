# Engineer Wiki Web

面向工程知识库的本地 Web 应用。一个 Web 实例可以管理多个 Knowledge Base；每个知识库绑定独立 Wiki、固定版本的 Engineer LLM Wiki Skill，以及一个或多个 Git Source。

Web 负责知识库配置、已发布知识的阅读与检索，以及后续工作流的交互入口。知识模型、知识抽取和治理规则由 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 提供，Web 不重新实现 Wiki Core。

## 当前实现

### 已实现

- **Knowledge Base 管理**：加载多个 YAML 配置，校验字段、重复 ID、YAML 重复键及版本约束。
- **工作区与 Git 校验**：限制仓库路径在授权工作区内；检查符号链接、挂载点、Git worktree 元数据、仓库身份和版本可用性。
- **Published Snapshot Reader**：固定读取 Wiki target branch 的完整 commit，只展示通过发布记录和目标 Git 历史校验的页面。
- **知识溯源展示**：展示 Markdown 页面、Claims、Evidence、Source ID、Revision ID 和原生 Locator；页面内部链接只允许跳转到当前可见快照。
- **全文搜索**：基于 SQLite FTS5 trigram 建立快照绑定索引；不支持 trigram 的 SQLite 环境回退到字面子串扫描。
- **页面关系图**：基于 Markdown CommonMark AST 提取内部页面链接，支持入链、出链、双向和有界深度导航。
- **Run Control Plane**：基于 SQLite 持久化 Run，支持幂等创建、事件游标、状态查询和取消；当前只管理任务，不启动 Agent。
- **Workspace Manager**：按 Run 创建固定 commit 的隔离 Git Worktree；Source / Skill 以只读权限位准备，Wiki / Registry 候选独立可写，并通过 manifest 校验和清理。
- **Run / Workspace 生命周期协调**：Run Claim 后固定 Revision、创建 Workspace、将相对路径和 manifest 摘要持久化到 SQLite；支持中断后验证复用，以及终态清理队列。
- **安全与一致性**：Reader、搜索和图谱共用 Published Snapshot；Markdown 不启用原始 HTML，并经过 sanitize 过滤。
- **自动化检查**：提供后端测试、前端 TypeScript 检查、生产构建和 GitHub Actions CI。

### 尚未实现

- 基于上游 wiki-query Skill 的 AI 问答及 Evidence 跳转。
- Source 文件内容和行级预览、图片资产预览。
- 当前尚无后台 Worker 消费 Run 队列，API 创建的 Run 仍保持 queued；RunWorkspaceCoordinator 已提供 Worker 可调用的 Claim / Workspace / Recovery / Cleanup 生命周期入口，但尚未由常驻 Worker 自动驱动。Agent Host 和 Skill 执行尚未实现。
- Ingest、Update、Lint 的实际 Skill 执行，以及候选 Diff、人工审核、批准和独立发布的 Web 工作流界面。

## 技术栈

| 层 | 当前实现 |
|---|---|
| 前端 | React、TypeScript、Vite |
| 后端 | Python 3.11+、FastAPI、Pydantic、PyYAML |
| Markdown | react-markdown、remark-gfm、rehype-sanitize |
| 页面关系解析 | markdown-it-py CommonMark AST |
| 搜索索引 | Python sqlite3、SQLite FTS5 trigram；不可用时回退字面扫描 |
| 测试与 CI | pytest、httpx、TypeScript build、GitHub Actions |

## 项目结构

~~~text
.
├── backend/
│   ├── engineer_wiki_web/
│   │   ├── config.py          # Knowledge Base 配置加载与校验
│   │   ├── git.py             # Git 仓库与对象读取
│   │   ├── reader.py          # Published Snapshot 校验与页面读取
│   │   ├── search.py          # 快照绑定全文搜索
│   │   ├── graph.py           # Markdown 页面关系提取与图谱
│   │   ├── run_models.py      # Run 请求与输入契约
│   │   ├── run_store.py       # SQLite Run Store 与状态 / 事件管理
│   │   ├── workspace.py       # Run 隔离 Git Worktree 管理
│   │   ├── run_workspace.py   # Run Claim、Workspace、恢复与清理协调
│   │   └── main.py            # FastAPI 路由
│   └── tests/
├── frontend/
│   └── src/                   # React 管理界面、Reader、搜索与图谱
├── config/
│   └── knowledge-bases.example.yaml
├── docs/
│   ├── architecture.md
│   ├── wiki-reader.md
│   ├── search-and-navigation.md
│   └── workflow-runner.md
├── .github/workflows/ci.yml
└── pyproject.toml
~~~

## 本地工作区布局

建议将 Web、Skill、Source、Wiki 和 Registry 分别检出到同一个授权工作区下：

~~~text
engineering-wiki/
├── engineer-wiki-web/
├── engineer-llm-wiki/
├── sources/
│   └── QNX_Wiki/
├── knowledge/
│   ├── qnx-wiki/
│   └── qnx-wiki-records/
└── runtime/
    ├── workspaces/            # 按 Run 隔离的临时 Git Worktree
    ├── config/
    │   └── knowledge-bases.yaml
    └── state/
        └── runs.sqlite3
~~~

目录名和布局可以不同，实际关联由配置文件决定。Source、Wiki、Skill 和 Registry 的路径必须是相对于授权工作区根目录的路径。

## 配置

复制示例配置并按本地仓库实际情况修改：

~~~bash
mkdir -p runtime/config
cp engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
~~~

配置结构示例：

~~~yaml
schema_version: 1
knowledge_bases:
  - knowledge_base_id: qnx
    display_name: QNX 工程知识库
    wiki:
      repository: knowledge/qnx-wiki
      target_branch: main
      registry: knowledge/qnx-wiki-records
    skill:
      repository: engineer-llm-wiki
      commit_sha: "<完整的 40 位 commit SHA>"
    sources:
      - source_binding_id: qnx-sdp-docs
        adapter: git
        repository: sources/QNX_Wiki
        revision_selector: refs/heads/main
        source_id: null
        access: read_only
~~~

配置约束：

- **knowledge_base_id** 使用小写字母、数字和连字符，并且在配置中唯一。
- 每个 Knowledge Base 只能配置一个 Wiki 目标，必须配置固定 Skill commit 和至少一个 Source。
- 当前 Source Adapter 仅支持 **git**，且 access 固定为 **read_only**。
- revision_selector 支持 branch、tag 或完整 commit SHA；运行时必须解析到完整 commit SHA。推荐使用 refs/heads/branch 或 refs/tags/tag 消除歧义。
- skill.commit_sha 必须是完整 40 位 SHA，且该 commit 已存在于本地 Skill 仓库。
- repository 和 registry 不允许使用绝对路径或 ..。解析符号链接后仍必须位于授权工作区根目录内。
- 不要在配置文件中保存 Token、SSH 私钥或其他凭据。
- Source 在应用中始终按只读来源处理；应用不会对 Source 执行写操作。

## 启动

需要 Python 3.11+、Node.js 20+ 和 Git。

### 1. 启动后端

在 engineer-wiki-web 仓库根目录执行：

~~~bash
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows PowerShell
# .venv\Scripts\Activate.ps1

python -m pip install -e ".[dev]"

# 将工作区根目录设置为包含 engineer-wiki-web、engineer-llm-wiki、sources 和 knowledge 的目录。
export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
export ENGINEER_WIKI_CONFIG="runtime/config/knowledge-bases.yaml"

# Windows PowerShell 示例：
# $env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
# $env:ENGINEER_WIKI_CONFIG = "runtime/config/knowledge-bases.yaml"

uvicorn engineer_wiki_web.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
~~~

如果配置文件缺失或格式错误，后端仍会启动；管理首页会显示配置文件位置和错误信息。

### 2. 启动前端

另开终端，在 engineer-wiki-web/frontend 目录执行：

~~~bash
npm install
npm run dev
~~~

浏览器打开 http://127.0.0.1:5173。Vite 开发服务器会将 /api 请求代理到 http://127.0.0.1:8000。后端 API 文档位于 http://127.0.0.1:8000/docs。

## 当前 API

| 方法与路径 | 用途 |
|---|---|
| GET /api/v1/health | 服务健康状态 |
| GET /api/v1/knowledge-bases | Knowledge Base 列表 |
| GET /api/v1/knowledge-bases/{knowledge_base_id} | Knowledge Base 详情与校验状态 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/snapshot | 当前 Published Snapshot |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id} | 已发布页面正文与溯源信息 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/search | 当前快照全文搜索 |
| GET /api/v1/knowledge-bases/{knowledge_base_id}/graph | 当前快照页面关系图 |
| POST /api/v1/runs | 创建 Run（仅持久化，不执行 Skill） |
| GET /api/v1/runs/{run_id} | 查询 Run 状态 |
| GET /api/v1/runs/{run_id}/events | 按 cursor 读取 Run 事件 |
| POST /api/v1/runs/{run_id}/cancel | 取消排队任务或请求协作式取消 |

Run Control Plane 将数据保存在授权工作区的 `runtime/state/runs.sqlite3`（POSIX 环境下数据库文件权限为 0600，当前 schema version 2）。`RunWorkspaceCoordinator` 已提供 Worker 内部调用入口：Claim 后固定 Revision 并准备 Workspace，SQLite 记录相对路径和 manifest SHA-256；中断恢复会校验原 Workspace，不重新解析分支；Run 终态后通过独立清理租约回收工作区。当前尚无后台 Worker 消费队列，因此 API 新建任务仍保持 `queued` 并返回 `runner_available: false`；Lint 暂不由 Workspace Coordinator Claim，因为它必须绑定已冻结候选。人工决策和 Publication 接口尚未实现。

## 测试与构建

后端：

~~~bash
python -m pip install -e ".[dev]"
pytest
~~~

前端：

~~~bash
cd frontend
npm install
npm run build
~~~

npm run build 会先执行 TypeScript 检查，再生成生产构建产物。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| ENGINEER_WIKI_WORKSPACE_ROOT | 当前工作目录 | 授权工作区根目录；所有配置中的仓库路径都必须位于该目录内 |
| ENGINEER_WIKI_CONFIG | runtime/config/knowledge-bases.yaml | 配置文件路径；相对路径按授权工作区根目录解析 |

## 设计文档

- [总体架构与接口契约](docs/architecture.md)
- [Wiki Reader 实现契约](docs/wiki-reader.md)
- [Published Snapshot 搜索与导航契约](docs/search-and-navigation.md)
- [Workflow Runner 执行契约](docs/workflow-runner.md)

## 后续路线

下一阶段先把 Workspace Manager 接入受控 Runner 生命周期，再验证 Agent Host Adapter；随后接入上游 wiki-query，实现带 Evidence 引用的 AI 问答，并逐步实现 Ingest、Update、Lint、人工审核和独立发布工作流。

当前版本尚未执行 Agent Skill，不包含 RAG、Embedding 或向量数据库。
