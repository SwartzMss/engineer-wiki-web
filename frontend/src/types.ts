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
  raw_sources?: RawSourceConfig[];
  validation: KnowledgeBaseValidation;
}

export interface RawSourceConfig {
  id: string;
  adapter: 'git' | 'filesystem';
  location: string;
  ref?: string | null;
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
  path: string;
}

export interface ReaderWarning {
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
}

export interface SearchResult {
  page_id: string;
  title: string;
  path: string;
  snippet: string;
  matched_fields: Array<'title' | 'body'>;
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
  path: string;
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

export type GraphTruncationReason = 'node_limit' | 'link_limit' | 'edge_limit' | 'warning_limit';

export interface GraphResponse {
  knowledge_base_id: string;
  snapshot_id: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  warnings: GraphWarning[];
  truncated: boolean;
  truncation_reasons: GraphTruncationReason[];
  total_pages: number;
  indexed_edge_count: number;
}

export interface GraphRequest {
  pageId?: string;
  direction?: GraphDirection;
  depth?: 1 | 2;
  limit?: number;
  snapshotId: string;
}
