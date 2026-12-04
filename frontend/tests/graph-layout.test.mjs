import assert from 'node:assert/strict';
import testRunner from 'node:test';

import { buildGraphLayout, buildUnifiedGraphLayout } from '../src/graph-layout.ts';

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



testRunner('lays out typed knowledge nodes and preserves semantic relationship labels', () => {
  const nodes = [
    { id: 'page:startup', node_type: 'page', label: '启动流程', subtitle: 'process' },
    { id: 'page:config', node_type: 'page', label: '配置模块', subtitle: 'module' },
    { id: 'claim:startup.order', node_type: 'claim', label: '先初始化配置，再启动服务', subtitle: 'startup.order' },
    { id: 'evidence:startup.impl', node_type: 'evidence', label: 'initialize(); start();', subtitle: 'implementation' },
    { id: 'revision:repo:abc123', node_type: 'revision', label: 'abc123', subtitle: 'selected' },
    { id: 'source:repo', node_type: 'source', label: '工程源码', subtitle: 'repo' },
  ];
  const edges = [
    { id: 'e1', source_id: 'page:startup', target_id: 'page:config', relation_type: 'page_link', label: 'Markdown 链接' },
    { id: 'e2', source_id: 'page:startup', target_id: 'claim:startup.order', relation_type: 'has_claim', label: '包含观点' },
    { id: 'e3', source_id: 'claim:startup.order', target_id: 'evidence:startup.impl', relation_type: 'supports', label: '支持' },
    { id: 'e4', source_id: 'evidence:startup.impl', target_id: 'revision:repo:abc123', relation_type: 'from_revision', label: '来自版本' },
    { id: 'e5', source_id: 'revision:repo:abc123', target_id: 'source:repo', relation_type: 'belongs_to_source', label: '属于来源' },
  ];

  const layout = buildUnifiedGraphLayout(nodes, edges, 'page:startup');

  assert.ok(layout);
  assert.deepEqual(layout.positions.get('page:startup'), {
    x: layout.width / 2,
    y: layout.height / 2,
  });
  assert.deepEqual([...layout.relatedNodeIds].sort(), [
    'claim:startup.order',
    'page:config',
    'page:startup',
  ]);
  assert.equal(layout.metrics.get('claim:startup.order')?.incoming, 1);
  assert.equal(layout.metrics.get('claim:startup.order')?.outgoing, 1);
  assert.equal(layout.edges.find((edge) => edge.relationType === 'supports')?.label, '支持');
  assert.equal(layout.edges.length, 5);
  assert.ok(layout.edges.every((edge) => edge.path.length > 0));
});


testRunner('produces deterministic finite positions for a mixed knowledge graph', () => {
  const nodes = [
    { id: 'page:a', node_type: 'page', label: 'A', subtitle: 'page' },
    { id: 'claim:a', node_type: 'claim', label: 'Claim A', subtitle: 'claim' },
    { id: 'evidence:a', node_type: 'evidence', label: 'Evidence A', subtitle: 'evidence' },
    { id: 'revision:a', node_type: 'revision', label: 'Revision A', subtitle: 'revision' },
    { id: 'source:a', node_type: 'source', label: 'Source A', subtitle: 'source' },
  ];
  const edges = [
    { id: '1', source_id: 'page:a', target_id: 'claim:a', relation_type: 'has_claim', label: '包含观点' },
    { id: '2', source_id: 'claim:a', target_id: 'evidence:a', relation_type: 'supports', label: '支持' },
    { id: '3', source_id: 'evidence:a', target_id: 'revision:a', relation_type: 'from_revision', label: '来自版本' },
    { id: '4', source_id: 'revision:a', target_id: 'source:a', relation_type: 'belongs_to_source', label: '属于来源' },
  ];
  const first = buildUnifiedGraphLayout(nodes, edges);
  const second = buildUnifiedGraphLayout(nodes, edges);

  assert.ok(first);
  assert.ok(second);
  assert.deepEqual([...first.positions], [...second.positions]);
  assert.deepEqual(first.edges.map((edge) => edge.path), second.edges.map((edge) => edge.path));
  for (const point of first.positions.values()) {
    assert.ok(Number.isFinite(point.x));
    assert.ok(Number.isFinite(point.y));
  }
});



testRunner('renders self-referential page links as visible loops in the unified graph', () => {
  const nodes = [
    { id: 'page:self', node_type: 'page', label: 'Self', subtitle: 'page' },
  ];
  const edges = [
    { id: 'self', source_id: 'page:self', target_id: 'page:self', relation_type: 'page_link', label: '本页' },
  ];
  const layout = buildUnifiedGraphLayout(nodes, edges, 'page:self');

  assert.ok(layout);
  assert.equal(layout.edges.length, 1);
  assert.match(layout.edges[0].path, / C /);
  assert.equal(/NaN|Infinity/.test(layout.edges[0].path), false);
});



testRunner('separates reciprocal knowledge graph relations into distinct curves', () => {
  const nodes = [
    { id: 'page:a', node_type: 'page', label: 'A', subtitle: 'page' },
    { id: 'page:b', node_type: 'page', label: 'B', subtitle: 'page' },
  ];
  const edges = [
    { id: 'forward', source_id: 'page:a', target_id: 'page:b', relation_type: 'page_link', label: 'A to B' },
    { id: 'reverse', source_id: 'page:b', target_id: 'page:a', relation_type: 'page_link', label: 'B to A' },
  ];
  const layout = buildUnifiedGraphLayout(nodes, edges, 'page:a');

  assert.ok(layout);
  const forward = layout.edges.find((edge) => edge.sourceId === 'page:a');
  const reverse = layout.edges.find((edge) => edge.sourceId === 'page:b');
  assert.ok(forward);
  assert.ok(reverse);
  assert.notEqual(forward.path, reverse.path);
});
