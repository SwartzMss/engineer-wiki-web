import assert from 'node:assert/strict';
import testRunner from 'node:test';

import { buildGraphLayout } from '../src/graph-layout.ts';

const graph = {
  knowledge_base_id: 'demo',
  snapshot_id: 'snapshot-1',
  nodes: [
    { page_id: 'overview', title: '总览', page_type: 'overview', content_status: 'accepted' },
    { page_id: 'core', title: '核心模块', page_type: 'module', content_status: 'stale' },
    { page_id: 'runtime', title: '运行流程', page_type: 'process', content_status: 'unreviewed' },
    { page_id: 'isolated', title: '独立页面', page_type: 'document', content_status: 'accepted' },
  ],
  edges: [
    { source_page_id: 'overview', target_page_id: 'core', link_text: '核心模块', target_path: 'core.md', anchor: null },
    { source_page_id: 'overview', target_page_id: 'core', link_text: '核心模块说明', target_path: 'core.md', anchor: null },
    { source_page_id: 'core', target_page_id: 'overview', link_text: '返回总览', target_path: 'index.md', anchor: null },
    { source_page_id: 'core', target_page_id: 'runtime', link_text: '运行流程', target_path: 'runtime.md', anchor: null },
  ],
  warnings: [],
  truncated: false,
};

testRunner('aggregates repeated page links without changing the underlying link count', () => {
  const layout = buildGraphLayout(graph, 'core');
  assert.ok(layout);
  assert.equal(layout.relationCount, 3);
  assert.equal(layout.linkCount, 4);
  assert.equal(layout.edges.length, 3);
  assert.equal(layout.edges.find((edge) => edge.sourcePageId === 'overview')?.count, 2);
  const forwardPath = layout.edges.find((edge) =>
    edge.sourcePageId === 'overview' && edge.targetPageId === 'core')?.path;
  const reversePath = layout.edges.find((edge) =>
    edge.sourcePageId === 'core' && edge.targetPageId === 'overview')?.path;
  assert.ok(forwardPath);
  assert.ok(reversePath);
  const forwardControlY = Number(forwardPath.match(/ Q [-\d.]+ ([-\d.]+)/)?.[1]);
  const reverseControlY = Number(reversePath.match(/ Q [-\d.]+ ([-\d.]+)/)?.[1]);
  assert.notEqual(forwardControlY, reverseControlY);
  assert.deepEqual(layout.metrics.get('core'), {
    incomingLinks: 2,
    outgoingLinks: 2,
    incomingRelations: 1,
    outgoingRelations: 2,
    degree: 2,
  });
});

testRunner('keeps the selected page central and marks only its direct neighbors as related', () => {
  const layout = buildGraphLayout(graph, 'core');
  assert.ok(layout);
  assert.deepEqual(layout.positions.get('core'), {
    x: layout.width / 2,
    y: layout.height / 2,
  });
  assert.deepEqual([...layout.relatedNodeIds].sort(), ['core', 'overview', 'runtime']);
  assert.equal(layout.relatedNodeIds.has('isolated'), false);
});

testRunner('produces deterministic finite positions and paths, including self-links', () => {
  const withSelfLink = {
    ...graph,
    edges: [
      ...graph.edges,
      { source_page_id: 'runtime', target_page_id: 'runtime', link_text: '本页', target_path: 'runtime.md', anchor: null },
    ],
  };
  const first = buildGraphLayout(withSelfLink);
  const second = buildGraphLayout(withSelfLink);
  assert.ok(first);
  assert.ok(second);
  assert.deepEqual([...first.positions], [...second.positions]);
  assert.deepEqual(first.edges.map((edge) => edge.path), second.edges.map((edge) => edge.path));
  for (const point of first.positions.values()) {
    assert.ok(Number.isFinite(point.x));
    assert.ok(Number.isFinite(point.y));
  }
  for (const edge of first.edges) {
    assert.ok(edge.path.length > 0);
    assert.equal(/NaN|Infinity/.test(edge.path), false);
  }
});

testRunner('returns no layout for an empty graph', () => {
  assert.equal(buildGraphLayout({ ...graph, nodes: [], edges: [] }), null);
});
