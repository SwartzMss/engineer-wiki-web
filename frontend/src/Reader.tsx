import QueryPanel from './QueryPanel';
import { useEffect, useMemo, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import type { Components } from 'react-markdown';
import rehypeSanitize from 'rehype-sanitize';
import remarkGfm from 'remark-gfm';
import {
  AlertCircle,
  ArrowLeft,
  BookOpen,
  ChevronRight,
  CircleAlert,
  FileText,
  GitBranch,
  Link2,
  Network,
  RefreshCw,
  Search,
  ShieldCheck,
} from 'lucide-react';
import { ApiError, fetchPublishedGraph, fetchPublishedPage, fetchPublishedSearch, fetchPublishedSnapshot } from './api';
import type {
  GraphDirection,
  GraphResponse,
  PublishedSnapshot,
  SearchResponse,
  SearchResult,
  WikiPage,
  WikiPageSummary,
} from './types';

interface ReaderProps {
  knowledgeBaseId: string;
  displayName: string;
  onBack: () => void;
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

function shortSha(value: string): string {
  return value.slice(0, 10) + '…' + value.slice(-6);
}

function locatorText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (!value || typeof value !== 'object') return String(value ?? '未提供');
  const locator = value as Record<string, unknown>;
  if (typeof locator.path === 'string') {
    if (typeof locator.start_line === 'number' && typeof locator.end_line === 'number') {
      return locator.path + ':' + locator.start_line + '-' + locator.end_line;
    }
    return locator.path;
  }
  return JSON.stringify(value);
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
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]} components={components}>
        {page.markdown}
      </ReactMarkdown>
    </div>
  );
}


