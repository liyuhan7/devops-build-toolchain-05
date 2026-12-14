import React from "react";
import { api } from "../api";
import type { AnalysisReport, GateDetail } from "../types";

const DEFAULT_GATES: Array<{ key: string; label: string; okText: string; failText: string }> = [
  { key: "patch_applies", label: "1. 补丁应用", okText: "git apply 无冲突写入副本", failText: "补丁应用存在冲突" },
  { key: "fresh_build", label: "2. 全新构建", okText: "清理后全量编译通过", failText: "打补丁后构建失败" },
  { key: "project_test", label: "3. 功能测试", okText: "项目自有测试全部通过", failText: "功能测试未通过" },
  { key: "noop_make", label: "4. 空跑对照", okText: "未改源码无多余重编", failText: "空跑触发非预期重编" },
  { key: "header_freshness", label: "5. 头文件增量", okText: "触碰头文件后正确重编", failText: "触碰头文件未触发重编" },
  { key: "full_recheck", label: "6. 全量复检", okText: "复检确认缺失依赖归零", failText: "复检仍有残留缺失" },
];

const REPAIR_STATUS_LABELS: Record<string, string> = {
  PATCH_GENERATED: "已生成确定性补丁",
  REPAIR_REJECTED: "声明存在歧义 · 安全拒修",
  SKIPPED: "无需修复 · 已跳过",
  NOT_RUN: "未执行",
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
        <p className="muted">请先在「任务执行」中选择已完成任务查看修复补丁与门禁。</p>
      </div>
    );
  }

  const diffLines = (report.repair.unified_diff || "").split("\n");
  const rawGates = report.verification.gates || {};
  const hasGates = Object.keys(rawGates).length > 0 || (report.process_trace?.gate_details?.length ?? 0) > 0;

  const gateCards: GateDetail[] =
    report.process_trace?.gate_details && report.process_trace.gate_details.length > 0
      ? report.process_trace.gate_details
      : DEFAULT_GATES.filter((g) => g.key in rawGates).map((g) => ({
          key: g.key,
          label: g.label,
          passed: Boolean(rawGates[g.key]),
          summary: rawGates[g.key] ? g.okText : g.failText,
        }));

  const isRejected = report.repair.status === "REPAIR_REJECTED";

  return (
    <div>
      <div className="card">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0 }}>{report.project_name} · 修复补丁与六步验证门禁</h2>
            <div className="muted" style={{ marginTop: 4 }}>
              规划结论：<strong>{REPAIR_STATUS_LABELS[report.repair.status || "NOT_RUN"] ?? report.repair.status}</strong>
              {report.verification.rolled_back ? " · 已自动回滚隔离副本" : ""}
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

        {isRejected ? (
          <div className="status-banner" style={{ marginTop: 14, background: "#fffbeb", borderColor: "#fde68a", color: "#92400e" }}>
            <div>
              <strong>已触发安全拒修保护：</strong>
              {report.repair.message || "目标 Makefile 声明来源存在歧义或由配置脚本生成，已保持源码工作区不变。"}
            </div>
          </div>
        ) : !hasGates ? (
          <div className="status-banner" style={{ marginTop: 14 }}>
            <span>本次任务未触发修复验证流程。</span>
          </div>
        ) : (
          <div className="gate-grid">
            {gateCards.map((gate, idx) => (
              <div key={gate.key} className={`gate-card ${gate.passed ? "ok" : "err"}`}>
                <div className="gate-card-head">
                  <span>{gate.label.startsWith(`${idx + 1}.`) ? gate.label : `${idx + 1}. ${gate.label}`}</span>
                  <span className={`badge ${gate.passed ? "badge-ok" : "badge-err"}`}>
                    {gate.passed ? "通过" : "未通过"}
                  </span>
                </div>
                <div className="gate-card-summary">{gate.summary}</div>
              </div>
            ))}
          </div>
        )}
      </div>

      {report.repair.unified_diff && (
        <div className="card">
          <h2>Makefile 修复补丁</h2>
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
        </div>
      )}

      {report.artifacts.length > 0 && (
        <div className="card">
          <h2>可下载产物 ({report.artifacts.length})</h2>
          <table>
            <thead>
              <tr>
                <th>产物名称</th>
                <th>校验摘要 (SHA-256)</th>
                <th>大小</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {report.artifacts.map((art) => (
                <tr key={art.artifact_id}>
                  <td><strong>{art.filename}</strong></td>
                  <td><code>{art.sha256.slice(0, 16)}...</code></td>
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
        </div>
      )}
    </div>
  );
};
