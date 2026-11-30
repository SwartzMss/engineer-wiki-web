# Engineer Wiki Web

Engineer Wiki Web 是一个轻量的工程知识浏览与问答应用。

**Web 只消费已发布知识，不负责生产和维护知识。**

- 图谱：浏览 Wiki 页面之间的链接关系。
- Reader：查看已发布页面、Claims、Evidence 和来源版本。
- Search：搜索当前已发布知识。
- Chat：针对已发布 Wiki 提问，并查看可验证引用。

知识 Init、Ingest、Update、Lint、Review 和 Publish 由 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) Skills 在 Web 之外完成。用户可以在 IDE、Codex CLI、TRAE CLI 或其他已批准的 Agent 环境中执行；发布后的 Git 内容由 Web 读取。

## 当前功能

- 多 Knowledge Base YAML 配置与本地仓库校验。
- Published Snapshot Reader：只展示通过发布记录和目标 Git 历史校验的页面。
- Wiki Reader：Markdown、Claims、Evidence、Source ID、Revision ID 和原生 Locator。
- 全文搜索：基于 SQLite FTS5 trigram，必要时回退到字面子串扫描。
- 页面关系图：从 CommonMark AST 提取内部页面链接。
- Wiki-only Chat：Query Worker 调用管理员配置的外部 JSON Adapter，验证答案引用并保存问答历史。
- 安全边界：Reader、Search、Graph 和 Query 均绑定已发布快照；Web 不写入 Source、Wiki 或 Registry。

## 明确不做

- Web 内的 Init / Ingest / Update / Lint / Review / Publish。
- Wiki 页面编辑器、候选 Diff 和知识审批工作流。
- 通用 Agent Worker、通用 Operation Handler 或 Agent Session 管理。
- 内置模型 API / Tool Calling Runtime。
- RAG、Embedding 或向量数据库。

知识生产和治理以 Engineer LLM Wiki Skills 与 Git 仓库为准。Web 不维护第二套知识事实或生产状态。

## 技术栈

| 层 | 技术 |
|---|---|
| 前端 | React、TypeScript、Vite |
| 后端 | Python 3.11+、FastAPI、Pydantic、PyYAML |
| Markdown | react-markdown、remark-gfm、rehype-sanitize |
| 页面关系解析 | markdown-it-py CommonMark AST |
| 搜索索引 | Python sqlite3、SQLite FTS5 trigram |
| 测试 | pytest、httpx、TypeScript build、GitHub Actions |

## 项目结构

```text
.
├── backend/
│   ├── engineer_wiki_web/
│   │   ├── reader.py          # 已发布快照校验与页面读取
│   │   ├── search.py          # 快照绑定全文搜索
│   │   ├── graph.py           # 页面关系提取与图谱
│   │   ├── query_worker.py    # 只读问答执行
│   │   ├── query_contract.py  # 答案和引用校验
│   │   ├── run_store.py       # Query 状态、事件和结果
│   │   └── workspace.py       # 固定版本的只读 Query Worktree
│   └── tests/
├── frontend/src/              # Knowledge Base、Reader、Search、Graph、Chat
├── config/knowledge-bases.example.yaml
└── docs/
    ├── architecture.md
    ├── wiki-reader.md
    ├── search-and-navigation.md
    └── query-worker.md
```

## 本地工作区

建议将 Web、Skill、Source、Wiki 和 Registry 检出到同一个授权工作区：

```text
engineering-wiki/
├── engineer-wiki-web/
├── engineer-llm-wiki/
├── sources/
│   └── QNX_Wiki/
├── knowledge/
│   ├── qnx-wiki/
│   └── qnx-wiki-records/
└── runtime/
    ├── config/knowledge-bases.yaml
    ├── state/runs.sqlite3
    └── workspaces/
```

实际目录由配置文件决定。所有仓库必须位于授权工作区根目录内。

## 配置

```bash
mkdir -p runtime/config
cp engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

配置示例：

```yaml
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
```

约束：

- `knowledge_base_id` 使用小写字母、数字和连字符，且必须唯一。
- 每个 Knowledge Base 绑定一个 Wiki、一个固定 Skill commit 和至少一个 Git Source。
- Source 当前仅支持 Git Adapter，且只读。
- `skill.commit_sha` 必须是本地存在的完整 40 位 SHA。
- 所有 repository / registry 路径必须是授权工作区内的相对路径。
- 不要在配置文件中保存 Token、SSH 私钥或其他凭据。

## 启动

需要 Python 3.11+、Node.js 20+ 和 Git。

### 1. 后端

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"

export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
export ENGINEER_WIKI_CONFIG="runtime/config/knowledge-bases.yaml"

uvicorn engineer_wiki_web.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Windows PowerShell：

```powershell
.venv\Scripts\Activate.ps1
$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
$env:ENGINEER_WIKI_CONFIG = "runtime/config/knowledge-bases.yaml"
```

### 2. 前端

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 http://127.0.0.1:5173，后端 API 文档位于 http://127.0.0.1:8000/docs。

### 3. 可选：启用 Web Chat

Web 服务默认不启动 Query Worker。只有在管理员准备好受控的外部 JSON Adapter 后，才启动 Worker：

```bash
export ENGINEER_WIKI_WORKSPACE_ROOT="/path/to/authorized/workspace"
python -m engineer_wiki_web.query_worker \
  --adapter /absolute/path/to/query-adapter \
  --external-isolation-confirmed
```

Adapter 负责调用实际 Agent / 模型并返回约定的 JSON 答案。部署方负责 Adapter 的 OS 隔离、凭据和网络策略。当前 Web 尚未内置 Codex CLI 或 TRAE CLI Adapter。

## API

| 方法与路径 | 用途 |
|---|---|
| GET `/api/v1/health` | 健康状态 |
| GET `/api/v1/knowledge-bases` | 知识库列表 |
| GET `/api/v1/knowledge-bases/{id}/snapshot` | 当前已发布快照 |
| GET `/api/v1/knowledge-bases/{id}/pages/{page_id}` | 页面正文和溯源信息 |
| GET `/api/v1/knowledge-bases/{id}/search` | 全文搜索 |
| GET `/api/v1/knowledge-bases/{id}/graph` | 页面关系图 |
| POST `/api/v1/runs` | 创建只读 Query |
| GET `/api/v1/runs/{run_id}` | 问答状态和结果 |
| GET `/api/v1/runs/{run_id}/events` | 问答事件 |
| POST `/api/v1/runs/{run_id}/cancel` | 取消问答 |

Run API 只接受 `operation=query`。历史数据库中遗留的其他 operation 不会被新 Worker 消费；新的写入型 Run 会被 API 拒绝。

## 测试

```bash
python -m pip install -e ".[dev]"
pytest

cd frontend
npm install
npm run build
```

## 文档

- [架构与产品边界](docs/architecture.md)
- [Wiki Reader](docs/wiki-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [Query Worker](docs/query-worker.md)
