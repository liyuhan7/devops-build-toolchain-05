import React, { useState } from "react";
import { api } from "../api";
import type { DraftMode, ProjectRecord, ProjectSpec } from "../types";

interface Props {
  projects: ProjectRecord[];
  localImportRoot: string;
  onCreated: () => Promise<void>;
  onStartJob: (projectId: string) => Promise<void>;
}

interface PresetItem {
  label: string;
  name: string;
  repoKind: "https_git" | "local_git";
  locator: string;
  baseCommit: string;
  targetCommit: string;
  workdir: string;
  cleanCmd: string;
  buildCmd: string;
  testCmd: string;
  draftMode: DraftMode;
}

const DEMO_PRESETS: PresetItem[] = [
  {
    label: "zlib 官方项目",
    name: "zlib",
    repoKind: "https_git",
    locator: "https://github.com/madler/zlib.git",
    baseCommit: "5be708b7cc8799c8b401e0864b66e5456fecc3ff",
    targetCommit: "358aaf67b33c3f87cbf03e6bd988507f896e05f6",
    workdir: ".",
    cleanCmd: "make clean",
    buildCmd: "make -j1 static",
    testCmd: "make teststatic",
    draftMode: "replay",
  },
  {
    label: "fzy 开源项目",
    name: "fzy",
    repoKind: "local_git",
    locator: "fixtures/e3/fzy",
    baseCommit: "c5a58462a694b071c4c4bbff17af3e98aec95daa",
    targetCommit: "e36fbe1495284598370d623dbc0c4ed04f0ddd9a",
    workdir: ".",
    cleanCmd: "make clean",
    buildCmd: "make -j1 CC=gcc fzy",
    testCmd: "make CC=gcc check",
    draftMode: "existing_dockerfile",
  },
];

const DRAFT_MODE_LABELS: Record<DraftMode, string> = {
  auto: "自动生成环境",
  existing_dockerfile: "仓库自带环境",
  replay: "候选环境重放",
};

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

  const applyPreset = (preset: PresetItem) => {
    setName(preset.name);
    setRepoKind(preset.repoKind);
    setLocator(preset.locator);
    setBaseCommit(preset.baseCommit);
    setTargetCommit(preset.targetCommit);
    setWorkdir(preset.workdir);
    setCleanCmd(preset.cleanCmd);
    setBuildCmd(preset.buildCmd);
    setTestCmd(preset.testCmd);
    setDraftMode(preset.draftMode);
    setError(null);
  };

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
        <div className="preset-bar">
          {DEMO_PRESETS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              className="preset-btn"
              onClick={() => applyPreset(preset)}
            >
              填入：{preset.label}
            </button>
          ))}
        </div>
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
              <option value="https_git">远端 HTTPS 仓库</option>
              <option value="local_git">本地受控仓库（{localImportRoot}）</option>
            </select>
          </div>
          <div className="field">
            <label>仓库地址 / 相对路径</label>
            <input value={locator} onChange={(e) => setLocator(e.target.value)} required />
          </div>
          <div className="field">
            <label>基准版本（Base 提交）</label>
            <input
              value={baseCommit}
              onChange={(e) => setBaseCommit(e.target.value)}
              placeholder="40位小写十六进制 SHA"
              required
            />
          </div>
          <div className="field">
            <label>目标版本（Target 提交）</label>
            <input
              value={targetCommit}
              onChange={(e) => setTargetCommit(e.target.value)}
              placeholder="40位小写十六进制 SHA"
              required
            />
          </div>
          <div className="field">
            <label>构建目录</label>
            <input value={workdir} onChange={(e) => setWorkdir(e.target.value)} />
          </div>
          <div className="field">
            <label>清理命令</label>
            <input value={cleanCmd} onChange={(e) => setCleanCmd(e.target.value)} />
          </div>
          <div className="field">
            <label>构建命令</label>
            <input value={buildCmd} onChange={(e) => setBuildCmd(e.target.value)} required />
          </div>
          <div className="field">
            <label>测试命令</label>
            <input value={testCmd} onChange={(e) => setTestCmd(e.target.value)} required />
          </div>
          <div className="field">
            <label>环境构建方式</label>
            <select value={draftMode} onChange={(e) => setDraftMode(e.target.value as DraftMode)}>
              <option value="auto">自动生成并迭代环境</option>
              <option value="existing_dockerfile">使用仓库现有 Dockerfile</option>
              <option value="replay">离线候选环境重放</option>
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
          <p className="muted">暂无项目，可在左侧选择预设或填写项目配置。</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>项目</th>
                <th>构建命令</th>
                <th>环境方式</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.project_id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div className="muted" title={p.repository_locator}>
                      {p.config.source.base_commit.slice(0, 7)} → {p.config.source.target_commit.slice(0, 7)}
                    </div>
                  </td>
                  <td>
                    <code>{p.config.build.command.join(" ")}</code>
                  </td>
                  <td>
                    <span className="badge">{DRAFT_MODE_LABELS[p.config.draft.mode] ?? p.config.draft.mode}</span>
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
