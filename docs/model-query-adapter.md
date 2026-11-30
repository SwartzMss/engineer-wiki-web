# Model Query Adapter：Linux Docker + OpenAI-compatible API

此 Adapter 是第一种内置的实际模型宿主。Web Backend 仍不直接调用模型 API；独立容器中的有限工具 Agent 调用管理员配置的 Chat Completions 服务。上游 Wiki Core 与 Skill 不变。仅支持已发布 Wiki 的只读 Query；不是完整上游 Skill Runtime。

## 1. 准备

- Linux、Python 3.11+、Docker CLI 和本地 Linux Docker daemon（支持 Unix socket；推荐 rootless，管理员负责 daemon 权限）。
- 可访问的 OpenAI-compatible `/v1/chat/completions` 模型端点，模型需支持 `tools`、`tool_choice: auto`、多轮 tool 消息和最终 JSON 输出。
- vLLM 需按具体模型与版本配置 auto tool choice 和相应 tool call parser；不能假设所有模型都支持。
- 管理员准备专用 Docker bridge 网络。若模型服务也是容器，推荐专用 internal bridge；若服务在内网其他机器，需额外配置出站防火墙，仅允许访问批准的模型端点。普通 bridge 本身不是出站白名单。
- 已存在并通过 Reader 验证的 Published Wiki；Skill commit 包含根 Skill、wiki-query Skill、规范文档与 Profile。

## 2. 构建与启动

在 Web 仓库根目录：

```bash
docker build -t engineer-wiki-query-adapter:local runtime-adapter
MODEL_IMAGE="$(docker image inspect --format '{{.Id}}' engineer-wiki-query-adapter:local)"

export ENGINEER_WIKI_WORKSPACE_ROOT=/path/to/authorized/workspace
export WIKI_MODEL_BASE_URL=https://your-approved-model-endpoint/v1
export WIKI_MODEL_NAME=your-model
# 需要认证时，从受控 secret manager 或管理员环境注入 WIKI_MODEL_API_KEY。
# 不把密钥写入仓库、Wiki 配置、浏览器请求或命令行。

python -m engineer_wiki_web.query_worker \
  --model-image "$MODEL_IMAGE" \
  --model-network your-approved-query-network
```

可用 `--docker-socket` 指定 rootless Unix socket、`--once` 单次消费，`--timeout` 设置容器执行超时（默认 300 秒）。模型端配置：

| 变量 | 含义 |
| --- | --- |
| WIKI_MODEL_BASE_URL | 管理员固定的 OpenAI-compatible API 根 URL，必须包含所需版本路径 |
| WIKI_MODEL_NAME | 模型名称 |
| WIKI_MODEL_API_KEY | 可选 Bearer token；不进入模型消息 |
| WIKI_MODEL_MAX_TOKENS | 单轮最大生成 token，默认 4096 |
| WIKI_MODEL_CONTEXT_BYTES | 工具消息累计字节预算，默认 196608；不是模型 tokenizer 的 token 数 |

默认使用 HTTPS。内网 HTTP 明文端点仅在部署方明确接受其传输风险时使用。容器运行时会将选定环境变量注入容器，具备 Docker 管理权限的人员可能通过 inspect 读取它们；应使用最小权限模型凭据。默认不启动 Worker，也不自动向任何公网服务发送数据。

## 3. 执行边界

每个 Query 启动一个新的、固定本地 image ID 的容器，不自动拉取镜像。镜像构建所用 Python 基础镜像及 daemon 由管理员信任与审核。容器以非 root 用户运行，根文件系统只读，丢弃所有 Linux capabilities，no-new-privileges，限制进程数、CPU、内存和临时目录。拒绝声明自动 Volume 的镜像；不挂载 Source、Wiki、Skill、Registry、SQLite、宿主目录或 Docker socket，不共享宿主 PID/network namespace。传输为标准输入/输出 JSON。容器可访问批准网络内的模型服务，网络出站白名单需额外建立。

模型只拥有四个受限工具：`list_pages`、`read_page`、`list_skill_files`、`read_skill`。没有 Shell、任意文件读取、URL fetch、Git 操作或写入工具。根 Skill 和 Query Skill 作为指令；其他固定 commit 中的 Markdown 规范和 Profile 通过工具按需读取。PASS 要求实际加载 Profile、实际读取被引用页面；Worker 再校验页面及 Evidence ID 归属。模型无法核验原始来源、完整 Map/Registry 产物，也不能保证答案语义正确；必须披露限制。

工具调用总量、模型轮次、输入输出和累积上下文均有上限。超限显式 BLOCKED，不静默丢弃证据。工具调用错误、协议错误或模型端不可用时失败，不假装模型执行成功。初始适配仍需完整 Published Snapshot 在 4 MiB 输入预算内，后续再扩展检索式传输。

## 4. 停止与故障

正常返回、取消、超时后均执行 Docker 强制删除容器；删除未获 daemon 确认时停止 Worker，不写入成功或取消终态，交由租约中断及人工核对。若 Worker 或整机突然退出，可能遗留容器；管理员可用 `docker ps -a --filter label=engineer-wiki.component=query-adapter` 检查，确认无活动任务后按具体容器 ID 删除。不会自动删除未知任务或候选 Workspace。远端模型请求可能已被模型服务接收，停止本地容器并不等于远端推理立即停止。

## 5. 验收

CI 运行工具循环、HTTP 协议、隔离参数及终止失败测试，并使用实际 Docker 容器、独立 internal 网络、模拟 Chat Completions 服务、真实 Git Wiki fixture 和 Run API 做一次端到端传输验证。此测试不进行真实模型推理。

目标环境仍需通过真实模型 POC：创建 Query、看到实际工具调用与有效答案、确认引用和取消行为，确认网络、凭据与实际模型上下文适配。只有在真实端点验证完成后才能宣称该部署的真实 AI Query 可用。后续 Source 辅助查询和写入工作流需要独立的安全与 Skill Runtime 契约。
