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
  RefreshCw,
  Search,
  ShieldCheck,
} from 'lucide-react';
import { ApiError, fetchPublishedPage, fetchPublishedSearch, fetchPublishedSnapshot } from './api';
import type { PublishedSnapshot, SearchResponse, SearchResult, WikiPage, WikiPageSummary } from './types';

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

function shortSha(value: string): string {')
    .replaceAll('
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

function resolveWikiTarget(
  href: string,
  currentPath: string,
  pagesByPath: Map<string, WikiPageSummary>,
): WikiPageSummary | null {
  try {
    const base = new URL(currentPath, 'https://wiki.local/');
    const target = new URL(href, base);
    if (target.origin !== 'https://wiki.local') return null;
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
      if (/^(https?:|mailto:)/i.test(href)) {
        return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
      }
      const target = resolveWikiTarget(href, page.path, pagesByPath);
      if (!target) {
        return <span className="wiki-link-unavailable" title="目标不在当前已发布快照中">{children}</span>;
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

function PageTree({
  pages,
  selectedPageId,
  onSelect,
}: {
  pages: WikiPageSummary[];
  selectedPageId: string | null;
  onSelect: (pageId: string) => void;
}) {
  const groups = useMemo(() => {
    const result = new Map<string, WikiPageSummary[]>();
    for (const page of pages) {
      const parts = page.path.split('/');
      const group = parts.slice(1, -1).join('/') || '根目录';
      const existing = result.get(group) ?? [];
      existing.push(page);
      result.set(group, existing);
    }
    return [...result.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [pages]);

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
      setSnapshotError(error instanceof Error ? error.message : '无法读取 Published Snapshot');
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
            ? searchContentStatus as 'accepted' | 'stale'
            : undefined,
          sourceId: searchSourceId.trim() || undefined,
        },
        controller.signal,
      )
        .then((result) => {
          if (result.snapshot_id !== snapshot.snapshot_id) {
            setSearchError('搜索结果所属快照已变化，请重新搜索');
            void loadSnapshot();
            return;
          }
          setSearchResults(result);
        })
        .catch((error: unknown) => {
          if (error instanceof DOMException && error.name === 'AbortError') return;
          if (error instanceof ApiError && error.code === 'snapshot_changed') {
            setSearchError('发布快照已变化，正在刷新；请重新搜索');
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
          <div className="reader-sidebar-title">
            <div><span>KNOWLEDGE BASE</span><strong>{displayName}</strong></div>
            <BookOpen size={18} />
          </div>

          {snapshot && (
            <section className="reader-search-panel" aria-label="全文搜索">
              <label className="reader-search-label" htmlFor="reader-search-input">搜索已发布知识</label>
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
                  <option value="accepted">已接受</option>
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
                    <div className="reader-search-empty">没有找到匹配的已发布页面</div>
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
                            {result.content_status === 'stale' ? '待复核' : '已接受'}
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
            <div className="reader-sidebar-loading">正在验证发布快照…</div>
          ) : snapshot ? (
            <>
              <div className="reader-tree-heading">
                <span>已发布页面</span>
                <strong>{snapshot.page_count}</strong>
              </div>
              <PageTree pages={snapshot.pages} selectedPageId={selectedPageId} onSelect={handleNavigate} />
              {snapshot.hidden_page_count > 0 && (
                <div className="reader-hidden-note">
                  <ShieldCheck size={14} />
                  {snapshot.hidden_page_count} 个页面因未发布或验证失败而隐藏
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
              <h2>无法读取已发布知识</h2>
              <p>{snapshotError}</p>
              <button className="reader-retry-button" type="button" onClick={() => void loadSnapshot()}>
                <RefreshCw size={14} /> 重新验证
              </button>
            </section>
          ) : snapshotLoading && !snapshot ? (
            <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在验证 Published Snapshot</div>
          ) : snapshot && snapshot.page_count === 0 ? (
            <section className="reader-empty-state">
              <BookOpen size={27} />
              <h2>当前没有可阅读的已发布页面</h2>
              <p>候选页面不会出现在普通阅读视图中。当前有 {snapshot.hidden_page_count} 个页面未进入普通阅读视图。</p>
              {snapshot.warnings.length > 0 && (
                <details className="reader-warnings reader-empty-warnings" open>
                  <summary><AlertCircle size={14} /> {snapshot.warning_count} 项发布 / 溯源提醒</summary>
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
                  <div><ShieldCheck size={14} /><span>已验证发布快照</span></div>
                  <span className="snapshot-sha" title={snapshot.wiki_commit_sha}>{shortSha(snapshot.wiki_commit_sha)}</span>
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
              {pageLoading ? (
                <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在读取页面</div>
              ) : pageError ? (
                <div className="reader-inline-error"><AlertCircle size={16} /> {pageError}</div>
              ) : page ? (
                <article className="reader-article">
                  <div className="reader-article-meta">
                    <span className="reader-page-type">{page.page_type}</span>
                    <span className={'reader-content-status ' + (page.content_status === 'stale' ? 'is-stale' : '')}>
                      {page.content_status === 'stale' ? '内容待复核' : '已接受'}
                    </span>
                    <span className="reader-change-id">Change · {page.change_id}</span>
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
                    <span>Published Snapshot</span>
                    <code>{snapshot?.wiki_commit_sha}</code>
                  </section>
                </article>
              ) : (
                <div className="reader-empty-state">
                  <FileText size={25} />
                  <h2>选择一个页面开始阅读</h2>
                  <p>左侧目录仅包含当前 Published Snapshot 中通过发布校验的页面。</p>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
, String.fromCharCode(92) + '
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

function resolveWikiTarget(
  href: string,
  currentPath: string,
  pagesByPath: Map<string, WikiPageSummary>,
): WikiPageSummary | null {
  try {
    const base = new URL(currentPath, 'https://wiki.local/');
    const target = new URL(href, base);
    if (target.origin !== 'https://wiki.local') return null;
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
      if (/^(https?:|mailto:)/i.test(href)) {
        return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
      }
      const target = resolveWikiTarget(href, page.path, pagesByPath);
      if (!target) {
        return <span className="wiki-link-unavailable" title="目标不在当前已发布快照中">{children}</span>;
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

function PageTree({
  pages,
  selectedPageId,
  onSelect,
}: {
  pages: WikiPageSummary[];
  selectedPageId: string | null;
  onSelect: (pageId: string) => void;
}) {
  const groups = useMemo(() => {
    const result = new Map<string, WikiPageSummary[]>();
    for (const page of pages) {
      const parts = page.path.split('/');
      const group = parts.slice(1, -1).join('/') || '根目录';
      const existing = result.get(group) ?? [];
      existing.push(page);
      result.set(group, existing);
    }
    return [...result.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [pages]);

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
      setSnapshotError(error instanceof Error ? error.message : '无法读取 Published Snapshot');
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
    if (!selectedPageId) {
      setPage(null);
      return;
    }
    const controller = new AbortController();
    setPageLoading(true);
    setPageError(null);
    setPage(null);
    void fetchPublishedPage(knowledgeBaseId, selectedPageId, controller.signal)
      .then(setPage)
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
          <div className="reader-sidebar-title">
            <div><span>KNOWLEDGE BASE</span><strong>{displayName}</strong></div>
            <BookOpen size={18} />
          </div>
          {snapshotLoading && !snapshot ? (
            <div className="reader-sidebar-loading">正在验证发布快照…</div>
          ) : snapshot ? (
            <>
              <div className="reader-tree-heading">
                <span>已发布页面</span>
                <strong>{snapshot.page_count}</strong>
              </div>
              <PageTree pages={snapshot.pages} selectedPageId={selectedPageId} onSelect={handleNavigate} />
              {snapshot.hidden_page_count > 0 && (
                <div className="reader-hidden-note">
                  <ShieldCheck size={14} />
                  {snapshot.hidden_page_count} 个页面因未发布或验证失败而隐藏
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
              <h2>无法读取已发布知识</h2>
              <p>{snapshotError}</p>
              <button className="reader-retry-button" type="button" onClick={() => void loadSnapshot()}>
                <RefreshCw size={14} /> 重新验证
              </button>
            </section>
          ) : snapshotLoading && !snapshot ? (
            <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在验证 Published Snapshot</div>
          ) : snapshot && snapshot.page_count === 0 ? (
            <section className="reader-empty-state">
              <BookOpen size={27} />
              <h2>当前没有可阅读的已发布页面</h2>
              <p>候选页面不会出现在普通阅读视图中。当前有 {snapshot.hidden_page_count} 个页面未进入普通阅读视图。</p>
              {snapshot.warnings.length > 0 && (
                <details className="reader-warnings reader-empty-warnings" open>
                  <summary><AlertCircle size={14} /> {snapshot.warning_count} 项发布 / 溯源提醒</summary>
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
                  <div><ShieldCheck size={14} /><span>已验证发布快照</span></div>
                  <span className="snapshot-sha" title={snapshot.wiki_commit_sha}>{shortSha(snapshot.wiki_commit_sha)}</span>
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
              {pageLoading ? (
                <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在读取页面</div>
              ) : pageError ? (
                <div className="reader-inline-error"><AlertCircle size={16} /> {pageError}</div>
              ) : page ? (
                <article className="reader-article">
                  <div className="reader-article-meta">
                    <span className="reader-page-type">{page.page_type}</span>
                    <span className={'reader-content-status ' + (page.content_status === 'stale' ? 'is-stale' : '')}>
                      {page.content_status === 'stale' ? '内容待复核' : '已接受'}
                    </span>
                    <span className="reader-change-id">Change · {page.change_id}</span>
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
                    <span>Published Snapshot</span>
                    <code>{snapshot?.wiki_commit_sha}</code>
                  </section>
                </article>
              ) : (
                <div className="reader-empty-state">
                  <FileText size={25} />
                  <h2>选择一个页面开始阅读</h2>
                  <p>左侧目录仅包含当前 Published Snapshot 中通过发布校验的页面。</p>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
);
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

function resolveWikiTarget(
  href: string,
  currentPath: string,
  pagesByPath: Map<string, WikiPageSummary>,
): WikiPageSummary | null {
  try {
    const base = new URL(currentPath, 'https://wiki.local/');
    const target = new URL(href, base);
    if (target.origin !== 'https://wiki.local') return null;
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
      if (/^(https?:|mailto:)/i.test(href)) {
        return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
      }
      const target = resolveWikiTarget(href, page.path, pagesByPath);
      if (!target) {
        return <span className="wiki-link-unavailable" title="目标不在当前已发布快照中">{children}</span>;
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

function PageTree({
  pages,
  selectedPageId,
  onSelect,
}: {
  pages: WikiPageSummary[];
  selectedPageId: string | null;
  onSelect: (pageId: string) => void;
}) {
  const groups = useMemo(() => {
    const result = new Map<string, WikiPageSummary[]>();
    for (const page of pages) {
      const parts = page.path.split('/');
      const group = parts.slice(1, -1).join('/') || '根目录';
      const existing = result.get(group) ?? [];
      existing.push(page);
      result.set(group, existing);
    }
    return [...result.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [pages]);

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
      setSnapshotError(error instanceof Error ? error.message : '无法读取 Published Snapshot');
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
    if (!selectedPageId) {
      setPage(null);
      return;
    }
    const controller = new AbortController();
    setPageLoading(true);
    setPageError(null);
    setPage(null);
    void fetchPublishedPage(knowledgeBaseId, selectedPageId, controller.signal)
      .then(setPage)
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
          <div className="reader-sidebar-title">
            <div><span>KNOWLEDGE BASE</span><strong>{displayName}</strong></div>
            <BookOpen size={18} />
          </div>
          {snapshotLoading && !snapshot ? (
            <div className="reader-sidebar-loading">正在验证发布快照…</div>
          ) : snapshot ? (
            <>
              <div className="reader-tree-heading">
                <span>已发布页面</span>
                <strong>{snapshot.page_count}</strong>
              </div>
              <PageTree pages={snapshot.pages} selectedPageId={selectedPageId} onSelect={handleNavigate} />
              {snapshot.hidden_page_count > 0 && (
                <div className="reader-hidden-note">
                  <ShieldCheck size={14} />
                  {snapshot.hidden_page_count} 个页面因未发布或验证失败而隐藏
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
              <h2>无法读取已发布知识</h2>
              <p>{snapshotError}</p>
              <button className="reader-retry-button" type="button" onClick={() => void loadSnapshot()}>
                <RefreshCw size={14} /> 重新验证
              </button>
            </section>
          ) : snapshotLoading && !snapshot ? (
            <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在验证 Published Snapshot</div>
          ) : snapshot && snapshot.page_count === 0 ? (
            <section className="reader-empty-state">
              <BookOpen size={27} />
              <h2>当前没有可阅读的已发布页面</h2>
              <p>候选页面不会出现在普通阅读视图中。当前有 {snapshot.hidden_page_count} 个页面未进入普通阅读视图。</p>
              {snapshot.warnings.length > 0 && (
                <details className="reader-warnings reader-empty-warnings" open>
                  <summary><AlertCircle size={14} /> {snapshot.warning_count} 项发布 / 溯源提醒</summary>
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
                  <div><ShieldCheck size={14} /><span>已验证发布快照</span></div>
                  <span className="snapshot-sha" title={snapshot.wiki_commit_sha}>{shortSha(snapshot.wiki_commit_sha)}</span>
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
              {pageLoading ? (
                <div className="reader-loading"><RefreshCw size={18} className="spin" /> 正在读取页面</div>
              ) : pageError ? (
                <div className="reader-inline-error"><AlertCircle size={16} /> {pageError}</div>
              ) : page ? (
                <article className="reader-article">
                  <div className="reader-article-meta">
                    <span className="reader-page-type">{page.page_type}</span>
                    <span className={'reader-content-status ' + (page.content_status === 'stale' ? 'is-stale' : '')}>
                      {page.content_status === 'stale' ? '内容待复核' : '已接受'}
                    </span>
                    <span className="reader-change-id">Change · {page.change_id}</span>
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
                    <span>Published Snapshot</span>
                    <code>{snapshot?.wiki_commit_sha}</code>
                  </section>
                </article>
              ) : (
                <div className="reader-empty-state">
                  <FileText size={25} />
                  <h2>选择一个页面开始阅读</h2>
                  <p>左侧目录仅包含当前 Published Snapshot 中通过发布校验的页面。</p>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
