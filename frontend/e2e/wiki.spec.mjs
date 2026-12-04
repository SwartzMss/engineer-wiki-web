import { test, expect } from '@playwright/test';

const kb = 'demo';
const original = 'a'.repeat(64);
const summary = (id, title, path) => ({
  page_id: id, title, path, page_type: 'document', content_status: 'accepted',
  change_id: '', source_count: 0,
});
const overview = summary('overview', '演示总览', 'index.md');
const core = { ...summary('core', '核心模块', 'modules/core.md'), page_type: 'module' };
const pages = [overview, core];

async function fixture(page) {
  const state = { snapshot: original, chats: [], runs: [], reads: [], online: true };
  const session = (chat, after = 0) => {
    const turns = state.runs.filter(run => run.request.input.chat_id === chat.chat_id);
    const last = turns.at(-1);
    const active = !!last && ['queued', 'running', 'cancel_requested'].includes(last.execution_status);
    return { ...chat, active, can_continue: !last || last.execution_status === 'completed',
      runner_available: true, after_turn: after, turn_count: turns.length, turns: turns.slice(after) };
  };
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();
    const send = json => route.fulfill({ json });
    const base = '/api/v1/knowledge-bases/demo';
    if (path === '/api/v1/knowledge-bases') return send({
      config_status: 'loaded', config_file: 'config.yaml', errors: [],
      knowledge_bases: [{ knowledge_base_id: kb, display_name: '演示知识库', path: 'examples/wiki',
        validation: { status: 'ready', checks: [], error_count: 0, warning_count: 0 } }],
    });
    if (path === base + '/snapshot') return send({
      knowledge_base_id: kb, display_name: '演示知识库', snapshot_id: state.snapshot,
      page_count: 2, hidden_page_count: 0, warning_count: 0, pages, warnings: [],
    });
    if (path.startsWith(base + '/pages/')) {
      const item = pages.find(p => path.endsWith('/' + p.page_id));
      return send({ ...item, knowledge_base_id: kb, snapshot_id: state.snapshot, source_revisions: [],
        markdown: item === overview ? '这里是演示入口。[阅读核心模块](modules/core.md)' : '启动流程：初始化后开始处理任务。' });
    }
    if (path === base + '/search') return send({
      knowledge_base_id: kb, snapshot_id: state.snapshot, query: url.searchParams.get('q'),
      total: 1, limit: 20, offset: 0, results: [{
        ...core,
        snippet: '启动流程由初始化阶段驱动',
        matched_fields: ['claim', 'evidence'],
        source_ids: ['source-core'],
        knowledge_matches: {
          claims: [{
            claim_id: 'claim.core.startup',
            statement: '启动流程由初始化阶段驱动',
            status: 'verified',
            evidence_integrity: 'complete',
            matched_fields: ['statement'],
            matched_text: '启动流程由初始化阶段驱动',
          }],
          evidence: [{
            evidence_id: 'ev.core.startup',
            source_id: 'source-core',
            source_name: 'Core Source',
            evidence_type: 'implementation',
            status: 'valid',
            revision_status: 'selected',
            matched_fields: ['excerpt'],
            matched_text: 'startup.initialize()',
          }],
        },
      }],
    });
    if (path === base + '/graph') return send({
      knowledge_base_id: kb, snapshot_id: state.snapshot, nodes: pages,
      edges: [{ source_page_id: 'overview', target_page_id: 'core', link_text: '核心模块', target_path: 'modules/core.md', anchor: null }],
      warnings: [], truncated: false,
      knowledge_graph: {
        status: 'complete',
        summary: {
          source_count: 1, claim_count: 1, evidence_count: 1, mapped_page_count: 1,
          warning_count: 0, visible_page_count: 1, visible_claim_count: 1,
          visible_evidence_count: 1, visible_revision_count: 1, visible_source_count: 1,
          relation_count: 6,
        },
        nodes: [
          {
            id: 'claim:claim.core.startup', node_type: 'claim',
            label: '启动流程由初始化阶段驱动', subtitle: 'claim.core.startup',
            status: 'verified', claim_id: 'claim.core.startup',
            statement: '启动流程由初始化阶段驱动', scope_type: 'process', scope_id: 'startup',
            evidence_integrity: 'complete', reasoning: '初始化完成后再进入服务启动。',
          },
          {
            id: 'evidence:ev.core.startup', node_type: 'evidence',
            label: 'startup.initialize()', subtitle: 'implementation · ev.core.startup',
            status: 'valid', evidence_id: 'ev.core.startup',
            evidence_type: 'implementation', source_id: 'source-core', source_name: 'Core Source',
            revision_id: 'abc123', revision_status: 'selected',
            excerpt: 'startup.initialize() precedes service.start().',
          },
          {
            id: 'revision:source-core:abc123', node_type: 'revision',
            label: 'abc123', subtitle: 'source-core · selected',
            status: 'selected', source_id: 'source-core', revision_id: 'abc123',
            revision_status: 'selected',
          },
          {
            id: 'source:source-core', node_type: 'source',
            label: 'Core Source', subtitle: 'source-core',
            status: 'accessible', source_id: 'source-core', adapter: 'git',
            access_status: 'accessible',
          },
        ],
        edges: [
          { id: '1', source_id: 'page:core', target_id: 'claim:claim.core.startup', relation_type: 'has_claim', label: '包含观点' },
          { id: '2', source_id: 'page:core', target_id: 'evidence:ev.core.startup', relation_type: 'has_evidence', label: '关联证据' },
          { id: '3', source_id: 'claim:claim.core.startup', target_id: 'evidence:ev.core.startup', relation_type: 'supports', label: '支持' },
          { id: '4', source_id: 'evidence:ev.core.startup', target_id: 'revision:source-core:abc123', relation_type: 'from_revision', label: '来自版本' },
          { id: '5', source_id: 'page:core', target_id: 'revision:source-core:abc123', relation_type: 'references_revision', label: '引用版本' },
          { id: '6', source_id: 'revision:source-core:abc123', target_id: 'source:source-core', relation_type: 'belongs_to_source', label: '属于来源' },
          { id: '7', source_id: 'page:core', target_id: 'source:source-core', relation_type: 'references_source', label: '引用来源' },
        ],
        warnings: [], truncated: false,
      },
    });
    if (path === base + '/chat-status') return send({ runner_available: state.online });
    if (path === base + '/chats') {
      if (method === 'GET') return send({ chats: state.chats });
      const chat = { chat_id: 'chat-' + (state.chats.length + 1), knowledge_base_id: kb,
        snapshot_id: route.request().postDataJSON().snapshot_id, created_at: '2026-01-01T00:00:00Z', title: '' };
      state.chats.unshift(chat);
      return send(session(chat));
    }
    if (path.startsWith('/api/v1/chats/')) {
      const chat = state.chats.find(item => path.endsWith('/' + item.chat_id));
      const after = Number(url.searchParams.get('after_turn') || 0);
      state.reads.push(after);
      return send(session(chat, after));
    }
    if (path === '/api/v1/runs' && method === 'POST') {
      const request = route.request().postDataJSON();
      const chat = state.chats.find(item => item.chat_id === request.input.chat_id);
      const previous = state.runs.filter(run => run.request.input.chat_id === chat.chat_id);
      const run = { run_id: 'run-' + (state.runs.length + 1), request, turn: previous.length + 1,
        preview: '', failure_message: null, execution_status: 'queued', stage: 'queued',
        runner_available: true, outcome: null, query_result: null };
      state.runs.push(run);
      if (!chat.title) chat.title = request.input.question;
      return send(run);
    }
    if (path.endsWith('/cancel')) {
      const id = path.split('/').at(-2);
      const run = state.runs.find(item => item.run_id === id);
      Object.assign(run, { execution_status: 'cancelled', stage: 'cancelled', preview: '' });
      return send(run);
    }
    return route.fulfill({ status: 404, json: { detail: 'unexpected API: ' + path } });
  });
  return state;
}

