import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveWikiAssetUrl } from '../src/wiki-assets.ts';

function query(url) {
  return new URL(url, 'http://127.0.0.1');
}

test('resolves a relative image path against the Markdown page', () => {
  const result = resolveWikiAssetUrl(
    '../assets/board diagram.png',
    'modules/core.md',
    'demo',
    'page-' + 'a'.repeat(64),
    'snapshot-1',
  );
  assert.ok(result);
  const parsed = query(result);
  assert.equal(parsed.pathname, '/api/v1/knowledge-bases/demo/assets');
  assert.equal(parsed.searchParams.get('path'), 'assets/board diagram.png');
  assert.equal(parsed.searchParams.get('root_relative'), 'true');
  assert.equal(parsed.searchParams.get('snapshot_id'), 'snapshot-1');
});

test('supports Wiki-root paths and ignores query strings and fragments', () => {
  const result = resolveWikiAssetUrl(
    '/assets/core.png?download=1#preview',
    'modules/core.md',
    'demo',
    'page-1',
    'snapshot-1',
  );
  assert.ok(result);
  assert.equal(query(result).searchParams.get('path'), 'assets/core.png');
  assert.equal(query(result).searchParams.get('root_relative'), 'true');
});

test('rejects remote, protocol-relative, data and unsafe image paths', () => {
  const page = 'modules/core.md';
  const args = ['demo', 'page-1', 'snapshot-1'];
  for (const src of [
    'https://example.com/track.png',
    '//example.com/track.png',
    'data:image/png;base64,AAAA',
    '../../private.png',
    '/%2e%2e/private.png',
    '..%2f..%2fprivate.png',
    '..\\private.png',
    '',
  ]) {
    assert.equal(resolveWikiAssetUrl(src, page, ...args), null, src);
  }
});
