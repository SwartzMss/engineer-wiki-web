export type CheckStatus = 'ok' | 'warning' | 'error';
export type ValidationStatus = 'ready' | 'attention';
export type ConfigStatus = 'loaded' | 'missing' | 'invalid';

export interface ResourceCheck {
  resource: string;
  locator: string;
  status: CheckStatus;
  message: string;
  access_mode?: string | null;
}

export interface KnowledgeBaseValidation {
  status: ValidationStatus;
  checks: ResourceCheck[];
  error_count: number;
  warning_count: number;
}

export interface KnowledgeBase {
  knowledge_base_id: string;
  display_name: string;
  path: string;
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
  source_count: number;
}

export interface ReaderWarning {
  page_id?: string;
  change_id?: string;
  message: string;
}

export interface WikiSnapshot {
  knowledge_base_id: string;
  display_name: string;
  snapshot_id: string;
  page_count: number;
  hidden_page_count: number;
  warning_count: number;
  pages: WikiPageSummary[];
  warnings: ReaderWarning[];
}

export interface WikiPage extends WikiPageSummary {
  knowledge_base_id: string;
  snapshot_id: string;
  markdown: string;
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
  matched_fields: Array<'title' | 'body'>;
  source_ids: string[];
}

export interface SearchResponse {
  knowledge_base_id: string;
  snapshot_id: string;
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
