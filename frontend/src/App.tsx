import { useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  ArrowDownRight,
  ArrowUpRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  Code2,
  Database,
  FileCode2,
  FolderGit2,
  GitBranch,
  Layers3,
  RefreshCw,
  Server,
  Settings2,
  ShieldCheck,
  TerminalSquare,
  TriangleAlert,
} from 'lucide-react';
import { fetchKnowledgeBases } from './api';
import type { KnowledgeBase, KnowledgeBaseCatalog, ResourceCheck } from './types';
import ReaderView from './Reader';

function shortSha(value?: string | null): string {
  return value ? value.slice(0, 7) + '…' + value.slice(-5) : '尚未解析';
}

function StatusPill({ status }: { status: 'ready' | 'attention' | 'ok' | 'warning' | 'error' }) {
  const labels = {
    ready: '配置就绪',
    attention: '需要处理',
    ok: '正常',
    warning: '待初始化',
    error: '异常',
  };
  return <span className={'status-pill status-' + status}>{labels[status]}</span>;
}

function ResourceRow({ check }: { check: ResourceCheck }) {
  const Icon = check.resource.startsWith('Source')
    ? FolderGit2
    : check.resource === 'Wiki'
      ? BookOpen
      : check.resource === 'Skill'
        ? Code2
        : Database;
  return (
    <div className="resource-row">
      <div className={'resource-icon resource-' + check.status}><Icon size={16} /></div>
      <div className="resource-copy">
        <div className="resource-heading">
          <span className="resource-name">{check.resource}</span>
          <StatusPill status={check.status} />
        </div>
        <span className="resource-locator">{check.locator}</span>
        <p>{check.message}</p>
        {check.resolved_commit_sha && (
          <span className="commit-line"><GitBranch size={12} /> {shortSha(check.resolved_commit_sha)}</span>
        )}
      </div>
    </div>
  );
}

function KnowledgeBaseCard({
  knowledgeBase,
  selected,
  onSelect,
}: {
  knowledgeBase: KnowledgeBase;
  selected: boolean;
  onSelect: () => void;
}) {
  const { validation } = knowledgeBase;
  return (
    <button className={'kb-card ' + (selected ? 'kb-card-selected' : '')} onClick={onSelect} type="button">
      <div className="kb-card-top">
        <div className="kb-avatar"><Layers3 size={19} /></div>
        <StatusPill status={validation.status} />
      </div>
      <div className="kb-card-title">{knowledgeBase.display_name}</div>
      <div className="kb-card-id">{knowledgeBase.knowledge_base_id}</div>
      <div className="kb-card-meta">
        <span><FolderGit2 size={14} /> {knowledgeBase.path ? "Wiki 目录" : "Git 发布库"}</span>
        {knowledgeBase.wiki && <span><GitBranch size={14} /> {knowledgeBase.wiki.target_branch}</span>}
      </div>
      <div className="kb-card-footer">
        <span>
          {validation.error_count > 0 ? validation.error_count + ' 项异常' : validation.warning_count > 0 ? validation.warning_count + ' 项待处理' : '所有检查通过'}
        </span>
        <ChevronRight size={16} />
      </div>
    </button>
  );
}

function ConfigNotice({ catalog }: { catalog: KnowledgeBaseCatalog }) {
  const missing = catalog.config_status === 'missing';
  return (
    <section className={'notice ' + (missing ? 'notice-info' : 'notice-danger')}>
      <div className="notice-icon">{missing ? <Settings2 size={19} /> : <AlertCircle size={19} />}</div>
      <div className="notice-body">
        <strong>{missing ? '还没有配置 Knowledge Base' : '配置文件存在问题'}</strong>
        <p>{missing ? '创建配置文件并登记 Wiki 目录后，这里会自动显示知识库。' : '服务已正常启动，但当前配置无法加载。请根据下面的错误信息修复 YAML。'}</p>
        <code>{catalog.config_file}</code>
        {catalog.errors.map((error) => <div className="notice-error" key={error}>{error}</div>)}
      </div>
    </section>
  );
}

