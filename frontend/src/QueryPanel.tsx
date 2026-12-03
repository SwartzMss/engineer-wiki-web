import { useEffect, useRef, useState } from 'react';
import { cancelQueryRun, createQueryRun, fetchQueryRun } from './api';
import type { QueryRun } from './api';

const terminal = new Set(['completed', 'failed', 'cancelled', 'interrupted']);
const labels: Record<QueryRun['execution_status'], string> = {
  queued: '排队中', starting: '准备工作区', running: '执行中', cancel_requested: '正在取消',
  completed: '已结束', failed: '执行失败', cancelled: '已取消', interrupted: '已中断',
};

export default function QueryPanel({ knowledgeBaseId, snapshotId, onNavigate }: {
  knowledgeBaseId: string;
  snapshotId: string;
  onNavigate: (pageId: string) => void;
}) {
  const [question, setQuestion] = useState('');
  const [run, setRun] = useState<QueryRun | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const retry = useRef<{ question: string; snapshotId: string; key: string } | null>(null);
  const active = run !== null && !terminal.has(run.execution_status);
  const runId = run?.run_id;
  useEffect(() => {
    if (!runId || !active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const next = await fetchQueryRun(runId, controller.signal);
        if (controller.signal.aborted) return;
        setRun(next);
        setError(null);
        if (!terminal.has(next.execution_status)) timer = setTimeout(poll, 1000);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : '状态读取失败');
        timer = setTimeout(poll, 3000);
      }
    };
    timer = setTimeout(poll, 500);
    return () => { controller.abort(); if (timer !== undefined) clearTimeout(timer); };
  }, [runId, active]);

  async function submit() {
    const value = question.trim();
    if (!value || pending || active) return;
    setPending(true);
    setError(null);
    try {
      if (retry.current?.question !== value || retry.current?.snapshotId !== snapshotId) retry.current = { question: value, snapshotId, key: crypto.randomUUID() };
      const next = await createQueryRun(knowledgeBaseId, value, retry.current.key, snapshotId);
      retry.current = null;
      setRun(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : '任务创建失败');
    } finally {
      setPending(false);
    }
  }

  async function cancel() {
    if (!runId || pending || !active) return;
    setPending(true);
    try {
      const next = await cancelQueryRun(runId);
      setRun(current => current && terminal.has(current.execution_status) ? current : next);
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消失败');
    } finally {
      setPending(false);
    }
  }

  const result = run?.query_result;
  return (
    <details className="reader-query-panel">
      <summary>AI 问答 · TRAE ACP</summary>
      <form onSubmit={event => { event.preventDefault(); void submit(); }}>
        <label htmlFor="wiki-query-question">问题</label>
        <textarea id="wiki-query-question" value={question} maxLength={4000}
          onChange={event => setQuestion(event.target.value)} disabled={pending || active}
          placeholder="例如：这个模块主要负责什么？" rows={3} />
        <button type="submit" disabled={!question.trim() || pending || active}>提交问题</button>
        {active && <button type="button" onClick={() => void cancel()} disabled={pending || run?.execution_status === 'cancel_requested'}>取消</button>}
      </form>
      {error && <p role="alert">{error}</p>}
      {run && <div aria-live="polite">
        <p>{labels[run.execution_status]}{run.outcome ? ' · ' + run.outcome : ''}</p>
        {run.execution_status === 'queued' && !run.runner_available && <p>尚未检测到 Query Worker，任务已保存，可取消。</p>}
        {(run.execution_status === 'failed' || run.execution_status === 'interrupted') && <p>请检查 Worker 或 TRAE ACP 的运行状态。任务不会自动重试。</p>}
      </div>}
      {result && <div>
        <div className="reader-query-answer">{result.answer}</div>
        <small>Wiki 快照: {result.snapshot_id.slice(0, 12)}{result.wiki_commit_sha ? ` · Commit: ${result.wiki_commit_sha.slice(0, 12)}` : ""}</small>
        {result.snapshot_id !== snapshotId && <p>答案属于另一快照，引用跳转已禁用。</p>}
        {result.citations.length > 0 && <ul className="reader-query-citations">
          {result.citations.map(citation => <li key={citation.page_id + ':' + citation.evidence_id}>
            <button type="button" disabled={result.snapshot_id !== snapshotId}
              onClick={() => onNavigate(citation.page_id)}>{citation.page_id}{citation.evidence_id ? ' / ' + citation.evidence_id : ''}</button>
          </li>)}
        </ul>}
      </div>}
    </details>
  );
}
