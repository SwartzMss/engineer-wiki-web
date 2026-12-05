import test from 'node:test';
import assert from 'node:assert/strict';
import { splitAnswerSections } from '../src/answer-sections.ts';

test('separates a trailing model-generated Footnotes section', () => {
  const result = splitAnswerSections([
    '## 结论',
    '',
    '模块由初始化和任务调度两部分组成。',
    '',
    '## Footnotes',
    '',
    '- [^1]: 由模型生成的来源说明',
  ].join('\n'));

  assert.equal(result.answer, '## 结论\n\n模块由初始化和任务调度两部分组成。');
  assert.equal(result.footnotes, '- [^1]: 由模型生成的来源说明');
});

test('recognizes Chinese reference headings and keeps their content available', () => {
  const result = splitAnswerSections('回答正文\n\n## 参考资料\n\n- Wiki 页面中的相关描述');
  assert.equal(result.answer, '回答正文');
  assert.equal(result.footnotes, '- Wiki 页面中的相关描述');
});

test('does not split a reference heading when another peer section follows', () => {
  const markdown = [
    '## 结论',
    '',
    '模块由初始化和调度两部分组成。',
    '',
    '## Sources',
    '',
    '- 一条补充资料',
    '',
    '## 实现流程',
    '',
    '先初始化，再开始调度。',
  ].join('\n');

  const result = splitAnswerSections(markdown);
  assert.equal(result.answer, markdown);
  assert.equal(result.footnotes, null);
});

test('keeps nested headings inside a trailing reference section', () => {
  const markdown = [
    '## 结论',
    '',
    '模块由初始化和调度两部分组成。',
    '',
    '## Footnotes',
    '',
    '- [^1]: 第一条补充资料',
    '',
    '### Additional sources',
    '',
    '- [^2]: 第二条补充资料',
  ].join('\n');

  const result = splitAnswerSections(markdown);
  assert.equal(result.answer, '## 结论\n\n模块由初始化和调度两部分组成。');
  assert.equal(result.footnotes, [
    '- [^1]: 第一条补充资料',
    '',
    '### Additional sources',
    '',
    '- [^2]: 第二条补充资料',
  ].join('\n'));
});

test('does not split a Footnotes heading inside a fenced code block', () => {
  const markdown = [
    '## 示例',
    '',
    '\x60\x60\x60markdown',
    '## Footnotes',
    '- 这只是代码示例',
    '\x60\x60\x60',
    '',
    '正文继续。',
  ].join('\n');

  const result = splitAnswerSections(markdown);
  assert.equal(result.answer, markdown);
  assert.equal(result.footnotes, null);
});

test('leaves answers without a usable trailing reference section unchanged', () => {
  for (const markdown of [
    '普通回答，没有脚注。',
    '## Footnotes\n\n只有脚注，没有正文。',
    '正文\n\n## Footnotes',
  ]) {
    const result = splitAnswerSections(markdown);
    assert.equal(result.answer, markdown);
    assert.equal(result.footnotes, null);
  }
});
