# Document Parser

DOCX 解析由独立的 [engineer-wiki-document](https://github.com/SwartzMss/engineer-wiki-document) Python 包提供。Engineer Wiki Web 不再维护解析器实现；DeepQuery Worker 通过 Python API 调用，Engineer LLM Wiki 的 Ingest / Update Skill 使用同一包的 CLI。

## 安装

DOCX 能力是可选依赖。在线环境在 Web 项目根目录执行：

~~~bash
python -m pip install -e ".[document]"
~~~

Windows：

~~~powershell
py -3.11 -m pip install -e ".[document]"
~~~

这会安装独立解析包，并由 pip 自动安装 python-docx 和 lxml。基础 Reader、Search、Graph 和不读取 DOCX 的 DeepQuery 不依赖该包。若未安装，Worker 仍可启动；请求读取 DOCX 时会返回明确的缺失依赖错误。

内网离线环境不要安装 document extra（它使用 Git 源）。先从 engineer-wiki-document 仓库下载与目标操作系统、CPU 架构和 Python 主次版本匹配的离线 wheelhouse，再在 Worker 的 Python 环境执行：

~~~bash
python -m pip install --no-index --find-links=/path/to/wheelhouse engineer-wiki-document
~~~

wheelhouse 包含解析器、python-docx、lxml 及其他运行时依赖。lxml 是平台相关的二进制 Wheel，Windows / Linux、x64 / ARM64 和 Python ABI 不可混用。离线包生成和下载方式见独立解析器仓库 README。

## 命令行与 Python API

终端 Skill 使用：

~~~bash
engineer-wiki-document search path/to/design.docx "startup"
engineer-wiki-document parse path/to/design.docx
~~~

Worker 使用相同包的 Python API：

~~~python
from engineer_wiki_document import parse_document_bytes, search_document

parsed = parse_document_bytes(raw_bytes, "design.docx")
matches = search_document(parsed, "startup")
~~~

## 支持范围

| 格式 | 当前提取内容 | Locator |
|---|---|---|
| DOCX | 正文段落、标题样式、表格单元格、页眉 / 页脚 | paragraph:N、table:N/row:N/cell:N、section Locator |

旧版 .doc、PDF、图片 OCR 和复杂嵌套对象的完整提取暂不支持。

## 输出与证据

JSON 包含原始文件名、格式、大小、SHA-256、解析器版本及 blocks[]。每个 block 包含 locator、kind 和 text。

Evidence 必须引用原始文件路径、Raw Source Revision、原始文件 SHA-256 和 block Locator。解析后的 JSON 只是读取视图，不替代原始文件，也不能将解析 JSON 的行号作为原始文档位置。

## 资源与失败

- 默认原始文件大小上限 64 MiB，内容块上限 100,000。
- DOCX 检查 ZIP 条目数量、解压总大小和压缩比，防止异常归档。
- 损坏 DOCX 和超限文档会返回明确错误。DOCX 内的图片文字暂不提取。
- DeepQuery 将解析后的 JSON 限制在 64 MiB，并将其实际字节计入单次 Run 物化预算。
