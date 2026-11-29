import type { KnowledgeBaseCatalog, PublishedSnapshot, WikiPage } from './types';

async function readApiError(response: Response): Promise<string> {
  try {
    const body = await response.json() as { detail?: { message?: string } | string };
    if (typeof body.detail === 'string') return body.detail;
    if (body.detail?.message) return body.detail.message;
  } catch {
    // Use the HTTP status below when the response is not JSON.
  }
  return '请求失败：HTTP ' + response.status;
}

export async function fetchKnowledgeBases(signal?: AbortSignal): Promise<KnowledgeBaseCatalog> {
  const response = await fetch('/api/v1/knowledge-bases', { signal });
  if (!response.ok) throw new Error(await readApiError(response));
  return (await response.json()) as KnowledgeBaseCatalog;
}

export async function fetchPublishedSnapshot(
  knowledgeBaseId: string,
  signal?: AbortSignal,
): Promise<PublishedSnapshot> {
  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/snapshot',
    { signal },
  );
  if (!response.ok) throw new Error(await readApiError(response));
  return (await response.json()) as PublishedSnapshot;
}

export async function fetchPublishedPage(
  knowledgeBaseId: string,
  pageId: string,
  signal?: AbortSignal,
): Promise<WikiPage> {
  const response = await fetch(
    '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId) + '/pages/' + encodeURIComponent(pageId),
    { signal },
  );
  if (!response.ok) throw new Error(await readApiError(response));
  return (await response.json()) as WikiPage;
}
