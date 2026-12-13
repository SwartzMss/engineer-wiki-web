import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ChevronDown, MessageCircle, Plus, SearchCode } from 'lucide-react';
import { fetchChats, fetchDeepQuerySessions } from './api';
import DeepQueryPanel from './DeepQueryPanel';
import QueryPanel from './QueryPanel';
import type { WikiPageSummary } from './types';

export type ConversationMode = 'query' | 'deepquery';

const modeLabels: Record<ConversationMode, string> = { query: '普通', deepquery: '深度' };

function storeDraft(key: string, value: string) {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // The input still works when browser storage is unavailable.
  }
}

function readDraft(key: string) {
  try {
    return sessionStorage.getItem(key)?.slice(0, 4000) ?? '';
  } catch {
    return '';
  }
}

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
  knowledgeBaseId, snapshotId, pages, onNavigate,
}: {
  knowledgeBaseId: string;
  snapshotId: string;
  pages: WikiPageSummary[];
  onNavigate: (pageId: string) => void;
}) {
  const [address] = useState(() => new URLSearchParams(window.location.search));
  const [mode, setMode] = useState<ConversationMode>(address.get('view') === 'deepquery' ? 'deepquery' : 'query');
  const [activeId, setActiveId] = useState(address.get('session') ?? '');
  const [entry, setEntry] = useState({ id: activeId, revision: 0 });
  function draftKey(id: string, nextMode: ConversationMode, checkId = '') {
    return 'engineer-wiki:draft:' + JSON.stringify([knowledgeBaseId, id ? [nextMode, id] : ['new', checkId]]);
  }
  const draft = useRef(draftKey(activeId, mode, address.get('verify') ?? ''));
  const [question, setQuestionState] = useState(() => readDraft(draft.current));
  function setQuestion(value: string) {
    setQuestionState(value);
    storeDraft(draft.current, value);
  }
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
        id: item.chat_id, title: item.title || '空会话', date: item.last_activity_at ?? item.created_at, mode: 'query',
      })))),
      loadHistory(fetchDeepQuerySessions(knowledgeBaseId, signal).then(items => items.map(item => ({
        id: item.session_id, title: item.title, date: item.last_activity_at ?? item.updated_at, mode: 'deepquery',
      })))),
    ]).then(() => {
      if (!signal.aborted) setHistoryLoading(false);
    });
    return () => controller.abort();
  }, [knowledgeBaseId]);

  function updateAddress(nextMode: ConversationMode, id: string, checkId = '') {
    const url = new URL(window.location.href);
    url.searchParams.set('view', nextMode === 'deepquery' ? 'deepquery' : 'chat');
    if (id || checkId) url.searchParams.set('kb', knowledgeBaseId);
    if (id) url.searchParams.set('session', id);
    else url.searchParams.delete('session');
    if (checkId) url.searchParams.set('verify', checkId);
    else url.searchParams.delete('verify');
    window.history.replaceState(window.history.state, '', url);
  }

  function openSession(id: string, nextMode: ConversationMode, checkId = '', prefill = '') {
    if (busy) return;
    setEntry(previous => ({ id, revision: previous.revision + 1 }));
    setActiveId(id);
    setMode(nextMode);
    setHistoryOpen(false);
    draft.current = draftKey(id, nextMode, checkId);
    setQuestion(readDraft(draft.current) || prefill.slice(0, 4000));
    updateAddress(nextMode, id, checkId);
  }

  function saveSession(item: HistoryItem) {
    const nextDraft = draftKey(item.id, item.mode);
    if (draft.current !== nextDraft) {
      storeDraft(draft.current, '');
      draft.current = nextDraft;
      storeDraft(draft.current, question);
      updateAddress(item.mode, item.id);
    }
    setActiveId(item.id);
    setHistory(current => [item, ...current.filter(saved => saved.id !== item.id || saved.mode !== item.mode)]);
  }

  const modeControl = activeId ? (
    <span className="chat-mode-fixed">{modeLabels[mode]} · 新建会话可切换</span>
  ) : (
    <select ref={modeSelect} className="chat-mode-select" aria-label="对话模式"
      value={mode} disabled={busy} onChange={event => {
        restoreModeFocus.current = true;
        const nextMode = event.target.value === 'deepquery' ? 'deepquery' : 'query';
        setMode(nextMode);
        updateAddress(nextMode, '', new URLSearchParams(window.location.search).get('verify') ?? '');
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
            <button type="button" className="chat-new" disabled={busy} onClick={() => openSession('', mode)}>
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
                    onClick={() => openSession(item.id, item.mode)}>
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
          : <QueryPanel key={entry.revision} {...panelProps} pages={pages} onNavigate={onNavigate}
              onVerify={(runId, originalQuestion) => openSession('', 'deepquery', runId, originalQuestion)}
              navigationBusy={busy} />}
      </div>
    </section>
  );
}
