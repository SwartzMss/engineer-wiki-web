# Engineer Wiki Web

面向工程师的轻量级知识库 Web 应用，提供已发布 Wiki 的浏览、搜索、关系导航和 AI 问答。

知识由 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) Skills 在 IDE / CLI 中生成、更新和发布；Web 只消费发布结果，不参与知识生产。

## 核心功能

| 功能 | 说明 |
|---|---|
| Reader | 阅读 Markdown 页面、Claims、Evidence 和来源信息 |
| Search | 全文检索已发布知识，支持类型、状态和来源筛选 |
| Graph | 查看页面间的 Markdown 链接关系 |
| Chat | 基于已发布 Wiki 提问，返回答案及页面 / Evidence 引用 |

支持配置多个 Knowledge Base。Reader、Search、Graph 可独立使用；Chat 需要另行配置外部 Query Adapter，当前没有内置 Codex CLI / TRAE CLI 集成。

## 快速开始

环境：Python 3.11+、Node.js 20+、Git。

### 1. 准备工作区

将 Web、Skill、Wiki、Records Registry 和 Source 放在同一授权目录下，例如：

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
    └── config/knowledge-bases.yaml
```

在 `engineering-wiki/` 下复制 [配置示例](config/knowledge-bases.example.yaml)，修改各仓库路径、Wiki 目标分支、Source revision 和完整 Skill commit SHA。

```bash
mkdir -p runtime/config
cp engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

每个知识库关联一个 Wiki、一个 Registry、固定版本的 Skill 和至少一个 Git Source。配置路径均相对于授权工作区，不保存凭据。

### 2. 启动后端

从 `engineer-wiki-web/` 目录执行（Linux / macOS）：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
uvicorn engineer_wiki_web.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Windows PowerShell：使用 `.venv\Scripts\Activate.ps1` 激活环境，使用 `$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path` 设置工作区，再执行相同的安装和启动命令。

配置默认读取工作区下的 `runtime/config/knowledge-bases.yaml`，可通过 `ENGINEER_WIKI_CONFIG` 覆盖。

### 3. 启动前端

另开终端，在 `engineer-wiki-web/frontend/` 下执行：

```bash
npm install
npm run dev
```

浏览器访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)。后端 API 文档：[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)。

### 4. 启用 Chat（可选）

在 POSIX 环境中准备受控的外部 JSON Adapter，并启动独立 Query Worker。具体配置、协议和安全边界见 [Query Worker](docs/query-worker.md)。未配置时，浏览、搜索和图谱仍可使用。

## 开发

后端使用 Python / FastAPI / SQLite，前端使用 React / TypeScript / Vite。

在已安装依赖的仓库根目录运行 `pytest`；在 `frontend/` 下运行 `npm run build`。

## 文档

- [架构与职责](docs/architecture.md)
- [Wiki Reader](docs/wiki-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [Query Worker](docs/query-worker.md)
