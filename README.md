# Engineer Wiki Web

面向工程师的轻量级 Wiki 阅读与问答工作台。支持普通 Markdown 目录，不限定知识生成工具。

| 功能 | 说明 |
|---|---|
| Reader | 浏览 Markdown 页面、目录与来源版本 |
| Search | 全文检索，支持类型、状态和来源筛选 |
| Graph | 查看页面之间明确存在的 Markdown 链接 |
| Chat | 通过 TRAE ACP 按需读取 Wiki，支持多轮对话、引用、历史和取消 |

Web 只消费知识，不负责生成、修改或发布知识。不依赖 Git、Skill 仓库、独立模型 API 或 Registry。

## 快速开始

环境：Python 3.11、Node.js 22、npm。Reader、Search、Graph 不需要 TRAE；Chat 需要已安装、登录且支持 ACP v1 / session/load 的 TRAE CLI。

### 1. 准备工作区

```text
engineering-wiki/
├── engineer-wiki-web/
│   └── examples/wiki/       # 仓库内自带的演示 Wiki
├── knowledge/              # 可选：自己的知识目录
└── runtime/
    └── config/knowledge-bases.yaml
```

从 engineering-wiki/ 目录执行，复制配置示例即可读取内置演示 Wiki。

Linux：

```bash
mkdir -p runtime/config
cp engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

Windows PowerShell：

```powershell
New-Item -ItemType Directory -Force runtime/config | Out-Null
Copy-Item engineer-wiki-web/config/knowledge-bases.example.yaml runtime/config/knowledge-bases.yaml
```

将 path 改为自己的 Wiki 目录即可接入实际知识库。接入 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 产物时，指向其 wiki/ 子目录，不需要复制源码、Skill 或生产端管理记录。详见[目录接入规则](docs/directory-reader.md#接入示例)。

### 2. 启动后端

从 engineer-wiki-web/ 目录执行。

Linux：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
python -m uvicorn engineer_wiki_web.main:app --host 127.0.0.1 --port 8000
```

Windows PowerShell：

```powershell
python -m venv .venv
$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m uvicorn engineer_wiki_web.main:app --host 127.0.0.1 --port 8000
```

配置默认位于工作区的 runtime/config/knowledge-bases.yaml。可通过 ENGINEER_WIKI_CONFIG 覆盖；.env.example 仅作环境变量参考，不自动加载。

### 3. 启动前端

另开终端，在 engineer-wiki-web/frontend/ 下执行：

```bash
npm ci
npm run dev
```

打开 [Web 工作台](http://127.0.0.1:5173)；[API 文档](http://127.0.0.1:8000/docs)。

### 4. 启用 Chat（可选）

安装并登录 TRAE CLI，确认其位于 PATH，**先独立验证外部进程隔离及网络、权限设置**。再在相同 Python 环境、授权工作区和配置下运行诊断及 Worker。

Linux（另开终端，位于 engineer-wiki-web/）：

```bash
source .venv/bin/activate
export ENGINEER_WIKI_WORKSPACE_ROOT="$(cd .. && pwd)"
python -m engineer_wiki_web.acp_probe --external-isolation-confirmed
python -m engineer_wiki_web.query_worker --external-isolation-confirmed
```

Windows PowerShell（另开终端，位于 engineer-wiki-web/）：

```powershell
$env:ENGINEER_WIKI_WORKSPACE_ROOT = (Resolve-Path ..).Path
Get-Command traecli
.\.venv\Scripts\python.exe -m engineer_wiki_web.acp_probe --external-isolation-confirmed
.\.venv\Scripts\python.exe -m engineer_wiki_web.query_worker --external-isolation-confirmed
```

诊断必须通过后再启动正式 Worker；若不通过，不去掉安全参数重试。诊断使用合成 Wiki，验证两轮跨进程会话，不证明隔离有效。详见[ACP 问答](docs/query-worker.md)。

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
