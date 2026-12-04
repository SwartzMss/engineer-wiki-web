import { useEffect, useRef, useState } from 'react';
import { ArrowUp, ArrowUpRight, BookOpen, ChevronDown, MessageCircle, Plus } from 'lucide-react';
import { cancelQueryRun, createChat, createQueryRun, fetchChat, fetchChatAvailability, fetchChats } from './api';
import type { ChatSession, ChatSummary, QueryRun } from './api';
import type { WikiPageSummary } from './types';
import { applyRun, createChatRequestGate, mergeChatDelta, terminalPrefix } from './chat-state';
import { SafeMarkdown } from './SafeMarkdown';

const labels: Record<QueryRun['execution_status'], string> = {
  queued: '排队中', starting: '准备知识目录', running: '回答中', cancel_requested: '正在取消',
  completed: '已结束', failed: '执行失败', cancelled: '已取消', interrupted: '已中断',
};

const knowledgeStatusLabels: Record<string, string> = {
  verified: '已验证', inferred: '推断', unknown: '未知', stale: '已过期',
  contradicted: '存在矛盾', complete: '完整', incomplete: '不完整',
  valid: '有效', unverified: '未验证', inaccessible: '无法访问',
  conflicting: '冲突', redacted: '已脱敏', selected: '当前版本',
  historical: '历史版本', mismatch: '版本不匹配', accessible: '可访问',
};

