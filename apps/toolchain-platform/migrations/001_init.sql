PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    repository_kind TEXT NOT NULL,
    repository_locator TEXT NOT NULL,
    config_json TEXT NOT NULL,
    config_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_jobs (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE RESTRICT,
    trace_id TEXT NOT NULL,
    retry_of_job_id TEXT NULL REFERENCES pipeline_jobs(job_id) ON DELETE SET NULL,
    from_stage TEXT NULL,
    tool_scope TEXT NOT NULL DEFAULT 'pipeline',
    request_json TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    idempotency_key TEXT UNIQUE NULL,
    status TEXT NOT NULL,
    cancel_requested_at TEXT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT NULL,
    finished_at TEXT NULL,
    runner_pid INTEGER NULL,
    lease_owner TEXT NULL,
    heartbeat_at TEXT NULL,
    outcome_json TEXT NULL,
    error_json TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_pipeline_jobs_project ON pipeline_jobs(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pipeline_jobs_trace ON pipeline_jobs(trace_id, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_pipeline_jobs_status ON pipeline_jobs(status, created_at ASC);

CREATE TABLE IF NOT EXISTS job_stages (
    stage_job_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES pipeline_jobs(job_id) ON DELETE CASCADE,
    stage_name TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL DEFAULT 1,
    retry_of_stage_job_id TEXT NULL REFERENCES job_stages(stage_job_id) ON DELETE SET NULL,
    job_type TEXT NULL,
    status TEXT NOT NULL,
    input_manifest_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NULL,
    started_at TEXT NULL,
    finished_at TEXT NULL,
    error_json TEXT NULL,
    UNIQUE(job_id, stage_name, attempt_no)
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES pipeline_jobs(job_id) ON DELETE CASCADE,
    stage_job_id TEXT NOT NULL REFERENCES job_stages(stage_job_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    media_type TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    source_commit TEXT NOT NULL,
    configuration_id TEXT NOT NULL,
    patch_sha256 TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_artifacts_job ON artifacts(job_id, created_at ASC);

CREATE TABLE IF NOT EXISTS execution_resources (
    resource_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES pipeline_jobs(job_id) ON DELETE CASCADE,
    stage_job_id TEXT NULL,
    resource_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    ownership_labels_json TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    cleaned_at TEXT NULL,
    last_error TEXT NULL
);

CREATE TABLE IF NOT EXISTS baselines (
    baseline_key TEXT PRIMARY KEY,
    repo_identity TEXT NOT NULL,
    base_commit TEXT NOT NULL,
    configuration_id TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    analyzer_digest TEXT NOT NULL,
    manifest_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    origin_stage_job_id TEXT NOT NULL REFERENCES job_stages(stage_job_id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL
);
