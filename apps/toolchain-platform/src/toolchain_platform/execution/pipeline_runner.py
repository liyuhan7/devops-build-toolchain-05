"""生产级五阶段真容器流水线执行引擎：串联只读快照、DRAFT/Overlay、BuildChecker、EChecker 与 MDFixer。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import posixpath
import re
import shlex
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any
import uuid

from toolchain_platform.config import ProjectSpecV1, parse_project_spec
from toolchain_platform.errors import ExecutionError, PlatformError
from toolchain_platform.execution.analyzer_image import AnalyzerOverlayBuilder
from toolchain_platform.execution.docker import DockerClient
from toolchain_platform.execution.resources import ResourceLedger
from toolchain_platform.execution.workspace import NamedVolumeWorkspace
from toolchain_platform.repository import GitRepositoryManager
from toolchain_platform.storage import PlatformStorage


def _ensure_service_paths() -> None:
    """将仓库内四工具源码目录加入导入路径，兼容容器安装与本地源码开发。"""
    candidates = [
        Path.cwd() / "services",
        Path("/opt/toolchain/services"),
    ]
    try:
        candidates.append(Path(__file__).resolve().parents[4] / "services")
    except IndexError:
        pass
    for services_root in candidates:
        if services_root.is_dir():
            for tool in ("draft", "buildchecker", "echecker", "mdfixer"):
                tool_dir = str(services_root / tool)
                if tool_dir not in sys.path:
                    sys.path.insert(0, tool_dir)
            break


def _extract_tar_safely(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r") as tf:
        for member in tf.getmembers():
            target_path = (dest_resolved / member.name).resolve()
            if target_path != dest_resolved and dest_resolved not in target_path.parents:
                raise ExecutionError("UNSAFE_ARCHIVE_ENTRY", f"归档包含越界条目: {member.name}")
        tf.extractall(dest_resolved)


def _strip_compiler_to_dep_probe(compile_argv: list[str], target: str) -> list[str] | None:
    """保留真实编译器的 include/宏/标准参数，构造只输出依赖清单的 -MM 探针命令。"""
    if not compile_argv:
        return None
    exe = posixpath.basename(compile_argv[0])
    if exe not in {"gcc", "g++", "cc", "c++", "clang", "clang++"}:
        return None
    out: list[str] = [compile_argv[0]]
    idx = 1
    while idx < len(compile_argv):
        arg = compile_argv[idx]
        if arg in {"-o", "-MF", "-MT", "-MQ"}:
            idx += 2
            continue
        if arg in {"-c", "-S", "-E", "-M", "-MM", "-MD", "-MMD", "-MP"} or arg.startswith(("-MF", "-MT", "-MQ")):
            idx += 1
            continue
        out.append(arg)
        idx += 1
    out.extend(["-MM", "-MT", target])
    return out


def _parse_make_dep_rule(dep_stdout: str, cwd: str, root: str) -> list[str]:
    """解析 gcc -MM 输出的依赖规则并归一化为仓库根相对路径。"""
    joined = dep_stdout.replace("\\\r\n", " ").replace("\\\n", " ")
    if ":" not in joined:
        return []
    rhs = joined.split(":", 1)[1]
    root_norm = posixpath.normpath(root)
    deps: set[str] = set()
    for item in rhs.split():
        abs_p = posixpath.normpath(item if item.startswith("/") else posixpath.join(cwd, item))
        if abs_p.startswith(root_norm.rstrip("/") + "/"):
            deps.add(posixpath.relpath(abs_p, root_norm))
    return sorted(deps)


def _parse_make_debug_recipes(debug_stdout: str, make_cwd: str, root: str) -> dict[str, str]:
    """从 make -n -B --debug=basic 输出按目标提取展开后的 recipe 摘要。"""
    recipes: dict[str, list[str]] = {}
    current_target: str | None = None
    target_re = re.compile(r"Must remake target '([^']+)'")
    root_norm = posixpath.normpath(root)
    cwd_norm = posixpath.normpath(make_cwd)

    for raw in debug_stdout.splitlines():
        m = target_re.search(raw)
        if m:
            raw_t = m.group(1)
            abs_t = posixpath.normpath(raw_t if raw_t.startswith("/") else posixpath.join(cwd_norm, raw_t))
            if abs_t.startswith(root_norm.rstrip("/") + "/"):
                current_target = posixpath.relpath(abs_t, root_norm)
                recipes.setdefault(current_target, [])
            else:
                current_target = None
            continue
        if raw.startswith("Successfully remade target file"):
            current_target = None
            continue
        if current_target and raw.strip() and not raw.lstrip().startswith(("Considering", "Pruning", "Finished", "Prerequisite", "File ", "No need", "GNU Make", "Reading", "Updating")):
            recipes[current_target].append(raw.strip())

    return {
        t: hashlib.sha256("\n".join(cmds).encode("utf-8")).hexdigest()
        for t, cmds in recipes.items()
    }


def _make_database_command(build_command: list[str]) -> list[str]:
    """基于用户的 GNU Make 命令构造隔离副本上的数据库查询命令。"""
    return [build_command[0], "-p", "-q", *build_command[1:]]


def _make_dryrun_debug_command(build_command: list[str]) -> list[str]:
    """构造 make -n -B --debug=basic 展开命令快照指令。"""
    return [build_command[0], "-n", "-B", "--debug=basic", *build_command[1:]]


class DockerPipelineExecutor:
    """完整五阶段真容器流水线执行器，对接统一控制平面与四工具通用引擎。"""

    def __init__(self, *, installation_id: str = "platform") -> None:
        self.installation_id = installation_id

    def execute(
        self,
        *,
        job: dict[str, Any],
        storage: PlatformStorage,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        _ensure_service_paths()
        from buildchecker.generic.engine import (  # type: ignore[import-not-found]
            analyze_generic_trace,
            compare_generic_graphs,
            parse_make_database_single,
        )
        from draft.generic.llm import OpenAICompatibleClient, load_llm_settings  # type: ignore[import-not-found]
        from draft.generic.workflow import (  # type: ignore[import-not-found]
            BuildVerifyOutcome,
            GenericDraftRequest,
            prepare_environment,
        )
        from echecker.generic.engine import (  # type: ignore[import-not-found]
            BaselineManifest,
            IncrementalRequest,
            TargetSnapshot,
            analyze_incremental,
            verify_against_shadow_full,
        )
        from mdfixer.generic.planner import plan_and_generate_patch  # type: ignore[import-not-found]
        from mdfixer.generic.validator import (  # type: ignore[import-not-found]
            HeaderProbeResult,
            RecheckOutcome,
            verify_repair_patch,
        )

        job_id = job["job_id"]
        spec = parse_project_spec(job["request"])
        stages = {st["stage_name"]: st for st in job["stages"]}
        ledger = ResourceLedger(storage.data_dir / "ledgers" / f"{job_id}.json")
        docker = DockerClient(installation_id=self.installation_id, ledger=ledger)
        docker.probe_engine()

        workspace = NamedVolumeWorkspace(docker, job_id=job_id)
        cleanup_report: dict[str, Any] = {}
        workdir_rel = "" if spec.build.workdir == "." else f"/{spec.build.workdir}"

        def check_cancelled() -> None:
            if cancel_event.is_set() or storage.is_cancel_requested(job_id):
                cancel_event.set()
                raise ExecutionError("JOB_CANCELLED", "任务已收到取消指令", phase="cancel")

        def run_in_analyzer(
            *,
            stage_tag: str,
            stage_job_id: str,
            analyzer_image: str,
            shell_cmd: str,
            workdir: str,
            ptrace: bool = False,
            timeout: int | None = None,
        ):
            check_cancelled()
            return docker.run_container(
                name=f"tc-{stage_tag}-{job_id[-6:]}-{uuid.uuid4().hex[:5]}",
                image=analyzer_image,
                entrypoint="/bin/sh",
                command=["-lc", shell_cmd],
                job_id=job_id,
                stage_job_id=stage_job_id,
                volume_mounts=[(workspace.volume_name, "/workspace")],
                workdir=workdir,
                network="none",
                env=spec.build.environment,
                cap_add=["SYS_PTRACE"] if ptrace else None,
                timeout_seconds=timeout or spec.build.timeout_seconds,
                cancel_event=cancel_event,
            )

        try:
            # 1. 只读 Git 仓库镜像与快照
            st_repo = stages["repository_prepare"]
            storage.update_stage(st_repo["stage_job_id"], status="RUNNING")
            storage.append_log(job_id, st_repo["stage_job_id"], "同步只读 Git 裸镜像并校验 C0/C1 祖先关系")
            check_cancelled()
            repo_mgr = GitRepositoryManager(storage.data_dir / "git-cache")
            prepared = repo_mgr.prepare(spec, snapshot_dir=storage.data_dir / "snapshots" / job_id)
            manifest_bytes = json.dumps(
                {
                    "repo_identity": prepared.repo_identity,
                    "base": prepared.base_manifest.to_dict(),
                    "target": prepared.target_manifest.to_dict(),
                    "diff": prepared.diff.to_dict(),
                },
                indent=2,
                ensure_ascii=False,
            ).encode("utf-8")
            storage.publish_artifact(
                job_id=job_id,
                stage_job_id=st_repo["stage_job_id"],
                kind="SOURCE_MANIFEST",
                filename="source-manifest.json",
                content=manifest_bytes,
                media_type="application/json",
                source_commit=spec.source.target_commit,
                configuration_id=spec.configuration_id(),
            )
            storage.update_stage(
                st_repo["stage_job_id"],
                status="SUCCEEDED",
                result={"changed_paths": list(prepared.diff.changed_paths)},
            )
            storage.append_log(
                job_id,
                st_repo["stage_job_id"],
                f"仓库快照完成：C0->C1 共 {len(prepared.diff.changed_paths)} 个变更文件",
            )

            # 2. DRAFT 环境构建实测与 Analyzer Overlay
            st_draft = stages["draft"]
            storage.update_stage(st_draft["stage_job_id"], status="RUNNING")
            storage.append_log(job_id, st_draft["stage_job_id"], f"启动 DRAFT 环境准备 (mode={spec.draft.mode})")
            check_cancelled()

            # 准备文档与文件树摘要（从裸镜像只读读取，零污染）
            docs_content: list[tuple[str, str]] = []
            c1_paths = [entry.path for entry in prepared.target_manifest.entries]
            for doc_rel in spec.draft.documents:
                if doc_rel in c1_paths:
                    docs_content.append((doc_rel, repo_mgr.read_blob_text(prepared.mirror_dir, spec.source.target_commit, doc_rel)))

            existing_df_text: str | None = None
            if spec.draft.mode == "existing_dockerfile":
                df_rel = spec.draft.dockerfile_path or "Dockerfile"
                if df_rel not in c1_paths:
                    raise ExecutionError("DOCKERFILE_NOT_FOUND", f"目标提交缺少指定 Dockerfile: {df_rel}", phase="draft")
                existing_df_text = repo_mgr.read_blob_text(prepared.mirror_dir, spec.source.target_commit, df_rel)

            replay_candidates: list[str] = []
            if spec.draft.mode == "replay" and spec.draft.replay_manifest:
                replay_file = Path(spec.draft.replay_manifest)
                if replay_file.is_file():
                    replay_candidates = [replay_file.read_text(encoding="utf-8")]

            llm_client = None
            known_secrets: tuple[str, ...] = ()
            if spec.draft.mode == "auto":
                dotenv_path = Path.cwd() / ".env"
                settings = load_llm_settings(dotenv_path if dotenv_path.is_file() else None)
                llm_client = OpenAICompatibleClient(settings)
                known_secrets = (settings.api_key,)

            workspace.create()

            class _DockerDraftVerifier:
                def build_and_verify(self, *, iteration: int, dockerfile_text: str, docker_target: str | None = None):
                    check_cancelled()
                    tag = f"toolchain-proj/{spec.name.lower()}:{job_id[-8:]}-i{iteration}"
                    with tempfile.TemporaryDirectory(prefix=f"tc-draft-{job_id[-5:]}-") as tmp_ctx:
                        ctx_root = Path(tmp_ctx)
                        _extract_tar_safely(prepared.target_archive, ctx_root)
                        df_path = ctx_root / f".toolchain-iter-{iteration}.Dockerfile"
                        df_path.write_text(dockerfile_text, encoding="utf-8")
                        ctx_dir = (ctx_root / spec.draft.docker_context).resolve()
                        try:
                            build_res = docker.build_image(
                                context_dir=ctx_dir,
                                dockerfile_path=df_path,
                                tag=tag,
                                target=docker_target,
                                timeout_seconds=spec.draft.total_timeout_seconds,
                                cancel_event=cancel_event,
                            )
                        except ExecutionError as exc:
                            return BuildVerifyOutcome(
                                build_ok=False,
                                verify_ok=False,
                                build_exit_code=1,
                                build_log=str(exc.details.get("stderr_tail") or exc.message),
                            )
                        if build_res.cancelled:
                            raise ExecutionError("JOB_CANCELLED", "DRAFT 构建已取消", phase="draft")

                    # 在原始 project_image 的无网络命名卷容器内实跑 build_command + test_command
                    workspace.seed_tar_archive(
                        prepared.target_archive,
                        target_subdir="draft_verify",
                        helper_image=build_res.image_id,
                    )
                    verify_parts: list[str] = ["set -e"]
                    if spec.build.prepare_command:
                        verify_parts.append(shlex.join(spec.build.prepare_command))
                    if spec.build.clean_command:
                        verify_parts.append(shlex.join(spec.build.clean_command))
                    verify_parts.append(shlex.join(spec.build.command))
                    verify_parts.append(shlex.join(spec.build.test_command))
                    verify_run = docker.run_container(
                        name=f"tc-dver-{job_id[-6:]}-i{iteration}",
                        image=build_res.image_id,
                        entrypoint="/bin/sh",
                        command=["-lc", " && ".join(verify_parts)],
                        job_id=job_id,
                        stage_job_id=st_draft["stage_job_id"],
                        volume_mounts=[(workspace.volume_name, "/workspace")],
                        workdir=f"/workspace/draft_verify{workdir_rel}",
                        network="none",
                        env=spec.build.environment,
                        timeout_seconds=spec.build.timeout_seconds,
                        cancel_event=cancel_event,
                    )
                    return BuildVerifyOutcome(
                        build_ok=True,
                        verify_ok=(verify_run.exit_code == 0 and not verify_run.timed_out and not verify_run.cancelled),
                        image_id=build_res.image_id,
                        image_tag=build_res.image_tag,
                        build_exit_code=0,
                        verify_exit_code=verify_run.exit_code,
                        build_log=build_res.stdout + "\n" + build_res.stderr,
                        verify_log=verify_run.stdout + "\n" + verify_run.stderr,
                    )

            draft_req = GenericDraftRequest(
                mode=spec.draft.mode,
                project_name=spec.name,
                build_command=spec.build.command,
                test_command=spec.build.test_command,
                workdir=spec.build.workdir,
                documents=docs_content,
                file_tree_summary=c1_paths,
                existing_dockerfile=existing_df_text,
                replay_candidates=replay_candidates,
                docker_target=spec.draft.docker_target,
                iteration_limit=spec.draft.iteration_limit,
                total_timeout_seconds=spec.draft.total_timeout_seconds,
                known_secrets=known_secrets,
            )
            draft_res = prepare_environment(draft_req, _DockerDraftVerifier(), llm_client=llm_client)
            if draft_res.status != "SUCCEEDED":
                raise ExecutionError(
                    draft_res.error_code or "DRAFT_FAILED",
                    draft_res.error_message or "DRAFT 环境构建验证失败",
                    phase="draft",
                    details={"attempts": [a.to_dict() for a in draft_res.attempts]},
                )

            # 派生或复用 Analyzer Overlay 双镜像，核验 git/strace/python3 与编译器指纹
            storage.append_log(job_id, st_draft["stage_job_id"], "项目镜像构建与测试通过，正在检查并准备分析镜像叠加层")
            overlay_builder = AnalyzerOverlayBuilder(docker)
            overlay_res = overlay_builder.ensure_analyzer_image(
                project_image_id=draft_res.image_id,
                project_image_tag=draft_res.image_tag,
                job_id=job_id,
                cancel_event=cancel_event,
            )
            analyzer_image = overlay_res.analyzer_image_id
            storage.publish_artifact(
                job_id=job_id,
                stage_job_id=st_draft["stage_job_id"],
                kind="DRAFT_ENVIRONMENT_MANIFEST",
                filename="draft-manifest.json",
                content=json.dumps(
                    {"draft": draft_res.to_dict(), "overlay": overlay_res.to_dict()},
                    indent=2,
                    ensure_ascii=False,
                ).encode("utf-8"),
                media_type="application/json",
                source_commit=spec.source.target_commit,
                configuration_id=spec.configuration_id(),
            )
            storage.update_stage(
                st_draft["stage_job_id"],
                status="SUCCEEDED",
                result={
                    "project_image_id": draft_res.image_id,
                    "analyzer_image_id": analyzer_image,
                    "overlay_cache_hit": overlay_res.cache_hit,
                },
            )
            storage.append_log(
                job_id,
                st_draft["stage_job_id"],
                f"环境准备通过：project={draft_res.image_id[:19]} | analyzer={analyzer_image[:19]}",
            )

            # 3. BuildChecker C0 全量基线检测
            st_c0 = stages["buildchecker_c0"]
            storage.update_stage(st_c0["stage_job_id"], status="RUNNING")
            storage.append_log(job_id, st_c0["stage_job_id"], "导入 C0 源码树并执行全量 strace + GNU Make 依赖采集")
            workspace.seed_tar_archive(prepared.base_archive, target_subdir="c0", helper_image=analyzer_image)

            def _run_full_buildchecker_in_subdir(subdir: str, stage_tag: str, stage_job_id: str) -> dict[str, Any]:
                root_dir = f"/workspace/{subdir}"
                wd = f"{root_dir}{workdir_rel}"
                trace_out = f"/workspace/trace_{subdir}"
                db_out = f"/workspace/meta_{subdir}/make_db.txt"
                debug_out = f"/workspace/meta_{subdir}/make_debug.txt"

                prep_cmds: list[str] = [
                    "set -e",
                    f"rm -rf '{trace_out}' '/workspace/meta_{subdir}' && mkdir -p '{trace_out}' '/workspace/meta_{subdir}'",
                ]
                if spec.build.prepare_command:
                    prep_cmds.append(shlex.join(spec.build.prepare_command))
                if spec.build.clean_command:
                    prep_cmds.append(shlex.join(spec.build.clean_command))
                # 先在干净树采集展开 recipe 与数据库，再实跑 strace 完整构建
                prep_cmds.append(f"({shlex.join(_make_dryrun_debug_command(spec.build.command))} > '{debug_out}' 2>&1 || true)")
                prep_cmds.append(
                    f"strace -ff -s 4096 -e trace=file,process -o '{trace_out}/t' {shlex.join(spec.build.command)}"
                )
                prep_cmds.append(f"({shlex.join(_make_database_command(spec.build.command))} > '{db_out}' 2>/dev/null || true)")

                run_res = run_in_analyzer(
                    stage_tag=stage_tag,
                    stage_job_id=stage_job_id,
                    analyzer_image=analyzer_image,
                    shell_cmd=" && ".join(prep_cmds),
                    workdir=wd,
                    ptrace=True,
                )
                if run_res.exit_code != 0:
                    raise ExecutionError(
                        "BUILDCHECKER_EXECUTION_FAILED",
                        f"容器内全量依赖采集失败 (exit={run_res.exit_code})",
                        phase="buildchecker",
                        details={"stdout_tail": run_res.stdout[-1500:], "stderr_tail": run_res.stderr[-1500:]},
                    )

                with tempfile.TemporaryDirectory(prefix=f"tc-bc-{subdir}-") as local_tmp:
                    tmp_path = Path(local_tmp)
                    workspace.export_path(
                        relative_path=f"trace_{subdir}",
                        host_destination=tmp_path / "trace",
                        helper_image=analyzer_image,
                    )
                    workspace.export_path(
                        relative_path=f"meta_{subdir}",
                        host_destination=tmp_path / "meta",
                        helper_image=analyzer_image,
                    )
                    traced = analyze_generic_trace(tmp_path / "trace", root_dir, initial_cwd=wd)
                    db_text = (tmp_path / "meta" / "make_db.txt").read_text(encoding="utf-8", errors="replace")
                    debug_text = (tmp_path / "meta" / "make_debug.txt").read_text(encoding="utf-8", errors="replace")
                    declared = parse_make_database_single(db_text, wd, root_dir)
                    compared = compare_generic_graphs(traced["actual"], declared)
                    recipe_digests = _parse_make_debug_recipes(debug_text, wd, root_dir)
                    return {
                        "traced": traced,
                        "declared": declared,
                        "compared": compared,
                        "recipe_digests": recipe_digests,
                    }

            c0_full = _run_full_buildchecker_in_subdir("c0", "bc-c0", st_c0["stage_job_id"])
            c0_targets: dict[str, TargetSnapshot] = {}
            for target_name, act_info in c0_full["traced"]["actual"].items():
                decl_info = c0_full["declared"].get(target_name)
                if decl_info is None:
                    continue
                comp_cmds = act_info.get("compile_commands") or []
                first_cmd = comp_cmds[0] if comp_cmds else {"argv": [], "cwd": ""}
                raw_cwd = str(first_cmd.get("cwd") or "/workspace/c0")
                rel_cwd = posixpath.relpath(posixpath.normpath(raw_cwd), "/workspace/c0")
                c0_targets[target_name] = TargetSnapshot(
                    target=target_name,
                    actual_deps=list(act_info["dependencies"]),
                    declared_deps=list(decl_info.regular_deps),
                    compile_argv=list(first_cmd.get("argv") or []),
                    compile_cwd=rel_cwd,
                    recipe_digest=c0_full["recipe_digests"].get(target_name, ""),
                )

            baseline = BaselineManifest(
                schema_version="echecker-generic-1",
                engine_version="0.1.0",
                repo_identity=prepared.repo_identity,
                base_commit=spec.source.base_commit,
                configuration_id=spec.configuration_id(),
                config_hash=spec.config_hash(),
                analyzer_digest=analyzer_image,
                compiler_fingerprint=overlay_res.after_fingerprint.compiler_digest(),
                targets=c0_targets,
                file_digests={e.path: e.blob_sha for e in prepared.base_manifest.entries},
                findings=c0_full["compared"]["findings"],
                complete=len(c0_full["traced"]["unsupported_jobs"]) == 0,
            ).seal()

            storage.publish_artifact(
                job_id=job_id,
                stage_job_id=st_c0["stage_job_id"],
                kind="BUILDCHECKER_REPORT",
                filename="buildchecker-c0.json",
                content=json.dumps(c0_full["compared"], indent=2, ensure_ascii=False).encode("utf-8"),
                media_type="application/json",
                source_commit=spec.source.base_commit,
                configuration_id=spec.configuration_id(),
            )
            storage.update_stage(st_c0["stage_job_id"], status="SUCCEEDED", result=c0_full["compared"]["summary"])
            storage.append_log(
                job_id,
                st_c0["stage_job_id"],
                f"C0 基线完成：覆盖 {c0_full['compared']['summary']['covered_count']} 个目标，"
                f"MD={c0_full['compared']['summary']['missing_count']}，RD={c0_full['compared']['summary']['redundant_count']}",
            )

            # 4. EChecker C0->C1 增量依赖分析
            st_c1 = stages["echecker_c1"]
            storage.update_stage(st_c1["stage_job_id"], status="RUNNING")
            storage.append_log(job_id, st_c1["stage_job_id"], "保留 C0 构建树 mtime 并施加 C0->C1 变更，运行真实增量检测")

            # 1) 独立导入干净 C1 源码树用于探测与提取变更文件
            workspace.seed_tar_archive(prepared.target_archive, target_subdir="c1_clean", helper_image=analyzer_image)
            # 2) 使用 cp -a 保留 C0 编译产物与 mtime，仅覆盖/删除 C0->C1 实际变更路径，推进 1 秒时钟确保修改文件 mtime 更新
            deleted_cmds = " ".join(f"rm -f {shlex.quote('/workspace/c1_inc/' + p)};" for p in prepared.diff.deleted)
            copy_changed_paths = sorted(set(prepared.diff.added) | set(prepared.diff.modified) | {new for _, new in prepared.diff.renamed})
            copy_cmds = " ".join(
                f"mkdir -p $(dirname {shlex.quote('/workspace/c1_inc/' + p)}) && "
                f"cp -f {shlex.quote('/workspace/c1_clean/' + p)} {shlex.quote('/workspace/c1_inc/' + p)} && "
                f"touch {shlex.quote('/workspace/c1_inc/' + p)};"
                for p in copy_changed_paths
            )
            c1_inc_wd = f"/workspace/c1_inc{workdir_rel}"
            c1_probe_wd = f"/workspace/c1_probe{workdir_rel}"
            probe_prepare = f"{shlex.join(spec.build.prepare_command)} && " if spec.build.prepare_command else ""
            inc_script = (
                "set -e; "
                "rm -rf /workspace/c1_inc /workspace/c1_probe /workspace/trace_c1_inc /workspace/meta_c1 && "
                "cp -a /workspace/c0 /workspace/c1_inc && "
                "cp -a /workspace/c1_clean /workspace/c1_probe && "
                "mkdir -p /workspace/trace_c1_inc /workspace/meta_c1 && "
                "sleep 1.1 && "
                f"{deleted_cmds} {copy_cmds} "
                f"cd {shlex.quote(c1_probe_wd)} && "
                f"{probe_prepare}"
                f"({shlex.join(_make_dryrun_debug_command(spec.build.command))} > /workspace/meta_c1/make_debug.txt 2>&1 || true) && "
                f"cd {shlex.quote(c1_inc_wd)} && "
                f"strace -ff -s 4096 -e trace=file,process -o /workspace/trace_c1_inc/t {shlex.join(spec.build.command)} && "
                # 遵循 BuildChecker (TSE '25)：在真实增量构建完成后采集 make -p 数据库，确保 -include *.d 自动依赖完整可见
                f"({shlex.join(_make_database_command(spec.build.command))} > /workspace/meta_c1/make_db.txt 2>/dev/null || true)"
            )
            inc_run = run_in_analyzer(
                stage_tag="ec-c1",
                stage_job_id=st_c1["stage_job_id"],
                analyzer_image=analyzer_image,
                shell_cmd=inc_script,
                workdir="/workspace",
                ptrace=True,
            )
            if inc_run.exit_code != 0:
                raise ExecutionError(
                    "ECHECKER_INCREMENTAL_BUILD_FAILED",
                    f"C1 增量构建执行失败 (exit={inc_run.exit_code})",
                    phase="echecker",
                    details={"stdout_tail": inc_run.stdout[-1500:], "stderr_tail": inc_run.stderr[-1500:]},
                )

            with tempfile.TemporaryDirectory(prefix="tc-ec-") as ec_tmp:
                ec_path = Path(ec_tmp)
                workspace.export_path(relative_path="trace_c1_inc", host_destination=ec_path / "trace", helper_image=analyzer_image)
                workspace.export_path(relative_path="meta_c1", host_destination=ec_path / "meta", helper_image=analyzer_image)
                ib_traced = analyze_generic_trace(ec_path / "trace", "/workspace/c1_inc", initial_cwd=c1_inc_wd)
                c1_db_text = (ec_path / "meta" / "make_db.txt").read_text(encoding="utf-8", errors="replace")
                c1_debug_text = (ec_path / "meta" / "make_debug.txt").read_text(encoding="utf-8", errors="replace")
                c1_declared = parse_make_database_single(c1_db_text, c1_inc_wd, "/workspace/c1_inc")
                c1_recipe_digests = _parse_make_debug_recipes(c1_debug_text, c1_probe_wd, "/workspace/c1_probe")

            ibgraph_actual = {t: info["dependencies"] for t, info in ib_traced["actual"].items()}
            # 仅保留本次 build.command 实际构建范围内的目标（排除未请求的测试/安装目标及纯目录创建规则）
            in_build_scope = set(baseline.targets.keys()) | set(ibgraph_actual.keys())
            if c1_recipe_digests:
                in_build_scope |= {t for t in c1_recipe_digests if t in c1_declared and bool(c1_declared[t].regular_deps)}
            c1_declared = {t: info for t, info in c1_declared.items() if t in in_build_scope}
            # 为增量分析构造每目标编译命令（compile_cwd 统一归一化为相对仓库根路径，避免临时目录前缀触发误刷新）
            c1_compile_cmds: dict[str, tuple[list[str], str]] = {}
            for t in c1_declared:
                if t in ib_traced["actual"] and ib_traced["actual"][t]["compile_commands"]:
                    cinfo = ib_traced["actual"][t]["compile_commands"][0]
                    raw_cwd = str(cinfo.get("cwd") or "/workspace/c1_inc")
                    c1_compile_cmds[t] = (
                        list(cinfo["argv"]),
                        posixpath.relpath(posixpath.normpath(raw_cwd), "/workspace/c1_inc"),
                    )
                elif t in baseline.targets and baseline.targets[t].compile_argv:
                    c1_compile_cmds[t] = (list(baseline.targets[t].compile_argv), baseline.targets[t].compile_cwd)

            class _DockerRefresher:
                def probe_compiler_deps(self, target: str, compile_argv: list[str], compile_cwd: str) -> list[str] | None:
                    probe_cmd = _strip_compiler_to_dep_probe(compile_argv, target)
                    if not probe_cmd:
                        return None
                    abs_cwd = posixpath.normpath(posixpath.join("/workspace/c1_inc", compile_cwd or "."))
                    res = run_in_analyzer(
                        stage_tag="ec-mm",
                        stage_job_id=st_c1["stage_job_id"],
                        analyzer_image=analyzer_image,
                        shell_cmd=shlex.join(probe_cmd),
                        workdir=abs_cwd,
                        timeout=60,
                    )
                    if res.exit_code != 0:
                        return None
                    return _parse_make_dep_rule(res.stdout, abs_cwd, "/workspace/c1_inc")

                def targeted_dynamic_refresh(self, target: str) -> list[str] | None:
                    return None

            class _DockerFullFallback:
                def run_full_check(self) -> dict[str, dict[str, Any]]:
                    workspace.seed_tar_archive(prepared.target_archive, target_subdir="c1_full", helper_image=analyzer_image)
                    res = _run_full_buildchecker_in_subdir("c1_full", "bc-c1-fb", st_c1["stage_job_id"])
                    return res["traced"]["actual"]

            inc_req = IncrementalRequest(
                repo_identity=prepared.repo_identity,
                base_commit=spec.source.base_commit,
                target_commit=spec.source.target_commit,
                configuration_id=spec.configuration_id(),
                config_hash=spec.config_hash(),
                analyzer_digest=analyzer_image,
                compiler_fingerprint=overlay_res.after_fingerprint.compiler_digest(),
                changed_paths=list(prepared.diff.changed_paths),
                added_paths=list(prepared.diff.added),
                deleted_paths=list(prepared.diff.deleted),
                current_declared=c1_declared,
                current_recipe_digests=c1_recipe_digests,
                current_compile_commands=c1_compile_cmds,
                ibgraph_actual=ibgraph_actual,
                refresh_cost_ratio=spec.analysis.refresh_cost_ratio,
                fallback_policy=spec.analysis.fallback_policy,
            )
            inc_res = analyze_incremental(
                baseline=baseline,
                request=inc_req,
                refresher=_DockerRefresher(),
                fallback_provider=_DockerFullFallback(),
            )

            shadow_summary: dict[str, Any] | None = None
            if spec.validation.shadow_full_check:
                storage.append_log(job_id, st_c1["stage_job_id"], "开启 shadow_full_check：独立运行 C1 全量 BuildChecker 对照一致性")
                workspace.seed_tar_archive(prepared.target_archive, target_subdir="c1_shadow", helper_image=analyzer_image)
                shadow_full = _run_full_buildchecker_in_subdir("c1_shadow", "bc-shadow", st_c1["stage_job_id"])
                shadow_summary = verify_against_shadow_full(
                    inc_res,
                    shadow_full["traced"]["actual"],
                    c1_declared,
                    baseline.findings,
                )

            analysis_payload = inc_res.to_dict()
            if shadow_summary is not None:
                analysis_payload["shadow_full_check"] = shadow_summary

            # 汇总目标级“实际读取 vs Make 声明”对照表，供前端直观展示差集来源
            final_actual_map: dict[str, list[str]] = {}
            for t_name, deps in (inc_res.actual or {}).items():
                final_actual_map[t_name] = sorted(deps)
            if not final_actual_map:
                for t_name, act_info in c0_full["traced"]["actual"].items():
                    final_actual_map[t_name] = sorted(act_info["dependencies"])

            target_comparisons: list[dict[str, Any]] = []
            for t_name in sorted(set(final_actual_map.keys()) | set(c1_declared.keys())):
                actual_list = final_actual_map.get(t_name, [])
                decl_obj = c1_declared.get(t_name)
                declared_list = sorted(inc_res.declared.get(t_name, [])) if inc_res.declared else (
                    sorted(decl_obj.regular_deps) if decl_obj is not None else []
                )
                actual_set = set(actual_list)
                declared_set = set(declared_list)
                missing_list = sorted(actual_set - declared_set)
                redundant_list = sorted(declared_set - actual_set)
                target_comparisons.append(
                    {
                        "target": t_name,
                        "actual_deps": actual_list,
                        "declared_deps": declared_list,
                        "missing": missing_list,
                        "redundant": redundant_list,
                        "reused": t_name in inc_res.reused_targets,
                    }
                )
            target_comparisons.sort(
                key=lambda item: (0 if (item["missing"] or item["redundant"]) else 1, item["target"])
            )

            process_trace: dict[str, Any] = {
                "changed_files": {
                    "added": list(prepared.diff.added),
                    "modified": list(prepared.diff.modified),
                    "deleted": list(prepared.diff.deleted),
                    "renamed": [f"{old} -> {new}" for old, new in prepared.diff.renamed],
                },
                "target_comparisons": target_comparisons,
                "gate_details": [],
            }

            storage.publish_artifact(
                job_id=job_id,
                stage_job_id=st_c1["stage_job_id"],
                kind="ECHECKER_REPORT",
                filename="echecker-c1.json",
                content=json.dumps(analysis_payload, indent=2, ensure_ascii=False).encode("utf-8"),
                media_type="application/json",
                source_commit=spec.source.target_commit,
                configuration_id=spec.configuration_id(),
            )
            storage.update_stage(
                st_c1["stage_job_id"],
                status="SUCCEEDED",
                result={
                    "analysis_mode": inc_res.analysis_mode,
                    "fallback_reason": inc_res.fallback_reason,
                    "reused_count": len(inc_res.reused_targets),
                    "refreshed_count": len(inc_res.refreshed_targets),
                    "shadow_consistent": shadow_summary["consistent"] if shadow_summary else None,
                },
            )
            storage.append_log(
                job_id,
                st_c1["stage_job_id"],
                f"增量分析完成：mode={inc_res.analysis_mode}，复用={len(inc_res.reused_targets)}，刷新={len(inc_res.refreshed_targets)}，"
                f"新增缺陷={len(inc_res.delta['introduced'])}",
            )

            # 5. MDFixer 显式依赖修复与六步容器门禁
            st_fix = stages["mdfixer_repair"]
            repair_payload: dict[str, Any] = {"status": "SKIPPED", "reason_code": "REPAIR_DISABLED"}
            verify_payload: dict[str, Any] = {"outcome": "NOT_RUN"}

            if not spec.repair.enabled:
                storage.update_stage(st_fix["stage_job_id"], status="SKIPPED", result=repair_payload)
            else:
                storage.update_stage(st_fix["stage_job_id"], status="RUNNING")
                storage.append_log(job_id, st_fix["stage_job_id"], "分析 Makefile 显式声明并规划缺失依赖修复补丁")

                makefiles_map: dict[str, str] = {}
                for rel in c1_paths:
                    base_name = posixpath.basename(rel)
                    if base_name in {"Makefile", "GNUmakefile", "makefile"} or rel.endswith(".mk"):
                        makefiles_map[rel] = repo_mgr.read_blob_text(prepared.mirror_dir, spec.source.target_commit, rel)

                introduced_keys = {
                    (str(k[0]), str(k[1]), str(k[2]), str(k[3]), k[4])
                    for k in inc_res.delta.get("introduced", [])
                    if len(k) == 5
                }
                plan = plan_and_generate_patch(
                    makefiles=makefiles_map,
                    findings=inc_res.findings,
                    existing_source_files=set(c1_paths),
                    allowed_declaration_paths=spec.repair.allowed_declaration_paths,
                    maximum_changed_files=spec.repair.maximum_changed_files,
                    scope=spec.repair.scope,
                    introduced_keys=introduced_keys,
                )
                repair_payload = plan.to_dict()

                if plan.status == "SKIPPED":
                    storage.update_stage(st_fix["stage_job_id"], status="SKIPPED", result={"reason_code": plan.reason_code})
                    storage.append_log(job_id, st_fix["stage_job_id"], f"跳过修复：{plan.message}")
                elif plan.status == "REPAIR_REJECTED" or not plan.unified_diff:
                    storage.update_stage(st_fix["stage_job_id"], status="SUCCEEDED", result={"status": plan.status, "reason_code": plan.reason_code})
                    storage.append_log(job_id, st_fix["stage_job_id"], f"拒绝自动修复：{plan.message}")
                else:
                    storage.append_log(job_id, st_fix["stage_job_id"], f"已生成确定性补丁 ({len(plan.actions)} 项)，开始 6 步隔离容器门禁验证")
                    sandbox_wd = f"/workspace/repair_sandbox{workdir_rel}"
                    gate_notes: dict[str, str] = {}

                    class _DockerRepairSandbox:
                        def apply_patch(self, unified_diff: str) -> tuple[bool, str]:
                            storage.append_log(job_id, st_fix["stage_job_id"], "门禁 1/6：校验并在隔离副本应用 Makefile 修复补丁")
                            workspace.seed_tar_archive(prepared.target_archive, target_subdir="repair_sandbox", helper_image=analyzer_image)
                            with tempfile.TemporaryDirectory(prefix="tc-patch-") as ptmp:
                                ptar = Path(ptmp) / "patch.tar"
                                pfile = Path(ptmp) / "repair.patch"
                                # 保持与 git show / git archive 原字节完全一致的行尾，避免 CRLF/LF 失配
                                pfile.write_bytes(unified_diff.encode("utf-8"))
                                with tarfile.open(ptar, "w") as tf:
                                    tf.add(pfile, arcname="repair.patch")
                                workspace.seed_tar_archive(ptar, target_subdir="repair_patch", helper_image=analyzer_image)
                            res = run_in_analyzer(
                                stage_tag="fix-apply",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd="git apply -v --check /workspace/repair_patch/repair.patch && git apply /workspace/repair_patch/repair.patch",
                                workdir="/workspace/repair_sandbox",
                                timeout=60,
                            )
                            ok = res.exit_code == 0
                            gate_notes["patch_applies"] = "补丁无冲突应用至隔离副本" if ok else "补丁应用失败"
                            return ok, (res.stderr or res.stdout).strip()

                        def run_fresh_build(self) -> tuple[bool, str]:
                            storage.append_log(job_id, st_fix["stage_job_id"], "门禁 2/6：在打补丁副本中执行全新清理与构建")
                            parts = ["set -e"]
                            if spec.build.prepare_command:
                                parts.append(shlex.join(spec.build.prepare_command))
                            if spec.build.clean_command:
                                parts.append(shlex.join(spec.build.clean_command))
                            parts.append(shlex.join(spec.build.command))
                            res = run_in_analyzer(
                                stage_tag="fix-bld",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd=" && ".join(parts),
                                workdir=sandbox_wd,
                            )
                            ok = res.exit_code == 0
                            gate_notes["fresh_build"] = "清理后全量构建退出码为 0" if ok else f"全量构建失败 (exit={res.exit_code})"
                            return ok, (res.stderr or res.stdout)[-500:]

                        def run_tests(self) -> tuple[bool, str]:
                            storage.append_log(job_id, st_fix["stage_job_id"], "门禁 3/6：运行项目自有功能测试套件")
                            res = run_in_analyzer(
                                stage_tag="fix-tst",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd=shlex.join(spec.build.test_command),
                                workdir=sandbox_wd,
                            )
                            ok = res.exit_code == 0
                            gate_notes["project_test"] = "项目功能测试全部通过" if ok else f"功能测试失败 (exit={res.exit_code})"
                            return ok, (res.stderr or res.stdout)[-500:]

                        def run_noop_make(self, targets: list[str]) -> tuple[bool, str]:
                            storage.append_log(job_id, st_fix["stage_job_id"], "门禁 4/6：执行空跑 make 确认无多余重建")
                            stat_expr = " ".join(shlex.quote(f"/workspace/repair_sandbox/{t}") for t in targets)
                            script = (
                                "set -e; "
                                f"BEFORE=$(stat -c '%n:%Y' {stat_expr}); "
                                f"sleep 1.1; {shlex.join(spec.build.command)}; "
                                f"AFTER=$(stat -c '%n:%Y' {stat_expr}); "
                                '[ "$BEFORE" = "$AFTER" ]'
                            )
                            res = run_in_analyzer(
                                stage_tag="fix-noop",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd=script,
                                workdir=sandbox_wd,
                            )
                            ok = res.exit_code == 0
                            gate_notes["noop_make"] = "未改源码时目标 mtime 保持不变" if ok else "空跑触发了非预期重建"
                            return ok, (res.stderr or res.stdout)[-300:]

                        def probe_header_incremental_rebuild(self, header: str, targets: list[str]) -> list[HeaderProbeResult]:
                            storage.append_log(job_id, st_fix["stage_job_id"], f"门禁 5/6：触碰缺失头文件 {header} 验证普通 make 触发重编")
                            probe_dir = f"/workspace/repair_probe_{uuid.uuid4().hex[:6]}"
                            probe_wd = f"{probe_dir}{workdir_rel}"
                            hdr_path = f"{probe_dir}/{header}"
                            py_probe = (
                                "import hashlib, json, os, subprocess, time; "
                                f"hdr={hdr_path!r}; targets={targets!r}; root={probe_dir!r}; cmd={spec.build.command!r}; "
                                "h0=hashlib.sha256(open(hdr,'rb').read()).hexdigest(); "
                                "m0={t: os.stat(os.path.join(root,t)).st_mtime_ns for t in targets}; "
                                "time.sleep(1.1); os.utime(hdr, None); "
                                "p=subprocess.run(cmd, capture_output=True, text=True); "
                                "h1=hashlib.sha256(open(hdr,'rb').read()).hexdigest(); "
                                "m1={t: os.stat(os.path.join(root,t)).st_mtime_ns for t in targets}; "
                                "print(json.dumps({'rc':p.returncode,'h_same':h0==h1,'m0':m0,'m1':m1}))"
                            )
                            script = (
                                "set -e; "
                                f"cp -a /workspace/repair_sandbox {shlex.quote(probe_dir)} && "
                                f"cd {shlex.quote(probe_wd)} && "
                                f"python3 -c {shlex.quote(py_probe)}"
                            )
                            res = run_in_analyzer(
                                stage_tag="fix-hdr",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd=script,
                                workdir="/workspace",
                            )
                            if res.exit_code != 0:
                                gate_notes["header_freshness"] = f"触碰 {header} 后增量构建失败"
                                return [HeaderProbeResult(header, t, 0, 0, False, False, res.exit_code) for t in targets]
                            data = json.loads(res.stdout.strip().splitlines()[-1])
                            probes = [
                                HeaderProbeResult(
                                    header=header,
                                    target=t,
                                    old_mtime_ns=int(data["m0"][t]),
                                    new_mtime_ns=int(data["m1"][t]),
                                    header_hash_unchanged=bool(data["h_same"]),
                                    rebuilt_observed=int(data["m1"][t]) > int(data["m0"][t]),
                                    exit_code=int(data["rc"]),
                                )
                                for t in targets
                            ]
                            all_rebuilt = all(p.rebuilt_observed and p.header_hash_unchanged and p.exit_code == 0 for p in probes)
                            gate_notes["header_freshness"] = (
                                f"触碰 {header} 后 {', '.join(targets)} 均触发增量重编" if all_rebuilt else f"触碰 {header} 未能触发目标重编"
                            )
                            return probes

                        def run_full_recheck(self) -> RecheckOutcome:
                            storage.append_log(job_id, st_fix["stage_job_id"], "门禁 6/6：对打补丁副本重跑全量 BuildChecker 复检缺失依赖")
                            try:
                                rec = _run_full_buildchecker_in_subdir("repair_sandbox", "fix-rechk", st_fix["stage_job_id"])
                                summary = rec["compared"]["summary"]
                                rem_md = int(summary["missing_count"])
                                rem_rd = int(summary["redundant_count"])
                                gate_notes["full_recheck"] = f"复检剩余缺失 {rem_md} 条，保留冗余 {rem_rd} 条"
                                return RecheckOutcome(
                                    status="SUCCEEDED",
                                    remaining_missing=rem_md,
                                    remaining_redundant=rem_rd,
                                )
                            except Exception as exc:
                                gate_notes["full_recheck"] = f"全量复检异常: {exc}"
                                return RecheckOutcome(status="FAILED", remaining_missing=-1, remaining_redundant=-1, error_message=str(exc))

                        def discard_sandbox(self) -> None:
                            run_in_analyzer(
                                stage_tag="fix-drop",
                                stage_job_id=st_fix["stage_job_id"],
                                analyzer_image=analyzer_image,
                                shell_cmd="rm -rf /workspace/repair_sandbox /workspace/repair_probe_*",
                                workdir="/workspace",
                                timeout=30,
                            )

                    repaired_pairs = [(a.target, a.missing_dependency) for a in plan.actions]
                    ver_report = verify_repair_patch(
                        unified_diff=plan.unified_diff,
                        build_command=spec.build.command,
                        repaired_pairs=repaired_pairs,
                        executor=_DockerRepairSandbox(),
                    )
                    verify_payload = ver_report.to_dict()
                    gate_meta = [
                        ("patch_applies", "补丁应用"),
                        ("fresh_build", "全新构建"),
                        ("project_test", "功能测试"),
                        ("noop_make", "空跑对照"),
                        ("header_freshness", "头文件增量验证"),
                        ("full_recheck", "全量复检无缺失"),
                    ]
                    process_trace["gate_details"] = [
                        {
                            "key": g_key,
                            "label": g_label,
                            "passed": bool(ver_report.gates.get(g_key, False)),
                            "summary": gate_notes.get(g_key, "已执行验证" if ver_report.gates.get(g_key) else "未通过"),
                        }
                        for g_key, g_label in gate_meta
                    ]
                    if ver_report.outcome == "ACCEPTED":
                        patch_bytes = plan.unified_diff.encode("utf-8")
                        storage.publish_artifact(
                            job_id=job_id,
                            stage_job_id=st_fix["stage_job_id"],
                            kind="REPAIR_PATCH",
                            filename="repair.patch",
                            content=patch_bytes,
                            media_type="text/x-diff",
                            source_commit=spec.source.target_commit,
                            configuration_id=spec.configuration_id(),
                            patch_sha256=plan.patch_sha256,
                        )
                    storage.update_stage(
                        st_fix["stage_job_id"],
                        status="SUCCEEDED" if ver_report.outcome == "ACCEPTED" else "FAILED",
                        result={"outcome": ver_report.outcome, "gates": ver_report.gates},
                    )
                    storage.append_log(
                        job_id,
                        st_fix["stage_job_id"],
                        f"修复门禁验证完成：outcome={ver_report.outcome}，gates={ver_report.gates}",
                    )

            return {
                "configuration_id": spec.configuration_id(),
                "project_image_id": draft_res.image_id,
                "analyzer_image_id": analyzer_image,
                "analysis": analysis_payload,
                "process_trace": process_trace,
                "repair": repair_payload,
                "verification": verify_payload,
                "cleanup": cleanup_report,
            }
        finally:
            cleanup_report.update(docker.cleanup_job_resources(job_id))
