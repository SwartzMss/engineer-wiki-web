import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ChevronDown, MessageCircle, Plus, SearchCode } from 'lucide-react';
import { fetchChats, fetchDeepQuerySessions } from './api';
import DeepQueryPanel from './DeepQueryPanel';
import QueryPanel from './QueryPanel';
import type { WikiPageSummary } from './types';

export type ConversationMode = 'query' | 'deepquery';

const modeLabels: Record<ConversationMode, string> = { query: '普通', deepquery: '深度' };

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
  modeControl: ReactNode;
}

export default function ConversationWorkspace({
  knowledgeBaseId, snapshotId, pages, onNavigate, initialMode, onModeChange,
}: {
  knowledgeBaseId: string;
  snapshotId: string;
  pages: WikiPageSummary[];
  onNavigate: (pageId: string) => void;
  initialMode: ConversationMode;
  onModeChange: (mode: ConversationMode) => void;
}) {
  const [mode, setMode] = useState(initialMode);
  const [entry, setEntry] = useState({ id: '', revision: 0 });
  const [activeId, setActiveId] = useState('');
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState(false);
  const modeSelect = useRef<HTMLSelectElement>(null);
  const restoreModeFocus = useRef(false);

  useLayoutEffect(() => {
    if (!restoreModeFocus.current) return;
    restoreModeFocus.current = false;
    modeSelect.current?.focus();
  }, [mode]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    function loadHistory(request: Promise<HistoryItem[]>) {
      return request.then(loaded => {
        if (signal.aborted) return;
        setHistory(current => [...current, ...loaded.filter(item =>
          !current.some(saved => saved.id === item.id && saved.mode === item.mode),
        )]);
      }).catch(() => {
        if (!signal.aborted) setHistoryError(true);
      });
    }
    void Promise.all([
      loadHistory(fetchChats(knowledgeBaseId, signal).then(items => items.map(item => ({
        id: item.chat_id, title: item.title || '空会话', date: item.created_at, mode: 'query',
      })))),
      loadHistory(fetchDeepQuerySessions(knowledgeBaseId, signal).then(items => items.map(item => ({
        id: item.session_id, title: item.title, date: item.updated_at, mode: 'deepquery',
      })))),
    ]).then(() => {
      if (!signal.aborted) setHistoryLoading(false);
    });
    return () => controller.abort();
  }, [knowledgeBaseId]);

  function changeMode(next: ConversationMode) {
    setMode(next);
    onModeChange(next);
  }

  function openSession(item?: HistoryItem) {
    if (busy) return;
    const id = item?.id ?? '';
    setEntry(previous => ({ id, revision: previous.revision + 1 }));
    setActiveId(id);
    setQuestion('');
    setHistoryOpen(false);
    if (item && item.mode !== mode) changeMode(item.mode);
  }

  function saveSession(item: HistoryItem) {
    setActiveId(item.id);
    setHistory(current => [item, ...current.filter(saved => saved.id !== item.id || saved.mode !== item.mode)]);
  }

  const modeControl = activeId ? (
    <span className="chat-mode-fixed">{modeLabels[mode]} · 新建会话可切换</span>
  ) : (
    <select ref={modeSelect} className="chat-mode-select" aria-label="对话模式"
      value={mode} disabled={busy} onChange={event => {
        restoreModeFocus.current = true;
        changeMode(event.target.value === 'deepquery' ? 'deepquery' : 'query');
      }}>
      <option value="query">普通</option>
      <option value="deepquery">深度</option>
    </select>
  );

  const panelProps = {
    knowledgeBaseId, snapshotId, initialSessionId: entry.id,
    question, setQuestion, onSessionSaved: saveSession, setBusy, modeControl,
  };

  return (
    <section className="conversation-page" aria-labelledby="conversation-heading">
      <div className="chat-shell">
        <aside className="chat-history" aria-label="历史会话">
          <div className="chat-history-header">
            <h2>历史会话</h2>
            <button type="button" className="chat-history-toggle" aria-expanded={historyOpen}
              aria-controls="conversation-history" onClick={() => setHistoryOpen(open => !open)}>
              历史会话 <ChevronDown size={16} aria-hidden="true" />
            </button>
            <button type="button" className="chat-new" disabled={busy} onClick={() => openSession()}>
              <Plus size={16} aria-hidden="true" /> 新建会话
            </button>
          </div>
          <div className="chat-history-body" id="conversation-history" data-expanded={historyOpen}>
            {historyError && <p role="status">部分历史会话暂时无法读取</p>}
            {history.length ? <ul className="chat-history-list">
              {[...history].sort((a, b) => b.date.localeCompare(a.date)).map(item => (
                <li key={item.mode + ':' + item.id}>
                  <button type="button" disabled={busy} title={item.title}
                    aria-current={item.id === activeId && item.mode === mode ? 'true' : undefined}
                    onClick={() => openSession(item)}>
                    {item.mode === 'deepquery'
                      ? <SearchCode size={16} aria-hidden="true" />
                      : <MessageCircle size={16} aria-hidden="true" />}
                    <span>{item.title}</span>
                    <small className="chat-history-meta">{modeLabels[item.mode]} · <time dateTime={item.date}>{item.date.slice(0, 10)}</time></small>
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