export default function App() {
  const [catalog, setCatalog] = useState<KnowledgeBaseCatalog | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [readerKnowledgeBase, setReaderKnowledgeBase] = useState<KnowledgeBase | null>(null);

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError(null);
    try {
      const next = await fetchKnowledgeBases(signal);
      setCatalog(next);
      setSelectedId((current) => current && next.knowledge_bases.some((kb) => kb.knowledge_base_id === current)
        ? current
        : next.knowledge_bases[0]?.knowledge_base_id ?? null);
      setLastUpdated(new Date());
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      setLoadError(error instanceof Error ? error.message : '无法连接后端服务');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, []);

  const selected = useMemo(
    () => catalog?.knowledge_bases.find((kb) => kb.knowledge_base_id === selectedId) ?? null,
    [catalog, selectedId],
  );

  const totals = useMemo(() => {
    const knowledgeBases = catalog?.knowledge_bases ?? [];
    return {
      count: knowledgeBases.length,
      ready: knowledgeBases.filter((kb) => kb.validation.status === 'ready').length,
      directories: knowledgeBases.filter((kb) => Boolean(kb.path)).length,
    };
  }, [catalog]);

  if (readerKnowledgeBase) {
    return (
      <ReaderView
        knowledgeBaseId={readerKnowledgeBase.knowledge_base_id}
        displayName={readerKnowledgeBase.display_name}
        onBack={() => setReaderKnowledgeBase(null)}
      />
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><Layers3 size={21} strokeWidth={2.1} /></div>
          <div><strong>Engineer Wiki</strong><span>ENGINEERING KNOWLEDGE</span></div>
        </div>
        <div className="sidebar-section-label">工作区</div>
        <div className="sidebar-nav-item sidebar-nav-active"><BookOpen size={17} /> 知识库总览</div>
        
        <div className="sidebar-nav-item sidebar-nav-muted"><TerminalSquare size={17} /> 工作流任务 <span>即将开放</span></div>
        <div className="sidebar-bottom">
          <div className="local-badge"><span className="local-dot" /> 本地工作区</div>
          <p>知识由 Engineer LLM Wiki 构建与治理，Web 负责统一浏览和管理。</p>
          <a href="https://github.com/SwartzMss/engineer-llm-wiki" target="_blank" rel="noreferrer">Engineer LLM Wiki <ArrowUpRight size={13} /></a>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb"><span>工作区</span><ChevronRight size={14} /><strong>知识库总览</strong></div>
          <div className="topbar-right">
            <span className="connection-state"><span className="connection-dot" /> 本地服务</span>
            <button className="icon-button" type="button" onClick={() => void load()} disabled={loading} aria-label="刷新配置" title="刷新配置">
              <RefreshCw size={16} className={loading ? 'spin' : ''} />
            </button>
          </div>
        </header>

        <div className="page-content">
          <section className="page-heading">
            <div>
              <div className="eyebrow"><span /> ENGINEERING KNOWLEDGE WORKSPACE</div>
              <h1>工程知识库</h1>
              <p>统一管理工程来源与 Wiki 知识空间，让知识可追溯、可验证、可持续维护。</p>
            </div>
            <div className="heading-art" aria-hidden="true">
              <div className="art-orbit orbit-one" /><div className="art-orbit orbit-two" />
              <div className="art-core"><Layers3 size={30} /></div>
              <div className="art-node node-one"><Code2 size={15} /></div>
              <div className="art-node node-two"><FileCode2 size={15} /></div>
              <div className="art-node node-three"><Database size={15} /></div>
            </div>
          </section>

          {loadError && (
            <section className="notice notice-danger">
              <div className="notice-icon"><AlertCircle size={19} /></div>
              <div className="notice-body"><strong>无法连接后端服务</strong><p>{loadError}</p><span>请确认 FastAPI 服务已启动，并检查前端代理配置。</span></div>
            </section>
          )}

          {catalog && catalog.config_status !== 'loaded' && <ConfigNotice catalog={catalog} />}

          <section className="stats-grid" aria-label="知识库统计">
            <div className="stat-card"><div className="stat-icon stat-icon-blue"><Layers3 size={18} /></div><div><span>知识库</span><strong>{totals.count}</strong></div><small>已登记</small></div>
            <div className="stat-card"><div className="stat-icon stat-icon-green"><ShieldCheck size={18} /></div><div><span>配置就绪</span><strong>{totals.ready}</strong></div><small>通过全部检查</small></div>
            <div className="stat-card"><div className="stat-icon stat-icon-violet"><FolderGit2 size={18} /></div><div><span>来源仓库</span><strong>{totals.sources}</strong></div><small>Git Source Binding</small></div>
            <div className="stat-card"><div className="stat-icon stat-icon-amber"><Server size={18} /></div><div><span>配置状态</span><strong className="stat-word">{catalog?.config_status === 'loaded' ? '已加载' : catalog?.config_status === 'invalid' ? '有错误' : '未配置'}</strong></div><small>{catalog?.config_file ?? '等待连接'}</small></div>
          </section>

          <div className="section-heading">
            <div><h2>我的知识库</h2><p>每个知识库对应一个 Wiki 目录。</p></div>
            <div className="section-meta"><span className="live-indicator" /> {loading ? '正在检查' : lastUpdated ? '更新于 ' + lastUpdated.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '等待数据'}</div>
          </div>

          {catalog?.knowledge_bases.length ? (
            <div className="workspace-grid">
              <div className="kb-list">
                {catalog.knowledge_bases.map((kb) => (
                  <KnowledgeBaseCard key={kb.knowledge_base_id} knowledgeBase={kb} selected={selectedId === kb.knowledge_base_id} onSelect={() => setSelectedId(kb.knowledge_base_id)} />
                ))}
              </div>
              <section className="detail-panel">
                {selected ? (
                  <>
                    <div className="detail-header">
                      <div><div className="detail-kicker">KNOWLEDGE BASE</div><h3>{selected.display_name}</h3><span>{selected.knowledge_base_id}</span></div>
                      <StatusPill status={selected.validation.status} />
                    </div>
                    <div className="detail-summary">
                      <div><span>Wiki 目录</span><strong>{selected.path ?? selected.wiki?.repository}</strong></div>
                      <div><span>读取模式</span><strong>{selected.path ? "普通目录" : "Git 发布库"}</strong></div>
                      {selected.wiki && <div><span>目标分支</span><strong><GitBranch size={13} /> {selected.wiki.target_branch}</strong></div>}
                      {selected.skill && <div><span>Skill 版本</span><strong className="mono">{shortSha(selected.skill.commit_sha)}</strong></div>}
                    </div>
                    <button
                      className="open-reader-button"
                      type="button"
                      onClick={() => setReaderKnowledgeBase(selected)}
                    >
                      <BookOpen size={15} /> 打开 Wiki Reader <ChevronRight size={15} />
                    </button>
                    <div className="checks-heading"><strong>资源检查</strong><span>{selected.validation.checks.length} 项</span></div>
                    <div className="resource-list">
                      {selected.validation.checks.map((check) => <ResourceRow key={check.resource + '-' + check.locator} check={check} />)}
                    </div>
                    <div className={'validation-summary ' + (selected.validation.error_count ? 'summary-error' : selected.validation.warning_count ? 'summary-warning' : 'summary-ok')}>
                      {selected.validation.error_count ? <TriangleAlert size={17} /> : selected.validation.warning_count ? <CircleHelp size={17} /> : <CheckCircle2 size={17} />}
                      <span>{selected.validation.error_count ? selected.validation.error_count + ' 项检查失败，请修复后刷新。' : selected.validation.warning_count ? selected.validation.warning_count + ' 项警告，知识库尚未完全就绪。' : '全部配置检查已通过。'}</span>
                    </div>
                  </>
                ) : null}
              </section>
            </div>
          ) : !loadError && catalog?.config_status === 'loaded' ? (
            <section className="empty-state">
              <div className="empty-icon"><BookOpen size={25} /></div>
              <h3>还没有登记知识库</h3>
              <p>在配置文件中添加第一个 Knowledge Base。只需指定一个可读的 Wiki 目录。</p>
              <code>{catalog.config_file}</code>
            </section>
          ) : !loadError && catalog?.config_status === 'missing' ? (
            <section className="empty-state compact-empty">
              <div className="empty-icon"><Settings2 size={24} /></div>
              <h3>等待接入第一个知识库</h3>
              <p>先创建配置文件，再点击右上角刷新即可重新加载。</p>
              <div className="empty-steps"><span><Check size={13} /> 准备 Wiki 目录</span><ArrowDownRight size={14} /><span><Check size={13} /> 填写 YAML 配置</span><ArrowDownRight size={14} /><span><Check size={13} /> 校验并接入</span></div>
            </section>
          ) : null}

          <footer className="page-footer">
            <span>ENGINEER WIKI WEB <span className="footer-separator">/</span> LOCAL FIRST</span>
            <span>知识内容与治理规则由 Engineer LLM Wiki 提供</span>
          </footer>
        </div>
      </main>
    </div>
  );
}
