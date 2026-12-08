import ConversationWorkspace from './ConversationWorkspace';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { SafeMarkdown } from './SafeMarkdown';
import { resolveWikiAssetUrl } from './wiki-assets';
import type { Components } from 'react-markdown';
import {
  AlertCircle,
  FileText,
  MessageCircle,
  Network,
  RefreshCw,
  Search,
  SearchCode,
  X,
} from 'lucide-react';
import { ApiError, fetchWikiGraph, fetchWikiPage, fetchWikiSearch, fetchWikiSnapshot } from './api';
import {
  buildGraphLayout,
  GRAPH_NODE_HEIGHT,
  GRAPH_NODE_WIDTH,
} from './graph-layout';
import type {
  GraphResponse,
  GraphTruncationReason,
  WikiSnapshot,
  SearchResponse,
  SearchResult,
  WikiPage,
  WikiPageSummary,
} from './types';

interface ReaderProps {
  knowledgeBaseId: string;
}

type WorkspaceView = 'graph' | 'chat' | 'deepquery';

const views = [
  { id: 'graph', label: '页面关系', icon: Network },
  { id: 'chat', label: '对话', icon: MessageCircle },
  { id: 'deepquery', label: '深度对话', icon: SearchCode },
] as const;

const searchFieldLabels: Record<SearchResult['matched_fields'][number], string> = {
  title: '标题',
  body: '正文',
};

const graphTruncationLabels: Record<GraphTruncationReason, string> = {
  node_limit: '当前请求达到节点展示上限，部分页面尚未显示',
  link_limit: 'Markdown 链接解析达到安全上限，部分链接尚未解析',
  edge_limit: '关系边数量达到安全上限，部分关系尚未建立索引',
  warning_limit: '链接提醒数量达到安全上限，部分提醒未显示',
};

