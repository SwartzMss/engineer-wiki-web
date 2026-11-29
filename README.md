# Engineer Wiki Web

面向工程知识库的 Web 应用。规划用一个网页浏览多个知识库、查看页面关系，并就代码和文档提出带来源引用的问题。

**项目处于设计阶段。** 下面描述首版计划和本地部署布局。

## 首版范围

- **Wiki 阅读**：按知识库浏览已发布页面，从知识页跳转到证据和固定版本的原文。
- **图谱**：从已发布页面的交叉引用生成可点击的页面关系图。代码调用、依赖和概念关系需要有对应证据，再作为单独的关系类型展示。
- **对话问答**：选择知识库后提问，查看回答引用的 Wiki 页面与原始来源。证据不足时，按配置读取固定版本的来源进行核验。
- **更新任务**：登记来源、发起入库或更新、查看候选差异和检查结果。人工批准并授权发布后，网页才读取新知识。

## 仓库分工

| 仓库 | 职责 |
| --- | --- |
| `engineer-wiki-web` | 网页、后端、知识库配置、任务执行器和检索索引 |
| `engineer-llm-wiki` | Agent 使用的 Skill、知识格式、入库、查询、更新与质量门禁 |
| 来源仓库 | 业务代码、设计文档、产品规范或官方资料 |
| Wiki 知识仓库 | 生成的 `wiki/`、证据、来源映射及发布记录引用 |

一个知识库可以接入多个来源仓库。同一个来源仓库也可以服务多个知识库，每个知识库分别记录使用的来源版本。

## 本地部署布局

```text
engineering-wiki/
├── engineer-wiki-web/       # Web 应用
├── engineer-llm-wiki/       # 固定版本的 Skill 包
├── sources/
│   ├── QNX_Wiki/            # QNX 原始资料
│   ├── product-a-code/      # 业务代码
│   └── product-a-design/    # 需求与设计文档
└── knowledge/
    ├── qnx-knowledge/       # 独立 Wiki Git 仓库
    ├── qnx-knowledge-records/ # 对应的外部 Records Registry
    ├── product-a-wiki/      # 独立 Wiki Git 仓库
    └── product-a-wiki-records/ # 对应的外部 Records Registry
```

Web 后端按知识库配置解析来源仓库、目标 Wiki 和 Skill 版本。本地布局里的这些目录都是独立检出的仓库，通过路径配置关联。当前可执行 Source Adapter 为 Git；纯文档知识库也应以 Git 仓库提供文档来源，独立非 Git 来源尚未接入。后台执行器需要能访问对应目录、固定的 Git commit，以及验证发布状态所需的记录 Registry。搜索和图谱索引可从已验证的发布快照重建。

## Web 如何使用 Skill

```mermaid
flowchart LR
    UI[浏览器] --> API[Web 后端]
    API --> Wiki[已验证的发布快照]
    API --> Agent[后台 Agent 执行器]
    Skill[固定版本的 Skill 包] --> Agent
    Source[固定版本的 Git 来源] --> Agent
    Wiki --> Agent
    Agent --> Candidate[候选更新]
    Candidate --> Lint[wiki-lint]
    Lint --> Human[人工批准]
    Human --> Auth[显式发布授权]
    Auth --> Publish[发布执行与回执验证]
    Publish --> Wiki
    Registry[外部 Records Registry] <--> Agent
    Registry --> API
```

浏览器通过后端提交请求。问答任务调用 `wiki-query`，默认只读。入库和更新任务调用 `wiki-ingest` 或 `wiki-update` 产生候选，再对冻结候选执行 `wiki-lint`。AI Review PASS 后仍需人工批准；批准与显式发布授权分离。发布后还要验证 Registry 回执和目标 Git 历史，Reader 才会将新知识纳入发布快照。Web 的阅读、图谱和搜索以同一个已验证发布快照为准。

首个接入案例计划使用 `QNX_Wiki/raw/` 中的一组 QNX SDP 8.0 文档，打通入库、阅读、页面关系、带原文引用的问答和更新流程。

## 架构设计

- [总体架构与接口契约](docs/architecture.md)

## 相关仓库

- [Engineer LLM Wiki 工作流](https://github.com/SwartzMss/engineer-llm-wiki)
- [QNX 原始资料](https://github.com/SwartzMss/QNX_Wiki)
