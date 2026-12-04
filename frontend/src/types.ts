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

export interface KnowledgeSummary {
  status: 'not_present' | 'complete' | 'partial' | 'invalid';
  source_count: number;
  claim_count: number;
  evidence_count: number;
  mapped_page_count: number;
  warning_count: number;
}

export interface KnowledgeEvidenceRef {
  evidence_id: string;
  relation: 'supports' | 'contradicts' | 'qualifies';
}

export interface WikiClaim {
  claim_id: string;
  statement: string;
  scope_type: string;
  scope_id: string;
  status: 'verified' | 'inferred' | 'unknown' | 'stale' | 'contradicted';
  evidence_refs: KnowledgeEvidenceRef[];
  evidence_integrity?: 'complete' | 'incomplete';
  reasoning?: string;
  limitations?: string;
  last_verified_at?: string;
  assumptions?: string[];
}

export interface WikiEvidence {
  evidence_id: string;
  source_id: string;
  source_name?: string;
  revision_id: string;
  revision_status?: 'selected' | 'historical' | 'inaccessible' | 'mismatch';
  locator: { type: string; value: unknown };
  evidence_type: string;
  status: 'valid' | 'unverified' | 'stale' | 'inaccessible' | 'conflicting' | 'redacted';
  checked_at?: string;
  excerpt?: string;
}

export interface PageKnowledge {
  claims: WikiClaim[];
  evidence: WikiEvidence[];
  sources: Array<{
    source_id: string;
    name: string;
    adapter: string;
    access_status: 'accessible' | 'inaccessible' | 'unknown';
  }>;
  source_revisions: Array<{ source_id: string; revision_id: string }>;
}

export interface WikiSnapshot {
  knowledge_base_id: string;
  display_name: string;
  snapshot_id: string;
  page_count: number;
  hidden_page_count: number;
  warning_count: number;
  knowledge_summary?: KnowledgeSummary;
  knowledge_warnings?: Array<{ path: string; message: string }>;
  pages: WikiPageSummary[];
  warnings: ReaderWarning[];
}

export interface WikiPage extends WikiPageSummary {
  knowledge_base_id: string;
  snapshot_id: string;
  markdown: string;
  source_revisions: Array<{ source_id: string; revision_id: string }>;
  knowledge?: PageKnowledge;
}


export interface SearchClaimMatch {
  claim_id: string;
  statement: string;
  status: string;
  evidence_integrity: string;
  matched_fields: string[];
  matched_text: string;
}

export interface SearchEvidenceMatch {
  evidence_id: string;
  source_id: string;
  source_name: string;
  evidence_type: string;
  status: string;
  revision_status: string;
  matched_fields: string[];
  matched_text: string;
}

export interface SearchResult {
  page_id: string;
  title: string;
  page_type: string;
  path: string;
  content_status: 'accepted' | 'stale' | 'unreviewed';
  change_id: string;
  snippet: string;
  matched_fields: Array<'title' | 'claim' | 'evidence' | 'body'>;
  knowledge_matches?: {
    claims: SearchClaimMatch[];
    evidence: SearchEvidenceMatch[];
  };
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
  path?: string;
}

export type GraphKnowledgeNodeType = 'claim' | 'evidence' | 'revision' | 'source';

export interface GraphKnowledgeNode {
  id: string;
  node_type: GraphKnowledgeNodeType;
  label: string;
  subtitle: string;
  status: string;
  claim_id?: string;
  statement?: string;
  scope_type?: string;
  scope_id?: string;
  evidence_integrity?: 'complete' | 'incomplete' | string;
  reasoning?: string;
  limitations?: string;
  assumptions?: string[];
  evidence_id?: string;
  evidence_type?: string;
  excerpt?: string;
  source_id?: string;
  source_name?: string;
  revision_id?: string;
  revision_status?: string;
  adapter?: string;
  access_status?: string;
}

export interface GraphKnowledgeEdge {
  id: string;
  source_id: string;
  target_id: string;
  relation_type: string;
  label: string;
}

export interface GraphKnowledgeSummary {
  status: 'not_present' | 'complete' | 'partial' | 'invalid';
  source_count: number;
  claim_count: number;
  evidence_count: number;
  mapped_page_count: number;
  warning_count: number;
  visible_page_count: number;
  visible_claim_count: number;
  visible_evidence_count: number;
  visible_revision_count: number;
  visible_source_count: number;
  relation_count: number;
}

export interface GraphKnowledgeGraph {
  status: 'not_present' | 'complete' | 'partial' | 'invalid';
  summary: GraphKnowledgeSummary;
  nodes: GraphKnowledgeNode[];
  edges: GraphKnowledgeEdge[];
  warnings: Array<{ path: string; message: string }>;
  truncated: boolean;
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
  knowledge_graph: GraphKnowledgeGraph;
}

export interface GraphRequest {
  pageId?: string;
  direction?: GraphDirection;
  depth?: 1 | 2;
  limit?: number;
  snapshotId: string;
}
