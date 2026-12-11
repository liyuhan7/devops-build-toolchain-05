import React, { useState } from "react";
import { api } from "../api";
import type { DraftMode, ProjectRecord, ProjectSpec } from "../types";

interface Props {
  projects: ProjectRecord[];
  localImportRoot: string;
  onCreated: () => Promise<void>;
  onStartJob: (projectId: string) => Promise<void>;
}

function splitArgs(input: string): string[] {
  return input
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

export const ProjectsPage: React.FC<Props> = ({
  projects,
  localImportRoot,
  onCreated,
  onStartJob,
}) => {
  const [name, setName] = useState("demo-c-project");
  const [repoKind, setRepoKind] = useState<"https_git" | "local_git">("https_git");
  const [locator, setLocator] = useState("https://github.com/example/project.git");
  const [baseCommit, setBaseCommit] = useState("");
  const [targetCommit, setTargetCommit] = useState("");
  const [workdir, setWorkdir] = useState(".");
  const [cleanCmd, setCleanCmd] = useState("make clean");
  const [buildCmd, setBuildCmd] = useState("make -j1 all");
  const [testCmd, setTestCmd] = useState("make check");
  const [draftMode, setDraftMode] = useState<DraftMode>("auto");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const spec: ProjectSpec = {
        schema_version: "toolchain-project-1",
        name: name.trim(),
        repository: { kind: repoKind, locator: locator.trim() },
        source: { base_commit: baseCommit.trim(), target_commit: targetCommit.trim() },
        build: {
          system: "gnu_make",
          workdir: workdir.trim() || ".",
          clean_command: cleanCmd.trim() ? splitArgs(cleanCmd) : null,
          command: splitArgs(buildCmd),
          test_command: splitArgs(testCmd),
          timeout_seconds: 600,
        },
        draft: {
          mode: draftMode,
          documents: ["README.md"],
          dockerfile_path: draftMode === "existing_dockerfile" ? "Dockerfile" : null,
          iteration_limit: 6,
        },
        repair: { enabled: true, scope: "current_missing" },
        validation: { shadow_full_check: false },
      };
      await api.createProject(spec);
      await onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建项目失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid-2">
      <div className="card">
        <h2>新建分析项目</h2>
        {error && <div className="error-banner">{error}</div>}
        <form onSubmit={handleSubmit}>
          <div className="field">
            <label>项目名称</label>
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </div>
          <div className="field">
            <label>仓库来源</label>
            <select
              value={repoKind}
              onChange={(e) => setRepoKind(e.target.value as "https_git" | "local_git")}
            >
              <option value="https_git">远端 HTTPS Git</option>
              <option value="local_git">服务端本地 Git（根目录：{localImportRoot}）</option>
            </select>
          </div>
          <div className="field">
            <label>仓库地址 / 路径</label>
            <input value={locator} onChange={(e) => setLocator(e.target.value)} required />
          </div>
          <div className="field">
            <label>基准提交 (Base Commit · 40位 SHA)</label>
            <input
              value={baseCommit}
              onChange={(e) => setBaseCommit(e.target.value)}
              placeholder="40位小写十六进制 SHA"
              required
            />
          </div>
          <div className="field">
            <label>目标提交 (Target Commit · 40位 SHA)</label>
            <input
              value={targetCommit}
              onChange={(e) => setTargetCommit(e.target.value)}
              placeholder="40位小写十六进制 SHA"
              required
            />
          </div>
          <div className="field">
            <label>构建工作目录</label>
            <input value={workdir} onChange={(e) => setWorkdir(e.target.value)} />
          </div>
          <div className="field">
            <label>清理命令（可留空）</label>
            <input value={cleanCmd} onChange={(e) => setCleanCmd(e.target.value)} />
          </div>
          <div className="field">
            <label>构建命令 (GNU Make)</label>
            <input value={buildCmd} onChange={(e) => setBuildCmd(e.target.value)} required />
          </div>
          <div className="field">
            <label>测试命令</label>
            <input value={testCmd} onChange={(e) => setTestCmd(e.target.value)} required />
          </div>
          <div className="field">
            <label>DRAFT 环境模式</label>
            <select value={draftMode} onChange={(e) => setDraftMode(e.target.value as DraftMode)}>
              <option value="auto">在线自动生成与迭代 (auto)</option>
              <option value="existing_dockerfile">使用仓库现有 Dockerfile</option>
              <option value="replay">离线候选重放 (replay)</option>
            </select>
          </div>
          <button className="btn btn-primary" type="submit" disabled={submitting}>
            {submitting ? "保存中..." : "保存项目"}
          </button>
        </form>
      </div>

      <div className="card">
        <h2>已配置项目 ({projects.length})</h2>
        {projects.length === 0 ? (
          <p className="muted">暂无项目，请在左侧填写 Git 仓库与构建命令创建。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>名称</th>
                <th>仓库位置</th>
                <th>构建命令</th>
                <th>模式</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.project_id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div className="muted" title={`配置版本 v${p.config_version}`}>
                      {p.config.source.base_commit.slice(0, 7)} → {p.config.source.target_commit.slice(0, 7)}
                    </div>
                  </td>
                  <td style={{ maxWidth: 240, wordBreak: "break-all" }}>{p.repository_locator}</td>
                  <td>
                    <code>{p.config.build.command.join(" ")}</code>
                  </td>
                  <td>
                    <span className="badge">{p.config.draft.mode}</span>
                  </td>
                  <td>
                    <button className="btn btn-primary" onClick={() => onStartJob(p.project_id)}>
                      开始分析
                    </button>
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
