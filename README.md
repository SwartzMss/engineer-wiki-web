# Engineer Wiki Web

面向工程师的轻量级 Wiki 阅读与问答工作台。支持普通 Markdown 目录，不限定知识生成工具。

| 功能 | 说明 |
|---|---|
| Reader | 浏览 Markdown 页面、Claims、Evidence 与来源版本 |
| Search | 检索 Markdown、Claims 与 Evidence，支持类型、状态和来源筛选 |
| 知识图谱 | 联合展示页面、Claim、Evidence、Revision、Source 及 Markdown 链接，支持关系追溯与节点详情 |
| Chat | 通过 TRAE ACP 按需读取 Wiki；结构化 Wiki 支持 Claim / Evidence 引用、Source / Revision 追溯，多轮对话、历史和取消 |

Web 只消费知识，不负责生成、修改或发布知识。不依赖 Git、Skill 仓库、独立模型 API 或 Registry。

## 快速开始

环境：Python 3.11、Node.js 22、npm。Reader、Search、Graph 不需要 TRAE；Chat 需要已安装、登录且支持 ACP v1 / session/load 的 TRAE CLI。

### 1. 准备工作区

```text
engineering-wiki/
├── engineer-wiki-web/
│   ├── config.yaml              # 唯一配置文件
│   └── examples/wiki/           # 仓库内自带的演示 Wiki
└── knowledge/                   # 可选：自己的知识目录
```

直接编辑项目根目录的 `config.yaml`，无需复制模板或设置环境变量：

- `workspace_root`：相对于项目根目录解析，也可以填写绝对路径；这是 Web 允许读取的工作区边界。
- `knowledge_bases[].path`：相对于 `workspace_root`，填写 Wiki 的最终 Markdown 目录。

默认配置即可读取内置演示 Wiki。接入 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 产物时，将 path 指向其 wiki/ 子目录，不需要复制源码、Skill 或生产端管理记录。详见[目录接入规则](docs/directory-reader.md#接入示例)。

如果之前使用旧版 runtime/config 或 config/knowledge-bases.yaml 配置，将其中的 `knowledge_bases` 内容合并到项目根目录的 `config.yaml`，并按实际目录结构设置 `workspace_root`。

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

#### 内网离线安装前端 npm 依赖

仓库中的 `frontend/offline/npm-cache.tar.gz` 是由当前 `frontend/package-lock.json` 生成的 npm 离线缓存，包含锁定的前端 npm 包，以及 Linux x64 / Windows x64 所需的可选原生依赖。其他操作系统或 CPU 架构不在当前离线包覆盖范围内。内网机器无需访问 npm registry：

Linux / Windows（在仓库根目录执行）：

```bash
node frontend/scripts/install-offline.mjs
```

要求 Node.js 22，且 npm 主版本与 `frontend/offline/manifest.json` 中记录的一致。安装脚本会校验锁文件和压缩包摘要，再通过 `npm ci --offline` 安装到 `frontend/node_modules`；安装完成后会清理临时缓存。

离线包只包含前端 npm 依赖，不包含 Python wheels。Python 后端仍按上面的 pip 安装方式准备。Playwright 的 npm 包已包含在缓存中，但 Chromium 浏览器本体不属于 npm 依赖；如需在完全离线环境运行 E2E 测试，需要另行准备浏览器文件。

修改 `frontend/package.json` 或 `frontend/package-lock.json` 后，在可访问 npm registry 的环境运行：

```bash
node frontend/scripts/create-offline-cache.mjs
```

将更新后的 `frontend/offline/npm-cache.tar.gz` 和 `frontend/offline/manifest.json` 一并提交。仓库内 PR 的 CI 也会在锁文件变化时重新生成并提交离线缓存。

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
- API 固定监听 `127.0.0.1:8000`；前端默认监听 `127.0.0.1:5173`，前端端口冲突时可传入 `--frontend-port 15173`。
- 工作区根目录及知识库路径统一在项目根目录的 `config.yaml` 中配置，不使用应用环境变量或 `--workspace` 覆盖。

## 运行边界与数据

- 本地可信单用户工作台，默认仅监听 127.0.0.1，不提供多租户、认证或远程生产部署。
- 管理员负责选择授权且可供消费的知识目录。Web 读取 Markdown 和 Wiki `_meta/` 中固定位置的结构化知识记录，但不执行知识发布审核、不访问原始来源，也不渲染本地图片。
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

CI 在 Ubuntu 和 Windows 上执行后端测试，在 Ubuntu 上执行前端单元测试、构建及 Chromium 浏览器交互测试，并在 Ubuntu / Windows 上验证 npm 离线安装。模拟 API / ACP 测试不代替真实 TRAE 实机验收。

- [架构与职责](docs/architecture.md)
- [Wiki 目录接入](docs/directory-reader.md)
- [Search 与 Graph](docs/search-and-navigation.md)
- [TRAE ACP 问答](docs/query-worker.md)
- [MVP 实机验收清单](docs/acceptance.md)
