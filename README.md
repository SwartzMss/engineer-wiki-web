# Engineer Wiki Web

面向工程师的轻量级 Wiki 阅读与问答工作台。支持普通 Markdown 目录，不限定知识生成工具。

| 功能 | 说明 |
|---|---|
| Reader | 浏览 Markdown 页面、目录与来源版本 |
| Search | 全文检索，支持类型、状态和来源筛选 |
| 页面关系图 | 查看 Wiki 页面之间的 Markdown 链接并点击打开正文 |
| Chat | 通过 TRAE ACP 按需读取 Wiki，支持多轮对话、引用、历史和取消 |

Web 只消费知识，不负责生成、修改或发布知识。不依赖 Git、Skill 仓库、独立模型 API 或 Registry。

## 快速开始

环境：Python 3.11、Node.js 22、npm。Reader、Search、Graph 不需要 TRAE；Chat 需要已安装、登录且支持 ACP v1 / session/load 的 TRAE CLI。

### 1. 准备工作区

```text
engineering-wiki/
├── engineer-wiki-web/
│   ├── config/
│   │   ├── knowledge-bases.example.yaml
│   │   └── knowledge-bases.yaml  # 本地配置
│   └── examples/wiki/           # 仓库内自带的演示 Wiki
└── knowledge/                   # 可选：自己的知识目录
```

从 engineering-wiki/ 目录执行，复制配置示例即可读取内置演示 Wiki。

Linux：

```bash
cp engineer-wiki-web/config/knowledge-bases.example.yaml engineer-wiki-web/config/knowledge-bases.yaml
```

Windows PowerShell：

```powershell
Copy-Item engineer-wiki-web/config/knowledge-bases.example.yaml engineer-wiki-web/config/knowledge-bases.yaml
```

如果之前使用 `runtime/config/knowledge-bases.yaml`，将原文件移动到 `engineer-wiki-web/config/knowledge-bases.yaml` 即可迁移。

编辑 `engineer-wiki-web/config/knowledge-bases.yaml`，将 path 改为自己的 Wiki 目录即可接入实际知识库。path 相对于授权工作区根目录。接入 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 产物时，指向其 wiki/ 子目录，不需要复制源码、Skill 或生产端管理记录。详见[目录接入规则](docs/directory-reader.md#接入示例)。

### 2. 安装依赖（首次运行）

在 `engineer-wiki-web/` 目录执行。

Linux：

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -e .
npm --prefix frontend ci
```

Windows PowerShell：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
npm --prefix frontend ci
```

### 3. 启动知识图谱与对话

安装并登录 TRAE CLI，再运行以下命令。Windows 启动器会在当前 PATH 及 TRAE CLI 的常见安装位置查找可执行文件。请仅在可信本机工作区使用问答，权限边界见 [TRAE ACP 问答](docs/query-worker.md)。

Linux：

```bash
.venv/bin/python -m engineer_wiki_web.launch
```

Windows PowerShell：

```powershell
.\.venv\Scripts\python.exe -m engineer_wiki_web.launch
```

启动器先用合成 Wiki 运行两轮 ACP 诊断，再启动 Web API、前端和问答 Worker。它在检测到该 Worker 的心跳后报告就绪。打开 [Web 工作台](http://127.0.0.1:5173)，在启动终端按 Ctrl+C 可停止。诊断未通过时命令退出并显示原因。

- 仅浏览图谱时，传入 `--web-only`。此模式跳过 TRAE 诊断和 Worker。
- 端口被占用时，可传入 `--api-port 18765` 或 `--frontend-port 15173`。
- 工作区默认为 Web 仓库的父目录，可用 `--workspace` 或 `ENGINEER_WIKI_WORKSPACE_ROOT` 指定。知识库配置固定读取 Web 仓库内的 `config/knowledge-bases.yaml`，不需要配置文件路径环境变量。

## 运行边界与数据

- 本地可信单用户工作台，默认仅监听 127.0.0.1，不提供多租户、认证或远程生产部署。
- 管理员负责选择授权且可供消费的知识目录。Web 不执行知识发布审核，不访问原始来源，也不渲染本地图片。
- Chat、回答和事件保存在 runtime/state/runs.sqlite3（schema v4）；搜索索引可重建。备份、恢复或升级前停止后端及 Worker。旧数据库升级要求见[架构说明](docs/architecture.md)。
- 同一 Chat 绑定固定 Wiki 内容快照；刷新后快照变化应新建会话。

## 开发与验收

后端使用 Python / FastAPI / SQLite；前端使用 React / TypeScript / Vite。

```bash
# 仓库根目录
python -m pip install -e ".[dev]"
pytest

# frontend/
npm ci
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

CI 在 Ubuntu 和 Windows 上执行后端测试，在 Ubuntu 上执行前端单元测试、构建及 Chromium 浏览器交互测试。模拟 API / ACP 测试不代替真实 TRAE 实机验收。

- [架构与职责](docs/architecture.md)
- [Wiki 目录接入](docs/directory-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [TRAE ACP 问答](docs/query-worker.md)
- [MVP 实机验收清单](docs/acceptance.md)
