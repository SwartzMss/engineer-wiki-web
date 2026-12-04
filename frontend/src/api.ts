import type {
  GraphRequest,
  GraphResponse,
  KnowledgeBaseCatalog,
  WikiSnapshot,
  SearchResponse,
  WikiPage,
} from './types';

export class ApiError extends Error {
  code?: string;

  constructor(message: string, code?: string) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
  }
}

async function readApiError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json() as {
      detail?: { code?: string; message?: string } | string;
    };
    if (typeof body.detail === 'string') return new ApiError(body.detail);
    if (body.detail?.message) return new ApiError(body.detail.message, body.detail.code);
  } catch {
    // Use the HTTP status below when the response is not JSON.
  }
  return new ApiError('请求失败：HTTP ' + response.status);
}

export async function fetchKnowledgeBases(signal?: AbortSignal): Promise<KnowledgeBaseCatalog> {
  const response = await fetch('/api/v1/knowledge-bases', { signal });
  if (!response.ok) throw await readApiError(response);
  return (await response.json()) as KnowledgeBaseCatalog;
}

export async function fetchWikiSnapshot(
  knowledgeBaseId: string,
  signal?: AbortSignal,
): Promise<WikiSnapshot> {
  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/snapshot',
    { signal },
  );
  if (!response.ok) throw await readApiError(response);
  return (await response.json()) as WikiSnapshot;
}

export async function fetchWikiPage(
  knowledgeBaseId: string,
  pageId: string,
  signal?: AbortSignal,
): Promise<WikiPage> {
  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/pages/' + encodeURIComponent(pageId),
    { signal },
  );
  if (!response.ok) throw await readApiError(response);
  return (await response.json()) as WikiPage;
}


export interface SearchRequest {
  query: string;
  snapshotId: string;
  limit?: number;
  offset?: number;
  pageType?: string;
  contentStatus?: 'accepted' | 'stale' | 'unreviewed';
  sourceId?: string;
}

export async function fetchWikiSearch(
  knowledgeBaseId: string,
  request: SearchRequest,
  signal?: AbortSignal,
): Promise<SearchResponse> {
  const params = new URLSearchParams({
    q: request.query,
    snapshot_id: request.snapshotId,
    limit: String(request.limit ?? 20),
    offset: String(request.offset ?? 0),
  });
  if (request.pageType) params.set('page_type', request.pageType);
  if (request.contentStatus) params.set('content_status', request.contentStatus);
  if (request.sourceId) params.set('source_id', request.sourceId);

  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/search?' + params.toString(),
    { signal },
  );
  if (!response.ok) throw await readApiError(response);
  return (await response.json()) as SearchResponse;
}


export async function fetchWikiGraph(
  knowledgeBaseId: string,
  request: GraphRequest,
  signal?: AbortSignal,
): Promise<GraphResponse> {
  const params = new URLSearchParams({
    direction: request.direction ?? 'both',
    depth: String(request.depth ?? 1),
    limit: String(request.limit ?? 100),
    snapshot_id: request.snapshotId,
  });
  if (request.pageId) params.set('page_id', request.pageId);

  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/graph?' + params.toString(),
    { signal },
  );
  if (!response.ok) throw await readApiError(response);
  return (await response.json()) as GraphResponse;
}


export interface QueryClaimCitation {
  claim_id: string;
  statement: string;
  scope_type: string;
  scope_id: string;
  status: string;
  evidence_integrity: string;
  evidence_refs: Array<{ evidence_id: string; relation: 'supports' | 'contradicts' | 'qualifies' }>;
  reasoning?: string | null;
  limitations?: string | null;
  assumptions: string[];
}

export interface QueryEvidenceCitation {
  evidence_id: string;
  evidence_type: string;
  status: string;
  source_id: string;
  source_name?: string | null;
  source_access_status?: string | null;
  revision_id: string;
  revision_status: string;
  excerpt?: string | null;
  checked_at?: string | null;
}

export interface QueryCitation {
  page_id: string;
  claim_ids?: string[];
  evidence_ids?: string[];
  claims?: QueryClaimCitation[];
  evidence?: QueryEvidenceCitation[];
}

export interface QueryRun {
  run_id: string;
  request: { input: { question: string; snapshot_id: string; chat_id: string } };
  execution_status: 'queued' | 'starting' | 'running' | 'cancel_requested' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
  stage: string;
  runner_available: boolean;
  message?: string;
  outcome: string | null;
  query_result: {
    outcome: string;
    answer: string;
    snapshot_id: string;
    citations: QueryCitation[];
  } | null;
}

export async function createQueryRun(knowledgeBaseId: string, question: string, key: string, snapshotId: string, chatId: string): Promise<QueryRun> {
  const response = await fetch('/api/v1/runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      contract_version: '1', idempotency_key: key,
      knowledge_base_id: knowledgeBaseId, operation: 'query', input: { question, snapshot_id: snapshotId, chat_id: chatId },
    }),
  });
  if (!response.ok) throw await readApiError(response);
  return await response.json() as QueryRun;
}

export async function cancelQueryRun(runId: string): Promise<QueryRun> {
  const response = await fetch('/api/v1/runs/' + encodeURIComponent(runId) + '/cancel', { method: 'POST' });
  if (!response.ok) throw await readApiError(response);
  return await response.json() as QueryRun;
}


export interface ChatSummary {
  chat_id: string;
  knowledge_base_id: string;
  snapshot_id: string;
  created_at: string;
  title?: string | null;
}

export interface ChatSession extends ChatSummary {
  active: boolean;
  can_continue: boolean;
  turns: Array<QueryRun & { turn: number; preview: string; failure_message?: string | null }>;
  runner_available?: boolean;
}

export async function fetchChatAvailability(knowledgeBaseId: string, signal: AbortSignal): Promise<boolean> {
  const response = await fetch('/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/chat-status', {
    signal, cache: 'no-store',
  });
  if (!response.ok) throw await readApiError(response);
  return ((await response.json()) as { runner_available: boolean }).runner_available;
}

export async function fetchChats(knowledgeBaseId: string, signal?: AbortSignal): Promise<ChatSummary[]> {
  const response = await fetch('/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/chats', { signal, cache: 'no-store' });
  if (!response.ok) throw await readApiError(response);
  return ((await response.json()) as { chats: ChatSummary[] }).chats;
}

export async function createChat(knowledgeBaseId: string, snapshotId: string): Promise<ChatSession> {
  const response = await fetch('/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/chats', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ snapshot_id: snapshotId }),
  });
  if (!response.ok) throw await readApiError(response);
  return await response.json() as ChatSession;
}

export interface ChatDelta extends ChatSession {
  after_turn: number;
  turn_count: number;
}

export async function fetchChat(chatId: string, signal?: AbortSignal, afterTurn = 0): Promise<ChatDelta> {
  const response = await fetch('/api/v1/chats/' + encodeURIComponent(chatId) + '?after_turn=' + afterTurn, { signal, cache: 'no-store' });
  if (!response.ok) throw await readApiError(response);
  return await response.json() as ChatDelta;
}
