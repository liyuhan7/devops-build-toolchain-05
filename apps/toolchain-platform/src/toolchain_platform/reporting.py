"""统一用户可读分析报告生成器：输出结构化 JSON 与转义安全的独立 HTML 报告。"""

from __future__ import annotations

import html
from typing import Any


def build_json_report(job: dict[str, Any]) -> dict[str, Any]:
    """汇总流水线任务各阶段产出，形成面向前端与命令行消费的统一分析报告。"""
    outcome = job.get("outcome") or {}
    req = job.get("request") or {}
    source = req.get("source") or {}
    analysis = outcome.get("analysis") or {}
    repair = outcome.get("repair") or {}
    verification = outcome.get("verification") or {}
    findings = analysis.get("findings") or []

    missing_count = sum(1 for item in findings if item.get("category") == "MISSING")
    redundant_count = sum(1 for item in findings if item.get("category") == "REDUNDANT")

    return {
        "schema_version": "toolchain-report-1",
        "trace_id": job["trace_id"],
        "job_id": job["job_id"],
        "project_id": job["project_id"],
        "project_name": req.get("name", ""),
        "execution_status": job["status"],
        "display_status": job["display_status"],
        "base_commit": source.get("base_commit", ""),
        "target_commit": source.get("target_commit", ""),
        "configuration_id": outcome.get("configuration_id", ""),
        "project_image_id": outcome.get("project_image_id", ""),
        "analyzer_image_id": outcome.get("analyzer_image_id", ""),
        "analysis_mode": analysis.get("analysis_mode", "not_run"),
        "fallback_reason": analysis.get("fallback_reason"),
        "reused_targets": analysis.get("reused_targets", []),
        "refreshed_targets": analysis.get("refreshed_targets", []),
        "summary": {
            "missing_count": missing_count,
            "redundant_count": redundant_count,
            "repair_status": repair.get("status", "NOT_RUN"),
            "verification_outcome": verification.get("outcome", "NOT_RUN"),
        },
        "findings": findings,
        "delta": analysis.get("delta", {"introduced": [], "resolved": [], "unchanged": []}),
        "process_trace": outcome.get("process_trace") or {},
        "repair": repair,
        "verification": verification,
        "stages": job.get("stages", []),
        "artifacts": job.get("artifacts", []),
        "cleanup": outcome.get("cleanup", {}),
        "error": job.get("error"),
        "created_at": job.get("created_at"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
    }


def render_html_report(report: dict[str, Any]) -> str:
    """渲染独立单文件 HTML 报告，所有项目文本、路径与补丁内容均严格 HTML 转义。"""
    esc = html.escape
    summary = report["summary"]
    findings_rows = "".join(
        f"<tr><td>{esc(str(f.get('category', '')))}</td>"
        f"<td><code>{esc(str(f.get('target', '')))}</code></td>"
        f"<td><code>{esc(str(f.get('dependency', '')))}</code></td></tr>"
        for f in report.get("findings", [])
    ) or '<tr><td colspan="3">无依赖缺陷</td></tr>'

    stage_rows = "".join(
        f"<tr><td>{esc(str(s.get('ordinal', '')))}</td>"
        f"<td>{esc(str(s.get('stage_name', '')))}</td>"
        f"<td><code>{esc(str(s.get('stage_job_id', '')))}</code></td>"
        f"<td>{esc(str(s.get('status', '')))}</td></tr>"
        for s in report.get("stages", [])
    )

    patch_text = str((report.get("repair") or {}).get("unified_diff") or "(无补丁)")
    gates = (report.get("verification") or {}).get("gates") or {}
    gate_badges = " ".join(
        f"<span class='badge {'ok' if passed else 'fail'}'>{esc(name)}: {'通过' if passed else '未通过'}</span>"
        for name, passed in gates.items()
    ) or "<span class='badge'>未执行修复验证</span>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>构建依赖分析报告 - {esc(str(report.get('project_name', '')))}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px auto; max-width: 980px; color: #0f172a; background: #f8fafc; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px 20px; margin-bottom: 16px; }}
  .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }}
  .metric {{ background: #f1f5f9; border-radius: 8px; padding: 12px; }}
  .metric strong {{ display: block; font-size: 22px; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th, td {{ border-bottom: 1px solid #e2e8f0; padding: 8px; text-align: left; font-size: 13px; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 14px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
  .badge {{ display: inline-block; padding: 3px 8px; border-radius: 999px; font-size: 12px; margin-right: 6px; background: #e2e8f0; }}
  .badge.ok {{ background: #dcfce7; color: #166534; }}
  .badge.fail {{ background: #fee2e2; color: #991b1b; }}
</style>
</head>
<body>
  <div class="card">
    <h1>构建依赖分析报告 · {esc(str(report.get('project_name', '')))}</h1>
    <p>状态：<strong>{esc(str(report.get('execution_status', '')))}</strong> ｜ Trace：<code>{esc(str(report.get('trace_id', '')))}</code> ｜ Job：<code>{esc(str(report.get('job_id', '')))}</code></p>
    <p>提交区间：<code>{esc(str(report.get('base_commit', ''))[:12])}</code> → <code>{esc(str(report.get('target_commit', ''))[:12])}</code> ｜ 分析模式：<code>{esc(str(report.get('analysis_mode', '')))}</code></p>
    <div class="grid">
      <div class="metric">缺失依赖 (MD)<strong>{int(summary.get('missing_count', 0))}</strong></div>
      <div class="metric">冗余依赖 (RD)<strong>{int(summary.get('redundant_count', 0))}</strong></div>
      <div class="metric">修复规划<strong>{esc(str(summary.get('repair_status', '')))}</strong></div>
      <div class="metric">门禁复验<strong>{esc(str(summary.get('verification_outcome', '')))}</strong></div>
    </div>
  </div>
  <div class="card">
    <h2>阶段执行轨迹</h2>
    <table><thead><tr><th>#</th><th>阶段</th><th>Stage Job ID</th><th>状态</th></tr></thead><tbody>{stage_rows}</tbody></table>
  </div>
  <div class="card">
    <h2>依赖检测清单</h2>
    <table><thead><tr><th>类型</th><th>目标文件</th><th>依赖项</th></tr></thead><tbody>{findings_rows}</tbody></table>
  </div>
  <div class="card">
    <h2>修复补丁与门禁结果</h2>
    <p>{gate_badges}</p>
    <pre>{esc(patch_text)}</pre>
  </div>
</body>
</html>
"""
