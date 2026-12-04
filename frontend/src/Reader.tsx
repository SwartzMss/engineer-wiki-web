import QueryPanel from './QueryPanel';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { SafeMarkdown } from './SafeMarkdown';
import type { Components } from 'react-markdown';
import {
  AlertCircle,
  FileText,
  MessageCircle,
  Network,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import { ApiError, fetchWikiGraph, fetchWikiPage, fetchWikiSearch, fetchWikiSnapshot } from './api';
import {
  buildUnifiedGraphLayout,
  UNIFIED_GRAPH_NODE_HEIGHT,
  UNIFIED_GRAPH_NODE_WIDTH,
} from './graph-layout';
import type {
  GraphResponse,
  GraphKnowledgeNode,
  WikiSnapshot,
  SearchResponse,
  SearchResult,
  WikiPage,
  WikiPageSummary,
  PageKnowledge,
} from './types';

interface ReaderProps {
  knowledgeBaseId: string;
}

type WorkspaceView = 'graph' | 'chat';

const views = [
  { id: 'graph', label: '知识图谱', icon: Network },
  { id: 'chat', label: '对话', icon: MessageCircle },
] as const;

const searchFieldLabels: Record<SearchResult['matched_fields'][number], string> = {
  title: '标题',
  claim: '观点',
  evidence: '证据',
  body: '正文',
};

const claimStatusLabels: Record<string, string> = {
  verified: '已验证',
  inferred: '推断',
  unknown: '未知',
  stale: '已过期',
  contradicted: '存在矛盾',
};

const evidenceStatusLabels: Record<string, string> = {
  valid: '有效',
  unverified: '未验证',
  stale: '已过期',
  inaccessible: '无法访问',
  conflicting: '冲突',
  redacted: '已脱敏',
};

function viewFromUrl(): WorkspaceView {
  return new URLSearchParams(window.location.search).get('view') === 'chat' ? 'chat' : 'graph';
}

function pageFromUrl(): string | null {
  return new URLSearchParams(window.location.hash.slice(1)).get('page');
}

function viewUrl(view: WorkspaceView): URL {
  const url = new URL(window.location.href);
  url.searchParams.set('view', view);
  url.hash = '';
  return url;
}

function highlightQuery(text: string, query: string): ReactNode {
  const trimmed = query.trim();
  if (!trimmed) return text;
  const escaped = Array.from(trimmed, (character) =>
    '.^$*+?()[]{}|\\'.includes(character) ? '\\' + character : character,
  ).join('');
  const parts = text.split(new RegExp('(' + escaped + ')', 'ig'));
  return parts.map((part, index) =>
    part.toLocaleLowerCase() === trimmed.toLocaleLowerCase()
      ? <mark key={index}>{part}</mark>
      : <span key={index}>{part}</span>,
  );
}

function escapesWikiRoot(href: string, currentPath: string): boolean {
  const normalizedHref = href.replace(/\\/g, '/');
  const rawPath = normalizedHref.split(/[?#]/, 1)[0];
  if (!rawPath) return false;
  let depth = rawPath.startsWith('/')
    ? 0
    : currentPath.split('/').slice(0, -1).length;
  const segments = rawPath.replace(/^\/+/, '').split('/');
  for (const segment of segments) {
    const normalized = segment.replace(/%2e/gi, '.');
    if (normalized === '.') continue;
    if (normalized === '..') {
      if (depth === 0) return true;
      depth -= 1;
    } else if (segment !== '') {
      depth += 1;
    }
  }
  return false;
}

function resolveWikiTarget(
  href: string,
  currentPath: string,
  pagesByPath: Map<string, WikiPageSummary>,
): WikiPageSummary | null {
  try {
    const base = new URL(currentPath.split('/').map(encodeURIComponent).join('/'), 'https://wiki.local/');
    const target = new URL(href, base);
    if (target.origin !== 'https://wiki.local' || escapesWikiRoot(href, currentPath)) return null;
    const path = decodeURIComponent(target.pathname.replace(/^\/+/, ''));
    return pagesByPath.get(path) ?? null;
  } catch {
    return null;
  }
}

function MarkdownContent({
  page,
  pages,
  onNavigate,
}: {
  page: WikiPage;
  pages: WikiPageSummary[];
  onNavigate: (pageId: string) => void;
}) {
  const pagesByPath = useMemo(() => new Map(pages.map((item) => [item.path, item])), [pages]);
  const components: Components = {
    a: ({ href, children }) => {
      if (!href) return <span>{children}</span>;
      if (href.startsWith('#')) return <a href={href}>{children}</a>;
      if (/^(https?:|mailto:|\/\/)/i.test(href)) {
        return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
      }
      const target = resolveWikiTarget(href, page.path, pagesByPath);
      if (!target) {
        return <span className="wiki-link-unavailable" title="目标不在当前 Wiki 快照中">{children}</span>;
      }
      const handleClick = (event: MouseEvent<HTMLAnchorElement>) => {
        event.preventDefault();
        onNavigate(target.page_id);
      };
      return <a href={'#page=' + encodeURIComponent(target.page_id)} onClick={handleClick}>{children}</a>;
    },
    img: ({ alt }) => (
      <span className="wiki-image-placeholder">
        <FileText size={14} /> {alt || '图片资源暂不可用'}
      </span>
    ),
  };

  return (
    <div className="markdown-body">
      <SafeMarkdown markdown={page.markdown} components={components} />
    </div>
  );
}


type GraphCanvasNode = Omit<GraphKnowledgeNode, 'node_type'> & {
  node_type: GraphKnowledgeNode['node_type'] | 'page';
  page_id?: string;
  page_type?: string;
  content_status?: 'accepted' | 'stale' | 'unreviewed';
  path?: string;
};

const graphNodeTypeLabels: Record<GraphCanvasNode['node_type'], string> = {
  page: '页面',
  claim: '观点',
  evidence: '证据',
  revision: '版本',
  source: '来源',
};

const graphNodeStatusLabels: Record<string, string> = {
  accepted: '已接受',
  stale: '待复核',
  unreviewed: '未标注',
  verified: '已验证',
  inferred: '推断',
  unknown: '未知',
  contradicted: '存在矛盾',
  valid: '有效',
  unverified: '未验证',
  inaccessible: '无法访问',
  conflicting: '冲突',
  redacted: '已脱敏',
  selected: '当前版本',
  historical: '历史版本',
  mismatch: '版本不匹配',
  accessible: '可访问',
};

function PageGraphPanel({
  graph,
  selectedPageId,
  loading,
  error,
  onNavigate,
}: {
  graph: GraphResponse | null;
  selectedPageId: string | null;
  loading: boolean;
  error: string | null;
  onNavigate: (pageId: string) => void;
}) {
  const [pageTypeFilter, setPageTypeFilter] = useState('');
  const [selectedKnowledgeNodeId, setSelectedKnowledgeNodeId] = useState<string | null>(null);

  useEffect(() => {
    setSelectedKnowledgeNodeId(null);
  }, [selectedPageId]);

  const pageTypes = useMemo(
    () => [...new Set((graph?.nodes ?? []).map((node) => node.page_type))].sort(),
    [graph?.nodes],
  );

  useEffect(() => {
    if (pageTypeFilter && !pageTypes.includes(pageTypeFilter)) setPageTypeFilter('');
  }, [pageTypeFilter, pageTypes]);

  const visiblePageNodes = useMemo(
    () => (graph?.nodes ?? []).filter((node) => !pageTypeFilter || node.page_type === pageTypeFilter),
    [graph?.nodes, pageTypeFilter],
  );

  const visiblePageIds = useMemo(
    () => new Set(visiblePageNodes.map((node) => 'page:' + node.page_id)),
    [visiblePageNodes],
  );

  const canvasNodes = useMemo<GraphCanvasNode[]>(() => {
    if (!graph) return [];
    const visibleIds = new Set(visiblePageIds);
    const knowledgeEdges = graph.knowledge_graph?.edges ?? [];

    // Keep the full knowledge chain attached to the selected page types, but do not
    // pull filtered-out page nodes back into the canvas through shared Claims/Sources.
    for (const edge of knowledgeEdges) {
      if (visiblePageIds.has(edge.source_id) && !edge.target_id.startsWith('page:')) {
        visibleIds.add(edge.target_id);
      }
      if (visiblePageIds.has(edge.target_id) && !edge.source_id.startsWith('page:')) {
        visibleIds.add(edge.source_id);
      }
    }
    let changed = true;
    while (changed) {
      changed = false;
      for (const edge of knowledgeEdges) {
        if (edge.source_id.startsWith('page:') || edge.target_id.startsWith('page:')) continue;
        if (visibleIds.has(edge.source_id) && !visibleIds.has(edge.target_id)) {
          visibleIds.add(edge.target_id);
          changed = true;
        } else if (visibleIds.has(edge.target_id) && !visibleIds.has(edge.source_id)) {
          visibleIds.add(edge.source_id);
          changed = true;
        }
      }
    }

    const pages: GraphCanvasNode[] = visiblePageNodes.map((node) => ({
      id: 'page:' + node.page_id,
      node_type: 'page',
      label: node.title,
      subtitle: node.page_type + ' · ' + (graphNodeStatusLabels[node.content_status] ?? node.content_status),
      status: node.content_status,
      page_id: node.page_id,
      page_type: node.page_type,
      content_status: node.content_status,
      path: node.path,
    }));
    const knowledgeNodes = (graph.knowledge_graph?.nodes ?? [])
      .filter((node) => visibleIds.has(node.id));
    return [...pages, ...knowledgeNodes];
  }, [graph, visiblePageNodes, visiblePageIds]);

  const canvasEdges = useMemo(() => {
    if (!graph) return [];
    const visibleIds = new Set(canvasNodes.map((node) => node.id));
    const pageGroups = new Map<string, {
      source_id: string;
      target_id: string;
      labels: string[];
      count: number;
    }>();
    for (const edge of graph.edges) {
      const sourceId = 'page:' + edge.source_page_id;
      const targetId = 'page:' + edge.target_page_id;
      if (!visibleIds.has(sourceId) || !visibleIds.has(targetId)) continue;
      const key = sourceId + '\u0000' + targetId;
      const group = pageGroups.get(key) ?? {
        source_id: sourceId,
        target_id: targetId,
        labels: [],
        count: 0,
      };
      group.count += 1;
      if (edge.link_text && !group.labels.includes(edge.link_text) && group.labels.length < 3) {
        group.labels.push(edge.link_text);
      }
      pageGroups.set(key, group);
    }
    const pageEdges = [...pageGroups.values()].map((group) => ({
      id: 'page-link:' + group.source_id + ':' + group.target_id,
      source_id: group.source_id,
      target_id: group.target_id,
      relation_type: 'page_link',
      label: (group.labels.join('、') || 'Markdown 页面链接')
        + (group.count > 1 ? '（' + group.count + ' 条）' : ''),
    }));
    const knowledgeEdges = (graph.knowledge_graph?.edges ?? [])
      .filter((edge) => visibleIds.has(edge.source_id) && visibleIds.has(edge.target_id));
    return [...pageEdges, ...knowledgeEdges];
  }, [graph, canvasNodes]);

  const selectedPageNodeId = selectedPageId ? 'page:' + selectedPageId : null;
  const selectedPageVisible = !!selectedPageNodeId && visibleIdsHas(canvasNodes, selectedPageNodeId);
  const activeSelectedNodeId = selectedKnowledgeNodeId && canvasNodes.some((node) => node.id === selectedKnowledgeNodeId)
    ? selectedKnowledgeNodeId
    : selectedPageVisible ? selectedPageNodeId : null;

  useEffect(() => {
    if (selectedKnowledgeNodeId && !canvasNodes.some((node) => node.id === selectedKnowledgeNodeId)) {
      setSelectedKnowledgeNodeId(null);
    }
  }, [selectedKnowledgeNodeId, canvasNodes]);

  const layout = useMemo(
    () => buildUnifiedGraphLayout(canvasNodes, canvasEdges, activeSelectedNodeId),
    [canvasNodes, canvasEdges, activeSelectedNodeId],
  );
  const selectedPage = graph?.nodes.find((node) => node.page_id === selectedPageId);
  const selectedKnowledgeNode = canvasNodes.find((node) =>
    node.id === activeSelectedNodeId && node.node_type !== 'page');

  const nodeCounts = useMemo(() => ({
    page: canvasNodes.filter((node) => node.node_type === 'page').length,
    claim: canvasNodes.filter((node) => node.node_type === 'claim').length,
    evidence: canvasNodes.filter((node) => node.node_type === 'evidence').length,
    revision: canvasNodes.filter((node) => node.node_type === 'revision').length,
    source: canvasNodes.filter((node) => node.node_type === 'source').length,
  }), [canvasNodes]);

  const graphWarnings = [
    ...(graph?.warnings ?? []).map((warning) => ({
      key: 'link:' + (warning.page_id ?? '') + ':' + (warning.target ?? '') + ':' + warning.reason,
      location: warning.page_id ?? '图谱',
      target: warning.target,
      message: warning.reason,
    })),
    ...(graph?.knowledge_graph?.warnings ?? []).map((warning, index) => ({
      key: 'knowledge:' + warning.path + ':' + index,
      location: warning.path,
      target: undefined,
      message: warning.message,
    })),
  ];

  function handleNodeActivate(node: GraphCanvasNode) {
    if (node.node_type === 'page' && node.page_id) {
      setSelectedKnowledgeNodeId(null);
      onNavigate(node.page_id);
      return;
    }
    setSelectedKnowledgeNodeId(node.id);
  }

  const graphHasNodes = canvasNodes.length > 0;

  return (
    <div className="reader-graph-panel">
      {loading && <div className="reader-graph-message"><RefreshCw size={14} className="spin" /> 正在构建当前快照的知识关系…</div>}
      {error && <div className="reader-graph-error"><AlertCircle size={14} /> {error}</div>}

      {graph && (
        <>
          <div className="reader-graph-toolbar">
            <div className="reader-graph-stats" aria-live="polite">
              <span><FileText size={15} aria-hidden="true" /> {nodeCounts.page} 个页面</span>
              <span><Network size={15} aria-hidden="true" /> {nodeCounts.claim} 个观点</span>
              <span>{nodeCounts.evidence} 个证据</span>
              <span>{nodeCounts.revision} 个版本</span>
              <span>{nodeCounts.source} 个来源</span>
              <span>{canvasEdges.length} 组关系</span>
            </div>
            <label className="reader-graph-filter">
              页面类型
              <select aria-label="图谱页面类型筛选" value={pageTypeFilter}
                onChange={(event) => setPageTypeFilter(event.target.value)}>
                <option value="">全部类型</option>
                {pageTypes.map((type) => <option value={type} key={type}>{type}</option>)}
              </select>
            </label>
          </div>

          <div className="reader-graph-legend" aria-label="图谱节点类型">
            {(['page', 'claim', 'evidence', 'revision', 'source'] as const).map((type) => (
              <span key={type}>
                <i className={'reader-graph-legend-dot is-' + type} />
                {graphNodeTypeLabels[type]}
              </span>
            ))}
          </div>
          <div className="reader-graph-relation-legend" aria-label="图谱关系类型">
            <span><i className="is-page-link" />页面链接</span>
            <span><i className="is-has-claim" />包含观点</span>
            <span><i className="is-supports" />支持</span>
            <span><i className="is-contradicts" />反驳</span>
            <span><i className="is-qualifies" />限定</span>
            <span><i className="is-provenance" />来源版本追溯</span>
          </div>

          {graph.knowledge_graph?.status === 'not_present' && (
            <div className="reader-graph-focus-note" role="status">
              当前 Wiki 未提供结构化知识元数据，暂时只展示 Markdown 页面链接
            </div>
          )}
          {graph.knowledge_graph?.status === 'partial' || graph.knowledge_graph?.status === 'invalid' ? (
            <div className="reader-graph-focus-note" role="status">
              结构化知识元数据状态：{graph.knowledge_graph.status === 'partial' ? '部分可用' : '无效'}；
              图谱只展示通过 Reader 校验的记录
            </div>
          ) : null}
          {selectedPageId && selectedPage && !selectedPageVisible && (
            <div className="reader-graph-focus-note" role="status">
              当前类型筛选隐藏了已选页面「{selectedPage.title}」
            </div>
          )}
          {selectedPageVisible && selectedPage && !selectedKnowledgeNode && (
            <div className="reader-graph-focus-note" role="status">
              已选中「{selectedPage.title}」，高亮显示直接关联的观点、证据与页面
            </div>
          )}

          {layout && graphHasNodes ? (
            <div className="reader-graph-canvas">
              <svg
                viewBox={'0 0 ' + layout.width + ' ' + layout.height}
                width={layout.width}
                height={layout.height}
                role="group"
                aria-label="页面、观点、证据、来源和版本之间的知识关系图"
              >
                <defs>
                  <marker id="reader-graph-arrow" markerWidth="8" markerHeight="8"
                    refX="7" refY="3" orient="auto" markerUnits="strokeWidth">
                    <path d="M0,0 L0,6 L7,3 z" />
                  </marker>
                  <clipPath id="reader-graph-title-clip">
                    <rect x="52" y="8" width="172" height="30" />
                  </clipPath>
                  <clipPath id="reader-graph-meta-clip">
                    <rect x="52" y="38" width="172" height="24" />
                  </clipPath>
                </defs>
                <g className="reader-graph-edges">
                  {layout.edges.map((edge) => {
                    const isRelated = !activeSelectedNodeId
                      || edge.sourceId === activeSelectedNodeId
                      || edge.targetId === activeSelectedNodeId
                      || layout.relatedNodeIds.has(edge.sourceId)
                        && layout.relatedNodeIds.has(edge.targetId);
                    return (
                      <path
                        key={edge.id}
                        className={'reader-graph-edge reader-graph-edge--' + edge.relationType
                          + (isRelated ? ' is-related' : ' is-dimmed')}
                        d={edge.path}
                        markerEnd="url(#reader-graph-arrow)"
                      >
                        <title>{edge.label}</title>
                      </path>
                    );
                  })}
                </g>
                <g className="reader-graph-nodes">
                  {canvasNodes.map((node) => {
                    const position = layout.positions.get(node.id);
                    const metrics = layout.metrics.get(node.id);
                    if (!position || !metrics) return null;
                    const isSelected = node.id === activeSelectedNodeId;
                    const isNeighbor = !!activeSelectedNodeId
                      && !isSelected && layout.relatedNodeIds.has(node.id);
                    const isDimmed = !!activeSelectedNodeId
                      && !layout.relatedNodeIds.has(node.id);
                    const typeLabel = graphNodeTypeLabels[node.node_type];
                    const statusLabel = graphNodeStatusLabels[node.status] ?? node.status;
                    const title = node.label.length > 24 ? node.label.slice(0, 23) + '…' : node.label;
                    const subtitle = node.subtitle.length > 34 ? node.subtitle.slice(0, 33) + '…' : node.subtitle;
                    const icon = ({ page: 'P', claim: 'C', evidence: 'E', revision: 'V', source: 'S' } as const)[node.node_type];
                    const actionLabel = node.node_type === 'page' ? '打开页面' : '查看' + typeLabel;
                    return (
                      <g
                        key={node.id}
                        className={'reader-graph-node reader-graph-node--' + node.node_type
                          + (node.status ? ' is-' + node.status : '')
                          + (isSelected ? ' is-selected' : '')
                          + (isNeighbor ? ' is-neighbor' : '')
                          + (isDimmed ? ' is-dimmed' : '')}
                        transform={'translate(' + (position.x - UNIFIED_GRAPH_NODE_WIDTH / 2)
                          + ', ' + (position.y - UNIFIED_GRAPH_NODE_HEIGHT / 2) + ')'}
                        role="button"
                        tabIndex={0}
                        aria-label={actionLabel + '：' + node.label + '；' + typeLabel
                          + '；状态：' + statusLabel + '；入边：' + metrics.incoming
                          + '；出边：' + metrics.outgoing}
                        onClick={() => handleNodeActivate(node)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            handleNodeActivate(node);
                          }
                        }}
                      >
                        <title>{node.label} · {node.subtitle} · {statusLabel}</title>
                        <rect width={UNIFIED_GRAPH_NODE_WIDTH} height={UNIFIED_GRAPH_NODE_HEIGHT} rx="11" />
                        <circle className="reader-graph-node-icon" cx="27" cy="41" r="15" />
                        <text x="27" y="45" textAnchor="middle" className="reader-graph-node-icon-label">{icon}</text>
                        <text x="52" y="29" dominantBaseline="middle" className="reader-graph-node-title"
                          clipPath="url(#reader-graph-title-clip)">
                          {title}
                        </text>
                        <text x="52" y="53" dominantBaseline="middle" className="reader-graph-node-meta"
                          clipPath="url(#reader-graph-meta-clip)">
                          {subtitle}
                        </text>
                        <text x={UNIFIED_GRAPH_NODE_WIDTH - 12} y="15" textAnchor="end"
                          className="reader-graph-node-type">{typeLabel}</text>
                      </g>
                    );
                  })}
                </g>
              </svg>
            </div>
          ) : (
            <div className="reader-graph-empty">
              {graph.nodes.length === 0
                ? '当前快照没有可显示的页面'
                : '当前筛选条件下没有可显示的知识关系'}
            </div>
          )}

          {selectedKnowledgeNode && (
            <GraphKnowledgeDetails node={selectedKnowledgeNode} />
          )}

          {(graph.truncated || graph.knowledge_graph?.truncated) && (
            <div className="reader-graph-truncated">
              <AlertCircle size={13} /> 当前图谱达到节点或关系数量上限，部分关系未显示
            </div>
          )}
          {graphWarnings.length > 0 && (
            <details className="reader-graph-warnings">
              <summary>图谱详情</summary>
              <p>{graphWarnings.length} 项链接或元数据提醒</p>
              <ul>
                {graphWarnings.map((warning) => (
                  <li key={warning.key}>
                    <strong>{warning.location}</strong>
                    {warning.target && <code>{warning.target}</code>}
                    <span>{warning.message}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}

function visibleIdsHas(nodes: GraphCanvasNode[], id: string): boolean {
  return nodes.some((node) => node.id === id);
}

function GraphKnowledgeDetails({ node }: { node: GraphCanvasNode }) {
  const status = graphNodeStatusLabels[node.status] ?? node.status;
  return (
    <section className="reader-graph-selection" aria-label="选中知识详情">
      <header>
        <strong>{graphNodeTypeLabels[node.node_type]}详情</strong>
        <span className={'reader-knowledge-status is-' + node.status}>{status}</span>
      </header>
      {node.node_type === 'claim' && (
        <>
          <p>{node.statement}</p>
          <small>{node.claim_id} · {node.scope_type}: {node.scope_id}</small>
          {node.evidence_integrity === 'incomplete' && <p className="reader-graph-selection-warning">该观点的证据引用不完整</p>}
          {node.reasoning && <p><strong>推理：</strong>{node.reasoning}</p>}
          {node.limitations && <p><strong>限制：</strong>{node.limitations}</p>}
          {node.assumptions && node.assumptions.length > 0 && <p><strong>假设：</strong>{node.assumptions.join('；')}</p>}
        </>
      )}
      {node.node_type === 'evidence' && (
        <>
          <p><strong>{node.evidence_id}</strong> · {node.evidence_type}</p>
          <small>{node.source_name || node.source_id} · Revision {node.revision_id}</small>
          {node.excerpt && <blockquote>{node.excerpt}</blockquote>}
          {node.revision_status && <small>来源版本状态：{graphNodeStatusLabels[node.revision_status] ?? node.revision_status}</small>}
        </>
      )}
      {node.node_type === 'revision' && (
        <>
          <p><strong>{node.revision_id}</strong></p>
          <small>Source ID：{node.source_id}</small>
          <small>版本状态：{graphNodeStatusLabels[node.revision_status ?? ''] ?? node.revision_status}</small>
        </>
      )}
      {node.node_type === 'source' && (
        <>
          <p><strong>{node.label}</strong></p>
          <small>Source ID：{node.source_id}</small>
          {node.adapter && <small>Adapter：{node.adapter}</small>}
          <small>访问状态：{graphNodeStatusLabels[node.access_status ?? ''] ?? node.access_status}</small>
        </>
      )}
    </section>
  );
}


function KnowledgePanel({ knowledge }: { knowledge: PageKnowledge }) {
  const evidenceById = useMemo(
    () => new Map(knowledge.evidence.map((item) => [item.evidence_id, item])),
    [knowledge.evidence],
  );
  const claimStatus: Record<string, string> = {
    verified: '已验证',
    inferred: '推断',
    unknown: '未知',
    stale: '已过期',
    contradicted: '存在矛盾',
  };
  const evidenceStatus: Record<string, string> = {
    valid: '有效',
    unverified: '未验证',
    stale: '已过期',
    inaccessible: '无法访问',
    conflicting: '冲突',
    redacted: '已脱敏',
  };
  const relationLabel: Record<string, string> = {
    supports: '支持',
    contradicts: '反驳',
    qualifies: '限定',
  };

  if (knowledge.claims.length === 0 && knowledge.evidence.length === 0) return null;

  return (
    <section className="reader-knowledge-section" aria-label="结构化知识与证据">
      <header>
        <h2>知识结论与证据</h2>
        <span>{knowledge.claims.length} 条 Claim · {knowledge.evidence.length} 条 Evidence</span>
      </header>
      {knowledge.claims.map((claim) => (
        <article className="reader-claim-card" key={claim.claim_id}>
          <div className="reader-claim-heading">
            <strong>{claim.statement}</strong>
            <span className={'reader-knowledge-status is-' + claim.status}>
              {claimStatus[claim.status] ?? claim.status}{claim.evidence_integrity === 'incomplete' ? ' · 引用不完整' : ''}
            </span>
          </div>
          <div className="reader-knowledge-meta">
            {claim.claim_id} · {claim.scope_type}: {claim.scope_id}
          </div>
          {claim.reasoning && <p><strong>推理：</strong>{claim.reasoning}</p>}
          {claim.limitations && <p><strong>适用范围：</strong>{claim.limitations}</p>}
          {claim.assumptions && claim.assumptions.length > 0 && <p><strong>假设：</strong>{claim.assumptions.join("；")}</p>}
          {claim.evidence_refs.length > 0 ? (
            <div className="reader-claim-evidence">
              {claim.evidence_refs.map((ref) => {
                const evidence = evidenceById.get(ref.evidence_id);
                return (
                  <div className="reader-evidence-card" key={ref.evidence_id}>
                    <div className="reader-evidence-heading">
                      <strong>{evidence?.source_name ?? evidence?.source_id ?? ref.evidence_id}</strong>
                      <span>{relationLabel[ref.relation] ?? ref.relation}</span>
                    </div>
                    {evidence ? (
                      <>
                        <div className="reader-knowledge-meta">
                          {evidence.evidence_id} · {evidenceStatus[evidence.status] ?? evidence.status}
                          {' · '}{evidence.evidence_type}{evidence.revision_status ? ' · Revision ' + evidence.revision_status : ''}
                        </div>
                        <div className="reader-evidence-locator">
                          <code>{evidence.locator.type}</code>
                          <span>{evidence.source_id} · {evidence.revision_id}</span>
                        </div>
                        {evidence.excerpt && <blockquote>{evidence.excerpt}</blockquote>}
                        <details>
                          <summary>查看来源定位</summary>
                          <pre>{typeof evidence.locator.value === 'string'
                            ? evidence.locator.value
                            : JSON.stringify(evidence.locator.value, null, 2)}</pre>
                        </details>
                      </>
                    ) : <p className="reader-knowledge-missing">该 Evidence 不存在或未通过元数据校验。</p>}
                  </div>
                );
              })}
            </div>
          ) : <p className="reader-knowledge-missing">{claim.status === "unknown" ? "该 Claim 标记为 Unknown，当前没有可用证据。" : "当前没有可用的 Evidence 引用。"}</p>}
        </article>
      ))}
      {knowledge.claims.length === 0 && (
        <p className="reader-knowledge-missing">该页面有来源证据记录，但没有关联 Claim。</p>
      )}
    </section>
  );
}


export default function ReaderView({ knowledgeBaseId }: ReaderProps) {
  const articleDialog = useRef<HTMLDialogElement>(null);
  const [view, setView] = useState(viewFromUrl);
  const [snapshot, setSnapshot] = useState<WikiSnapshot | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [selectedPageId, setSelectedPageId] = useState(pageFromUrl);
  const [graphFocusPageId, setGraphFocusPageId] = useState(pageFromUrl);
  const [snapshotLoading, setSnapshotLoading] = useState(true);
  const [pageLoading, setPageLoading] = useState(false);
  const [snapshotError, setSnapshotError] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchPageType, setSearchPageType] = useState('');
  const [searchContentStatus, setSearchContentStatus] = useState('');
  const [searchSourceId, setSearchSourceId] = useState('');
  const [searchResults, setSearchResults] = useState<SearchResponse | null>(null);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [graphData, setGraphData] = useState<GraphResponse | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState<string | null>(null);

  const loadSnapshot = async (signal?: AbortSignal) => {
    setSnapshotLoading(true);
    setSnapshotError(null);
    try {
      const result = await fetchWikiSnapshot(knowledgeBaseId, signal);
      setSnapshot(result);
      setSelectedPageId((current) =>
        current && result.pages.some((item) => item.page_id === current)
          ? current
          : null,
      );
      setGraphFocusPageId((current) =>
        current && result.pages.some((item) => item.page_id === current)
          ? current
          : null,
      );
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      setSnapshot(null);
      setSelectedPageId(null);
      setGraphFocusPageId(null);
      setSnapshotError(error instanceof Error ? error.message : '无法读取 Wiki 快照');
    } finally {
      if (!signal?.aborted) setSnapshotLoading(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    void loadSnapshot(controller.signal);
    return () => controller.abort();
  }, [knowledgeBaseId]);

  useEffect(() => {
    const restoreView = () => {
      setView(viewFromUrl());
      setSelectedPageId(pageFromUrl());
      setGraphFocusPageId(pageFromUrl());
    };
    window.addEventListener('popstate', restoreView);
    return () => window.removeEventListener('popstate', restoreView);
  }, []);

  function navigateView(event: MouseEvent<HTMLAnchorElement>, next: WorkspaceView) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (next === view) return;
    window.history.pushState(null, '', viewUrl(next));
    setSelectedPageId(null);
    setView(next);
  }

  useEffect(() => {
    const query = searchQuery.trim();
    if (!snapshot || !query) {
      setSearchResults(null);
      setSearchError(null);
      setSearchLoading(false);
      return;
    }
    if (query.length > 200) {
      setSearchResults(null);
      setSearchError('搜索内容不能超过 200 个字符');
      setSearchLoading(false);
      return;
    }

    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => {
      setSearchLoading(true);
      setSearchError(null);
      setSearchResults(null);
      void fetchWikiSearch(
        knowledgeBaseId,
        {
          query,
          snapshotId: snapshot.snapshot_id,
          limit: 20,
          pageType: searchPageType || undefined,
          contentStatus: searchContentStatus
            ? searchContentStatus as 'accepted' | 'stale' | 'unreviewed'
            : undefined,
          sourceId: searchSourceId.trim() || undefined,
        },
        controller.signal,
      )
        .then((result) => {
          if (result.snapshot_id !== snapshot.snapshot_id) {
            setSearchError('搜索结果所属快照已变化，请刷新后重新搜索');
            void loadSnapshot();
            return;
          }
          setSearchResults(result);
        })
        .catch((error: unknown) => {
          if (error instanceof DOMException && error.name === 'AbortError') return;
          if (error instanceof ApiError && error.code === 'snapshot_changed') {
            setSearchError('Wiki 快照已变化，正在刷新；请重新搜索');
            void loadSnapshot();
            return;
          }
          setSearchError(error instanceof Error ? error.message : '搜索失败');
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearchLoading(false);
        });
    }, 300);

    return () => {
      window.clearTimeout(timeoutId);
      controller.abort();
    };
  }, [
    knowledgeBaseId,
    snapshot?.snapshot_id,
    searchQuery,
    searchPageType,
    searchContentStatus,
    searchSourceId,
  ]);


  useEffect(() => {
    if (!snapshot) {
      setGraphData(null);
      setGraphError(null);
      setGraphLoading(false);
      return;
    }
    const controller = new AbortController();
    setGraphLoading(true);
    setGraphError(null);
    setGraphData(null);
    void fetchWikiGraph(
      knowledgeBaseId,
      {
        limit: 100,
        snapshotId: snapshot.snapshot_id,
      },
      controller.signal,
    )
      .then((result) => {
        if (result.snapshot_id !== snapshot.snapshot_id) {
          setGraphError('图谱所属快照已变化，正在重新加载图谱');
          void loadSnapshot();
          return;
        }
        setGraphData(result);
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === 'AbortError') return;
        if (error instanceof ApiError && error.code === 'snapshot_changed') {
          setGraphError('Wiki 快照已变化，正在重新加载图谱');
          void loadSnapshot();
          return;
        }
        setGraphError(error instanceof Error ? error.message : '无法读取页面关系图');
      })
      .finally(() => {
        if (!controller.signal.aborted) setGraphLoading(false);
      });
    return () => controller.abort();
  }, [
    knowledgeBaseId,
    snapshot?.snapshot_id,
  ]);

  useEffect(() => {
    if (!snapshot || !selectedPageId) {
      setPage(null);
      return;
    }
    const controller = new AbortController();
    setPageLoading(true);
    setPageError(null);
    setPage(null);
    void fetchWikiPage(knowledgeBaseId, selectedPageId, controller.signal)
      .then((result) => {
        if (snapshot && result.snapshot_id !== snapshot.snapshot_id) {
          setPageError('Wiki 快照 已变化，正在刷新快照…');
          void loadSnapshot();
          return;
        }
        setPage(result);
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === 'AbortError') return;
        setPageError(error instanceof Error ? error.message : '无法读取 Wiki 页面');
      })
      .finally(() => {
        if (!controller.signal.aborted) setPageLoading(false);
      });
    return () => controller.abort();
  }, [knowledgeBaseId, selectedPageId, snapshot?.snapshot_id]);

  const handleNavigate = (pageId: string) => {
    setSelectedPageId(pageId);
    setGraphFocusPageId(pageId);
    window.history.replaceState(null, '', '#page=' + encodeURIComponent(pageId));
  };

  const handleSearchNavigate = (result: SearchResult) => {
    if (!snapshot || !searchResults || searchResults.snapshot_id !== snapshot.snapshot_id) {
      setSearchError('搜索结果已过期，请刷新快照后重新搜索');
      void loadSnapshot();
      return;
    }
    handleNavigate(result.page_id);
  };

  const pageTypes = useMemo(
    () => [...new Set((snapshot?.pages ?? []).map((item) => item.page_type))].sort(),
    [snapshot?.pages],
  );

  useEffect(() => {
    const dialog = articleDialog.current;
    if (!dialog) return;
    if (snapshot && selectedPageId && !dialog.open) dialog.showModal();
    if (!selectedPageId && dialog.open) dialog.close();
  }, [snapshot, selectedPageId]);

  function closeArticle() {
    if (!selectedPageId) return;
    setSelectedPageId(null);
    const url = new URL(window.location.href);
    url.hash = '';
    window.history.replaceState(null, '', url);
  }

  return (
    <>
      <div className="workspace-toolbar">
        <nav className="workspace-switch" aria-label="工作区">
          {views.map(({ id, label, icon: Icon }) => (
            <a key={id} href={viewUrl(id).search} aria-current={view === id ? 'page' : undefined}
              onClick={event => navigateView(event, id)}>
              <Icon size={17} aria-hidden="true" /> {label}
            </a>
          ))}
        </nav>
        <button className="workspace-refresh" type="button" onClick={() => void loadSnapshot()}
          disabled={snapshotLoading} title="重新验证快照" aria-label="重新验证快照">
          <RefreshCw size={16} aria-hidden="true" className={snapshotLoading ? 'spin' : ''} /> <span>更新快照</span>
        </button>
      </div>
      <main className={view === 'chat' ? 'workspace-content workspace-content--chat' : 'workspace-content'}>
        <section className="workspace-graph" aria-labelledby="graph-heading" hidden={view !== 'graph'}>
          <header className="workspace-panel-heading graph-heading">
            <h1 id="graph-heading">知识图谱</h1>
            <p>连接页面、观点、证据、来源与版本；点击节点查看详情或打开正文。</p>
          </header>
          {snapshotError ? (
            <p className="workspace-notice" role="alert">{snapshotError}</p>
          ) : snapshot ? (
            <>
              {snapshot.knowledge_summary && snapshot.knowledge_summary.status !== 'not_present' && (
                <section className="reader-knowledge-overview" aria-label="结构化知识状态">
                  <div>
                    <strong>结构化知识</strong>
                    <span>
                      {snapshot.knowledge_summary.source_count} 个来源 · {snapshot.knowledge_summary.claim_count} 条 Claim
                      {' · '}{snapshot.knowledge_summary.evidence_count} 条 Evidence
                      {' · '}{snapshot.knowledge_summary.mapped_page_count} 个页面已映射
                    </span>
                  </div>
                  <span className={'reader-knowledge-status is-' + snapshot.knowledge_summary.status}>
                    {snapshot.knowledge_summary.status === 'complete' ? '校验通过'
                      : snapshot.knowledge_summary.status === 'partial' ? '部分可用' : '无效'}
                  </span>
                  {!!snapshot.knowledge_summary.warning_count && (
                    <details>
                      <summary>{snapshot.knowledge_summary.warning_count} 项元数据提醒</summary>
                      <ul>
                        {(snapshot.knowledge_warnings ?? []).map((warning, index) => (
                          <li key={warning.path + '-' + index}>
                            <code>{warning.path}</code>
                            <span>{warning.message}</span>
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </section>
              )}
              <section className="reader-search-panel" aria-label="全文搜索">
                <label className="reader-search-label" htmlFor="reader-search-input">搜索知识</label>
                <div className="reader-search-input-wrap">
                  <Search size={15} aria-hidden="true" />
                  <input id="reader-search-input" type="search" value={searchQuery}
                    onChange={event => setSearchQuery(event.target.value)}
                    placeholder="搜索页面、观点或证据" maxLength={200} />
                </div>
                <details className="workspace-filters">
                  <summary>筛选</summary>
                  <div className="reader-search-filters">
                    <select aria-label="页面类型筛选" value={searchPageType}
                      onChange={event => setSearchPageType(event.target.value)}>
                      <option value="">全部类型</option>
                      {pageTypes.map(type => <option value={type} key={type}>{type}</option>)}
                    </select>
                    <select aria-label="内容状态筛选" value={searchContentStatus}
                      onChange={event => setSearchContentStatus(event.target.value)}>
                      <option value="">全部状态</option>
                      <option value="accepted">来源标注已接受</option>
                      <option value="unreviewed">未标注审核状态</option>
                      <option value="stale">待复核</option>
                    </select>
                    <input aria-label="来源 ID 筛选" value={searchSourceId}
                      onChange={event => setSearchSourceId(event.target.value)}
                      placeholder="来源 ID（可选）" maxLength={128} />
                  </div>
                </details>
                {searchLoading && <div className="reader-search-message" role="status">正在搜索…</div>}
                {searchError && <div className="reader-search-error" role="alert">{searchError}</div>}
                {searchResults && searchResults.query === searchQuery.trim() && (
                  <div className="reader-search-results">
                    <div className="reader-search-results-heading">搜索结果 <strong>{searchResults.total}</strong></div>
                    {searchResults.results.length === 0 && (
                      <div className="reader-search-empty">没有找到匹配的知识</div>
                    )}
                    {searchResults.results.map(result => (
                      <button type="button" className="reader-search-result" key={result.page_id}
                        onClick={() => handleSearchNavigate(result)}>
                        <strong>{highlightQuery(result.title, searchQuery)}</strong>
                        <span className="reader-search-result-fields" aria-label="命中内容">
                          {result.matched_fields.map(field => (
                            <span className={'reader-search-match reader-search-match--' + field} key={field}>
                              {searchFieldLabels[field]}
                            </span>
                          ))}
                        </span>
                        <span className="reader-search-result-snippet">{highlightQuery(result.snippet, searchQuery)}</span>
                        {!!result.knowledge_matches?.claims.length && (
                          <span className="reader-search-result-records">
                            {result.knowledge_matches.claims.map(claim => (
                              <span key={claim.claim_id}>
                                Claim · {claim.claim_id} · {claimStatusLabels[claim.status] ?? claim.status}
                                {claim.evidence_integrity === 'incomplete' ? ' · 引用不完整' : ''}
                              </span>
                            ))}
                          </span>
                        )}
                        {!!result.knowledge_matches?.evidence.length && (
                          <span className="reader-search-result-records">
                            {result.knowledge_matches.evidence.map(evidence => (
                              <span key={evidence.evidence_id}>
                                Evidence · {evidence.evidence_id} · {evidence.source_name || evidence.source_id}
                                {' · '}{evidenceStatusLabels[evidence.status] ?? evidence.status}
                              </span>
                            ))}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </section>
              <PageGraphPanel
                graph={graphData?.snapshot_id === snapshot.snapshot_id ? graphData : null}
                selectedPageId={graphFocusPageId}
                loading={graphLoading}
                error={graphError}
                onNavigate={handleNavigate}
              />
            </>
          ) : <p className="workspace-notice" role="status">正在加载知识图谱…</p>}
        </section>
        <div className="workspace-chat" hidden={view !== 'chat'}>
          {snapshot ? (
            <QueryPanel knowledgeBaseId={knowledgeBaseId} snapshotId={snapshot.snapshot_id}
              pages={snapshot.pages} onNavigate={handleNavigate} />
          ) : <p className="workspace-notice">知识库加载后可使用对话。</p>}
        </div>
        <dialog ref={articleDialog} className="workspace-article-dialog" aria-labelledby="article-dialog-title" onClose={closeArticle}>
          <header className="workspace-panel-heading">
            <strong id="article-dialog-title"><FileText size={17} aria-hidden="true" /> Wiki 正文</strong>
            <form method="dialog"><button className="icon-button" type="submit" aria-label="关闭正文"><X size={20} /></button></form>
          </header>
          {pageLoading ? <p className="workspace-notice" role="status">正在读取页面…</p> : pageError ? (
            <p className="workspace-notice" role="alert">{pageError}</p>
          ) : page && snapshot && (
            <article className="reader-article">
              {page.markdown.trimStart().split(/\r?\n/, 1)[0]?.trimEnd() !== '# ' + page.title && <h1>{page.title}</h1>}
              <MarkdownContent page={page} pages={snapshot.pages} onNavigate={handleNavigate} />
              {page.knowledge && <KnowledgePanel knowledge={page.knowledge} />}
              {page.source_revisions.length > 0 && (
                <details className="reader-reference-section">
                  <summary>来源版本</summary>
                  {page.source_revisions.map(item => (
                    <div key={item.source_id + ':' + item.revision_id} className="reader-source-revision">
                      <strong>{item.source_id}</strong>
                      <div className="reader-source-revision-id">{item.revision_id}</div>
                    </div>
                  ))}
                </details>
              )}
            </article>
          )}
        </dialog>
      </main>
    </>
  );
}