async function openWorkspace(page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: '打开页面：演示总览' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '对话', exact: true })).toBeHidden();
}

test('Workspace opens on the graph, with articles available from nodes and search', async ({ page }) => {
  await fixture(page);
  await openWorkspace(page);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.reader-graph-node--page')).toHaveCount(2);
  await expect(page.getByText('2 个页面', { exact: false })).toBeVisible();
  const claimNode = page.locator('.reader-graph-node--claim');
  await expect(claimNode).toHaveCount(1);
  await claimNode.click();
  await expect(page.locator('.reader-graph-selection')).toContainText('claim.core.startup');
  await expect(page.locator('.reader-graph-selection')).toContainText('启动流程由初始化阶段驱动');
  const evidenceNode = page.locator('.reader-graph-node--evidence');
  await evidenceNode.click();
  await expect(page.locator('.reader-graph-selection')).toContainText('startup.initialize() precedes service.start().');
  const graphTypeFilter = page.getByLabel('图谱页面类型筛选');
  await graphTypeFilter.selectOption('module');
  await expect(page.locator('.reader-graph-node--page')).toHaveCount(1);
  await expect(page.getByText('1 个页面', { exact: false })).toBeVisible();
  await graphTypeFilter.selectOption('');
  await expect(page.locator('.reader-graph-node--page')).toHaveCount(2);
  await page.getByRole('button', { name: '打开页面：演示总览' }).click();
  await page.getByRole('link', { name: '阅读核心模块' }).click();
  await expect(page.locator('.reader-article h1')).toHaveText('核心模块');
  await expect(page.locator('.reader-graph-node--page.is-selected')).toHaveCount(1);
  await expect(page.locator('.reader-graph-node--claim.is-neighbor')).toHaveCount(1);
  await page.reload();
  await expect(page.getByRole('dialog').locator('h1')).toHaveText('核心模块');
  await page.getByRole('button', { name: '关闭正文' }).click();
  await expect(page.locator('.reader-graph-node--page.is-selected')).toHaveCount(1);
  await page.getByLabel('搜索知识').fill('启动流程');
  const searchResult = page.locator('.reader-search-result');
  await expect(searchResult.locator('.reader-search-match')).toHaveText(['观点', '证据']);
  await expect(searchResult).toContainText('Claim · claim.core.startup · 已验证');
  await expect(searchResult).toContainText('Evidence · ev.core.startup · Core Source · 有效');
  await searchResult.click();
  await expect(page.locator('.reader-article h1')).toHaveText('核心模块');
});

