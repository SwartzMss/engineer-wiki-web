import test from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { SafeMarkdown } from '../src/SafeMarkdown.ts';

const render = markdown => renderToStaticMarkup(createElement(SafeMarkdown, { markdown }));

test('Markdown renders engineering answer headings, code, tables and lists', () => {
  const html = render([
    '## 模块设计', '', '**职责**', '', '- 初始化', '- 读取', '',
    '| 模块 | 接口 |', '| --- | --- |', '| core | start |', '',
    '~~~cpp', 'int main() {}', '~~~',
  ].join('\n'));
  assert.match(html, /<h2>模块设计<\/h2>/);
  assert.match(html, /<strong>职责<\/strong>/);
  assert.match(html, /<ul>/);
  assert.match(html, /<table>/);
  assert.match(html, /<pre><code/);
  assert.match(html, /int main\(\) \{\}/);
});

test('raw HTML, dangerous links and image loads are blocked', () => {
  const html = render([
    '<script>alert(1)</script>', '',
    '<img src="https://evil.example/track" onerror="alert(1)">', '',
    '[bad](javascript:alert(1))', '',
    '![图示](https://evil.example/track)', '',
    '[local](/api/v1/runs)', '',
    '[外部资料](https://example.com)',
  ].join('\n'));
  assert.doesNotMatch(html, /<script|<img|onerror=|href="javascript:|href="\/api|evil\.example/);
  assert.match(html, /图示/);
  assert.match(html, /href="https:\/\/example\.com"/);
  assert.match(html, /rel="noreferrer noopener"/);
});

test('unfinished streaming code block renders without error', () => {
  assert.match(render('~~~python\nprint("hello")'), /<pre><code/);
});


test('Mermaid fences become diagram containers while ordinary code remains code', () => {
  const html = render([
    '~~~mermaid',
    'flowchart TD',
    '  A[输入] --> B[处理]',
    '~~~',
    '',
    '~~~python',
    'print("hello")',
    '~~~',
  ].join('\n'));
  assert.match(html, /class="wiki-mermaid"/);
  assert.match(html, /正在渲染 Mermaid 图表/);
  assert.match(html, /<pre><code class="language-python">/);
  assert.match(html, /print\(&quot;hello&quot;\)/);
});
