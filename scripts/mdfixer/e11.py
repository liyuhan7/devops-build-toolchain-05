"""E11-B 入口：构建教学镜像、生成样例、运行组内集成。"""
import argparse
import os
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("build", "prepare", "test", "run"))
    parser.add_argument("--request")
    parser.add_argument("--out")
    parser.add_argument("--image")
    parser.add_argument("--base-image")
    parser.add_argument("--docker-cli-image")
    parser.add_argument("--apt-mirror")
    parser.add_argument("--pip-index")
    parser.add_argument("--sample-base-image")
    parser.add_argument("--sample-apt-mirror")
    parser.add_argument("--style", choices=("direct", "macro", "mixed"), default="direct")
    args = parser.parse_args(argv)
    if os.name != "posix":
        parser.error("请在 Linux 或 WSL 的 Docker 环境运行")
    try:
        student_id = subprocess.check_output(["git", "config", "--local", "user.name"],
                                             cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        parser.error("请先将仓库本地 git user.name 设为本人数字学号")
    if not re.fullmatch(r"[0-9]{6,16}", student_id):
        parser.error("git user.name 必须是本人数字学号")
    image = args.image or f"course-e11-b:{student_id}"
    if args.stage == "build":
        command = ["docker", "build", "--progress=plain", "-f", str(ROOT / "services/mdfixer/Dockerfile.e11"),
                   "-t", image]
        for option, value in (("BASE_IMAGE", args.base_image), ("DOCKER_CLI_IMAGE", args.docker_cli_image),
                              ("APT_MIRROR", args.apt_mirror), ("PIP_INDEX", args.pip_index)):
            if value is not None:
                command += ["--build-arg", f"{option}={value}"]
        command.append(str(ROOT))
    else:
        socket = (["--network", "bridge", "--group-add", str(Path("/var/run/docker.sock").stat().st_gid),
                   "-v", "/var/run/docker.sock:/var/run/docker.sock"] if args.stage == "run"
                  else ["--network", "none"])
        command = ["docker", "run", "--rm", *socket, "--cap-add", "SYS_PTRACE",
                   "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
                   "-v", f"{ROOT}:/repo", "-w", "/repo", image, "python3"]
        if args.stage == "prepare":
            command += ["-m", "scripts.mdfixer.e11_sample", "--style", args.style]
            if args.sample_base_image is not None:
                command += ["--base-image", args.sample_base_image]
            if args.sample_apt_mirror is not None:
                command += ["--apt-mirror", args.sample_apt_mirror]
        elif args.stage == "test":
            command += ["-m", "unittest", "discover", "-s", "tests/mdfixer_lab",
                        "-p", "test_*.py", "-v"]
        else:
            if not args.request or not args.out:
                parser.error("run 需要 --request 与 --out")
            request, output = (ROOT / args.request).resolve(), (ROOT / args.out).resolve()
            if not request.is_relative_to((ROOT / "data").resolve()):
                parser.error("--request 必须位于 data/ 下")
            if not output.is_relative_to((ROOT / "work").resolve()) or output == (ROOT / "work").resolve():
                parser.error("--out 必须位于 work/ 的新目录")
            command += ["-m", "scripts.mdfixer.e11_pipeline", "--request",
                        "/repo/" + request.relative_to(ROOT).as_posix(), "--out",
                        "/repo/" + output.relative_to(ROOT).as_posix()]
    print("IMAGE=" + image, flush=True)
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
