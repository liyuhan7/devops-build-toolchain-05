import React, { useEffect, useState } from "react";
import { api } from "./api";
import { JobsPage } from "./pages/JobsPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { RepairPage } from "./pages/RepairPage";
import { ReportPage } from "./pages/ReportPage";
import type { AnalysisReport, PipelineJob, ProjectRecord } from "./types";

type TabKey = "projects" | "jobs" | "report" | "repair";

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabKey>("projects");
  const [localImportRoot, setLocalImportRoot] = useState("host");
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [jobs, setJobs] = useState<PipelineJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [report, setReport] = useState<AnalysisReport | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);

  const refreshProjects = async () => {
    const res = await api.listProjects();
    setProjects(res.items);
  };

  const refreshJobs = async () => {
    const res = await api.listJobs();
    setJobs(res.items);
    if (!selectedJobId && res.items.length > 0) {
      setSelectedJobId(res.items[0].job_id);
    }
  };

  useEffect(() => {
    api
      .health()
      .then((h) => setLocalImportRoot(h.local_import_root))
      .catch(() => {});
    refreshProjects().catch(() => {});
    refreshJobs().catch(() => {});
  }, []);

  useEffect(() => {
    if ((tab !== "report" && tab !== "repair") || !selectedJobId) return;
    setReportError(null);
    api
      .getJobReport(selectedJobId)
      .then((data) => setReport(data))
      .catch((err) => {
        setReport(null);
        setReportError(err instanceof Error ? err.message : "加载报告失败");
      });
  }, [tab, selectedJobId]);

  const handleStartJob = async (projectId: string) => {
    const job = await api.createJob({ project_id: projectId });
    await refreshJobs();
    setSelectedJobId(job.job_id);
    setTab("jobs");
  };

  return (
    <>
      <header className="topbar">
        <div className="brand">DevOps Build Toolchain · 构建依赖检测与修复平台</div>
        <nav className="nav">
          <button className={tab === "projects" ? "active" : ""} onClick={() => setTab("projects")}>
            项目管理
          </button>
          <button className={tab === "jobs" ? "active" : ""} onClick={() => setTab("jobs")}>
            任务执行
          </button>
          <button className={tab === "report" ? "active" : ""} onClick={() => setTab("report")}>
            检测报告
          </button>
          <button className={tab === "repair" ? "active" : ""} onClick={() => setTab("repair")}>
            修复详情
          </button>
        </nav>
      </header>
      <main className="container">
        {tab === "projects" && (
          <ProjectsPage
            projects={projects}
            localImportRoot={localImportRoot}
            onCreated={refreshProjects}
            onStartJob={handleStartJob}
          />
        )}
        {tab === "jobs" && (
          <JobsPage
            jobs={jobs}
            selectedJobId={selectedJobId}
            onSelectJob={setSelectedJobId}
            onRefreshJobs={refreshJobs}
            onOpenReport={() => setTab("report")}
          />
        )}
        {tab === "report" && (
          <ReportPage
            report={report}
            loadingError={reportError}
            onGoRepair={() => setTab("repair")}
          />
        )}
        {tab === "repair" && <RepairPage report={report} loadingError={reportError} />}
      </main>
    </>
  );
};
