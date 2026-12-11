"""双镜像分层管理：基于 DRAFT project_image 派生隔离的 analyzer_image 并校验工具链指纹。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from typing import Any
import uuid

from toolchain_platform.errors import ExecutionError
from toolchain_platform.execution.docker import DockerClient
from toolchain_platform.execution.mirrors import MirrorPolicy

ANALYZER_RECIPE_VERSION = "analyzer-overlay-v1"
REQUIRED_APT_PACKAGES = ("git", "strace", "python3", "ca-certificates")
REQUIRED_APK_PACKAGES = ("git", "strace", "python3", "ca-certificates")

PROBE_SHELL_SCRIPT = r"""
set -u
OS_ID="unknown"
OS_VERSION="unknown"
if [ -f /etc/os-release ]; then
  OS_ID=$(. /etc/os-release && printf '%s' "${ID:-unknown}")
  OS_VERSION=$(. /etc/os-release && printf '%s' "${VERSION_ID:-unknown}")
fi
PKG_MGR="none"
if command -v apt-get >/dev/null 2>&1; then
  PKG_MGR="apt"
elif command -v apk >/dev/null 2>&1; then
  PKG_MGR="apk"
fi
MAKE_VER=$(make --version 2>/dev/null | head -n 1 || true)
GCC_VER=$(gcc --version 2>/dev/null | head -n 1 || true)
GPP_VER=$(g++ --version 2>/dev/null | head -n 1 || true)
LD_VER=$(ld --version 2>/dev/null | head -n 1 || true)
LDD_VER=$(ldd --version 2>&1 | head -n 1 || true)
HAS_GIT=$(command -v git >/dev/null 2>&1 && echo 1 || echo 0)
HAS_STRACE=$(command -v strace >/dev/null 2>&1 && echo 1 || echo 0)
HAS_PY3=$(command -v python3 >/dev/null 2>&1 && echo 1 || echo 0)
printf 'OS_ID=%s\nOS_VERSION=%s\nPKG_MGR=%s\nMAKE_VER=%s\nGCC_VER=%s\nGPP_VER=%s\nLD_VER=%s\nLDD_VER=%s\nHAS_GIT=%s\nHAS_STRACE=%s\nHAS_PY3=%s\n' \
  "$OS_ID" "$OS_VERSION" "$PKG_MGR" "$MAKE_VER" "$GCC_VER" "$GPP_VER" "$LD_VER" "$LDD_VER" "$HAS_GIT" "$HAS_STRACE" "$HAS_PY3"
