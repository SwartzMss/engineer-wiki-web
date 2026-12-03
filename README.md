# Engineer Wiki Web

面向工程师的轻量级知识库 Web 应用，提供 Wiki 目录浏览、全文搜索、关系图谱和 TRAE ACP 多轮对话。

知识可以来自 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki)、人工维护或其他 Markdown 工具；Web 不参与知识生产。

## 核心功能

| 功能 | 说明 |
|---|---|
| Reader | 阅读 Markdown 页面、可选 frontmatter 及来源版本 |
| Search | 全文检索 Wiki 知识，支持类型、状态和来源筛选 |
| Graph | 查看页面间的 Markdown 链接关系 |
| Chat | 通过 TRAE ACP 对 Wiki 按需搜索、阅读及多轮对话 |

支持多个 Knowledge Base。每个知识库只指定 ID、名称和 Wiki 目录，无需 Git、Skill、Source 或 Registry。问答统一使用 TRAE ACP。

## 快速开始

环境：Python 3.11+、Node.js 22+。普通目录无需 Git。

### 1. 准备工作区

将 Web 与 Wiki 放在授权工作区内，例如：

```text
engineering-wiki/
├── engineer-wiki-web/
├── knowledge/
│   └── qnx-wiki/
│       ├── index.md
│       └── architecture.md
└── runtime/
    └── config/knowledge-bases.yaml
```

复制 [配置示例](config/knowledge-bases.example.yaml)：

```bash
mkdir -p runtime/config
cp engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

Windows PowerShell（在 `engineering-wiki/` 下）：

```powershell
New-Item -ItemType Directory -Force runtime/config | Out-Null
Copy-Item engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

配置只需要知识库 ID、名称和相对于授权工作区的目录路径。管理员应选择可供消费的知识目录，Web 不重复执行发布审核。详见 [普通 Wiki 目录模式](docs/directory-reader.md)。

### 2. 启动后端

从 `engineer-wiki-web/` 目录执行（Linux / macOS）：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
uvicorn engineer_wiki_web.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Windows PowerShell（从 `engineer-wiki-web/` 目录执行）：

```powershell
python -m venv .venv
$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn engineer_wiki_web.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

配置默认读取工作区下的 `runtime/config/knowledge-bases.yaml`，可通过 `ENGINEER_WIKI_CONFIG` 覆盖。

### 3. 启动前端

另开终端，在 `engineer-wiki-web/frontend/` 下执行：

```bash
npm install
npm run dev
```

浏览器访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)。后端 API 文档：[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)。

### 4. 启用 TRAE ACP 问答（可选）

安装并登录 TRAE CLI，确认隔离和权限配置后，在相同环境启动 Worker：

```bash
python -m engineer_wiki_web.query_worker --external-isolation-confirmed
```

新开的 Linux / macOS Worker 终端需要重新激活 `.venv` 并设置与后端相同的 `ENGINEER_WIKI_WORKSPACE_ROOT`。Windows PowerShell（从 `engineer-wiki-web/` 目录执行）：

```powershell
$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
Get-Command traecli
.\.venv\Scripts\python.exe -m engineer_wiki_web.query_worker --external-isolation-confirmed
```

如后端使用 `ENGINEER_WIKI_CONFIG`，Worker 也须使用同一配置。只有实际隔离已确认后才使用上述确认参数。

发布前建议先运行实机诊断（需要 TRAE 已登录且隔离已确认）：

```bash
python -m engineer_wiki_web.acp_probe --external-isolation-confirmed
```

该命令只使用合成 Wiki 验证实际启动、文件读取和跨进程两轮会话，不证明沙箱有效。无需外部 JSON Adapter 或独立模型 API。支持多轮会话、历史消息、生成中预览、取消及页面引用。TRAE 必须支持 ACP session/load。安全边界和实机验证要求见 [TRAE ACP 问答](docs/query-worker.md)。

## 数据维护

升级前停止后端及 Worker，并备份 runtime/state/runs.sqlite3。当前 SQLite schema 为 v4；首次启动可从 v3 事务迁移，保留 Chat、问题、回答和事件，移除废弃工作流及工作区字段，中断旧的未结束执行，不删除原始 Wiki 文件。v1/v2 须先用支持相应版本的程序升级至 v3。搜索索引自动重建。知识库配置只接受目录字段，不自动转换其他配置。

## 开发

后端使用 Python / FastAPI / SQLite，前端使用 React / TypeScript / Vite。

在已安装依赖的仓库根目录运行 `pytest`；在 `frontend/` 下运行 `npm test` 和 `npm run build`。CI 在 Linux / Windows 上执行后端测试，并执行前端单元测试及构建；模拟 ACP 测试不代替真实 TRAE 验收。

## 文档

- [架构与职责](docs/architecture.md)
- [普通 Wiki 目录模式](docs/directory-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [Query Worker](docs/query-worker.md)