function viewFromUrl(): WorkspaceView {
  const view = new URLSearchParams(window.location.search).get('view');
  return view === 'chat' || view === 'deepquery' ? view : 'graph';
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

function WikiImage({
  src,
  alt,
  title,
  knowledgeBaseId,
  page,
}: {
  src?: string;
  alt?: string;
  title?: string;
  knowledgeBaseId: string;
  page: WikiPage;
}) {
  const imageUrl = resolveWikiAssetUrl(
    src,
    page.path,
    knowledgeBaseId,
    page.page_id,
    page.snapshot_id,
  );
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  if (!imageUrl) {
    return <span className="wiki-image-placeholder">{alt || '仅支持当前 Wiki 目录内的图片'}</span>;
  }
  if (failedUrl === imageUrl) {
    return <span className="wiki-image-placeholder">{alt || '图片资源暂不可用'}</span>;
  }
  return (
    <img
      className="wiki-image"
      src={imageUrl}
      alt={alt || ''}
      title={title}
      loading="lazy"
      decoding="async"
      onError={() => setFailedUrl(imageUrl)}
    />
  );
}

function MarkdownContent({
  page,
  pages,
  knowledgeBaseId,
  onNavigate,
}: {
  page: WikiPage;
  pages: WikiPageSummary[];
  knowledgeBaseId: string;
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
    img: ({ src, alt, title }) => (
      <WikiImage
        src={src}
        alt={alt}
        title={title}
        knowledgeBaseId={knowledgeBaseId}
        page={page}
      />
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
  const layout = useMemo(
    () => graph ? buildGraphLayout(graph, selectedPageId) : null,
    [graph, selectedPageId],
  );

  return (
    <div className="reader-graph-panel">
      {loading && <div className="reader-graph-message"><RefreshCw size={14} className="spin" /> 正在构建页面关系图…</div>}
      {error && <div className="reader-graph-error"><AlertCircle size={14} /> {error}</div>}
      {graph && (
        <>
          <div className="reader-graph-toolbar">
            <div className="reader-graph-stats" aria-live="polite">
              <span><FileText size={15} aria-hidden="true" /> {selectedPageId
                ? graph.nodes.length + ' 个关系页面 · Wiki 共 ' + graph.total_pages + ' 个页面'
                : graph.nodes.length === graph.total_pages
                  ? graph.nodes.length + ' 个页面'
                  : graph.nodes.length + ' / ' + graph.total_pages + ' 个页面'}</span>
              <span><Network size={15} aria-hidden="true" /> {graph.edges.length} 条页面链接</span>
            </div>
          </div>
          <div className="reader-graph-legend" aria-label="图谱节点类型">
            <span><i className="reader-graph-legend-dot is-page" />Markdown 页面</span>
          </div>
          {layout ? (
            <div className="reader-graph-canvas">
              <svg
                viewBox={'0 0 ' + layout.width + ' ' + layout.height}
                width={layout.width}
                height={layout.height}
                role="group"
                aria-label="Markdown 页面及其链接关系图"
              >
                <defs>
                  <marker id="reader-graph-arrow" markerWidth="8" markerHeight="8"
                    refX="7" refY="3" orient="auto" markerUnits="strokeWidth">
                    <path d="M0,0 L0,6 L7,3 z" />
                  </marker>
                </defs>
                <g className="reader-graph-edges">
                  {layout.edges.map(edge => {
                    const related = !selectedPageId
                      || edge.sourcePageId === selectedPageId
                      || edge.targetPageId === selectedPageId
                      || layout.relatedNodeIds.has(edge.sourcePageId)
                        && layout.relatedNodeIds.has(edge.targetPageId);
                    return (
                      <path
                        key={edge.id}
                        className={'reader-graph-edge reader-graph-edge--page_link'
                          + (related ? ' is-related' : ' is-dimmed')}
                        d={edge.path}
                        markerEnd="url(#reader-graph-arrow)"
                      >
                        <title>{edge.linkTexts.join('、') || 'Markdown 页面链接'} · {edge.count} 条</title>
                      </path>
                    );
                  })}
                </g>
                <g className="reader-graph-nodes">
                  {graph.nodes.map(node => {
                    const position = layout.positions.get(node.page_id);
                    const metrics = layout.metrics.get(node.page_id);
                    if (!position || !metrics) return null;
                    const selected = node.page_id === selectedPageId;
                    const related = !selected && !!selectedPageId
                      && layout.relatedNodeIds.has(node.page_id);
                    const dimmed = !!selectedPageId && !layout.relatedNodeIds.has(node.page_id);
                    const title = node.title.length > 28 ? node.title.slice(0, 27) + '…' : node.title;
                    const subtitle = node.path.length > 34 ? '…' + node.path.slice(-31) : node.path;
                    return (
                      <g
                        key={node.page_id}
                        className={'reader-graph-node reader-graph-node--page'
                          + (selected ? ' is-selected' : '')
                          + (related ? ' is-neighbor' : '')
                          + (dimmed ? ' is-dimmed' : '')}
                        transform={'translate(' + (position.x - GRAPH_NODE_WIDTH / 2)
                          + ', ' + (position.y - GRAPH_NODE_HEIGHT / 2) + ')'}
                        role="button"
                        tabIndex={0}
                        aria-label={'打开页面：' + node.title + '；入链：' + metrics.incomingLinks
                          + '；出链：' + metrics.outgoingLinks}
                        onClick={() => onNavigate(node.page_id)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            onNavigate(node.page_id);
                          }
                        }}
                      >
                        <title>{node.title} · {node.path}</title>
                        <rect width={GRAPH_NODE_WIDTH} height={GRAPH_NODE_HEIGHT} rx="11" />
                        <circle className="reader-graph-node-icon" cx="27" cy="36" r="15" />
                        <text x="27" y="40" textAnchor="middle" className="reader-graph-node-icon-label">P</text>
                        <text x="52" y="27" dominantBaseline="middle" className="reader-graph-node-title">{title}</text>
                        <text x="52" y="51" dominantBaseline="middle" className="reader-graph-node-meta">{subtitle}</text>
                        <text x={GRAPH_NODE_WIDTH - 12} y="15" textAnchor="end" className="reader-graph-node-type">页面</text>
                      </g>
                    );
                  })}
                </g>
              </svg>
            </div>
          ) : (
            <div className="reader-graph-empty">当前 Wiki 没有可显示的 Markdown 页面</div>
          )}
          {graph.truncated && (
            <div className="reader-graph-truncated" role="status">
              <AlertCircle size={13} />
              <span>图谱存在未展示内容：</span>
              <ul>
                {graph.truncation_reasons.map(reason => (
                  <li key={reason}>{graphTruncationLabels[reason]}</li>
                ))}
              </ul>
            </div>
          )}
          {graph.warnings.length > 0 && (
            <details className="reader-graph-warnings">
              <summary>图谱详情 · {graph.warnings.length} 项链接提醒</summary>
              <ul>
                {graph.warnings.map((warning, index) => (
                  <li key={warning.page_id + ':' + warning.target + ':' + index}>
                    <strong>{graph.nodes.find(node => node.page_id === warning.page_id)?.title ?? '图谱'}</strong>
                    {warning.target && <code>{warning.target}</code>}
                    <span>{warning.reason}</span>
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
        pageId: graphFocusPageId ?? undefined,
        direction: 'both',
        depth: 1,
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
    graphFocusPageId,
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
      <main className={view === 'chat' || view === 'deepquery'
        ? 'workspace-content workspace-content--chat' : 'workspace-content'}>
        <section className="workspace-graph" aria-labelledby="graph-heading" hidden={view !== 'graph'}>
          <header className="workspace-panel-heading workspace-page-heading graph-heading">
            <h1 id="graph-heading">页面关系图</h1>
            <p>展示 Markdown 页面之间的链接关系；点击节点打开对应正文。</p>
          </header>
          {snapshotError ? (
            <p className="workspace-notice" role="alert">{snapshotError}</p>
          ) : snapshot ? (
            <>
              <section className="reader-search-panel" aria-label="全文搜索">
                <label className="reader-search-label" htmlFor="reader-search-input">搜索 Wiki</label>
                <div className="reader-search-input-wrap">
                  <Search size={15} aria-hidden="true" />
                  <input id="reader-search-input" type="search" value={searchQuery}
                    onChange={event => setSearchQuery(event.target.value)}
                    placeholder="搜索页面标题和正文" maxLength={200} />
                </div>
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
                        <span className="reader-search-result-fields" aria-label="命中内容">
                          {result.matched_fields.map(field => (
                            <span className={'reader-search-match reader-search-match--' + field} key={field}>
                              {searchFieldLabels[field]}
                            </span>
                          ))}
                        </span>
                        <span className="reader-search-result-snippet">{highlightQuery(result.snippet, searchQuery)}</span>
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
          ) : <p className="workspace-notice" role="status">正在加载页面关系图…</p>}
        </section>
        <div className="workspace-chat" hidden={view !== 'chat'}>
          {snapshot ? (
            <ConversationWorkspace knowledgeBaseId={knowledgeBaseId} snapshotId={snapshot.snapshot_id}
              mode="query"
              pages={snapshot.pages} onNavigate={handleNavigate} />
          ) : <p className="workspace-notice">知识库加载后可使用对话。</p>}
        </div>
        <div className="workspace-chat" hidden={view !== 'deepquery'}>
          {snapshot ? (
            <ConversationWorkspace knowledgeBaseId={knowledgeBaseId} snapshotId={snapshot.snapshot_id}
              mode="deepquery" pages={snapshot.pages} onNavigate={handleNavigate} />
          ) : <p className="workspace-notice">知识库加载后可使用深度对话。</p>}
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
              <MarkdownContent page={page} pages={snapshot.pages} knowledgeBaseId={knowledgeBaseId} onNavigate={handleNavigate} />
            </article>
          )}
        </dialog>
      </main>
    </>
  );
}
