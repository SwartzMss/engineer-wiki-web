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
  wiki: {
    repository: string;
    target_branch: string;
    registry: string;
  };
  skill: {
    repository: string;
    commit_sha: string;
  };
  sources: SourceBinding[];
  validation: KnowledgeBaseValidation;
}

export interface KnowledgeBaseCatalog {
  config_status: ConfigStatus;
  config_file: string;
  errors: string[];
  knowledge_bases: KnowledgeBase[];
}