export default function QueryPanel({ knowledgeBaseId, snapshotId, pages, onNavigate }: {
  knowledgeBaseId: string;
  snapshotId: string;
  pages: WikiPageSummary[];
  onNavigate: (pageId: string) => void;
}) {
  const [question, setQuestion] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [sessions, setSessions] = useState<ChatSummary[]>([]);
  const [chat, setChat] = useState<ChatSession | null>(null);
  const [selected, setSelected] = useState('');
  const selectedRef = useRef('');
  const serverChat = useRef<ChatSession | null>(null);
  const [pollRevision, setPollRevision] = useState(0);
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [availability, setAvailability] = useState<'checking' | 'online' | 'offline' | 'unknown'>('checking');
  const gate = useRef(createChatRequestGate()).current;
  const [pollError, setPollError] = useState<string | null>(null);
  const retry = useRef<{ question: string; chatId: string; key: string } | null>(null);
  const current = chat?.chat_id === selected ? chat : null;
  const active = current?.active ?? false;
  const last = current?.turns.at(-1);
  const outdated = !!current && current.snapshot_id !== snapshotId;
  const blocked = !!current && !current.active && !current.can_continue;
  const disabled = pending || loading || active || outdated || blocked || (!!selected && !current) || !!pollError;
  const canSend = !disabled && availability === 'online' && !!question.trim();
  const transcript = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const stickToBottom = useRef(true);
  const suggestedPages = pages.filter(page => page.path !== 'index.md').slice(0, 2);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function refreshAvailability() {
      try {
        const online = await fetchChatAvailability(knowledgeBaseId, controller.signal);
        if (!controller.signal.aborted) setAvailability(online ? 'online' : 'offline');
      } catch {
        if (!controller.signal.aborted) setAvailability('unknown');
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refreshAvailability, 5000);
      }
    }
    void refreshAvailability();
    return () => {
      controller.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [knowledgeBaseId]);

  useEffect(() => {
    if (transcript.current && stickToBottom.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [current?.turns]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setPollError(null);
    fetchChats(knowledgeBaseId, controller.signal).then(items => {
      if (controller.signal.aborted) return;
      setSessions(items);
      serverChat.current = null;
      selectedRef.current = '';
      setSelected(selectedRef.current);
      setLoading(false);
    }).catch(err => {
      if (controller.signal.aborted) return;
      setError(err instanceof Error ? err.message : '无法读取历史会话');
      setLoading(false);
    });
    return () => { controller.abort(); gate.reset(); };
  }, [knowledgeBaseId, gate]);

  // Exactly one poll loop. A mutation pauses polling and invalidates any
  // in-flight GET before issuing its POST; stale callbacks cannot set state.
  useEffect(() => {
    if (!selected || pending) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      if (controller.signal.aborted || selectedRef.current !== selected) return;
      const ticket = gate.beginRead();
      if (ticket === null) return;
      try {
        const previous = serverChat.current?.chat_id === selected ? serverChat.current : null;
        const delta = await fetchChat(selected, controller.signal, terminalPrefix(previous));
        if (controller.signal.aborted || selectedRef.current !== selected || !gate.isCurrent(ticket)) return;
        if (delta.chat_id !== selected || delta.knowledge_base_id !== knowledgeBaseId) {
          throw new Error('会话响应与当前知识库不匹配');
        }
        const next = mergeChatDelta(previous, delta);
        serverChat.current = next;
        setChat(next);
        setPollError(null);
        setLoading(false);
        timer = setTimeout(poll, next.active ? 600 : 2500);
      } catch (err) {
        if (controller.signal.aborted || selectedRef.current !== selected || !gate.isCurrent(ticket)) return;
        // A full reload repairs a cursor mismatch on the next poll.
        serverChat.current = null;
        setPollError(err instanceof Error ? err.message : '会话读取失败');
        setLoading(false);
        timer = setTimeout(poll, 3000);
      }
    }
    void poll();
    return () => { controller.abort(); if (timer !== undefined) clearTimeout(timer); };
  }, [selected, pending, pollRevision, knowledgeBaseId, gate]);

  function select(id: string) {
    if (pending || id === selected || !gate.invalidate()) return;
    setPollError(null);
    serverChat.current = null;
    selectedRef.current = id;
    setSelected(id);
    setChat(null);
    setQuestion('');
    setError(null);
    setLoading(!!id);
    retry.current = null;
    stickToBottom.current = true;
  }

  async function submit() {
    const value = question.trim();
    if (!canSend) return;
    const ticket = gate.beginMutation();
    if (ticket === null) return;
    setPending(true);
    setError(null);
    try {
      let id = selected;
      if (!id) {
        const created = await createChat(knowledgeBaseId, snapshotId);
        if (!gate.isCurrent(ticket)) return;
        id = created.chat_id;
        setSessions(old => [{ chat_id: id, knowledge_base_id: knowledgeBaseId, snapshot_id: snapshotId,
          created_at: created.created_at, title: value }, ...old]);
        setChat(created);
        serverChat.current = null;
        selectedRef.current = id;
        setSelected(id);
      }
      if (retry.current?.question !== value || retry.current?.chatId !== id) {
        retry.current = { question: value, chatId: id, key: crypto.randomUUID() };
      }
      const run = await createQueryRun(knowledgeBaseId, value, retry.current.key, snapshotId, id);
      if (!gate.isCurrent(ticket)) return;
      retry.current = null;
      setQuestion('');
      // POST success already proves submission. A failed GET must not make
      // the user resend an accepted question with a new idempotency key.
      setChat(old => old ? applyRun(old, run) : old);
      setSessions(old => old.map(item => item.chat_id === id && !item.title ? { ...item, title: value } : item));
    } catch (err) {
      if (gate.isCurrent(ticket)) setError(err instanceof Error ? err.message : '问题提交失败');
    } finally {
      if (gate.finishMutation(ticket)) {
        setPending(false);
        // Restart polling even when React batches pending=true and false.
        setPollRevision(value => value + 1);
      }
    }
  }

  async function cancel() {
    if (!last || !current?.active || pending) return;
    const ticket = gate.beginMutation();
    if (ticket === null) return;
    setPending(true);
    setError(null);
    try {
      const run = await cancelQueryRun(last.run_id);
      if (gate.isCurrent(ticket)) setChat(old => old ? applyRun(old, run) : old);
    } catch (err) {
      if (gate.isCurrent(ticket)) setError(err instanceof Error ? err.message : '取消失败');
    } finally {
      if (gate.finishMutation(ticket)) {
        setPending(false);
        // Restart polling even when React batches pending=true and false.
        setPollRevision(value => value + 1);
      }
    }
  }

  return (
    <div className="chat-shell">
      <aside className="chat-history" aria-label="历史会话">
        <div className="chat-history-header">
          <h2>历史会话</h2>
          <button className="chat-history-toggle" type="button" aria-expanded={historyOpen}
            aria-controls="chat-history-list" onClick={() => setHistoryOpen(open => !open)}>
            历史会话 <ChevronDown size={16} aria-hidden="true" />
          </button>
          <button type="button" className="chat-new" disabled={pending || loading || (!selected && !question)}
            onClick={() => { if (selected) select(''); else setQuestion(''); composer.current?.focus(); }}>
            <Plus size={16} aria-hidden="true" /> 新建会话
          </button>
        </div>
        <div className="chat-history-body" data-expanded={historyOpen} id="chat-history-list">
          {sessions.length > 0 ? (
            <ul className="chat-history-list">
              {sessions.map(item => (
                <li key={item.chat_id}>
                  <button type="button" disabled={pending || loading} aria-current={item.chat_id === selected ? 'true' : undefined}
                    onClick={() => select(item.chat_id)} title={item.title || '空会话'}>
                    <MessageCircle size={16} aria-hidden="true" />
                    <span>{item.title || '空会话'}</span>
                    <time dateTime={item.created_at}>{item.created_at.slice(0, 10)}</time>
                  </button>
                </li>
              ))}
            </ul>
          ) : <p>{loading ? '正在加载…' : '暂无历史会话'}</p>}
        </div>
      </aside>
      <section className="reader-query-panel" aria-labelledby="chat-heading">
        <header className="workspace-panel-heading chat-heading">
          <h1 id="chat-heading">对话</h1>
          {availability === 'online' && <p className="chat-connected">TRAE 已连接</p>}
        </header>
        <div className="chat-transcript" ref={transcript} aria-live="polite" onScroll={event => {
          const { scrollTop, clientHeight, scrollHeight } = event.currentTarget;
          stickToBottom.current = scrollHeight - clientHeight - scrollTop < 32;
        }}>
          {!current?.turns.length && <div className="chat-empty">
            <span className="chat-empty-icon"><MessageCircle size={26} aria-hidden="true" /></span>
            <strong>{loading ? '正在加载对话…' : '向知识库提问'}</strong>
            {!disabled && availability === 'online' && suggestedPages.length > 0 && (
              <div className="chat-suggestions">
                {suggestedPages.map(page => (
                  <button key={page.page_id} type="button" onClick={() => {
                    setQuestion(`请简要介绍「${page.title}」，并列出参考文件名。`);
                    composer.current?.focus();
                  }}>
                    {page.title} <ArrowUpRight size={15} aria-hidden="true" />
                  </button>
                ))}
              </div>
            )}
          </div>}
          {current?.turns.map(turn => {
            const result = turn.query_result;
            return <section className="chat-turn" key={turn.run_id}>
              <div className="chat-user-message">{turn.request.input.question}</div>
              <div className="chat-agent-message">
                {result ? <>
                  <div className="markdown-body chat-markdown"><SafeMarkdown markdown={result.answer} /></div>
                  {result.citations.length > 0 && <ul className="reader-query-citations">
                    {result.citations.map(citation => (
                      <li key={citation.page_id}>
                        <button type="button" disabled={result.snapshot_id !== snapshotId}
                          onClick={() => onNavigate(citation.page_id)}><BookOpen size={14} aria-hidden="true" />
                          {pages.find(page => page.page_id === citation.page_id)?.title ?? citation.page_id}</button>
                        {((citation.claims?.length ?? 0) > 0 || (citation.evidence?.length ?? 0) > 0) && (
                          <details className="chat-knowledge-citation">
                            <summary>知识依据 · {citation.claims?.length ?? 0} 个观点 · {citation.evidence?.length ?? 0} 条证据</summary>
                            {citation.claims?.map(claim => (
                              <article className="chat-knowledge-claim" key={claim.claim_id}>
                                <strong>观点 · {claim.claim_id}</strong>
                                <p>{claim.statement}</p>
                                <small>
                                  {knowledgeStatusLabels[claim.status] ?? claim.status}
                                  {' · '}{claim.scope_type}: {claim.scope_id}
                                  {claim.evidence_integrity === 'incomplete' ? ' · 证据引用不完整' : ''}
                                </small>
                                {claim.evidence_refs.length > 0 && (
                                  <small>证据关系：{claim.evidence_refs.map(ref =>
                                    ref.evidence_id + '（' + ref.relation + '）').join('、')}</small>
                                )}
                              </article>
                            ))}
                            {citation.evidence?.map(evidence => (
                              <article className="chat-knowledge-evidence" key={evidence.evidence_id}>
                                <strong>证据 · {evidence.evidence_id}</strong>
                                {evidence.excerpt && <blockquote>{evidence.excerpt}</blockquote>}
                                <small>
                                  {evidence.source_name ?? evidence.source_id}
                                  {' · '}{evidence.evidence_type}
                                  {' · Revision '}{evidence.revision_id}
                                  {' · '}{knowledgeStatusLabels[evidence.status] ?? evidence.status}
                                  {evidence.source_access_status && (
                                    ' · Source ' + (knowledgeStatusLabels[evidence.source_access_status] ?? evidence.source_access_status)
                                  )}
                                  {' · '}{knowledgeStatusLabels[evidence.revision_status] ?? evidence.revision_status}
                                </small>
                              </article>
                            ))}
                          </details>
                        )}
                      </li>
                    ))}
                  </ul>}
                </> : <>
                  <small>{labels[turn.execution_status]}</small>
                  {turn.failure_message && <p role="alert">{turn.failure_message}</p>}
                  {turn.preview && <><div className="markdown-body chat-markdown"><SafeMarkdown markdown={turn.preview} /></div><small>生成中 · 尚未校验</small></>}
                </>}
              </div>
            </section>;
          })}
        </div>
        {outdated && <p>Wiki 快照已变化，历史回答仅供参考，请新建会话。</p>}
        {blocked && <p>上一轮未可靠完成或会话已达上限，请新建会话。</p>}
        <form className="chat-compose" onSubmit={event => { event.preventDefault(); void submit(); }}>
          {availability !== 'online' && <p className="chat-availability" role="status">
            {availability === 'offline' ? '对话服务离线。启动 TRAE Query Worker 后即可发送。'
              : availability === 'checking' ? '正在检查对话服务…' : '暂时无法确认对话服务状态，正在重试。'}
          </p>}
          <label className="visually-hidden" htmlFor="wiki-query-question">问题</label>
          <textarea ref={composer} id="wiki-query-question" value={question} maxLength={4000}
            onChange={event => setQuestion(event.target.value)} disabled={disabled}
            placeholder={current?.turns.length ? '继续追问…' : '例如：这个模块主要负责什么？'} rows={3} />
          <button className="chat-send" type="submit" disabled={!canSend}><ArrowUp size={16} aria-hidden="true" /> 发送</button>
          {current?.active && <button type="button" onClick={() => void cancel()}
            disabled={pending || last?.execution_status === 'cancel_requested'}>停止生成</button>}
        </form>
        {pollError && <p role="alert">{pollError}，正在重新连接…</p>}
        {error && <p role="alert">{error}</p>}
      </section>
    </div>
  );
}
