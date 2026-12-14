import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { JobStage, LogEntry, PipelineJob } from "../types";

interface StageMeta {
  title: string;
  goal: string;
}

const STAGE_META: Record<string, StageMeta> = {
  repository_prepare: {
    title: "仓库快照",
    goal: "校验版本祖先关系，导出只读源码快照至隔离卷",
  },
  draft: {
    title: "环境构建",
    goal: "验证项目原始构建与测试，按需准备分析探针镜像",
  },
  buildchecker_c0: {
    title: "全量基线",
    goal: "在基准版本追踪实际文件读取并与 Make 声明做差",
  },
  echecker_c1: {
    title: "增量分析",
    goal: "基于变更文件复用未受影响目标，定位新增依赖缺陷",
  },
  mdfixer_repair: {
    title: "修复验证",
    goal: "生成显式 Makefile 补丁并在隔离副本跑 6 项门禁",
  },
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
    QUEUED: "等待中",
    RUNNING: "执行中",
    CANCELLING: "取消中",
    SUCCEEDED: "已完成",
    FAILED: "已失败",
    CANCELLED: "已取消",
    SKIPPED: "已跳过",
  };
  return map[status] ?? status;
}

function formatDuration(start: string | null, end: string | null): string {
  if (!start || !end) return "";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return "<1秒";
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}秒`;
  return `${Math.floor(sec / 60)}分${sec % 60}秒`;
}

function summarizeStageResult(stage: JobStage): string {
  const res = stage.result ?? {};
  if (stage.status === "QUEUED") return "等待前序阶段完成";
  if (stage.status === "RUNNING") return "正在容器中执行...";
  if (stage.error) return stage.error.message;

  if (stage.stage_name === "repository_prepare") {
    const changed = Array.isArray(res.changed_paths) ? res.changed_paths : [];
    return changed.length > 0 ? `识别 ${changed.length} 个变更文件` : "源码快照已就绪";
  }
  if (stage.stage_name === "draft") {
    const hit = res.overlay_cache_hit === true ? "复用分析镜像" : "已派生分析镜像";
    return `构建测试通过 · ${hit}`;
  }
  if (stage.stage_name === "buildchecker_c0") {
    const covered = typeof res.covered_count === "number" ? res.covered_count : null;
    const md = typeof res.missing_count === "number" ? res.missing_count : null;
    const rd = typeof res.redundant_count === "number" ? res.redundant_count : null;
    if (covered !== null) return `覆盖 ${covered} 目标 · 缺 ${md ?? 0} / 冗 ${rd ?? 0}`;
    return "基准依赖基线已建立";
  }
  if (stage.stage_name === "echecker_c1") {
    const mode = String(res.analysis_mode ?? "");
    const reused = typeof res.reused_count === "number" ? res.reused_count : 0;
    const refreshed = typeof res.refreshed_count === "number" ? res.refreshed_count : 0;
    if (mode === "full_fallback") return `安全回退全量 · 扫描 ${refreshed} 目标`;
    if (mode === "incremental") return `复用 ${reused} 目标 · 重扫 ${refreshed} 目标`;
    return "增量依赖分析完成";
  }
  if (stage.stage_name === "mdfixer_repair") {
    const outcome = String(res.outcome ?? res.status ?? "");
    if (outcome === "ACCEPTED") return "6/6 门禁通过 · 补丁已验收";
    if (outcome === "REPAIR_REJECTED") return "存在声明歧义 · 安全拒修";
    if (outcome === "SKIPPED" || stage.status === "SKIPPED") return "无需修复 · 已跳过";
    return "修复规划与验证完成";
  }
  return statusLabel(stage.status);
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
  const [selectedStageId, setSelectedStageId] = useState<string | null>(null);
  const [showAllLogs, setShowAllLogs] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedJobId) {
      setDetail(null);
      setLogs([]);
      setSelectedStageId(null);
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

  useEffect(() => {
    if (!detail || detail.stages.length === 0) return;
    const running = detail.stages.find((s) => s.status === "RUNNING");
    if (running) {
      setSelectedStageId(running.stage_job_id);
      return;
    }
    const stillValid = detail.stages.some((s) => s.stage_job_id === selectedStageId);
    if (!stillValid) {
      const failed = detail.stages.find((s) => s.status === "FAILED");
      const lastDone = [...detail.stages].reverse().find((s) => s.status !== "QUEUED");
      setSelectedStageId((failed ?? lastDone ?? detail.stages[0]).stage_job_id);
    }
  }, [detail]);

  const activeStage = useMemo(() => {
    if (!detail) return null;
    return detail.stages.find((s) => s.stage_job_id === selectedStageId) ?? detail.stages[0] ?? null;
  }, [detail, selectedStageId]);

  const visibleLogs = useMemo(() => {
    if (showAllLogs || !activeStage) return logs;
    const filtered = logs.filter((entry) => entry.stage_job_id === activeStage.stage_job_id);
    return filtered.length > 0 ? filtered : logs;
  }, [logs, showAllLogs, activeStage]);

  const stageArtifacts = useMemo(() => {
    if (!detail || !activeStage) return [];
    return detail.artifacts.filter((a) => a.stage_job_id === activeStage.stage_job_id);
  }, [detail, activeStage]);

  const bannerInfo = useMemo(() => {
    if (!detail) return null;
    const doneCount = detail.stages.filter((s) => s.status === "SUCCEEDED" || s.status === "SKIPPED").length;
    const running = detail.stages.find((s) => s.status === "RUNNING");
    if (running) {
      const meta = STAGE_META[running.stage_name];
      return {
        tone: "running",
        text: `正在执行第 ${running.ordinal}/${detail.stages.length} 步：${meta?.title ?? running.stage_name} — ${meta?.goal ?? ""}`,
      };
    }
    if (detail.status === "SUCCEEDED") {
      return {
        tone: "ok",
        text: `全部 ${doneCount}/${detail.stages.length} 阶段执行完成 · 点击任意步骤查看本步产出与日志`,
      };
    }
    if (detail.status === "FAILED") {
      return {
        tone: "err",
        text: `执行中断于第 ${doneCount + 1} 步：${detail.error?.message ?? "请查看失败阶段日志"}`,
      };
    }
    return { tone: "", text: `任务状态：${statusLabel(detail.display_status)}` };
  }, [detail]);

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
          <h2 style={{ margin: 0 }}>分析任务 ({jobs.length})</h2>
          <button className="btn" onClick={onRefreshJobs}>
            刷新
          </button>
        </div>
        {jobs.length === 0 ? (
          <p className="muted">暂无任务，请前往「项目管理」开始分析。</p>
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
                {job.retry_of_job_id ? " · 重试" : ""}
              </div>
            </div>
          ))
        )}
      </div>

      <div className="card">
        {error && <div className="error-banner">{error}</div>}
        {!detail ? (
          <p className="muted">选择左侧任务查看五阶段流水线执行过程。</p>
        ) : (
          <>
            <div className="row-between">
              <div>
                <h2 style={{ margin: 0 }}>
                  {detail.request.name}{" "}
                  <span className={badgeClass(detail.display_status)}>{statusLabel(detail.display_status)}</span>
                </h2>
                <div className="muted" style={{ marginTop: 4 }} title={`链路：${detail.trace_id} | 任务：${detail.job_id}`}>
                  版本对比：{detail.request.source.base_commit.slice(0, 8)} → {detail.request.source.target_commit.slice(0, 8)}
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

            {bannerInfo && (
              <div className={`status-banner ${bannerInfo.tone}`}>
                <div>
                  {bannerInfo.tone === "running" && <span className="pulse-dot" />}
                  <strong>{bannerInfo.text}</strong>
                </div>
                {formatDuration(detail.started_at, detail.finished_at) && (
                  <span className="muted">总耗时 {formatDuration(detail.started_at, detail.finished_at)}</span>
                )}
              </div>
            )}

            <div className="stage-flow">
              {detail.stages.map((st) => {
                const meta = STAGE_META[st.stage_name];
                const isActive = activeStage?.stage_job_id === st.stage_job_id;
                const dur = formatDuration(st.started_at, st.finished_at);
                return (
                  <button
                    type="button"
                    key={st.stage_job_id}
                    className={`stage-node ${isActive ? "active" : ""} ${st.status === "RUNNING" ? "running" : ""}`}
                    onClick={() => {
                      setSelectedStageId(st.stage_job_id);
                      setShowAllLogs(false);
                    }}
                  >
                    <div className="stage-node-head">
                      <span className="stage-step-idx">0{st.ordinal}</span>
                      <span className={badgeClass(st.status)}>{statusLabel(st.status)}</span>
                    </div>
                    <div className="stage-name">{meta?.title ?? st.stage_name}</div>
                    <div className="stage-summary">{summarizeStageResult(st)}</div>
                    {dur && <div className="muted" style={{ marginTop: 4 }}>{dur}</div>}
                  </button>
                );
              })}
            </div>

            {activeStage && (
              <div className="stage-focus">
                <div className="row-between">
                  <strong>
                    第 {activeStage.ordinal} 步 · {STAGE_META[activeStage.stage_name]?.title ?? activeStage.stage_name}
                  </strong>
                  <span className={badgeClass(activeStage.status)}>{statusLabel(activeStage.status)}</span>
                </div>
                <div className="stage-focus-grid">
                  <div className="stage-kv">
                    <div className="stage-kv-label">本步做什么</div>
                    <div className="stage-kv-val">{STAGE_META[activeStage.stage_name]?.goal ?? "执行阶段任务"}</div>
                  </div>
                  <div className="stage-kv">
                    <div className="stage-kv-label">本步结果</div>
                    <div className="stage-kv-val">{summarizeStageResult(activeStage)}</div>
                  </div>
                </div>
                {stageArtifacts.length > 0 && (
                  <div className="chip-list" style={{ marginTop: 10 }}>
                    {stageArtifacts.map((art) => (
                      <a
                        key={art.artifact_id}
                        className="chip chip-refreshed"
                        href={api.artifactDownloadUrl(art.artifact_id)}
                        style={{ textDecoration: "none" }}
                      >
                        产物：{art.filename}
                      </a>
                    ))}
                  </div>
                )}
              </div>
            )}

            {detail.error && (
              <div className="error-banner">
                <strong>{detail.error.code}</strong>：{detail.error.message}
              </div>
            )}

            <div className="row-between" style={{ marginBottom: 8 }}>
              <h2 style={{ margin: 0 }}>
                {showAllLogs || !activeStage
                  ? `全流程日志 (${logs.length})`
                  : `${STAGE_META[activeStage.stage_name]?.title ?? activeStage.stage_name} · 阶段日志 (${visibleLogs.length})`}
              </h2>
              <button className="btn" onClick={() => setShowAllLogs((v) => !v)}>
                {showAllLogs ? "仅看选中阶段" : "查看全部日志"}
              </button>
            </div>
            <div className="log-box">
              {visibleLogs.length === 0
                ? "等待阶段输出..."
                : visibleLogs.map((entry) => `[${entry.ts.slice(11, 19)}] ${entry.message}`).join("\n")}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
