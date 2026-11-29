import type { KnowledgeBaseCatalog } from './types';

export async function fetchKnowledgeBases(signal?: AbortSignal): Promise<KnowledgeBaseCatalog> {
  const response = await fetch('/api/v1/knowledge-bases', { signal });
  if (!response.ok) {
    throw new Error('请求失败：HTTP ' + response.status);
  }
  return (await response.json()) as KnowledgeBaseCatalog;
}
