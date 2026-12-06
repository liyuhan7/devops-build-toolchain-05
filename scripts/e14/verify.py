"""离线复算 E14 证据哈希，并核对五阶段交接。"""

import argparse
from pathlib import Path, PurePosixPath
import shutil

from scripts.e12.pipeline import load, read_stage
from scripts.e14.stages import STAGES, digest


def verify(out, require_success=True):
    result = load(out / "result.json")
    status = result["status"]
    if status not in ("SUCCEEDED", "FAILED", "TIMED_OUT") or (require_success and status != "SUCCEEDED"):
        raise ValueError(f"任务状态 {status}")
    prefix = f"artifact://{result['job_id']}/"
    entries = {}
    for entry in result["artifacts"]:
        uri = entry["uri"]
        name = PurePosixPath(uri.removeprefix(prefix))
        if (not uri.startswith(prefix) or uri in entries or name.is_absolute()
                or ".." in name.parts or "\\" in str(name)):
            raise ValueError(f"非法或重复产物 URI {uri}")
        path = out / name
        if (not path.resolve().is_relative_to(out) or path.is_symlink()
                or path.stat().st_size != entry["bytes"] or digest(path) != entry["sha256"]):
            raise ValueError(f"产物哈希或长度不一致 {name}")
        entries[uri] = entry
    if status != "SUCCEEDED":
        return result
    if [item["name"] for item in result["stages"]] != list(STAGES):
        raise ValueError("五阶段缺失或顺序错误")
    for stage, role in STAGES.items():
        commit = result["base_commit"] if stage == "full-check" else result["target_commit"]
        _, _, ref = read_stage(out, result, stage, commit)
        envelope = load(out / f"{stage}.json")
        reply = load(out / f"{stage}-response.json")
        if entries.get(ref["uri"]) != ref or any(entries.get(item["uri"]) != item for item in envelope["artifacts"]):
            raise ValueError(f"阶段产物不在总清单 {stage}")
        fields = (reply["job_id"], reply["trace_id"], reply["stage"], reply["role"], reply["status"])
        if fields != (result["job_id"], result["trace_id"], stage, role, "SUCCEEDED"):
            raise ValueError(f"阶段响应身份不一致 {stage}")
    repair = load(out / "repair.json")["data"]
    recheck = load(out / "recheck.json")["data"]
    if repair["input_report"] != entries[prefix + "incremental-check.json"]:
        raise ValueError("修复所用报告不是本轮增量报告")
    if entries[prefix + "repair-input.json"]["sha256"] != repair["input_report"]["sha256"]:
        raise ValueError("修复输入报告字节不一致")
    if {repair["patch_sha256"], recheck["patch_sha256"]} != {entries[prefix + "candidate.patch"]["sha256"]}:
        raise ValueError("修复与复验使用的补丁不一致")
    if not recheck["validation"]["accepted"] or any(item["type"] == "MISSING" for item in recheck["findings"]):
        raise ValueError("补丁未被接受或仍存在缺失依赖")
    return result


def export(out, destination, result):
    destination.mkdir(parents=True, exist_ok=False)
    prefix = f"artifact://{result['job_id']}/"
    for entry in result["artifacts"]:
        name = entry["uri"].removeprefix(prefix)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / name, target)
    shutil.copyfile(out / "result.json", destination / "result.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--allow-failed", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        result = verify(out, not args.allow_failed)
        if args.export:
            export(out, args.export, result)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(result["status"], result["job_id"], result["trace_id"], f"SHA256_OK={len(result['artifacts'])}")


if __name__ == "__main__":
    main()
