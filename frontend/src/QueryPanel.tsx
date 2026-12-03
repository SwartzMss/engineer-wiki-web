import { useEffect, useRef, useState } from 'react';
import { cancelQueryRun, createChat, createQueryRun, fetchChat, fetchChats } from './api';
import type { ChatSession, ChatSummary, QueryRun } from './api';

const labels: Record<QueryRun['execution_status'], string> = {
  queued: '排队中', starting: '准备知识目录', running: '回答中', cancel_requested: '正在取消',
  completed: '已结束', failed: '执行失败', cancelled: '已取消', interrupted: '已中断',
};

export default function QueryPanel({ knowledgeBaseId, snapshotId, onNavigate }: {
  knowledgeBaseId: string;
  snapshotId: string;
  onNavigate: (pageId: string) => void;
}) {
  const [question, setQuestion] = useState('');
  const [sessions, setSessions] = useState<ChatSummary[]>([]);
  const [chat, setChat] = useState<ChatSession | null>(null);
  const [selected, setSelected] = useState('');
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const retry = useRef<{ question: string; chatId: string; key: string } | null>(null);
  const current = chat?.chat_id === selected ? chat : null;
  const active = current?.active ?? false;
  const last = current?.turns.at(-1);
  const outdated = !!current && current.snapshot_id !== snapshotId;
  const blocked = !!current && !current.active && !current.can_continue;
  const disabled = pending || loading || active || outdated || blocked || (!!selected && !current);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    fetchChats(knowledgeBaseId, controller.signal).then(items => {
      if (controller.signal.aborted) return;
      setSessions(items);
      setSelected(items[0]?.chat_id ?? '');
      setLoading(false);
    }).catch(err => {
      if (controller.signal.aborted) return;
      setError(err instanceof Error ? err.message : '无法读取历史会话');
      setLoading(false);
    });
    return () => controller.abort();
  }, [knowledgeBaseId]);

  // Poll the persisted turn state and provisional answer, not the agent process.
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      try {
        const next = await fetchChat(selected, controller.signal);
        if (controller.signal.aborted) return;
        setChat(old => old?.chat_id === next.chat_id && old.turns.length > next.turns.length ? old : next);
        setLoading(false);
        timer = setTimeout(poll, next.active ? 600 : 2500);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : '会话读取失败');
        setLoading(false);
        timer = setTimeout(poll, 3000);
      }
    }
    void poll();
    return () => { controller.abort(); if (timer !== undefined) clearTimeout(timer); };
  }, [selected]);

  function select(id: string) {
    setSelected(id);
    setChat(null);
    setQuestion('');
    setError(null);
    setLoading(!!id);
    retry.current = null;
  }

  async function submit() {
    const value = question.trim();
    if (!value || disabled) return;
    setPending(true);
    setError(null);
    try {
      let id = selected;
      if (!id) {
        const created = await createChat(knowledgeBaseId, snapshotId);
        id = created.chat_id;
        setSessions(old => [{ chat_id: id, knowledge_base_id: knowledgeBaseId, snapshot_id: snapshotId,
          created_at: created.created_at, title: value }, ...old]);
        setChat(created);
        setSelected(id);
      }
      if (retry.current?.question !== value || retry.current?.chatId !== id) {
        retry.current = { question: value, chatId: id, key: crypto.randomUUID() };
      }
      await createQueryRun(knowledgeBaseId, value, retry.current.key, snapshotId, id);
      retry.current = null;
      setQuestion('');
      const next = await fetchChat(id);
      setChat(next);
      setSessions(old => old.map(item => item.chat_id === id && !item.title ? { ...item, title: value } : item));
    } catch (err) {
      setError(err instanceof Error ? err.message : '问题提交失败');
    } finally {
      setPending(false);
    }
  }

  async function cancel() {
    if (!last || !current?.active || pending) return;
    setPending(true);
    setError(null);
    try {
      await cancelQueryRun(last.run_id);
      setChat(await fetchChat(current.chat_id));
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消失败');
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="reader-query-panel" open>
      <summary>AI 对话 · TRAE ACP</summary>
      <div className="chat-session-controls">
        <select aria-label="历史会话" value={selected} disabled={pending || loading} onChange={e => select(e.target.value)}>
          <option value="">新会话</option>
          {sessions.map(item => <option key={item.chat_id} value={item.chat_id}>{item.title?.slice(0, 45) || '空会话'} · {item.created_at.slice(0, 10)}</option>)}
        </select>
        <button type="button" disabled={pending || loading} onClick={() => select('')}>新建会话</button>
      </div>
      {current && <div className="chat-transcript" aria-live="polite">
        {current.turns.map(turn => {
          const result = turn.query_result;
          return <section className="chat-turn" key={turn.run_id}>
            <div className="chat-user-message">{turn.request.input.question}</div>
            <div className="chat-agent-message">
              {result ? <>
                <div className="reader-query-answer">{result.answer}</div>
                {result.citations.length > 0 && <ul className="reader-query-citations">
                  {result.citations.map(citation => <li key={citation.page_id + ':' + citation.evidence_id}>
                    <button type="button" disabled={result.snapshot_id !== snapshotId}
                      onClick={() => onNavigate(citation.page_id)}>{citation.page_id}{citation.evidence_id ? ' / ' + citation.evidence_id : ''}</button>
                  </li>)}
                </ul>}
              </> : <>
                <small>{labels[turn.execution_status]}</small>
                {turn.preview && <><div className="reader-query-answer">{turn.preview}</div><small>生成中 · 尚未校验</small></>}
                {turn.execution_status === 'queued' && !current.runner_available && <p>尚未检测到 Query Worker。</p>}
              </>}
            </div>
          </section>;
        })}
      </div>}
      {outdated && <p>Wiki 快照已变化，历史回答仅供参考，请新建会话。</p>}
      {blocked && <p>上一轮未可靠完成或会话已达上限，请新建会话。</p>}
      <form onSubmit={event => { event.preventDefault(); void submit(); }}>
        <label htmlFor="wiki-query-question">问题</label>
        <textarea id="wiki-query-question" value={question} maxLength={4000}
          onChange={event => setQuestion(event.target.value)} disabled={disabled}
          placeholder={current?.turns.length ? '继续追问…' : '例如：这个模块主要负责什么？'} rows={3} />
        <button type="submit" disabled={!question.trim() || disabled}>发送</button>
        {current?.active && <button type="button" onClick={() => void cancel()}
          disabled={pending || last?.execution_status === 'cancel_requested'}>停止生成</button>}
      </form>
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
