# Engineer Wiki Web

面向工程知识库的本地 Web 应用。一个 Web 实例可以管理多个 Knowledge Base；每个知识库绑定独立 Wiki、固定版本的 Engineer LLM Wiki Skill，以及一个或多个 Git Source。

项目采用前后端分离结构：React + TypeScript + Vite 提供管理界面，Python + FastAPI 提供本地 API。知识抽取、查询和治理仍由 [Engineer LLM Wiki](https://github.com/SwartzMss/engineer-llm-wiki) 负责，Web 不重新实现 Wiki Core。

## 当前实现状态

当前版本完成了基础工程和 Knowledge Base 配置管理：

- 加载多个 Knowledge Base 的 YAML 配置。
- 校验配置字段、版本号、重复 ID 和 YAML 重复键。
- 拒绝绝对路径、路径穿越、越界符号链接和工作区内部挂载点。
- 检查 Wiki、Skill、Source 的 Git 工作区身份和版本可用性。
- 检查 Git 元数据目录没有通过 worktree 指针逃出授权工作区。
- 将 Source Revision Selector 解析为完整 commit SHA；不自动 fetch，也不静默回退。
- 检查 Registry 目录的读写权限，并提示尚未初始化的 Registry。
- 管理首页展示配置状态和资源校验结果。
- Wiki Reader 固定读取 Wiki target branch 的完整 commit，只展示通过 Published Snapshot 校验的页面。
- 校验 Source Manifest v4、Page-Source Map v2、Snapshot Binding、Publication Progress、人工批准、发布授权、发布事件和目标 Git 历史。
- 展示已发布 Markdown 页面、Claims / Evidence、Source ID、Revision ID 和原生 Locator；相对页面链接仅允许跳转到当前可见快照。
- Markdown 不启用原始 HTML，并经过 sanitize 过滤。
- 提供后端测试、前端构建检查和 GitHub Actions CI。

全文搜索、图谱、AI 问答、图片资产预览、源文件行级预览和工作流 Runner 尚未实现。

## 项目结构

~~~text
.
├── backend/
│   ├── engineer_wiki_web/     # FastAPI、配置模型、路径与 Git 校验
│   └── tests/                 # 后端测试
├── frontend/
│   └── src/                   # React 管理界面与 Wiki Reader
├── config/
│   └── knowledge-bases.example.yaml
├── docs/
│   └── architecture.md       # 总体架构与接口契约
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
    └── config/
        └── knowledge-bases.yaml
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

浏览器打开：<http://127.0.0.1:5173>

Vite 开发服务器会将 /api 请求代理到 http://127.0.0.1:8000。后端 API 文档位于 <http://127.0.0.1:8000/docs>。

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

## 架构与后续实现

- [总体架构与接口契约](docs/architecture.md)
- [Wiki Reader 实现契约](docs/wiki-reader.md)
- [Published Snapshot 搜索与导航契约](docs/search-and-navigation.md)
- [Issue #3：基础工程与 Knowledge Base 配置管理](https://github.com/SwartzMss/engineer-wiki-web/issues/3)
- [Issue #5：已发布 Wiki Reader](https://github.com/SwartzMss/engineer-wiki-web/issues/5)

后续再实现全文搜索与页面关系图，最后接入上游 wiki-query 和知识维护工作流。当前实现不包含 Agent Runner、RAG、Embedding 或向量数据库。