"""


@dataclass(frozen=True)
class ToolchainFingerprint:
    os_id: str
    os_version: str
    pkg_manager: str
    make_version: str
    gcc_version: str
    gpp_version: str
    ld_version: str
    ldd_version: str
    has_git: bool
    has_strace: bool
    has_python3: bool

    def compiler_digest(self) -> str:
        """仅对影响实际构建产物的核心编译工具链做指纹摘要。"""
        core = {
            "make_version": self.make_version,
            "gcc_version": self.gcc_version,
            "gpp_version": self.gpp_version,
            "ld_version": self.ld_version,
            "ldd_version": self.ldd_version,
        }
        raw = json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def is_gnu_make(self) -> bool:
        return "gnu make" in self.make_version.lower()

    def has_all_analyzer_tools(self) -> bool:
        return self.has_git and self.has_strace and self.has_python3

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "compiler_digest": self.compiler_digest()}


@dataclass(frozen=True)
class AnalyzerOverlayResult:
    project_image_id: str
    analyzer_image_id: str
    analyzer_image_tag: str
    cache_hit: bool
    overlay_applied: bool
    recipe_version: str
    mirror_policy_digest: str
    analyzer_dockerfile: str
    before_fingerprint: ToolchainFingerprint
    after_fingerprint: ToolchainFingerprint
    toolchain_fingerprint_changed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_image_id": self.project_image_id,
            "analyzer_image_id": self.analyzer_image_id,
            "analyzer_image_tag": self.analyzer_image_tag,
            "cache_hit": self.cache_hit,
            "overlay_applied": self.overlay_applied,
            "recipe_version": self.recipe_version,
            "mirror_policy_digest": self.mirror_policy_digest,
            "before_fingerprint": self.before_fingerprint.to_dict(),
            "after_fingerprint": self.after_fingerprint.to_dict(),
            "toolchain_fingerprint_changed": self.toolchain_fingerprint_changed,
        }


def parse_probe_output(stdout: str) -> ToolchainFingerprint:
    kv: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            kv[key.strip()] = value.strip()
    return ToolchainFingerprint(
        os_id=kv.get("OS_ID", "unknown"),
        os_version=kv.get("OS_VERSION", "unknown"),
        pkg_manager=kv.get("PKG_MGR", "none"),
        make_version=kv.get("MAKE_VER", ""),
        gcc_version=kv.get("GCC_VER", ""),
        gpp_version=kv.get("GPP_VER", ""),
        ld_version=kv.get("LD_VER", ""),
        ldd_version=kv.get("LDD_VER", ""),
        has_git=kv.get("HAS_GIT") == "1",
        has_strace=kv.get("HAS_STRACE") == "1",
        has_python3=kv.get("HAS_PY3") == "1",
    )


def render_analyzer_dockerfile(
    *,
    project_image_ref: str,
    fingerprint: ToolchainFingerprint,
    mirror_policy: MirrorPolicy,
) -> str:
    """按探测到的基础发行版生成独立 Analyzer.Dockerfile，绝不改动原始项目 Dockerfile。"""
    if fingerprint.pkg_manager == "apt":
        rewrite = mirror_policy.apt_rewrite_snippet(fingerprint.os_id)
        prefix = f"{rewrite} && " if rewrite else ""
        pkgs = " ".join(REQUIRED_APT_PACKAGES)
        return (
            f"FROM {project_image_ref}\n"
            f"ENV DEBIAN_FRONTEND=noninteractive\n"
            f"RUN {prefix}apt-get update && apt-get install -y --no-install-recommends {pkgs} "
            f"&& rm -rf /var/lib/apt/lists/*\n"
        )
    if fingerprint.pkg_manager == "apk":
        rewrite = mirror_policy.apk_rewrite_snippet()
        prefix = f"{rewrite} && " if rewrite else ""
        pkgs = " ".join(REQUIRED_APK_PACKAGES)
        return (
            f"FROM {project_image_ref}\n"
            f"RUN {prefix}apk add --no-cache {pkgs}\n"
        )
    raise ExecutionError(
        "ANALYZER_BASE_UNSUPPORTED",
        f"基础镜像缺少受支持的包管理器 (apt/apk)，无法自动派生分析环境: os={fingerprint.os_id}, pkg={fingerprint.pkg_manager}",
        phase="analyzer_overlay",
        details=fingerprint.to_dict(),
    )


def compute_analyzer_cache_tag(
    *,
    project_image_id: str,
    mirror_policy: MirrorPolicy,
    recipe_version: str = ANALYZER_RECIPE_VERSION,
) -> str:
    key_material = f"{project_image_id}|{recipe_version}|{mirror_policy.digest()}".encode("utf-8")
    digest = hashlib.sha256(key_material).hexdigest()[:20]
    return f"toolchain-analyzer:{digest}"


class AnalyzerOverlayBuilder:
    """确保所有分析阶段运行在具备 git/strace/python3 且工具链可核验的受控镜像内。"""

    def __init__(self, docker: DockerClient, *, mirror_policy: MirrorPolicy | None = None) -> None:
        self.docker = docker
        self.mirror_policy = mirror_policy or MirrorPolicy.from_env()

    def probe_image(self, image_ref: str, *, job_id: str, label_suffix: str) -> ToolchainFingerprint:
        res = self.docker.run_container(
            name=f"tc-fp-{label_suffix}-{uuid.uuid4().hex[:8]}",
            image=image_ref,
            entrypoint="/bin/sh",
            command=["-c", PROBE_SHELL_SCRIPT],
            job_id=job_id,
            stage_job_id=f"{job_id}-fp-{label_suffix}",
            network="none",
            timeout_seconds=45,
        )
        if res.exit_code != 0:
            raise ExecutionError(
                "ANALYZER_BASE_UNSUPPORTED",
                f"无法在项目镜像中运行 /bin/sh 环境探针（可能是 distroless 或 scratch 镜像）: {res.stderr.strip()}",
                phase="analyzer_overlay",
            )
        return parse_probe_output(res.stdout)

    def ensure_analyzer_image(
        self,
        *,
        project_image_id: str,
        project_image_tag: str | None = None,
        job_id: str,
        cancel_event: threading.Event | None = None,
    ) -> AnalyzerOverlayResult:
        before_fp = self.probe_image(project_image_id, job_id=job_id, label_suffix="before")
        if not before_fp.is_gnu_make():
            raise ExecutionError(
                "ANALYZER_BASE_UNSUPPORTED",
                f"项目镜像未安装 GNU Make，无法执行 GNU Make 依赖分析: make={before_fp.make_version or 'missing'}",
                phase="analyzer_overlay",
                details=before_fp.to_dict(),
            )

        # 若项目镜像本身已具备完整分析工具，直接零叠加复用，无需联网
        if before_fp.has_all_analyzer_tools():
            return AnalyzerOverlayResult(
                project_image_id=project_image_id,
                analyzer_image_id=project_image_id,
                analyzer_image_tag=project_image_tag or project_image_id,
                cache_hit=True,
                overlay_applied=False,
                recipe_version=ANALYZER_RECIPE_VERSION,
                mirror_policy_digest=self.mirror_policy.digest(),
                analyzer_dockerfile="",
                before_fingerprint=before_fp,
                after_fingerprint=before_fp,
                toolchain_fingerprint_changed=False,
            )

        cache_tag = compute_analyzer_cache_tag(
            project_image_id=project_image_id,
            mirror_policy=self.mirror_policy,
        )
        # BuildKit 不接受本地 sha256:<id> 作为 FROM 引用，优先使用同一镜像的本地 tag 派生
        from_ref = project_image_tag or project_image_id
        dockerfile_text = render_analyzer_dockerfile(
            project_image_ref=from_ref,
            fingerprint=before_fp,
            mirror_policy=self.mirror_policy,
        )

        # 缓存命中直接离线复用
        cached = self.docker._run_cli(["image", "inspect", "--format", "{{.Id}}", cache_tag], timeout=15, check=False)
        if cached.returncode == 0 and cached.stdout.strip():
            analyzer_id = cached.stdout.strip()
            after_fp = self.probe_image(analyzer_id, job_id=job_id, label_suffix="cached")
            return AnalyzerOverlayResult(
                project_image_id=project_image_id,
                analyzer_image_id=analyzer_id,
                analyzer_image_tag=cache_tag,
                cache_hit=True,
                overlay_applied=True,
                recipe_version=ANALYZER_RECIPE_VERSION,
                mirror_policy_digest=self.mirror_policy.digest(),
                analyzer_dockerfile=dockerfile_text,
                before_fingerprint=before_fp,
                after_fingerprint=after_fp,
                toolchain_fingerprint_changed=before_fp.compiler_digest() != after_fp.compiler_digest(),
            )

        with tempfile.TemporaryDirectory(prefix="tc-overlay-") as tmp_dir:
            df_path = Path(tmp_dir) / "Analyzer.Dockerfile"
            df_path.write_text(dockerfile_text, encoding="utf-8")
            build_res = self.docker.build_image(
                context_dir=Path(tmp_dir),
                dockerfile_path=df_path,
                tag=cache_tag,
                timeout_seconds=600,
                cancel_event=cancel_event,
            )
            if build_res.cancelled:
                raise ExecutionError("JOB_CANCELLED", "Analyzer Overlay 构建已取消", phase="analyzer_overlay")

        after_fp = self.probe_image(build_res.image_id, job_id=job_id, label_suffix="after")
        if not after_fp.has_all_analyzer_tools():
            raise ExecutionError(
                "ANALYZER_OVERLAY_INCOMPLETE",
                "Analyzer Overlay 构建完成后仍缺少 git/strace/python3 必需工具",
                phase="analyzer_overlay",
                details=after_fp.to_dict(),
            )

        return AnalyzerOverlayResult(
            project_image_id=project_image_id,
            analyzer_image_id=build_res.image_id,
            analyzer_image_tag=cache_tag,
            cache_hit=False,
            overlay_applied=True,
            recipe_version=ANALYZER_RECIPE_VERSION,
            mirror_policy_digest=self.mirror_policy.digest(),
            analyzer_dockerfile=dockerfile_text,
            before_fingerprint=before_fp,
            after_fingerprint=after_fp,
            toolchain_fingerprint_changed=before_fp.compiler_digest() != after_fp.compiler_digest(),
        )
