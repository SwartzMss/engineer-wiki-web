import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import {
  Check,
  Copy,
  FileCode2,
  LoaderCircle,
  Play,
  RefreshCw,
  ShieldCheck,
  Square,
} from 'lucide-react';
import {
  cancelDeepQueryRun,
  createDeepQueryRun,
  fetchDeepQueryEvents,
  fetchDeepQueryEvidencePreview,
  fetchDeepQueryRun,
  fetchDeepQueryStatus,
} from './api';
import type {
  DeepQueryCitation,
  DeepQueryEvent,
  DeepQueryEvidencePreview,
  DeepQueryRun,
  DeepQueryStatus,
  QueryOutcome,
} from './api';
import { SafeMarkdown } from './SafeMarkdown';

const terminalStatuses = new Set<DeepQueryRun['execution_status']>([
  'completed', 'failed', 'cancelled', 'interrupted',
]);

const statusLabels: Record<DeepQueryRun['execution_status'], string> = {
  queued: '等待 Worker 接管',
  starting: '准备调查视图',
  running: '正在调查 Raw Source',
  cancel_requested: '正在取消',
  completed: '调查完成',
  failed: '调查失败',
  cancelled: '已取消',
  interrupted: '执行中断',
};

const outcomeLabels: Record<QueryOutcome, string> = {
  PASS: '证据充分',
  PARTIAL: '部分结论',
  BLOCKED: '调查受阻',
  FAIL: '调查失败',
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

function citationLocator(citation: DeepQueryCitation): string {
  const range = citation.line_start === null
    ? ''
    : '#L' + citation.line_start + '-L' + citation.line_end;
  return citation.source_id + '@' + citation.revision + ':' + citation.path + range;
}

function EvidenceItem({ citation, index, runId }: {
  citation: DeepQueryCitation;
  index: number;
  runId: string;
}) {
  const [copied, setCopied] = useState(false);
  const [preview, setPreview] = useState<DeepQueryEvidencePreview | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  async function togglePreview() {
    if (previewOpen) {
      setPreviewOpen(false);
      return;
    }
    if (preview) {
      setPreviewOpen(true);
      return;
    }
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const next = await fetchDeepQueryEvidencePreview(runId, citation.evidence_id);
      setPreview(next);
      setPreviewOpen(true);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : '无法加载源码上下文');
    } finally {
      setPreviewLoading(false);
    }
  }

  async function copyLocator() {
    try {
      await navigator.clipboard.writeText(citationLocator(citation));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  return (
    <li className="deepquery-evidence-item">
      <div className="deepquery-evidence-topline">
        <span className="deepquery-evidence-number">证据 {index + 1}</span>
        <span className="deepquery-verified"><ShieldCheck size={13} aria-hidden="true" /> 服务端已验证</span>
        <button type="button" className="deepquery-copy" onClick={() => void copyLocator()}
          aria-label="复制证据定位" title="复制证据定位">
          {copied ? <Check size={14} /> : <Copy size={14} />}
          {copied ? '已复制' : '复制定位'}
        </button>
      </div>
      <code className="deepquery-evidence-path">{citation.path}</code>
      <div className="deepquery-evidence-meta">
        <span>Source：{citation.source_id}</span>
        <span>Revision：{citation.revision}</span>
        <span>{citation.line_start === null ? '文件级引用' : '行 ' + citation.line_start + '–' + citation.line_end}</span>
        <span>共 {citation.line_count} 行</span>
      </div>
      <button type="button" className="deepquery-preview-toggle"
        onClick={() => void togglePreview()} disabled={previewLoading}
        aria-expanded={previewOpen}>
        {previewLoading ? <LoaderCircle size={14} className="spin" /> : <FileCode2 size={14} />}
        {previewLoading ? '正在读取' : previewOpen ? '收起源码上下文' : '查看源码上下文'}
      </button>
      {previewError && <p className="deepquery-error" role="alert">{previewError}</p>}
      {previewOpen && preview && <section className="deepquery-source-preview"
        aria-label="已验证的源码上下文">
        <header>
          <span><ShieldCheck size={13} /> Revision 固定 · SHA-256 已验证</span>
          <code>{preview.path}</code>
        </header>
        <pre>{preview.preview_lines.map((line, lineIndex) => {
          const lineNumber = preview.preview_start + lineIndex;
          const cited = citation.line_start !== null && citation.line_end !== null
            && lineNumber >= citation.line_start && lineNumber <= citation.line_end;
          return <span className={cited ? 'deepquery-source-line is-cited' : 'deepquery-source-line'}
            key={lineNumber}>
            <span className="deepquery-source-line-number">{lineNumber}</span>
            <span className="deepquery-source-line-content">{line || ' '}</span>
          </span>;
        })}</pre>
        {preview.preview_truncated && <p>部分超长行或上下文已截断；证据定位及文件摘要仍以服务端校验结果为准。</p>}
      </section>}
      <details className="deepquery-evidence-integrity">
        <summary>证据完整性信息</summary>
        <dl>
          <dt>Evidence ID</dt><dd><code>{citation.evidence_id}</code></dd>
          <dt>文件 SHA-256</dt><dd><code>{citation.file_sha256}</code></dd>
        </dl>
      </details>
    </li>
  );
}

export default function DeepQueryPanel({
  knowledgeBaseId,
  snapshotId,
}: {
  knowledgeBaseId: string;
  snapshotId: string;
}) {
  const [status, setStatus] = useState<DeepQueryStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [followupQuestion, setFollowupQuestion] = useState('');
  const [history, setHistory] = useState<DeepQueryRun[]>([]);
  const [run, setRun] = useState<DeepQueryRun | null>(null);
  const [events, setEvents] = useState<DeepQueryEvent[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);

  async function refreshStatus(signal?: AbortSignal) {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const next = await fetchDeepQueryStatus(knowledgeBaseId, signal);
      if (!signal?.aborted) setStatus(next);
    } catch (err) {
      if (!signal?.aborted) {
        setStatusError(err instanceof Error ? err.message : '无法检查 DeepQuery 配置');
      }
    } finally {
      if (!signal?.aborted) setStatusLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    setRun(null);
    setHistory([]);
    setEvents([]);
    setQuestion('');
    setFollowupQuestion('');
    void refreshStatus(controller.signal);
    return () => controller.abort();
  }, [knowledgeBaseId]);

  useEffect(() => {
    if (!run || terminalStatuses.has(run.execution_status)) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      void fetchDeepQueryRun(run.run_id, controller.signal)
        .then(next => {
          if (!controller.signal.aborted) {
            setRun(next);
            setPollError(null);
          }
        })
        .catch(err => {
          if (!controller.signal.aborted) {
            setPollError(err instanceof Error ? err.message : '暂时无法获取调查进度');
          }
        });
      void fetchDeepQueryEvents(run.run_id, controller.signal)
        .then(next => {
          if (!controller.signal.aborted) setEvents(next);
        })
        .catch(err => {
          if (!controller.signal.aborted) {
            setPollError(err instanceof Error ? err.message : '暂时无法获取调查事件');
          }
        });
    }, 1200);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [run?.run_id, run?.execution_status]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || !status?.ready || submitting || (run && !terminalStatuses.has(run.execution_status))) return;
    setSubmitting(true);
    setError(null);
    setPollError(null);
    setRun(null);
    setHistory([]);
    setEvents([]);
    try {
      const created = await createDeepQueryRun(
        knowledgeBaseId,
        trimmed,
        'deepquery-' + crypto.randomUUID(),
        snapshotId,
      );
      setRun(created);
      setQuestion('');
      void fetchDeepQueryEvents(created.run_id).then(setEvents).catch(() => undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法创建 DeepQuery 调查');
    } finally {
      setSubmitting(false);
    }
  }

  async function submitFollowup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = followupQuestion.trim();
    if (!trimmed || !run?.query_result || run.execution_status !== 'completed'
        || submitting || !status?.ready) return;
    const parent = run;
    setSubmitting(true);
    setError(null);
    setPollError(null);
    try {
      const created = await createDeepQueryRun(
        knowledgeBaseId,
        trimmed,
        'deepquery-' + crypto.randomUUID(),
        snapshotId,
        parent.run_id,
      );
      setHistory(items => [...items, parent]);
      setRun(created);
      setFollowupQuestion('');
      setEvents([]);
      void fetchDeepQueryEvents(created.run_id).then(setEvents).catch(() => undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法继续 DeepQuery 调查');
    } finally {
      setSubmitting(false);
    }
  }

  async function cancel() {
    if (!run || cancelling || terminalStatuses.has(run.execution_status)) return;
    setCancelling(true);
    setError(null);
    try {
      setRun(await cancelDeepQueryRun(run.run_id));
      setEvents(await fetchDeepQueryEvents(run.run_id));
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消调查失败');
    } finally {
      setCancelling(false);
    }
  }

  const active = !!run && !terminalStatuses.has(run.execution_status);
  const result = run?.query_result;
  const sources = status?.raw_sources ?? [];
  const failureEvent = [...events].reverse().find(event => event.level === 'error');

  return (
    <section className="deepquery-panel" aria-labelledby="deepquery-heading">
      <header className="workspace-panel-heading deepquery-heading">
        <div>
          <h1 id="deepquery-heading">DeepQuery 深度调查</h1>
          <p>先利用 Wiki 建立上下文，再针对已授权的 Raw Source 查证实现细节。不会修改原始代码或 Wiki。</p>
        </div>
        <button type="button" className="deepquery-refresh" onClick={() => void refreshStatus()}
          disabled={statusLoading} title="重新检查 Skill 和 Raw Source 配置">
          <RefreshCw size={15} className={statusLoading ? 'spin' : ''} aria-hidden="true" />
          重新检查
        </button>
      </header>

      <section className="deepquery-readiness" aria-label="DeepQuery 就绪状态">
        <div className="deepquery-readiness-heading">
          <strong>执行前检查</strong>
          {statusLoading ? <span><LoaderCircle size={14} className="spin" /> 检查中</span>
            : status?.ready ? <span className="deepquery-ready"><Check size={14} /> 可以调查</span>
              : <span className="deepquery-not-ready">尚未就绪</span>}
        </div>
        {statusError && <p className="deepquery-error" role="alert">{statusError}</p>}
        {status && <>
          <p className="deepquery-readiness-message">{status.message}</p>
          <div className="deepquery-source-list">
            {status.skill && <div className="deepquery-source-row">
              <span className="deepquery-source-kind">Skill</span>
              <strong>wiki-deepquery</strong>
              <span data-state={status.skill.status}>{status.skill.status === 'available' ? '已发现' : status.skill.message}</span>
            </div>}
            {sources.map(source => <div className="deepquery-source-row" key={source.id}>
              <span className="deepquery-source-kind">Raw</span>
              <strong>{source.id}</strong>
              <span>{source.adapter === 'git' ? 'Git' : 'Filesystem'}</span>
              <span data-state={source.status}>{source.status === 'available' ? '可读取' : source.message}</span>
              {source.ref && <code>{source.ref}</code>}
            </div>)}
            {sources.length === 0 && <p className="deepquery-empty-sources">尚未配置 Raw Source。请在知识库 config.yaml 中明确授权来源。</p>}
          </div>
          <p className="deepquery-readiness-note">{status.note}</p>
        </>}
      </section>

      <form className="deepquery-compose" onSubmit={event => void submit(event)}>
        <label htmlFor="deepquery-question">调查问题</label>
        <textarea id="deepquery-question" value={question} maxLength={4000} rows={4}
          onChange={event => setQuestion(event.target.value)} disabled={active || submitting}
          placeholder="例如：这个模块的启动流程是什么？关键状态由哪些函数修改？请结合源码和测试给出证据。" />
        <div className="deepquery-compose-footer">
          <span>本次调查固定当前 Wiki 快照，并在执行时固定 Raw Source Revision。</span>
          <button type="submit" className="deepquery-submit"
            disabled={!status?.ready || statusLoading || submitting || active || !question.trim()}>
            {submitting ? <LoaderCircle size={15} className="spin" /> : <Play size={15} />}
            开始深度调查
          </button>
        </div>
      </form>

      {error && <p className="deepquery-error" role="alert">{error}</p>}
      {run && <section className="deepquery-run" aria-live="polite">
        <header className="deepquery-run-header">
          <div>
            <strong>调查任务</strong>
            <span>{statusLabels[run.execution_status]}</span>
          </div>
          {active && <button type="button" className="deepquery-cancel" onClick={() => void cancel()}
            disabled={cancelling || run.execution_status === 'cancel_requested'}>
            <Square size={13} /> {cancelling ? '正在取消' : '取消调查'}
          </button>}
          {!active && <button type="button" className="deepquery-new" onClick={() => { setRun(null); setEvents([]); }}>
            新建调查
          </button>}
        </header>
        <p className="deepquery-run-question">{run.request.input.question}</p>
        {active && <div className="deepquery-progress" role="status">
          <LoaderCircle size={16} className="spin" />
          <span>{run.stage || statusLabels[run.execution_status]}</span>
          {run.runner_available === false && <small>Worker 暂未连接，任务已排队等待接管。</small>}
        </div>}
        {pollError && <p className="deepquery-error" role="alert">{pollError}</p>}
        {run.execution_status === 'failed' && <p className="deepquery-error">{failureEvent?.message ?? '调查未能完成。请检查 Worker 日志后重试。'}</p>}
        {run.execution_status === 'interrupted' && <p className="deepquery-warning">Worker 中断，本次结果未发布。</p>}
        {events.length > 0 && <details className="deepquery-timeline">
          <summary>执行轨迹 · {events.length} 个事件</summary>
          <ol>{events.slice(-8).reverse().map(event => <li key={event.event_id}>
            <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleTimeString()}</time>
            <span>{event.message}</span>
          </li>)}</ol>
        </details>}
        {history.length > 0 && <section className="deepquery-history" aria-label="此前调查轮次">
          <h2>此前调查 · {history.length} 轮</h2>
          {history.map((item, index) => <details key={item.run_id}>
            <summary>第 {index + 1} 轮 · {item.request.input.question}</summary>
            {item.query_result && <>
              <div className="deepquery-history-meta">
                <span>{outcomeLabels[item.query_result.outcome]}</span>
                <span>{item.query_result.citations.length} 条已验证证据</span>
                <code>{item.run_id}</code>
              </div>
              <article className="deepquery-answer markdown-body">
                <SafeMarkdown markdown={item.query_result.answer} />
              </article>
            </>}
          </details>)}
        </section>}
        {result && <>
          {result.parent_run_id && <p className="deepquery-followup-context">
            <Check size={14} /> 本轮基于上一轮调查继续，Wiki Snapshot 保持不变；Raw Source 在本轮重新固定并验证。
          </p>}
          <div className="deepquery-result-status" data-outcome={result.outcome}>
            <strong>{outcomeLabels[result.outcome]}</strong>
            <span>{result.outcome === 'PASS' ? '所有展示的证据均已通过服务端定位校验。'
              : '部分资料可能不足；请结合证据范围判断结论。'}</span>
          </div>
          <article className="deepquery-answer markdown-body">
            <SafeMarkdown markdown={result.answer} />
          </article>
          <section className="deepquery-evidence" aria-labelledby="deepquery-evidence-heading">
            <header>
              <div>
                <h2 id="deepquery-evidence-heading">Raw Source 证据</h2>
                <p>{result.citations.length} 条引用 · Evidence Contract v{result.evidence_contract_version}</p>
              </div>
            </header>
            {result.citations.length > 0 ? (
              <ol>{result.citations.map((citation, index) =>
                <EvidenceItem key={citation.evidence_id} citation={citation} index={index} runId={run.run_id} />,
              )}</ol>
            ) : <p className="deepquery-empty-sources">本次调查没有可验证的 Raw Source 引用。</p>}
          </section>
          {run.execution_status === 'completed' && <form className="deepquery-followup-compose"
            onSubmit={event => void submitFollowup(event)}>
            <label htmlFor="deepquery-followup-question">继续追问</label>
            <textarea id="deepquery-followup-question" value={followupQuestion}
              maxLength={4000} rows={3} onChange={event => setFollowupQuestion(event.target.value)}
              disabled={submitting || !status?.ready}
              placeholder="例如：刚才提到的初始化函数，调用它的上层入口在哪里？继续沿用本轮调查上下文。" />
            <div className="deepquery-compose-footer">
              <span>沿用本轮 Wiki Snapshot 和调查结论；每轮重新固定 Raw Revision，历史证据保留在上轮记录。</span>
              <button type="submit" className="deepquery-submit"
                disabled={!status?.ready || submitting || !followupQuestion.trim()}>
                {submitting ? <LoaderCircle size={15} className="spin" /> : <Play size={15} />}
                继续调查
              </button>
            </div>
          </form>}
          <details className="deepquery-snapshot-meta">
            <summary>本次调查使用的固定快照</summary>
            <dl>
              <dt>Wiki Snapshot</dt><dd><code>{result.wiki_snapshot_id}</code></dd>
              <dt>Raw Snapshot</dt><dd><code>{result.raw_snapshot_id}</code></dd>
              <dt>来源</dt><dd>{result.raw_sources.map(source =>
                source.source_id + ' · ' + source.revision + ' · ' + source.file_count
                  + ' 个文件 · ' + formatBytes(source.total_bytes),
              ).join('；')}</dd>
            </dl>
          </details>
        </>}
      </section>}
    </section>
  );
}
