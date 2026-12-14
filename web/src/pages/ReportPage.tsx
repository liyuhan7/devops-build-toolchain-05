import React, { useMemo, useState } from "react";
import { api } from "../api";
import type { AnalysisReport, TargetComparison } from "../types";

const MODE_LABELS: Record<string, string> = {
  incremental: "增量复用分析",
  full_fallback: "安全回退全量",
  not_run: "未执行",
};

const FALLBACK_LABELS: Record<string, string> = {
  BASELINE_UNAVAILABLE: "基准基线不完整，自动切换全量核验以确保准确",
  COST_THRESHOLD_EXCEEDED: "受影响目标比例过高，自动切换全量分析",
  POLICY_FULL: "按项目配置执行全量分析",
};

const VERIFY_LABELS: Record<string, string> = {
  ACCEPTED: "6/6 门禁通过",
  REJECTED: "门禁未通过",
  NOT_RUN: "未触发修复验证",
};

interface Props {
  report: AnalysisReport | null;
  loadingError: string | null;
  onGoRepair: () => void;
}

export const ReportPage: React.FC<Props> = ({ report, loadingError, onGoRepair }) => {
  const [filter, setFilter] = useState<"ALL" | "MISSING" | "REDUNDANT">("ALL");
  const [showAllTargets, setShowAllTargets] = useState(false);
  const [showCleanCompares, setShowCleanCompares] = useState(false);

  const comparisons = useMemo<TargetComparison[]>(() => {
    if (!report) return [];
    const fromTrace = report.process_trace?.target_comparisons;
    if (fromTrace && fromTrace.length > 0) return fromTrace;

    // 报告未附带完整目标对照表时，按 findings 构造缺陷目标最小视图
    const grouped = new Map<string, { missing: string[]; redundant: string[] }>();
    for (const f of report.findings) {
      const slot = grouped.get(f.target) ?? { missing: [], redundant: [] };
      if (f.category === "MISSING") slot.missing.push(f.dependency);
      if (f.category === "REDUNDANT") slot.redundant.push(f.dependency);
      grouped.set(f.target, slot);
    }
    return Array.from(grouped.entries()).map(([target, slot]) => ({
      target,
      actual_deps: slot.missing,
      declared_deps: slot.redundant,
      missing: slot.missing,
      redundant: slot.redundant,
      reused: report.reused_targets.includes(target),
    }));
  }, [report]);

  if (loadingError) {
    return (
      <div className="card">
        <div className="error-banner">{loadingError}</div>
      </div>
    );
  }
  if (!report) {
    return (
      <div className="card">
        <p className="muted">请先在「任务执行」中选择已完成的任务查看检测报告。</p>
      </div>
    );
  }

  const findings = report.findings.filter((f) => filter === "ALL" || f.category === filter);
  const reusedCount = report.reused_targets.length;
  const refreshedCount = report.refreshed_targets.length;
  const totalTargets = reusedCount + refreshedCount;
  const reusedPct = totalTargets > 0 ? Math.round((reusedCount / totalTargets) * 100) : 0;

  const changedFiles = [
    ...(report.process_trace?.changed_files?.added ?? []).map((f) => `+ ${f}`),
    ...(report.process_trace?.changed_files?.modified ?? []).map((f) => `~ ${f}`),
    ...(report.process_trace?.changed_files?.deleted ?? []).map((f) => `- ${f}`),
  ];

  const defectTargets = comparisons.filter((c) => c.missing.length > 0 || c.redundant.length > 0);
  const cleanTargets = comparisons.filter((c) => c.missing.length === 0 && c.redundant.length === 0);
  const visibleRefreshed = showAllTargets ? report.refreshed_targets : report.refreshed_targets.slice(0, 8);

  return (
    <div>
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <h2 style={{ margin: 0 }}>{report.project_name} · 依赖检测报告</h2>
          <div className="muted" style={{ marginTop: 4 }}>
            版本区间：{report.base_commit.slice(0, 8)} → {report.target_commit.slice(0, 8)} ·{" "}
            <strong>{MODE_LABELS[report.analysis_mode] ?? report.analysis_mode}</strong>
          </div>
        </div>
        <div className="row">
          <a className="btn" href={api.htmlReportUrl(report.job_id)} target="_blank" rel="noreferrer">
            独立 HTML 报告
          </a>
          <button className="btn btn-primary" onClick={onGoRepair}>
            查看修复与门禁
          </button>
        </div>
      </div>

      <div className="grid-4">
        <div className="metric">
          <div className="metric-label">缺失依赖</div>
          <div className="metric-val" style={{ color: report.summary.missing_count > 0 ? "#b91c1c" : "#15803d" }}>
            {report.summary.missing_count}
          </div>
        </div>
        <div className="metric">
          <div className="metric-label">冗余依赖</div>
          <div className="metric-val" style={{ color: report.summary.redundant_count > 0 ? "#b45309" : "#15803d" }}>
            {report.summary.redundant_count}
          </div>
        </div>
        <div className="metric">
          <div className="metric-label">本次提交新增</div>
          <div className="metric-val">{report.delta.introduced.length}</div>
        </div>
        <div className="metric">
          <div className="metric-label">修复门禁结论</div>
          <div className="metric-val" style={{ fontSize: 18 }}>
            {VERIFY_LABELS[report.summary.verification_outcome] ?? report.summary.verification_outcome}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="row-between">
          <h2 style={{ margin: 0 }}>增量分析过程</h2>
          <span className={`badge ${report.analysis_mode === "incremental" ? "badge-ok" : "badge-warn"}`}>
            {MODE_LABELS[report.analysis_mode] ?? report.analysis_mode}
          </span>
        </div>

        {report.fallback_reason && (
          <div className="status-banner" style={{ marginTop: 10, background: "#fffbeb", borderColor: "#fde68a", color: "#92400e" }}>
            <span>回退原因：{FALLBACK_LABELS[report.fallback_reason] ?? report.fallback_reason}</span>
          </div>
        )}

        {changedFiles.length > 0 && (
          <div style={{ marginTop: 10 }}>
            <div className="muted">本次版本变更文件</div>
            <div className="chip-list">
              {changedFiles.map((cf) => (
                <span key={cf} className="chip chip-changed">
                  {cf}
                </span>
              ))}
            </div>
          </div>
        )}

        {totalTargets > 0 && (
          <div style={{ marginTop: 12 }}>
            <div className="row-between muted">
              <span>复用基线目标：{reusedCount} 个（{reusedPct}%）</span>
              <span>重新扫描目标：{refreshedCount} 个</span>
            </div>
            <div className="reuse-track">
              <div className="reuse-seg-reused" style={{ width: `${reusedPct}%` }} />
              <div className="reuse-seg-refreshed" style={{ width: `${100 - reusedPct}%` }} />
            </div>
            <div className="chip-list">
              {report.reused_targets.map((t) => (
                <span key={`r-${t}`} className="chip chip-reused">
                  复用 · {t}
                </span>
              ))}
              {visibleRefreshed.map((t) => (
                <span key={`f-${t}`} className="chip chip-refreshed">
                  重扫 · {t}
                </span>
              ))}
              {report.refreshed_targets.length > 8 && (
                <button
                  type="button"
                  className="preset-btn"
                  onClick={() => setShowAllTargets((v) => !v)}
                >
                  {showAllTargets ? "收起目标" : `展开其余 ${report.refreshed_targets.length - 8} 个`}
                </button>
              )}
            </div>
          </div>
        )}
      </div>

      {defectTargets.length > 0 && (
        <div className="card">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <h2 style={{ margin: 0 }}>
              缺陷差集对照（实际读取 vs Make 声明 · 仅展开 {defectTargets.length} 个异常目标）
            </h2>
            {cleanTargets.length > 0 && (
              <button
                type="button"
                className="btn"
                onClick={() => setShowCleanCompares((v) => !v)}
              >
                {showCleanCompares ? "隐藏正常目标" : `查看其余 ${cleanTargets.length} 个一致目标`}
              </button>
            )}
          </div>

          {(showCleanCompares ? [...defectTargets, ...cleanTargets] : defectTargets).map((item) => {
            const matchedCount = item.actual_deps.filter((d) => item.declared_deps.includes(d)).length;
            return (
              <div key={item.target} className="compare-card">
                <div className="row-between">
                  <div>
                    <strong><code>{item.target}</code></strong>
                    {matchedCount > 0 && (
                      <span className="muted" style={{ marginLeft: 10 }}>
                        一致依赖 {matchedCount} 项
                      </span>
                    )}
                  </div>
                  <div className="row">
                    {item.missing.length > 0 && (
                      <span className="badge badge-err">缺失 {item.missing.length}</span>
                    )}
                    {item.redundant.length > 0 && (
                      <span className="badge badge-warn">冗余 {item.redundant.length}</span>
                    )}
                    {item.missing.length === 0 && item.redundant.length === 0 && (
                      <span className="badge badge-ok">声明一致</span>
                    )}
                  </div>
                </div>

                {(item.missing.length > 0 || item.redundant.length > 0) && (
                  <div className="compare-cols">
                    <div className="compare-col">
                      <div className="compare-col-title">构建实际读取（strace）</div>
                      {item.missing.length === 0 ? (
                        <div className="muted">无未声明读取</div>
                      ) : (
                        item.missing.map((dep) => (
                          <div key={`m-${dep}`} className="dep-row missing">
                            <span>{dep}</span>
                            <span>缺失声明</span>
                          </div>
                        ))
                      )}
                    </div>
                    <div className="compare-col">
                      <div className="compare-col-title">Makefile 显式声明</div>
                      {item.redundant.length === 0 ? (
                        <div className="muted">无冗余声明</div>
                      ) : (
                        item.redundant.map((dep) => (
                          <div key={`r-${dep}`} className="dep-row redundant">
                            <span>{dep}</span>
                            <span>本次未读取</span>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="card">
        <div className="row-between" style={{ marginBottom: 10 }}>
          <h2 style={{ margin: 0 }}>依赖缺陷清单 ({findings.length})</h2>
          <div className="row">
            {(["ALL", "MISSING", "REDUNDANT"] as const).map((k) => (
              <button
                key={k}
                className={`btn ${filter === k ? "btn-primary" : ""}`}
                onClick={() => setFilter(k)}
              >
                {k === "ALL" ? "全部" : k === "MISSING" ? "缺失依赖" : "冗余依赖"}
              </button>
            ))}
          </div>
        </div>
        {findings.length === 0 ? (
          <p className="muted">当前筛选下无依赖缺陷。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>类型</th>
                <th>构建目标</th>
                <th>依赖文件</th>
              </tr>
            </thead>
            <tbody>
              {findings.map((f, idx) => (
                <tr key={`${f.category}-${f.target}-${f.dependency}-${idx}`}>
                  <td>
                    <span className={`badge ${f.category === "MISSING" ? "badge-err" : "badge-warn"}`}>
                      {f.category === "MISSING" ? "缺失依赖" : "冗余依赖"}
                    </span>
                  </td>
                  <td><code>{f.target}</code></td>
                  <td><code>{f.dependency}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};
