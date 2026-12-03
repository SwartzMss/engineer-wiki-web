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
import type {
  GraphResponse,
  WikiSnapshot,
  SearchResponse,
  SearchResult,
  WikiPage,
  WikiPageSummary,
} from './types';

interface ReaderProps {
  knowledgeBaseId: string;
}

type WorkspaceView = 'graph' | 'chat';

const views = [
  { id: 'graph', label: '页面关系图', icon: Network },
  { id: 'chat', label: '对话', icon: MessageCircle },
] as const;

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
  const layout = useMemo(() => {
    if (!graph?.nodes.length) return null;
    const count = graph.nodes.length;
    const columns = count > 6 ? 3 : 2;
    const width = columns === 3 ? 840 : 600;
    const rows = Math.ceil(count / columns);
    const height = Math.max(340, 120 + rows * 128);
    const positions = new Map<string, { x: number; y: number }>();
    graph.nodes.forEach((node, index) => {
      const row = Math.floor(index / columns);
      const rowSize = Math.min(columns, count - row * columns);
      const x = width / 2 + (index % columns - (rowSize - 1) / 2) * 255;
      const y = ((row + 1) * height) / (rows + 1);
      positions.set(node.page_id, { x, y });
    });
    return { positions, width, height };
  }, [graph]);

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
      const reverseKey = edge.target_page_id + '\u0000' + edge.source_page_id;
      const offset = (siblingIndex - (siblings.length - 1) / 2) * 14 + (groups.has(reverseKey) ? 15 : 0);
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
      const length = Math.hypot(dx, dy);
      return {
        key: String(index),
        d: 'M ' + startX + ' ' + startY +
          ' Q ' + ((source.x + target.x) / 2 - (dy / length) * offset) + ' ' + ((source.y + target.y) / 2 + (dx / length) * offset) +
          ' ' + endX + ' ' + endY,
      };
    }).filter((item): item is { key: string; d: string } => item !== null);
  }, [graph, layout]);

  return (
    <div className="reader-graph-panel">
      {loading && <div className="reader-graph-message"><RefreshCw size={14} className="spin" /> 正在构建当前快照的页面关系…</div>}
      {error && <div className="reader-graph-error"><AlertCircle size={14} /> {error}</div>}

      {graph && graph.nodes.length > 0 && layout && (
        <>
          <div className="reader-graph-canvas" data-compact={graph.nodes.length <= 8}>
            <div className="reader-graph-key">
              <span><FileText size={14} aria-hidden="true" /> {graph.nodes.length} 个页面</span>
              <span><Network size={14} aria-hidden="true" /> {graph.edges.length} 条链接</span>
            </div>
            <svg
              viewBox={`0 0 ${layout.width} ${layout.height}`}
              width={layout.width}
              height={layout.height}
              role="group"
              aria-label="页面之间的有向 Markdown 链接关系"
            >
              <defs>
                <marker id="reader-graph-arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
                  <path d="M0,0 L0,6 L7,3 z" />
                </marker>
                <clipPath id="reader-graph-label"><rect x="52" y="8" width="154" height="44" /></clipPath>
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
                  const isSelected = node.page_id === selectedPageId;
                  const title = node.title.length > 18 ? node.title.slice(0, 18) + '…' : node.title;
                  return (
                    <g
                      key={node.page_id}
                      className={
                        'reader-graph-node ' +
                        (isSelected ? 'is-selected ' : '') +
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
                    <circle className="reader-graph-node-icon" cx="29" cy="30" r="15" />
                    <FileText x={21} y={22} size={16} className="reader-graph-file" aria-hidden="true" />
                    <text x="53" y="31" dominantBaseline="middle" clipPath="url(#reader-graph-label)"
                      className="reader-graph-node-title">{title}</text>
                    </g>
                  );
                })}
              </g>
            </svg>
          </div>
          {graph.truncated && (
            <div className="reader-graph-truncated">
              <AlertCircle size={13} /> 图谱范围有限，可搜索其他页面
            </div>
          )}
          {graph.warnings.length > 0 && (
            <details className="reader-graph-warnings">
              <summary>图谱详情</summary>
              <p>{graph.warnings.length} 项链接或解析提醒</p>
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
        </>
      )}
      {graph && graph.nodes.length === 0 && <div className="reader-graph-empty">当前快照没有可显示的页面</div>}
    </div>
  );
}

export default function ReaderView({ knowledgeBaseId }: ReaderProps) {
  const articleDialog = useRef<HTMLDialogElement>(null);
  const [view, setView] = useState(viewFromUrl);
  const [snapshot, setSnapshot] = useState<WikiSnapshot | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [selectedPageId, setSelectedPageId] = useState(pageFromUrl);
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
    const restoreView = () => {
      setView(viewFromUrl());
      setSelectedPageId(pageFromUrl());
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
            <h1 id="graph-heading">页面关系图</h1>
            <p>沿着文章链接探索 Wiki。点击节点打开正文。</p>
          </header>
          {snapshotError ? (
            <p className="workspace-notice" role="alert">{snapshotError}</p>
          ) : snapshot ? (
            <>
              <section className="reader-search-panel" aria-label="全文搜索">
                <label className="reader-search-label" htmlFor="reader-search-input">搜索知识</label>
                <div className="reader-search-input-wrap">
                  <Search size={15} aria-hidden="true" />
                  <input id="reader-search-input" type="search" value={searchQuery}
                    onChange={event => setSearchQuery(event.target.value)}
                    placeholder="搜索标题或正文" maxLength={200} />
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
                      <div className="reader-search-empty">没有找到匹配的页面</div>
                    )}
                    {searchResults.results.map(result => (
                      <button type="button" className="reader-search-result" key={result.page_id}
                        onClick={() => handleSearchNavigate(result)}>
                        <strong>{highlightQuery(result.title, searchQuery)}</strong>
                        <span className="reader-search-result-snippet">{highlightQuery(result.snippet, searchQuery)}</span>
                      </button>
                    ))}
                  </div>
                )}
              </section>
              <PageGraphPanel
                graph={graphData?.snapshot_id === snapshot.snapshot_id ? graphData : null}
                selectedPageId={selectedPageId}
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