function PageGraphPanel({
  graph,
  centerPageId,
  direction,
  depth,
  loading,
  error,
  onDirectionChange,
  onDepthChange,
  onNavigate,
}: {
  graph: GraphResponse | null;
  centerPageId: string;
  direction: GraphDirection;
  depth: 1 | 2;
  loading: boolean;
  error: string | null;
  onDirectionChange: (value: GraphDirection) => void;
  onDepthChange: (value: 1 | 2) => void;
  onNavigate: (pageId: string) => void;
}) {
  const layout = useMemo(() => {
    if (!graph) return null;
    const nodeIds = new Set(graph.nodes.map((node) => node.page_id));
    const distances = new Map<string, number>([[centerPageId, 0]]);
    let frontier = new Set([centerPageId]);
    for (let level = 1; level <= depth; level += 1) {
      const next = new Set<string>();
      for (const edge of graph.edges) {
        if (direction !== 'incoming' && frontier.has(edge.source_page_id)) {
          next.add(edge.target_page_id);
        }
        if (direction !== 'outgoing' && frontier.has(edge.target_page_id)) {
          next.add(edge.source_page_id);
        }
      }
      for (const pageId of distances.keys()) next.delete(pageId);
      for (const pageId of next) {
        if (nodeIds.has(pageId)) distances.set(pageId, level);
      }
      frontier = next;
    }

    const first = graph.nodes
      .filter((node) => node.page_id !== centerPageId && (distances.get(node.page_id) ?? 1) === 1)
      .sort((a, b) => a.page_id.localeCompare(b.page_id));
    const second = graph.nodes
      .filter((node) => node.page_id !== centerPageId && distances.get(node.page_id) === 2)
      .sort((a, b) => a.page_id.localeCompare(b.page_id));
    const rowCount = Math.max(first.length, second.length, 1);
    const height = Math.max(520, rowCount * 86 + 100);
    const positions = new Map<string, { x: number; y: number }>();
    positions.set(centerPageId, { x: 150, y: height / 2 });
    const placeNodes = (items: GraphResponse['nodes'], x: number) => {
      items.forEach((node, index) => {
        positions.set(node.page_id, {
          x,
          y: ((index + 1) * height) / (items.length + 1),
        });
      });
    };
    placeNodes(first, 520);
    placeNodes(second, 890);
    return { positions, height };
  }, [graph, centerPageId, direction, depth]);

  const edgePaths = useMemo(() => {
    if (!graph || !layout) return [];
    const groups = new Map<string, number[]>();
    graph.edges.forEach((edge, index) => {
      const key = edge.source_page_id + '\u0000' + edge.target_page_id;
      const indices = groups.get(key) ?? [];
      indices.push(index);
      groups.set(key, indices);
    });
    return graph.edges.map((edge, index) => {
      const source = layout.positions.get(edge.source_page_id);
      const target = layout.positions.get(edge.target_page_id);
      if (!source || !target) return null;
      const key = edge.source_page_id + '\u0000' + edge.target_page_id;
      const siblings = groups.get(key) ?? [index];
      const siblingIndex = siblings.indexOf(index);
      const offset = (siblingIndex - (siblings.length - 1) / 2) * 18;
      if (edge.source_page_id === edge.target_page_id) {
        return {
          key: String(index),
          d: 'M ' + (source.x + 108) + ' ' + (source.y - 12) +
            ' Q ' + (source.x + 245) + ' ' + (source.y - 100 - offset) +
            ' ' + (source.x + 108) + ' ' + (source.y + 12),
        };
      }
      const dx = target.x - source.x;
      const dy = target.y - source.y;
      const scale = Math.min(
        dx === 0 ? Number.POSITIVE_INFINITY : 108 / Math.abs(dx),
        dy === 0 ? Number.POSITIVE_INFINITY : 30 / Math.abs(dy),
      );
      const startX = source.x + dx * scale;
      const startY = source.y + dy * scale;
      const endX = target.x - dx * scale;
      const endY = target.y - dy * scale;
      return {
        key: String(index),
        d: 'M ' + startX + ' ' + startY +
          ' Q ' + ((source.x + target.x) / 2) + ' ' + ((source.y + target.y) / 2 + offset) +
          ' ' + endX + ' ' + endY,
      };
    }).filter((item): item is { key: string; d: string } => item !== null);
  }, [graph, layout]);

  const nodeById = useMemo(() => {
    const result = new Map<string, GraphResponse['nodes'][number]>();
    for (const node of graph?.nodes ?? []) result.set(node.page_id, node);
    return result;
  }, [graph]);

  return (
    <section className="reader-graph-panel" aria-label="页面关系图">
      <div className="reader-graph-toolbar">
        <div>
          <strong>页面关系图</strong>
          <span>
            中心：{graph?.nodes.find((node) => node.page_id === centerPageId)?.title ?? centerPageId}
            {' · '}仅展示 Markdown 中明确存在的页面链接
          </span>
        </div>
        <div className="reader-graph-controls">
          <label>
            方向
            <select value={direction} onChange={(event) => onDirectionChange(event.target.value as GraphDirection)}>
              <option value="both">双向</option>
              <option value="outgoing">出链</option>
              <option value="incoming">入链</option>
            </select>
          </label>
          <label>
            深度
            <select value={depth} onChange={(event) => onDepthChange(Number(event.target.value) as 1 | 2)}>
              <option value={1}>1 层</option>
              <option value={2}>2 层</option>
            </select>
          </label>
        </div>
      </div>

      {loading && <div className="reader-graph-message"><RefreshCw size={14} className="spin" /> 正在构建当前快照的页面关系…</div>}
      {error && <div className="reader-graph-error"><AlertCircle size={14} /> {error}</div>}

      {graph && graph.nodes.length > 0 && layout && (
        <>
          <div className="reader-graph-meta">
            <span>{graph.nodes.length} 个页面</span>
            <span>{graph.edges.length} 条链接</span>
            <span title={graph.snapshot_id}>Snapshot · {shortSha(graph.snapshot_id)}</span>
          </div>
          {graph.nodes.length === 1 && graph.edges.length === 0 ? (
            <div className="reader-graph-empty">当前页面没有指向其他 Wiki 页面的关联</div>
          ) : (
            <div className="reader-graph-canvas">
              <svg
                viewBox={'0 0 1040 ' + layout.height}
                width="1040"
                height={layout.height}
                role="group"
                aria-label="页面之间的有向 Markdown 链接关系"
              >
                <defs>
                  <marker id="reader-graph-arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
                    <path d="M0,0 L0,6 L7,3 z" />
                  </marker>
                </defs>
                <g className="reader-graph-edges">
                  {edgePaths.map((edge) => (
                    <path key={edge.key} d={edge.d} markerEnd="url(#reader-graph-arrow)" />
                  ))}
                </g>
                <g className="reader-graph-nodes">
                  {graph.nodes.map((node) => {
                    const position = layout.positions.get(node.page_id);
                    if (!position) return null;
                    const isCenter = node.page_id === centerPageId;
                    const title = node.title.length > 26 ? node.title.slice(0, 26) + '…' : node.title;
                    return (
                      <g
                        key={node.page_id}
                        className={
                          'reader-graph-node ' +
                          (isCenter ? 'is-center ' : '') +
                          (node.content_status === 'stale' ? 'is-stale' : '')
                        }
                        transform={'translate(' + (position.x - 108) + ', ' + (position.y - 30) + ')'}
                        role="button"
                        tabIndex={0}
                        aria-label={'打开页面：' + node.title}
                        onClick={() => onNavigate(node.page_id)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            onNavigate(node.page_id);
                          }
                        }}
                      >
                        <title>{node.title} · {node.page_id}</title>
                        <rect width="216" height="60" rx="8" />
                        <text x="12" y="24" className="reader-graph-node-title">{title}</text>
                        <text x="12" y="43" className="reader-graph-node-type">
                          {node.page_type}{node.content_status === 'stale' ? ' · 待复核' : ''}
                        </text>
                      </g>
                    );
                  })}
                </g>
              </svg>
            </div>
          )}
          {graph.truncated && (
            <div className="reader-graph-truncated">
              <AlertCircle size={13} /> 图谱已截断，部分节点或链接未返回；可缩小范围或调整中心页面
            </div>
          )}
          {graph.warnings.length > 0 && (
            <details className="reader-graph-warnings">
              <summary><AlertCircle size={13} /> {graph.warnings.length} 项断链 / 解析提醒</summary>
              <ul>
                {graph.warnings.map((warning, index) => (
                  <li key={(warning.page_id ?? 'graph') + '-' + (warning.target ?? '') + '-' + index}>
                    <strong>{warning.page_id ?? '图谱'}</strong>
                    {warning.target && <code>{warning.target}</code>}
                    <span>{warning.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {graph.edges.length > 0 && (
            <div className="reader-graph-edge-list">
              {graph.edges.slice(0, 30).map((edge, index) => (
                <div key={edge.source_page_id + '-' + edge.target_page_id + '-' + edge.target_path + '-' + (edge.anchor ?? '') + '-' + index}>
                  <button type="button" onClick={() => onNavigate(edge.source_page_id)}>
                    {nodeById.get(edge.source_page_id)?.title ?? edge.source_page_id}
                  </button>
                  <span>{edge.link_text || edge.target_path}</span>
                  <button type="button" onClick={() => onNavigate(edge.target_page_id)}>
                    {nodeById.get(edge.target_page_id)?.title ?? edge.target_page_id}
                  </button>
                  {edge.anchor && <code>#{edge.anchor}</code>}
                </div>
              ))}
              {graph.edges.length > 30 && <small>仅列出前 30 条链接；完整关系见上方图谱</small>}
            </div>
          )}
        </>
      )}
      {graph && graph.nodes.length === 0 && <div className="reader-graph-empty">当前快照没有可显示的页面</div>}
    </section>
  );
}

function PageTree({
  pages,
  selectedPageId,
  onSelect,
  directoryMode,
}: {
  pages: WikiPageSummary[];
  directoryMode: boolean;
  selectedPageId: string | null;
  onSelect: (pageId: string) => void;
}) {
  const groups = useMemo(() => {
    const result = new Map<string, WikiPageSummary[]>();
    for (const page of pages) {
      const parts = page.path.split('/');
      const group = parts.slice(directoryMode ? 0 : 1, -1).join('/') || '根目录';
      const existing = result.get(group) ?? [];
      existing.push(page);
      result.set(group, existing);
    }
    return [...result.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [pages, directoryMode]);

  return (
    <div className="reader-page-tree">
      {groups.map(([group, items]) => (
        <section className="reader-tree-group" key={group}>
          <div className="reader-tree-folder">{group}</div>
          {items.sort((a, b) => a.title.localeCompare(b.title)).map((page) => (
            <button
              type="button"
              key={page.page_id}
              className={'reader-tree-page ' + (selectedPageId === page.page_id ? 'reader-tree-page-active' : '')}
              onClick={() => onSelect(page.page_id)}
              title={page.path}
            >
              <FileText size={14} />
              <span>{page.title}</span>
              {page.content_status === 'stale' && <span className="reader-stale-dot" title="内容过期" />}
            </button>
          ))}
        </section>
      ))}
    </div>
  );
}

export default function ReaderView({ knowledgeBaseId, displayName, onBack }: ReaderProps) {
  const [snapshot, setSnapshot] = useState<PublishedSnapshot | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [selectedPageId, setSelectedPageId] = useState<string | null>(null);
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
  const [graphOpen, setGraphOpen] = useState(false);
  const [graphDirection, setGraphDirection] = useState<GraphDirection>('both');
  const [graphDepth, setGraphDepth] = useState<1 | 2>(1);
  const [graphData, setGraphData] = useState<GraphResponse | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState<string | null>(null);

  const loadSnapshot = async (signal?: AbortSignal) => {
    setSnapshotLoading(true);
    setSnapshotError(null);
    try {
      const result = await fetchPublishedSnapshot(knowledgeBaseId, signal);
      setSnapshot(result);
      setSelectedPageId((current) =>
        current && result.pages.some((item) => item.page_id === current)
          ? current
          : result.pages[0]?.page_id ?? null,
      );
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      setSnapshot(null);
      setSelectedPageId(null);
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
      void fetchPublishedSearch(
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
    if (!graphOpen || !snapshot || !selectedPageId) {
      setGraphData(null);
      setGraphError(null);
      setGraphLoading(false);
      return;
    }
    const controller = new AbortController();
    setGraphLoading(true);
    setGraphError(null);
    setGraphData(null);
    void fetchPublishedGraph(
      knowledgeBaseId,
      {
        pageId: selectedPageId,
        direction: graphDirection,
        depth: graphDepth,
        limit: 100,
        snapshotId: snapshot.snapshot_id,
      },
      controller.signal,
    )
      .then((result) => {
        if (result.snapshot_id !== snapshot.snapshot_id) {
          setGraphError('图谱所属快照已变化，正在刷新；请重新打开关联页面');
          void loadSnapshot();
          return;
        }
        setGraphData(result);
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === 'AbortError') return;
        if (error instanceof ApiError && error.code === 'snapshot_changed') {
          setGraphError('Wiki 快照已变化，正在刷新；请重新打开关联页面');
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
    graphOpen,
    snapshot?.snapshot_id,
    selectedPageId,
    graphDirection,
    graphDepth,
  ]);

  useEffect(() => {
    if (!selectedPageId) {
      setPage(null);
      return;
    }
    const controller = new AbortController();
    setPageLoading(true);
    setPageError(null);
    setPage(null);
    void fetchPublishedPage(knowledgeBaseId, selectedPageId, controller.signal)
      .then((result) => {
        if (snapshot && result.snapshot_id !== snapshot.snapshot_id) {
          setPageError('Published Snapshot 已变化，正在刷新快照…');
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
    setGraphData(null);
    setGraphError(null);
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

  return (
    <div className="reader-shell">
      <header className="reader-topbar">
        <button className="reader-back-button" type="button" onClick={onBack}>
          <ArrowLeft size={16} /> 返回知识库
        </button>
        <div className="reader-breadcrumb">
          <BookOpen size={15} />
          <span>{displayName}</span>
          <ChevronRight size={14} />
          <strong>Wiki Reader</strong>
        </div>
        <button
          className="icon-button"
          type="button"
          onClick={() => void loadSnapshot()}
          disabled={snapshotLoading}
          title="重新验证快照"
          aria-label="重新验证快照"
        >
          <RefreshCw size={15} className={snapshotLoading ? 'spin' : ''} />
        </button>
      </header>

      <div className="reader-layout">
        <aside className="reader-sidebar">
          {snapshot && snapshot.mode !== 'directory' && <QueryPanel key={knowledgeBaseId} knowledgeBaseId={knowledgeBaseId} snapshotId={snapshot.snapshot_id} onNavigate={handleNavigate} />}
          {snapshot?.mode === 'directory' && <p className="reader-sidebar-loading">目录问答将在 ACP 接入后启用。</p>}
          <div className="reader-sidebar-title">
            <div><span>KNOWLEDGE BASE</span><strong>{displayName}</strong></div>
            <BookOpen size={18} />
          </div>

          {snapshot && (
            <section className="reader-search-panel" aria-label="全文搜索">
              <label className="reader-search-label" htmlFor="reader-search-input">搜索知识</label>
              <div className="reader-search-input-wrap">
                <Search size={15} />
                <input
                  id="reader-search-input"
                  type="search"
                  value={searchQuery}
                  onChange={(event) => setSearchQuery(event.target.value)}
                  placeholder="搜索中文、英文、路径或标识符"
                  maxLength={200}
                />
              </div>
              <div className="reader-search-filters">
                <select
                  aria-label="页面类型筛选"
                  value={searchPageType}
                  onChange={(event) => setSearchPageType(event.target.value)}
                >
                  <option value="">全部类型</option>
                  {pageTypes.map((type) => <option value={type} key={type}>{type}</option>)}
                </select>
                <select
                  aria-label="内容状态筛选"
                  value={searchContentStatus}
                  onChange={(event) => setSearchContentStatus(event.target.value)}
                >
                  <option value="">全部状态</option>
                  <option value="accepted">{snapshot?.mode === "directory" ? "来源标注已接受" : "已接受"}</option>
                  {snapshot?.mode === "directory" && <option value="unreviewed">未标注审核状态</option>}
                  <option value="stale">待复核</option>
                </select>
                <input
                  aria-label="Source ID 筛选"
                  value={searchSourceId}
                  onChange={(event) => setSearchSourceId(event.target.value)}
                  placeholder="Source ID（可选）"
                  maxLength={128}
                />
              </div>
              {searchLoading && <div className="reader-search-message"><RefreshCw size={12} className="spin" /> 正在搜索…</div>}
              {searchError && <div className="reader-search-error">{searchError}</div>}
              {searchResults && searchResults.query === searchQuery.trim() && (
                <div className="reader-search-results">
                  <div className="reader-search-results-heading">
                    <span>搜索结果</span><strong>{searchResults.total}</strong>
                  </div>
                  {searchResults.results.length === 0 ? (
                    <div className="reader-search-empty">没有找到匹配的页面</div>
                  ) : (
                    searchResults.results.map((result) => (
                      <button
                        type="button"
                        className="reader-search-result"
                        key={result.page_id}
                        onClick={() => handleSearchNavigate(result)}
                      >
                        <span className="reader-search-result-top">
                          <strong>{highlightQuery(result.title, searchQuery)}</strong>
                          <small className={result.content_status === 'stale' ? 'is-stale' : ''}>
                            {result.content_status === 'stale' ? '待复核' : result.content_status === 'unreviewed' ? '未标注审核状态' : snapshot?.mode === 'directory' ? '来源标注已接受' : '已接受'}
                          </small>
                        </span>
                        <span className="reader-search-result-meta">
                          {result.page_type} · {result.matched_fields.map((field) => ({
                            title: '标题',
                            claims: 'Claims',
                            body: '正文',
                            evidence: 'Evidence',
                          })[field]).join(' / ')} · Source: {result.source_ids.join(', ') || '无'}
                        </span>
                        <span className="reader-search-result-snippet">
                          {highlightQuery(result.snippet, searchQuery)}
                        </span>
                        <span className="reader-search-result-path">{result.path}</span>
                      </button>
                    ))
                  )}
                </div>
              )}
            </section>
          )}
          {snapshotLoading && !snapshot ? (
            <div className="reader-sidebar-loading">正在加载 Wiki 快照…</div>
          ) : snapshot ? (
            <>
              <div className="reader-tree-heading">
                <span>Wiki 页面</span>
                <strong>{snapshot.page_count}</strong>
              </div>
              <PageTree directoryMode={snapshot.mode === 'directory'} pages={snapshot.pages} selectedPageId={selectedPageId} onSelect={handleNavigate} />
              {snapshot.hidden_page_count > 0 && (
                <div className="reader-hidden-note">
                  <ShieldCheck size={14} />
                  {snapshot.hidden_page_count} 个页面未进入当前阅读视图
                </div>
              )}
            </>
          ) : (
            <div className="reader-sidebar-error"><AlertCircle size={16} /> 快照不可用</div>
          )}
        </aside>

        <main className="reader-main">
          {snapshotError ? (
            <section className="reader-error-state">
              <div className="reader-error-icon"><CircleAlert size={24} /></div>
              <h2>无法读取 Wiki</h2>
              <p>{snapshotError}</p>
              <button className="reader-retry-button" type="button" onClick={() => void loadSnapshot()}>
                <RefreshCw size={14} /> 重新验证
              </button>
            </section>
          ) : snapshotLoading && !snapshot ? (
            <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在加载 Wiki 快照</div>
          ) : snapshot && snapshot.page_count === 0 ? (
            <section className="reader-empty-state">
              <BookOpen size={27} />
              <h2>当前没有可阅读的页面</h2>
              <p>当前有 {snapshot.hidden_page_count} 个页面未进入普通阅读视图。</p>
              {snapshot.warnings.length > 0 && (
                <details className="reader-warnings reader-empty-warnings" open>
                  <summary><AlertCircle size={14} /> {snapshot.warning_count} 项读取提醒</summary>
                  <ul>{snapshot.warnings.map((warning, index) => (
                    <li key={warning.page_id + '-' + warning.change_id + '-' + index}>{warning.message}</li>
                  ))}</ul>
                </details>
              )}
            </section>
          ) : (
            <>
              {snapshot && (
                <div className="snapshot-strip">
                  <div><ShieldCheck size={14} /><span>{snapshot.mode === 'directory' ? '目录内容快照（未校验发布）' : '已验证发布快照'}</span></div>
                  <span className="snapshot-sha" title={snapshot.wiki_commit_sha ?? snapshot.snapshot_id}>{shortSha(snapshot.wiki_commit_sha ?? snapshot.snapshot_id)}</span>
                  <span className="snapshot-count">{snapshot.page_count} 页 · {snapshot.hidden_page_count} 页隐藏</span>
                </div>
              )}
              {snapshot && snapshot.warnings.length > 0 && (
                <details className="reader-warnings">
                  <summary><AlertCircle size={14} /> {snapshot.warning_count} 项可见性 / 溯源提醒</summary>
                  <ul>{snapshot.warnings.map((warning, index) => (
                    <li key={warning.page_id + '-' + warning.change_id + '-' + index}>{warning.message}</li>
                  ))}</ul>
                </details>
              )}
              {graphOpen && snapshot && selectedPageId && (
                <PageGraphPanel
                  graph={graphData && graphData.snapshot_id === snapshot.snapshot_id ? graphData : null}
                  centerPageId={selectedPageId}
                  direction={graphDirection}
                  depth={graphDepth}
                  loading={graphLoading}
                  error={graphError}
                  onDirectionChange={setGraphDirection}
                  onDepthChange={setGraphDepth}
                  onNavigate={handleNavigate}
                />
              )}
              {pageLoading ? (
                <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在读取页面</div>
              ) : pageError ? (
                <div className="reader-inline-error"><AlertCircle size={16} /> {pageError}</div>
              ) : page ? (
                <article className="reader-article">
                  <div className="reader-article-meta">
                    <span className="reader-page-type">{page.page_type}</span>
                    <span className={'reader-content-status ' + (page.content_status === 'stale' ? 'is-stale' : '')}>
                      {page.content_status === 'stale' ? '内容待复核' : page.content_status === 'unreviewed' ? '未标注审核状态' : snapshot?.mode === 'directory' ? '来源标注已接受' : '已接受'}
                    </span>
                    {page.change_id && <span className="reader-change-id">Change · {page.change_id}</span>}
                    <button
                      type="button"
                      className={'reader-graph-toggle ' + (graphOpen ? 'is-active' : '')}
                      onClick={() => setGraphOpen((current) => !current)}
                      aria-expanded={graphOpen}
                    >
                      <Network size={13} /> {graphOpen ? '收起关联图' : '关联页面'}
                    </button>
                  </div>
                  <h1>{page.title}</h1>
                  <div className="reader-page-path">{page.path}</div>
                  <MarkdownContent page={page} pages={snapshot?.pages ?? []} onNavigate={handleNavigate} />

                  {page.claims.length > 0 && (
                    <section className="reader-reference-section">
                      <div className="reader-reference-heading"><h2>关联 Claims</h2><span>{page.claims.length}</span></div>
                      {page.claims.map((claim) => (
                        <div className="reader-claim" key={claim.claim_id}>
                          <div className="reader-claim-top">
                            <strong>{claim.claim_id}</strong>
                            <span className={'claim-status claim-' + claim.status}>{claim.status}</span>
                          </div>
                          <p>{claim.statement}</p>
                          {claim.reasoning && <div className="claim-note">推理：{claim.reasoning}</div>}
                          {claim.limitations && <div className="claim-note">限制：{claim.limitations}</div>}
                          {claim.evidence_refs.length > 0 && (
                            <div className="claim-evidence-links">
                              {claim.evidence_refs.map((ref) => (
                                <span key={ref.evidence_id}>{ref.relation} · {ref.evidence_id}</span>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </section>
                  )}

                  {page.evidence.length > 0 && (
                    <section className="reader-reference-section">
                      <div className="reader-reference-heading"><h2>Evidence 来源</h2><span>{page.evidence.length}</span></div>
                      {page.evidence.map((item) => (
                        <div className="reader-evidence" key={item.evidence_id}>
                          <div className="reader-evidence-top">
                            <strong><Link2 size={13} /> {item.evidence_id}</strong>
                            <span className={'evidence-status evidence-' + item.status}>{item.status}</span>
                          </div>
                          <div className="reader-evidence-source">{item.source_name} <span>({item.source_id})</span></div>
                          <div className="reader-evidence-locator">{item.locator.type} · {locatorText(item.locator.value)}</div>
                          <div className="reader-evidence-revision">
                            <GitBranch size={12} /> {item.revision_id}
                          </div>
                          {item.excerpt && <blockquote>{item.excerpt}</blockquote>}
                        </div>
                      ))}
                    </section>
                  )}

                  <section className="reader-page-footer">
                    <span>Wiki Snapshot</span>
                    <code>{snapshot?.wiki_commit_sha ?? snapshot?.snapshot_id}</code>
                  </section>
                </article>
              ) : (
                <div className="reader-empty-state">
                  <FileText size={25} />
                  <h2>选择一个页面开始阅读</h2>
                  <p>左侧目录包含当前快照可阅读的页面。</p>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
