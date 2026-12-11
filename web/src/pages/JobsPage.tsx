import React, { useEffect, useState } from "react";
import { api } from "../api";
import type { LogEntry, PipelineJob } from "../types";

const STAGE_LABELS: Record<string, string> = {
  repository_prepare: "1. 仓库快照",
  draft: "2. DRAFT 环境",
  buildchecker_c0: "3. 全量基线 (C0)",
  echecker_c1: "4. 增量检测 (C1)",
  mdfixer_repair: "5. 修复与复验",
};

function badgeClass(status: string): string {
  if (status === "SUCCEEDED") return "badge badge-ok";
  if (status === "FAILED") return "badge badge-err";
  if (status === "CANCELLED" || status === "CANCELLING") return "badge badge-warn";
  if (status === "RUNNING") return "badge badge-info";
  return "badge";
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    QUEUED: "排队中",
    RUNNING: "运行中",
    CANCELLING: "正在取消",
    SUCCEEDED: "已完成",
    FAILED: "已失败",
    CANCELLED: "已取消",
    SKIPPED: "已跳过",
  };
  return map[status] ?? status;
}

interface Props {
  jobs: PipelineJob[];
  selectedJobId: string | null;
  onSelectJob: (jobId: string) => void;
  onRefreshJobs: () => Promise<void>;
  onOpenReport: () => void;
}

export const JobsPage: React.FC<Props> = ({
  jobs,
  selectedJobId,
  onSelectJob,
  onRefreshJobs,
  onOpenReport,
}) => {
  const [detail, setDetail] = useState<PipelineJob | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedJobId) {
      setDetail(null);
      setLogs([]);
      return;
    }

    let active = true;
    const load = async () => {
      try {
        const [jobData, logData] = await Promise.all([
          api.getJob(selectedJobId),
          api.getJobLogs(selectedJobId),
        ]);
        if (!active) return;
        setDetail(jobData);
        setLogs(logData.entries);
        setError(null);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "加载任务失败");
      }
    };

    load();
    const es = new EventSource(`/v1/jobs/${encodeURIComponent(selectedJobId)}/events`);
    es.addEventListener("job_update", () => {
      load();
      onRefreshJobs();
    });
    es.addEventListener("done", () => {
      load();
      onRefreshJobs();
      es.close();
    });
    es.onerror = () => {
      es.close();
    };

    return () => {
      active = false;
      es.close();
    };
  }, [selectedJobId]);

  const handleCancel = async () => {
    if (!detail) return;
    await api.cancelJob(detail.job_id);
    const updated = await api.getJob(detail.job_id);
    setDetail(updated);
    await onRefreshJobs();
  };

  const handleRetry = async () => {
    if (!detail) return;
    const retried = await api.retryJob(detail.job_id);
    await onRefreshJobs();
    onSelectJob(retried.job_id);
  };

  return (
    <div className="grid-2">
      <div className="card">
        <div className="row-between" style={{ marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>任务历史 ({jobs.length})</h2>
          <button className="btn" onClick={onRefreshJobs}>
            刷新
          </button>
        </div>
        {jobs.length === 0 ? (
          <p className="muted">暂无任务，请前往「项目管理」点击开始分析。</p>
        ) : (
          jobs.map((job) => (
            <div
              key={job.job_id}
              className={`list-item ${job.job_id === selectedJobId ? "selected" : ""}`}
              onClick={() => onSelectJob(job.job_id)}
            >
              <div className="row-between">
                <strong>{job.request.name}</strong>
                <span className={badgeClass(job.display_status)}>{statusLabel(job.display_status)}</span>
              </div>
              <div className="muted" style={{ marginTop: 4 }}>
                {job.request.source.base_commit.slice(0, 7)} → {job.request.source.target_commit.slice(0, 7)}
                {job.retry_of_job_id ? " · 重试任务" : ""}
              </div>
            </div>
          ))
        )}
      </div>

      <div className="card">
        {error && <div className="error-banner">{error}</div>}
        {!detail ? (
          <p className="muted">请选择左侧任务查看五阶段执行进度与实时日志。</p>
        ) : (
          <>
            <div className="row-between">
              <div>
                <h2 style={{ margin: 0 }}>
                  {detail.request.name}{" "}
                  <span className={badgeClass(detail.display_status)}>{statusLabel(detail.display_status)}</span>
                </h2>
                <div className="muted" style={{ marginTop: 4 }} title={`Trace: ${detail.trace_id} | Job: ${detail.job_id}`}>
                  提交区间：{detail.request.source.base_commit.slice(0, 8)} → {detail.request.source.target_commit.slice(0, 8)}
                </div>
              </div>
              <div className="row">
                {(detail.status === "QUEUED" || detail.status === "RUNNING") && (
                  <button className="btn btn-danger" onClick={handleCancel}>
                    取消任务
                  </button>
                )}
                {(detail.status === "SUCCEEDED" || detail.status === "FAILED" || detail.status === "CANCELLED") && (
                  <>
                    <button className="btn" onClick={handleRetry}>
                      同链路重试
                    </button>
                    <button className="btn btn-primary" onClick={onOpenReport}>
                      查看报告
                    </button>
                  </>
                )}
              </div>
            </div>

            <div className="stages">
              {detail.stages.map((st) => (
                <div key={st.stage_job_id} className="stage-box" title={`Stage Job: ${st.stage_job_id}`}>
                  <div className="stage-name">{STAGE_LABELS[st.stage_name] ?? st.stage_name}</div>
                  <span className={badgeClass(st.status)}>{statusLabel(st.status)}</span>
                </div>
              ))}
            </div>

            {detail.error && (
              <div className="error-banner">
                <strong>{detail.error.code}</strong>：{detail.error.message}
              </div>
            )}

            <h2>执行日志 ({logs.length})</h2>
            <div className="log-box">
              {logs.length === 0
                ? "暂无日志输出..."
                : logs.map((entry) => `[${entry.ts.slice(11, 19)}] ${entry.message}`).join("\n")}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
