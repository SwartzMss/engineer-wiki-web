# Engineer Wiki Web

面向工程师的轻量级知识库 Web 应用，提供 Wiki 目录的浏览、搜索和关系导航，和 TRAE ACP 问答。

知识可以来自 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki)、人工维护或其他 Markdown 工具；Web 不参与知识生产。

## 核心功能

| 功能 | 说明 |
|---|---|
| Reader | 阅读 Markdown 页面及可选 frontmatter；Git 发布模式仍支持 Claims / Evidence |
| Search | 全文检索 Wiki 知识，支持类型、状态和来源筛选 |
| Graph | 查看页面间的 Markdown 链接关系 |
| Chat | 通过 TRAE ACP 对 Wiki 按需搜索、阅读及多轮对话 |

支持多个 Knowledge Base。新知识库默认只指定 Wiki 目录，无需 Git、Skill、Source 或 Registry。现有 Git 发布 Reader 暂时保留；问答统一使用 TRAE ACP。

## 快速开始

环境：Python 3.11+、Node.js 20+。普通目录无需 Git。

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

Windows PowerShell：使用 `.venv\Scripts\Activate.ps1` 激活环境，使用 `$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path` 设置工作区，再执行相同的安装和启动命令。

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

无需外部 JSON Adapter 或独立模型 API。支持多轮会话、历史消息、生成中预览、取消及页面引用。TRAE 必须支持 ACP session/load。安全边界和实机验证要求见 [TRAE ACP 问答](docs/query-worker.md)。

## 开发

后端使用 Python / FastAPI / SQLite，前端使用 React / TypeScript / Vite。

在已安装依赖的仓库根目录运行 `pytest`；在 `frontend/` 下运行 `npm run build`。

## 文档

- [架构与职责](docs/architecture.md)
- [普通 Wiki 目录模式](docs/directory-reader.md)
- [Git 发布 Reader（迁移阶段）](docs/wiki-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [Query Worker](docs/query-worker.md)