test('Chat renders Markdown, retains history, cancels follow-up and rejects stale snapshot', async ({ page }) => {
  const state = await fixture(page);
  await openWorkspace(page);
  const chatLink = page.getByRole('link', { name: '对话', exact: true });
  await chatLink.click();
  await expect(chatLink).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: '对话', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '打开页面：演示总览' })).toBeHidden();
  const input = page.getByLabel('问题', { exact: true });
  await input.fill('介绍模块');
  await page.goBack();
  await expect(page.getByRole('link', { name: '知识图谱', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('button', { name: '打开页面：演示总览' })).toBeVisible();
  await page.goForward();
  await expect(input).toHaveValue('介绍模块');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect.poll(() => state.runs.length).toBe(1);
  await expect(page.getByRole('button', { name: '停止生成' })).toBeVisible();
  Object.assign(state.runs[0], {
    execution_status: 'completed', stage: 'completed', outcome: 'PASS',
    query_result: {
      outcome: 'PASS', answer: '## 模块职责\n\n**初始化**', snapshot_id: original,
      citations: [{
        page_id: 'core',
        claim_ids: ['claim.core.startup'],
        evidence_ids: ['ev.core.startup'],
        claims: [{
          claim_id: 'claim.core.startup', statement: '启动流程由初始化阶段驱动',
          scope_type: 'process', scope_id: 'startup', status: 'verified',
          evidence_integrity: 'complete',
          evidence_refs: [{ evidence_id: 'ev.core.startup', relation: 'supports' }],
          assumptions: [],
        }],
        evidence: [{
          evidence_id: 'ev.core.startup', evidence_type: 'implementation', status: 'valid',
          source_id: 'source-core', source_name: 'Core Source', source_access_status: 'accessible',
          revision_id: 'abc123', revision_status: 'selected',
          excerpt: 'startup.initialize() precedes service.start().',
        }],
      }],
    },
  });
  await expect(page.locator('.chat-markdown h2')).toHaveText('模块职责');
  await expect(page.locator('.chat-knowledge-citation')).toContainText('claim.core.startup');
  await expect(page.locator('.chat-knowledge-citation')).toContainText('ev.core.startup');
  await expect(page.locator('.chat-knowledge-citation')).toContainText('Core Source');
  await expect(page.locator('.chat-knowledge-citation')).toContainText('Source 可访问');
  await expect(page.locator('.chat-knowledge-citation')).toContainText('startup.initialize() precedes service.start().');
  await page.locator('.reader-query-citations').getByRole('button', { name: '核心模块' }).click();
  await expect(page.locator('.reader-article h1')).toHaveText('核心模块');
  await page.getByRole('button', { name: '关闭正文' }).click();
  await input.fill('继续追问');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect.poll(() => state.runs.length).toBe(2);
  await page.getByRole('button', { name: '停止生成' }).click();
  await expect(page.getByText('已取消', { exact: true })).toBeVisible();
  await expect.poll(() => state.reads.includes(1)).toBe(true);
  await expect(page.locator('.chat-markdown h2')).toHaveText('模块职责');
  await expect(input).toBeDisabled();
  state.snapshot = 'b'.repeat(64);
  await page.getByRole('button', { name: '重新验证快照' }).click();
  await expect(page.getByText('Wiki 快照已变化，历史回答仅供参考，请新建会话。')).toBeVisible();
  await expect(page.locator('.reader-query-citations').getByRole('button', { name: '核心模块' })).toBeDisabled();
  await page.getByRole('button', { name: '新建会话' }).click();
  await expect(input).toBeEnabled();
  const history = page.getByRole('complementary', { name: '历史会话' });
  const sessionButton = history.getByRole('button', { name: /介绍模块/ });
  await sessionButton.click();
  await expect(sessionButton).toHaveAttribute('aria-current', 'true');
  await expect(page.locator('.chat-markdown h2')).toHaveText('模块职责');
  await expect(input).toBeDisabled();
});

test('Narrow workspace exposes chat directly and prevents submitting while offline', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = await fixture(page);
  state.online = false;
  await page.goto('/');
  await expect(page.getByRole('button', { name: '打开页面：演示总览' })).toBeVisible();
  await page.getByRole('link', { name: '对话', exact: true }).click();
  await page.reload();
  await expect(page.getByRole('link', { name: '对话', exact: true })).toHaveAttribute('aria-current', 'page');
  const historyToggle = page.getByRole('button', { name: '历史会话', exact: true });
  await expect(historyToggle).toHaveAttribute('aria-expanded', 'false');
  await historyToggle.click();
  await expect(page.getByText('暂无历史会话')).toBeVisible();
  await historyToggle.click();
  await expect(page.getByText('对话服务离线。启动 TRAE Query Worker 后即可发送。')).toBeVisible();
  await page.getByLabel('问题', { exact: true }).fill('测试问题');
  const send = page.getByRole('button', { name: '发送', exact: true });
  await expect(send).toBeDisabled();
  expect(state.runs).toHaveLength(0);
  state.online = true;
  await expect(send).toBeEnabled({ timeout: 7000 });
});
