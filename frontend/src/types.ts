export type CheckStatus = 'ok' | 'warning' | 'error';
export type ValidationStatus = 'ready' | 'attention';
export type ConfigStatus = 'loaded' | 'missing' | 'invalid';

export interface ResourceCheck {
  resource: string;
  locator: string;
  status: CheckStatus;
  message: string;
  repository_head_sha?: string | null;
  resolved_commit_sha?: string | null;
  access_mode?: string | null;
}

export interface KnowledgeBaseValidation {
  status: ValidationStatus;
  checks: ResourceCheck[];
  error_count: number;
  warning_count: number;
}

export interface SourceBinding {
  source_binding_id: string;
  adapter: 'git';
  repository: string;
  revision_selector: string;
  source_id?: string | null;
  access: 'read_only';
}

export interface KnowledgeBase {
  knowledge_base_id: string;
  display_name: string;
  path?: string;
  wiki?: {
    repository: string;
    target_branch: string;
    registry: string;
  };
  skill?: {
    repository: string;
    commit_sha: string;
  };
  sources?: SourceBinding[];
  validation: KnowledgeBaseValidation;
}

export interface KnowledgeBaseCatalog {
  config_status: ConfigStatus;
  config_file: string;
  errors: string[];
  knowledge_bases: KnowledgeBase[];
}

export interface WikiPageSummary {
  page_id: string;
  title: string;
  page_type: string;
  path: string;
  content_status: 'accepted' | 'stale' | 'unreviewed';
  change_id: string;
  claim_count: number;
  source_count: number;
}

export interface ReaderWarning {
  page_id?: string;
  change_id?: string;
  message: string;
}

export interface PublishedSnapshot {
  mode?: 'directory' | 'published';
  knowledge_base_id: string;
  display_name: string;
  snapshot_id: string;
  wiki_repository_id: string;
  target_branch: string | null;
  wiki_commit_sha: string | null;
  repository_head_sha: string | null;
  page_count: number;
  hidden_page_count: number;
  warning_count: number;
  pages: WikiPageSummary[];
  warnings: ReaderWarning[];
}

export interface EvidenceView {
  evidence_id: string;
  source_id: string;
  source_name: string;
  revision_id: string;
  locator: {
    type: string;
    value: unknown;
  };
  evidence_type?: string | null;
  status: 'valid' | 'unverified' | 'stale' | 'inaccessible' | 'conflicting' | 'redacted';
  excerpt?: string | null;
}

export interface ClaimEvidenceRef {
  evidence_id: string;
  relation: 'supports' | 'contradicts' | 'qualifies';
}

export interface ClaimView {
  claim_id: string;
  statement: string;
  scope_type?: string | null;
  scope_id?: string | null;
  status: 'verified' | 'inferred' | 'unknown' | 'stale' | 'contradicted';
  reasoning?: string | null;
  limitations?: string | null;
  evidence_refs: ClaimEvidenceRef[];
}

export interface WikiPage extends WikiPageSummary {
  knowledge_base_id: string;
  snapshot_id: string;
  wiki_commit_sha: string | null;
  markdown: string;
  claims: ClaimView[];
  evidence: EvidenceView[];
  source_revisions: Array<{ source_id: string; revision_id: string }>;
}


export interface SearchResult {
  page_id: string;
  title: string;
  page_type: string;
  path: string;
  content_status: 'accepted' | 'stale' | 'unreviewed';
  change_id: string;
  snippet: string;
  matched_fields: Array<'title' | 'claims' | 'body' | 'evidence'>;
  source_ids: string[];
}

export interface SearchResponse {
  knowledge_base_id: string;
  snapshot_id: string;
  wiki_commit_sha: string | null;
  query: string;
  total: number;
  limit: number;
  offset: number;
  results: SearchResult[];
}


export type GraphDirection = 'outgoing' | 'incoming' | 'both';

export interface GraphNode {
  page_id: string;
  title: string;
  page_type: string;
  content_status: 'accepted' | 'stale' | 'unreviewed';
}

export interface GraphEdge {
  source_page_id: string;
  target_page_id: string;
  link_text: string;
  target_path: string;
  anchor: string | null;
}

export interface GraphWarning {
  page_id: string | null;
  target: string | null;
  reason: string;
}

export interface GraphResponse {
  knowledge_base_id: string;
  snapshot_id: string;
  wiki_commit_sha: string | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
  warnings: GraphWarning[];
  truncated: boolean;
}

export interface GraphRequest {
  pageId?: string;
  direction?: GraphDirection;
  depth?: 1 | 2;
  limit?: number;
  snapshotId: string;
}
