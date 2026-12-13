# Engineer Wiki Web

面向工程师的轻量级 Wiki 阅读与问答工作台。支持普通 Markdown 目录，不限定知识生成工具。

| 功能 | 说明 |
|---|---|
| 普通对话 | 通过 TRAE ACP 查询 Markdown Wiki，支持页面引用、多轮对话、历史和取消 |
| 深度对话 | 结合 Wiki 与已配置的原始资料调查实现细节，核对源码或文档证据 |
| 引用阅读 | 从对话打开 Markdown 正文，浏览页内链接、图片和 Mermaid 图表 |

Web 只消费知识，不负责生成、修改或发布知识。不依赖 Git、Skill 仓库、独立模型 API 或 Registry。

Reader 支持 Wiki 目录内的 PNG、JPEG、GIF、WebP、AVIF、BMP 图片，图片资源必须位于当前 Wiki 目录内，单文件不超过 10 MiB。Reader 和 Chat 均支持 Mermaid 围栏代码块；Mermaid 在浏览器端按需加载，生成的 SVG 会经过清理。远程图片、SVG 图片和原始 HTML 不会被加载或执行。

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

- `workspace_root`：相对于项目根目录解析，也可以填写绝对路径；用于 Wiki 相对路径及 Web 运行数据，不限制显式配置的 DeepQuery Raw Source。
- `knowledge_bases[].path`：相对于 `workspace_root`，填写 Wiki 的最终 Markdown 目录。

默认配置即可读取内置演示 Wiki。接入 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 产物时，将 path 指向其 wiki/ 子目录，不需要复制源码、Skill 或生产端管理记录。详见[目录接入规则](docs/directory-reader.md#接入示例)。

如果之前使用旧版 runtime/config 或 config/knowledge-bases.yaml 配置，将其中的 `knowledge_bases` 内容合并到项目根目录的 `config.yaml`，并按实际目录结构设置 `workspace_root`。

DeepQuery 的 `knowledge_bases[].raw_sources[].location` 可以使用相对路径或任意磁盘上的绝对路径（例如 `E:/Rain`、`D:/Projects/Other`）。Web 只访问在受信任 `config.yaml` 中明确登记的来源，不会自动扫描其他目录。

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

将更新后的 `frontend/package-lock.json`、`frontend/offline/npm-cache.tar.gz` 和 `frontend/offline/manifest.json` 一并提交。仓库内 PR 的 CI 会解析锁文件、验证 Linux/Windows 离线安装，并自动提交更新后的锁文件与离线缓存。

#### 可选：启用 DOCX DeepQuery

DOCX 解析已抽离为独立的 engineer-wiki-document 包。Web Worker 通过 Python API 使用它；终端 Ingest / Update Skill 使用同一个包提供的 CLI。它不再由 Web 仓库维护，也不依赖 Web 才能运行。

在线环境在 Web 虚拟环境中安装可选依赖：

~~~bash
.venv/bin/python -m pip install -e ".[document]"
~~~

Windows PowerShell：

~~~powershell
.\\.venv\\Scripts\\python.exe -m pip install -e ".[document]"
~~~

pip 会自动安装 engineer-wiki-document、python-docx 和 lxml。基础 Web Reader、Search、Graph 及非 DOCX 的 DeepQuery 不要求该包；未安装时 Worker 仍可启动，但 DOCX 读取会明确报告解析能力缺失。

内网离线环境不要安装 document extra（它使用 Git 源）。将 engineer-wiki-document 仓库生成的离线 wheelhouse 复制到目标机器后，在 Web Worker 的 Python 环境执行：

~~~bash
python -m pip install --no-index --find-links=/path/to/wheelhouse engineer-wiki-document
~~~

该 wheelhouse 包含解析器和全部运行时依赖。lxml Wheel 与操作系统、CPU 架构和 Python 主次版本绑定，必须使用匹配的离线包。详细说明见[Document Parser](docs/document-parser.md)。

### 3. 启动工作台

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

- 只启动 Web API 和前端时，传入 `--web-only`。此模式跳过 TRAE 诊断和问答 Worker，适合检查界面及 API。
- 在输入区选择「普通」或「深度」。普通回答中的「用深度模式核查」会把原问题带到新的深度草稿，便于补充后再发送。
- API 固定监听 `127.0.0.1:8000`；前端默认监听 `127.0.0.1:5173`，前端端口冲突时可传入 `--frontend-port 15173`。
- 工作区根目录及知识库路径统一在项目根目录的 `config.yaml` 中配置，不使用应用环境变量或 `--workspace` 覆盖。

## 运行边界与数据

- 默认启动器仍仅监听 127.0.0.1。团队可使用同源 HTTPS 反向代理部署：构建 frontend/dist，代理 /api 到仅监听回环地址的 FastAPI，保留原始 Host、由可信代理设置 X-Forwarded-Proto=https，禁止直接暴露后端。Worker 与 SQLite 仍在同一服务端。
- 浏览器匿名身份自动初始化；服务端 SQLite 保存独立 Query / DeepQuery 历史，所有会话、Run、事件、证据及追问按 owner_id 隔离。Cookie 使用 HttpOnly / SameSite=Lax，HTTPS 下使用 Secure 与 __Host- 前缀。HTTP 仅允许回环开发环境。浏览器身份默认 180 天，打开会话时续期；清除 Cookie、换浏览器或过期将失去旧历史访问权。
- 匿名身份不是真实员工认证；同一浏览器配置共享身份。所有访问者仍共享 Wiki、Raw Source 配置及 Agent 的服务端权限。仅向受信任团队开放，并在部署层限制网络访问、保护服务账号与文件权限。
- 管理员负责配置授权的 Markdown Wiki 目录和 DeepQuery Raw Sources。Reader / 普通 Chat 只消费 Markdown Wiki；DeepQuery Worker 只读取配置中明确授权的 Raw Source，并在固定 Revision 上按需搜索和读取代码、普通文本和 DOCX 文档，独立校验原始文件摘要与 Evidence Locator。Web 不负责生成或修改 Wiki，也不会自动扫描未授权目录。
- Chat 回答中的 Footnotes / 脚注属于模型生成内容，若出现会默认折叠并标注“未经独立验证”；独立 `citations` 字段由 Web 校验页面是否属于当前快照，并单独显示为可点击 Wiki 页面入口。该校验只确认页面归属，不代表逐条事实已完成证据级验证。
- Chat、回答和事件保存在 runtime/state/runs.sqlite3（schema v6）；搜索索引保存在 runtime/search-index，可随时重建。备份、恢复或升级前停止后端及 Worker。旧数据库升级要求见[架构说明](docs/architecture.md)。
- POSIX 系统将搜索索引目录限制为 0700、数据库文件限制为 0600。Windows 的文件权限依赖配置工作区的 ACL，应用不会擅自重写 ACL；请确保工作区 ACL 仅授予预期用户。
- 同一 Chat 绑定固定 Wiki 内容快照；刷新后快照变化应新建会话。

## 开发与验收

后端使用 Python / FastAPI / SQLite；前端使用 React / TypeScript / Vite。

```bash
# 仓库根目录
python -m pip install -e ".[dev,document]"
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
