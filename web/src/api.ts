import type { AnalysisReport, LogEntry, PipelineJob, ProjectRecord, ProjectSpec } from "./types";

const BASE = "";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE}${url}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : {};
  if (!resp.ok) {
    const errMsg = data?.error?.message || data?.detail || `请求失败 (HTTP ${resp.status})`;
    const err = new Error(errMsg) as Error & { status?: number; code?: string };
    err.status = resp.status;
    err.code = data?.error?.code;
    throw err;
  }
  return data as T;
}

export const api = {
  health: () => requestJson<{ status: string; local_import_root: string }>("/v1/health"),
  listProjects: () => requestJson<{ items: ProjectRecord[] }>("/v1/projects"),
  createProject: (spec: ProjectSpec) =>
    requestJson<ProjectRecord>("/v1/projects", { method: "POST", body: JSON.stringify(spec) }),
  listJobs: (projectId?: string) =>
    requestJson<{ items: PipelineJob[] }>(
      projectId ? `/v1/pipeline-jobs?project_id=${encodeURIComponent(projectId)}` : "/v1/pipeline-jobs"
    ),
  createJob: (payload: {
    project_id: string;
    base_commit?: string;
    target_commit?: string;
    draft_mode?: string;
    shadow_full_check?: boolean;
  }) =>
    requestJson<PipelineJob>("/v1/pipeline-jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getJob: (jobId: string) => requestJson<PipelineJob>(`/v1/jobs/${encodeURIComponent(jobId)}`),
  getJobLogs: (jobId: string) =>
    requestJson<{ total: number; entries: LogEntry[] }>(`/v1/jobs/${encodeURIComponent(jobId)}/logs?limit=300`),
  getJobReport: (jobId: string) =>
    requestJson<AnalysisReport>(`/v1/jobs/${encodeURIComponent(jobId)}/report`),
  cancelJob: (jobId: string) =>
    requestJson<PipelineJob>(`/v1/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
  retryJob: (jobId: string, fromStage = "repository_prepare") =>
    requestJson<PipelineJob>(`/v1/jobs/${encodeURIComponent(jobId)}/retry`, {
      method: "POST",
      body: JSON.stringify({ from_stage: fromStage }),
    }),
  artifactDownloadUrl: (artifactId: string) => `/v1/artifacts/${encodeURIComponent(artifactId)}/download`,
  htmlReportUrl: (jobId: string) => `/v1/jobs/${encodeURIComponent(jobId)}/report.html`,
};
