# Document Parser

离线解析 DOC、DOCX、PDF 的公共 Python 实现，供 DeepQuery Worker 和 Ingest / Update Skill 共用。

## 安装

在仓库根目录安装项目：

```bash
python -m pip install -e .
```

Windows：

```powershell
py -3.11 -m pip install -e .
```

安装后提供命令：

```bash
engineer-wiki-document search path/to/design.docx "startup"
engineer-wiki-document parse path/to/design.docx
```

`python-docx` 会自动安装 `lxml`；`pypdf` 用于 PDF 文本提取。依赖安装完成后，解析过程不访问网络。

旧版 `.doc` 需要额外安装 LibreOffice，并确保 `soffice` 或 `libreoffice` 位于 PATH。DOCX / PDF 不需要 LibreOffice。

## 支持范围

| 格式 | 当前提取内容 | Locator |
|---|---|---|
| DOCX | 正文段落、标题样式、表格单元格、页眉 / 页脚 | `paragraph:N`、`table:N/row:N/cell:N`、section Locator |
| DOC | LibreOffice 转换后提取段落和表格 | 转换后保留的段落 / 表格 Locator |
| PDF | 每页可提取文本 | `page:N` |

不执行 OCR；扫描 PDF 或图片中的文字不会被识别。PDF 复杂表格不保证结构化还原；旧版 DOC 转换后不保证原始 Word 页码映射。

## 输出与证据

JSON 包含原始文件名、格式、大小、SHA-256、解析器版本及 `blocks[]`。每个 block 包含 `locator`、`kind` 和 `text`。

Evidence 必须引用原始文件路径、Raw Source Revision、原始文件 SHA-256 和 block Locator。解析后的 JSON 只是读取视图，不替代原始文件，也不能将解析 JSON 的行号作为原始文档位置。

## 资源与失败

- 默认原始文件大小上限 64 MiB、PDF 页数上限 2,000、内容块上限 100,000。
- DOCX 检查 ZIP 条目数量、解压总大小和压缩比，防止异常归档。
- 加密 PDF、损坏文档、超限内容和缺失 LibreOffice 均明确失败。
- DeepQuery 将解析后的 JSON 限制在 64 MiB，并将其实际字节计入单次 Run 物化预算。
