import React from "react";
import { api } from "../api";
import type { AnalysisReport } from "../types";

const GATE_LABELS: Record<string, string> = {
  patch_applies: "补丁应用",
  fresh_build: "全新构建",
  project_test: "功能测试",
  noop_make: "空跑对照",
  header_freshness: "头文件增量验证",
  full_recheck: "全量复检无缺失",
};

interface Props {
  report: AnalysisReport | null;
  loadingError: string | null;
}

export const RepairPage: React.FC<Props> = ({ report, loadingError }) => {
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
        <p className="muted">请在「任务执行」中选择已结束的任务查看修复补丁与门禁验证。</p>
      </div>
    );
  }

  const diffLines = (report.repair.unified_diff || "").split("\n");
  const gates = Object.entries(report.verification.gates || {});

  return (
    <div>
      <div className="card">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0 }}>修复补丁与门禁验证</h2>
            <div className="muted" style={{ marginTop: 4 }}>
              规划状态：{report.repair.status || "NOT_RUN"}
              {report.repair.reason_code ? `（${report.repair.reason_code}）` : ""}
              {" · "}复验结论：{report.verification.outcome || "NOT_RUN"}
              {report.verification.rolled_back ? "（已自动回滚副本）" : ""}
            </div>
          </div>
          {report.artifacts
            .filter((a) => a.kind === "REPAIR_PATCH")
            .map((patchArt) => (
              <a
                key={patchArt.artifact_id}
                className="btn btn-primary"
                href={api.artifactDownloadUrl(patchArt.artifact_id)}
              >
                下载补丁 ({patchArt.filename})
              </a>
            ))}
        </div>

        <div className="row" style={{ flexWrap: "wrap", marginTop: 14 }}>
          {gates.length === 0 ? (
            <span className="badge">未触发修复验证</span>
          ) : (
            gates.map(([key, ok]) => (
              <span key={key} className={`badge ${ok ? "badge-ok" : "badge-err"}`}>
                {GATE_LABELS[key] ?? key}：{ok ? "通过" : "未通过"}
              </span>
            ))
          )}
        </div>
      </div>

      <div className="card">
        <h2>Patch Diff</h2>
        {!report.repair.unified_diff ? (
          <p className="muted">{report.repair.message || "无生成的修复补丁。"}</p>
        ) : (
          <div className="diff-box">
            {diffLines.map((line, i) => {
              const cls =
                line.startsWith("+") && !line.startsWith("+++")
                  ? "diff-add"
                  : line.startsWith("-") && !line.startsWith("---")
                  ? "diff-del"
                  : line.startsWith("@@")
                  ? "diff-hunk"
                  : "";
              return (
                <div key={i} className={cls}>
                  {line || " "}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="card">
        <h2>可下载运行产物 ({report.artifacts.length})</h2>
        {report.artifacts.length === 0 ? (
          <p className="muted">暂无可下载产物。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>类型</th>
                <th>文件名</th>
                <th>SHA256</th>
                <th>大小</th>
                <th>下载</th>
              </tr>
            </thead>
            <tbody>
              {report.artifacts.map((art) => (
                <tr key={art.artifact_id}>
                  <td>
                    <span className="badge">{art.kind}</span>
                  </td>
                  <td>{art.filename}</td>
                  <td>
                    <code>{art.sha256.slice(0, 16)}...</code>
                  </td>
                  <td>{art.size_bytes} B</td>
                  <td>
                    <a className="btn" href={api.artifactDownloadUrl(art.artifact_id)}>
                      下载
                    </a>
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
