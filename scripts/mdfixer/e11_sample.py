"""生成 E11-B 可复现的两提交 C/Make 样例与固定 MD 报告。"""
import hashlib
from pathlib import Path
import re

from scripts.mdfixer.e11_pipeline import save
from scripts.mdfixer.scenarios import commit, fixture, run, scan


BASE_IMAGE = "m.daocloud.io/docker.io/library/python:3.13-slim"
BASE_DIGEST = "70729b46c69b4f1e97c4822c1af3df53a1476cf5ddc6c087c0c10bc3a5678c2f"


def prepare(root, base_image=BASE_IMAGE, apt_mirror="https://mirrors.aliyun.com", style="direct"):
    if style not in ("direct", "macro", "mixed"):
        raise ValueError("不支持的 Make 声明风格")
    if base_image not in (BASE_IMAGE, "python:3.13-slim"):
        raise ValueError("样例只支持同一基础镜像的 DaoCloud 或 Docker Hub 地址")
    if apt_mirror and not re.fullmatch(r"https?://[A-Za-z0-9.:-]+", apt_mirror):
        raise ValueError("APT 镜像地址无效")
    sample_name = "integration-sample" if style == "direct" else f"integration-{style}"
    sample = Path(root) / "data" / sample_name
    if sample.exists():
        raise FileExistsError(f"保留已有样例：{sample}")
    sample.mkdir(parents=True)
    project = sample / "repo"
    fixture(project, style)
    base = run(["git", "rev-parse", "HEAD"], project).strip()
    broken = (
        f"FROM {base_image}\nWORKDIR /work\n"
        "COPY main.c helper.c config.h extra.h unused.h Makefile ./\n"
        "RUN make app\nCMD [\"./app\"]\n"
    )
    (project / "Dockerfile.broken").write_text(broken, encoding="utf-8")
    main = project / "main.c"
    main.write_text('#include "extra.h"\n' + main.read_text(encoding="utf-8"), encoding="utf-8")
    target = commit(project, "E11-B C1 add local header")
    install = "apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*"
    if apt_mirror:
        install = ("sed -i 's|http://deb.debian.org|" + apt_mirror + "|g' "
                   "/etc/apt/sources.list.d/debian.sources && " + install)
    candidate = broken.replace("FROM " + base_image, "FROM " + base_image + "@sha256:" + BASE_DIGEST).replace(
        "RUN make app",
        "RUN " + install + "\nRUN make app",
    )
    (sample / "candidate.Dockerfile").write_text(candidate, encoding="utf-8")
    fixed = sample / "fixed-md.json"
    save(fixed, {"schema_version": "e11e12-1", "kind": "fixed-md", "status": "SUCCEEDED",
                 "commit": target, "data": scan(project)})
    relative = f"data/{sample_name}/"
    save(sample / "e11-b.json", {
        "mode": "e11-b", "repo": relative + "repo", "base": base, "target": target,
        "candidate": relative + "candidate.Dockerfile", "fixed_report": relative + "fixed-md.json",
        "fixed_report_sha256": hashlib.sha256(fixed.read_bytes()).hexdigest(),
        "expected_output": "1", "build_timeout": 600,
    })
    save(sample / "dataset.json", {
        "source": "course-generated", "style": style, "base_commit": base, "target_commit": target,
        "purpose": "E11-B 固定报告验收样例；真实项目另行记录来源与适配",
    })
    return sample


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-image", default=BASE_IMAGE)
    parser.add_argument("--apt-mirror", default="https://mirrors.aliyun.com")
    parser.add_argument("--style", choices=("direct", "macro", "mixed"), default="direct")
    options = parser.parse_args()
    print(prepare(Path(__file__).resolve().parents[2], options.base_image, options.apt_mirror, options.style))
