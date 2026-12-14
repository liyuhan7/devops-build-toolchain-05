export type DraftMode = "auto" | "replay" | "existing_dockerfile";

export interface ProjectSpec {
  schema_version: "toolchain-project-1";
  name: string;
  repository: {
    kind: "https_git" | "local_git";
    locator: string;
  };
  source: {
    base_commit: string;
    target_commit: string;
  };
  build: {
    system: "gnu_make";
    workdir: string;
    clean_command: string[] | null;
    command: string[];
    test_command: string[];
    timeout_seconds: number;
  };
  draft: {
    mode: DraftMode;
    documents: string[];
    dockerfile_path?: string | null;
    iteration_limit: number;
  };
  repair: {
    enabled: boolean;
    scope: "current_missing" | "introduced_only";
  };
  validation: {
    shadow_full_check: boolean;
  };
}

export interface ProjectRecord {
  project_id: string;
  name: string;
  repository_kind: "https_git" | "local_git";
  repository_locator: string;
  config: ProjectSpec;
  config_version: number;
  configuration_id: string;
  created_at: string;
  updated_at: string;
}

export interface JobStage {
  stage_job_id: string;
  stage_name: string;
  ordinal: number;
  attempt_no: number;
  job_type: string | null;
  status: string;
  result?: Record<string, unknown> | null;
  started_at: string | null;
  finished_at: string | null;
  error: { code: string; message: string } | null;
}

export interface ArtifactRecord {
  artifact_id: string;
  job_id: string;
  stage_job_id: string;
  kind: string;
  filename: string;
  media_type: string;
  sha256: string;
  size_bytes: number;
  source_commit: string;
  created_at: string;
}

export interface PipelineJob {
  job_id: string;
  project_id: string;
  trace_id: string;
  retry_of_job_id: string | null;
  from_stage: string | null;
  tool_scope: string;
  status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED";
  display_status: string;
  cancel_requested_at: string | null;
  request: ProjectSpec;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  stages: JobStage[];
  artifacts: ArtifactRecord[];
  error: { code: string; message: string } | null;
}

export interface LogEntry {
  seq: number;
  ts: string;
  stage_job_id: string;
  message: string;
}

export interface FindingItem {
  category: "MISSING" | "REDUNDANT";
  target: string;
  dependency: string;
  ecosystem?: string;
}

export interface TargetComparison {
  target: string;
  actual_deps: string[];
  declared_deps: string[];
  missing: string[];
  redundant: string[];
  reused?: boolean;
}

export interface GateDetail {
  key: string;
  label: string;
  passed: boolean;
  summary: string;
}

export interface ProcessTrace {
  changed_files?: {
    added?: string[];
    modified?: string[];
    deleted?: string[];
    renamed?: string[];
  };
  target_comparisons?: TargetComparison[];
  gate_details?: GateDetail[];
}

export interface AnalysisReport {
  trace_id: string;
  job_id: string;
  project_name: string;
  execution_status: string;
  display_status: string;
  base_commit: string;
  target_commit: string;
  analysis_mode: string;
  fallback_reason: string | null;
  reused_targets: string[];
  refreshed_targets: string[];
  summary: {
    missing_count: number;
    redundant_count: number;
    repair_status: string;
    verification_outcome: string;
  };
  findings: FindingItem[];
  delta: {
    introduced: (string | null)[][];
    resolved: (string | null)[][];
    unchanged: (string | null)[][];
  };
  process_trace?: ProcessTrace;
  repair: {
    status?: string;
    reason_code?: string | null;
    message?: string;
    unified_diff?: string;
    patch_sha256?: string;
    actions?: Array<{
      target: string;
      missing_dependency: string;
      style: string;
      strategy: string;
    }>;
  };
  verification: {
    outcome?: string;
    reason_code?: string | null;
    message?: string;
    gates?: Record<string, boolean>;
    rolled_back?: boolean;
  };
  artifacts: ArtifactRecord[];
  error: { code: string; message: string } | null;
}
