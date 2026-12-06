import { useEffect, useState } from 'react';
import { ChevronDown, MessageCircle, Plus } from 'lucide-react';
import { fetchChats, fetchDeepQuerySessions } from './api';
import DeepQueryPanel from './DeepQueryPanel';
import QueryPanel from './QueryPanel';
import type { WikiPageSummary } from './types';

type ConversationMode = 'query' | 'deepquery';

interface HistoryItem {
  id: string;
  title: string;
  date: string;
  mode: ConversationMode;
}

export interface ConversationPanelProps {
  initialSessionId: string;
  question: string;
  setQuestion: (value: string) => void;
  onSessionSaved: (item: HistoryItem) => void;
  setBusy: (busy: boolean) => void;
}

export default function ConversationWorkspace({
  knowledgeBaseId, snapshotId, pages, onNavigate, mode,
}: {
  knowledgeBaseId: string;
  snapshotId: string;
  pages: WikiPageSummary[];
  onNavigate: (pageId: string) => void;
  mode: ConversationMode;
}) {
  const [entry, setEntry] = useState({ id: '', revision: 0 });
  const [activeId, setActiveId] = useState('');
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState(false);
  const deep = mode === 'deepquery';
  const headingId = mode + '-conversation-heading';
  const historyId = mode + '-conversation-history';

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    const request = deep
      ? fetchDeepQuerySessions(knowledgeBaseId, signal).then(items => items.map(item => ({
        id: item.session_id, title: item.title, date: item.updated_at, mode,
      })))
      : fetchChats(knowledgeBaseId, signal).then(items => items.map(item => ({
        id: item.chat_id, title: item.title || '空会话', date: item.created_at, mode,
      })));
    void request.then(loaded => {
      if (signal.aborted) return;
      setHistory(current => [...current, ...loaded.filter(item =>
        !current.some(saved => saved.id === item.id),
      )]);
    }).catch(() => {
      if (!signal.aborted) setHistoryError(true);
    }).finally(() => {
      if (!signal.aborted) setHistoryLoading(false);
    });
    return () => controller.abort();
  }, [knowledgeBaseId, deep, mode]);

  function openSession(item?: HistoryItem) {
    if (busy) return;
    const id = item?.id ?? '';
    setEntry(previous => ({ id, revision: previous.revision + 1 }));
    setActiveId(id);
    setQuestion('');
    setHistoryOpen(false);
  }

  function saveSession(item: HistoryItem) {
    setActiveId(item.id);
    setHistory(current => [item, ...current.filter(saved => saved.id !== item.id || saved.mode !== item.mode)]);
  }

  const panelProps = {
    knowledgeBaseId, snapshotId, initialSessionId: entry.id,
    question, setQuestion, onSessionSaved: saveSession, setBusy,
  };

  return (
    <section className="conversation-page" aria-labelledby={headingId}>
      <header className="workspace-panel-heading workspace-page-heading">
        <h1 id={headingId}>{deep ? '深度对话' : '对话'}</h1>
      </header>
      <div className="chat-shell">
        <aside className="chat-history" aria-label="历史会话">
          <div className="chat-history-header">
            <h2>历史会话</h2>
            <button type="button" className="chat-history-toggle" aria-expanded={historyOpen}
              aria-controls={historyId} onClick={() => setHistoryOpen(open => !open)}>
              历史会话 <ChevronDown size={16} aria-hidden="true" />
            </button>
            <button type="button" className="chat-new" disabled={busy} onClick={() => openSession()}>
              <Plus size={16} aria-hidden="true" /> 新建会话
            </button>
          </div>
          <div className="chat-history-body" id={historyId} data-expanded={historyOpen}>
            {historyError && <p role="status">历史会话暂时无法读取</p>}
            {history.length ? <ul className="chat-history-list">
              {[...history].sort((a, b) => b.date.localeCompare(a.date)).map(item => (
                <li key={item.mode + ':' + item.id}>
                  <button type="button" disabled={busy} title={item.title}
                    aria-current={item.id === activeId && item.mode === mode ? 'true' : undefined}
                    onClick={() => openSession(item)}>
                    <MessageCircle size={16} aria-hidden="true" />
                    <span>{item.title}</span>
                    <time dateTime={item.date}>{item.date.slice(0, 10)}</time>
                  </button>
                </li>
              ))}
            </ul> : !historyError && <p>{historyLoading ? '正在加载…' : '暂无历史会话'}</p>}
          </div>
        </aside>
        {mode === 'deepquery'
          ? <DeepQueryPanel key={entry.revision} {...panelProps} />
          : <QueryPanel key={entry.revision} {...panelProps} pages={pages} onNavigate={onNavigate} />}
      </div>
    </section>
  );
}
