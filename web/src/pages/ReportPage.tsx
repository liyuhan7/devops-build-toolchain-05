import React, { useState } from "react";
import { api } from "../api";
import type { AnalysisReport } from "../types";

interface Props {
  report: AnalysisReport | null;
  loadingError: string | null;
  onGoRepair: () => void;
}

export const ReportPage: React.FC<Props> = ({ report, loadingError, onGoRepair }) => {
  const [filter, setFilter] = useState<"ALL" | "MISSING" | "REDUNDANT">("ALL");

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
        <p className="muted">请在「任务执行」中选择一个已结束的任务查看检测报告。</p>
      </div>
    );
  }

  const findings = report.findings.filter((f) => filter === "ALL" || f.category === filter);

  return (
    <div>
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <h2 style={{ margin: 0 }}>{report.project_name} · 构建依赖检测报告</h2>
          <div className="muted" style={{ marginTop: 4 }}>
            分析模式：<strong>{report.analysis_mode}</strong>
            {report.fallback_reason ? `（回退原因：${report.fallback_reason}）` : ""}
            {" · "}复用目标 {report.reused_targets.length} 个 / 刷新目标 {report.refreshed_targets.length} 个
          </div>
        </div>
        <div className="row">
          <a className="btn" href={api.htmlReportUrl(report.job_id)} target="_blank" rel="noreferrer">
            打开独立 HTML 报告
          </a>
          <button className="btn btn-primary" onClick={onGoRepair}>
            查看修复补丁
          </button>
        </div>
      </div>

      <div className="grid-4">
        <div className="metric">
          <div className="metric-label">缺失依赖 (MD)</div>
          <div className="metric-val">{report.summary.missing_count}</div>
        </div>
        <div className="metric">
          <div className="metric-label">冗余依赖 (RD)</div>
          <div className="metric-val">{report.summary.redundant_count}</div>
        </div>
        <div className="metric">
          <div className="metric-label">新增缺陷 (Introduced)</div>
          <div className="metric-val">{report.delta.introduced.length}</div>
        </div>
        <div className="metric">
          <div className="metric-label">门禁复验结论</div>
          <div className="metric-val" style={{ fontSize: 18 }}>
            {report.summary.verification_outcome}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="row-between" style={{ marginBottom: 10 }}>
          <h2 style={{ margin: 0 }}>依赖缺陷明细 ({findings.length})</h2>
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
          <p className="muted">当前筛选条件下无依赖缺陷。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>类别</th>
                <th>构建目标</th>
                <th>依赖文件</th>
              </tr>
            </thead>
            <tbody>
              {findings.map((f, idx) => (
                <tr key={`${f.category}-${f.target}-${f.dependency}-${idx}`}>
                  <td>
                    <span className={`badge ${f.category === "MISSING" ? "badge-err" : "badge-warn"}`}>
                      {f.category}
                    </span>
                  </td>
                  <td>
                    <code>{f.target}</code>
                  </td>
                  <td>
                    <code>{f.dependency}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};
