import { useEffect, useState } from 'react';
import { BookOpen, Network, RefreshCw } from 'lucide-react';
import { fetchKnowledgeBases } from './api';
import type { KnowledgeBaseCatalog } from './types';
import ReaderView from './Reader';

export default function App() {
  const [catalog, setCatalog] = useState<KnowledgeBaseCatalog | null>(null);
  const [selectedId, setSelectedId] = useState(() => new URLSearchParams(window.location.search).get('kb'));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function load(signal?: AbortSignal) {
    setLoading(true);
    setError(null);
    try {
      setCatalog(await fetchKnowledgeBases(signal));
    } catch (error) {
      if (!signal?.aborted) setError(error instanceof Error ? error.message : '无法连接后端服务');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, []);

  const books = catalog?.knowledge_bases ?? [];
  const selected = books.find(book => book.knowledge_base_id === selectedId)
    ?? books.find(book => book.validation.status === 'ready') ?? books[0];

  function selectBook(id: string) {
    const url = new URL(window.location.href);
    url.searchParams.set('kb', id);
    url.searchParams.delete('session');
    url.searchParams.delete('verify');
    url.hash = '';
    window.history.replaceState(null, '', url);
    setSelectedId(id);
  }

  return (
    <div className="wiki-workspace">
      <header className="workspace-header">
        <div className="workspace-brand">
          <span className="workspace-brand-mark"><Network size={20} aria-hidden="true" /></span>
          <strong>Engineer Wiki</strong>
        </div>
        {books.length > 1 ? (
          <select aria-label="知识库" value={selected?.knowledge_base_id} onChange={event => selectBook(event.target.value)}>
            {books.map(book => <option key={book.knowledge_base_id} value={book.knowledge_base_id}>{book.display_name}</option>)}
          </select>
        ) : selected && (
          <span className="workspace-book"><BookOpen size={16} aria-hidden="true" /> {selected.display_name}</span>
        )}
        {(!selected || books.length > 1) && (
          <button className="icon-button" onClick={() => void load()} disabled={loading} aria-label="刷新知识库列表" title="刷新知识库列表">
            <RefreshCw size={16} />
          </button>
        )}
      </header>
      {error && <p className="workspace-notice" role="alert">{error}</p>}
      {selected ? (
        <ReaderView key={selected.knowledge_base_id} knowledgeBaseId={selected.knowledge_base_id} />
      ) : loading ? (
        <p className="workspace-notice" role="status">正在打开知识库…</p>
      ) : !error && (
        <section className="workspace-notice">
          <h1>{catalog?.config_status === 'invalid' ? '知识库配置有误' : '还没有可用的知识库'}</h1>
          {catalog && <p>配置文件 <code>{catalog.config_file}</code></p>}
          {catalog?.errors.map(error => <p key={error}>{error}</p>)}
        </section>
      )}
    </div>
  );
}
