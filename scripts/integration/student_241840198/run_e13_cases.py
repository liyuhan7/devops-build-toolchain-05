"""对 A 轨自有输入执行 E13 可见用例并记录独立判据。"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from verify_integration import read, save, verify


root = Path.cwd()
data = root / "data/personal-a"
output = root / "work/e13-visible-at658b"
output.mkdir()
e11a = read(data / "e11-a.json")
report = root / "work/e13-personal-a-report"
verify(report)


def run_case(name, request, expected_status=0, error=None):
    request_path = data / (name + ".json")
    save(request_path, request)
    run_dir = output / name
    command = [sys.executable, "run_e11e12.py", "run", "--request", str(request_path),
               "--out", str(run_dir)]
    save(output / (name + "-command.json"), command)
    with (output / (name + ".log")).open("w") as log:
        completed = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=220)
    result = read(run_dir / "result.json")
    assert completed.returncode == expected_status, result.get("error")
    if error is not None:
        assert result["error"]["code"] == error, result.get("error")
    save(output / (name + "-exit.json"), {"exit_code": completed.returncode, "status": result["status"]})
    return run_dir, result


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inside(path):
    return "/course/" + path.relative_to(root).as_posix()


def command(*args):
    return subprocess.check_output(args, text=True).strip()


subprocess.run([
    sys.executable, "labs/e13e14/handoff_a_to_b.py",
    "--a-result", str(report / "result.json"), "--target-sha", e11a["target"],
    "--out", str(data / "handoff.json"),
], check=True)
handoff = data / "handoff.json"
e11b = dict(e11a, mode="e11-b", fixed_report=inside(handoff),
            fixed_report_sha256=digest(handoff))
c1, c1_result = run_case("C1-live-handoff", e11b)
assert c1_result["status"] == "SUCCEEDED"
assert read(c1 / "fixed-md-input.json") == read(handoff)
assert read(c1 / "recheck.json")["data"]["validation"]["accepted"]
assert not any(x["type"] == "MISSING" for x in read(c1 / "recheck.json")["data"]["findings"])

old = data / "stale-handoff.json"
save(old, dict(read(handoff), commit=e11a["base"]))
run_case("C2-stale", dict(e11b, fixed_report=inside(old), fixed_report_sha256=digest(old)),
         1, "STALE_REPORT")

changed = data / "changed-handoff.json"
changed.write_bytes(handoff.read_bytes() + b"\n")
assert digest(changed) != digest(handoff)
save(output / "C3-hashes.json", {"original": digest(handoff), "changed": digest(changed)})
run_case("C3-changed", dict(e11b, fixed_report=inside(changed)), 1, "ARTIFACT_HASH_MISMATCH")

timeout, _ = run_case("C4-timeout", dict(e11b, build_timeout=0.01), 1, "DRAFT_FAILED")
draft = read(timeout / "draft-build/result.json")
assert draft["status"] == "TIMED_OUT"
processes = command("ps", "-eo", "pid,args")
assert not any("docker build" in line and timeout.name in line for line in processes.splitlines())
running_images = command("docker", "ps", "--format", "{{.Image}}").splitlines()
assert not any(item["tag"] in running_images for item in draft["attempts"])
save(output / "C4-cleanup.json", {"matching_build_client": False, "running_attempt_container": False})

# 保留合法但不完整的补丁，检查构建通过后能否拒绝遗留的 MD。
sys.path.insert(0, str(root / "labs/e8e10"))
from lab import patch, validate

project = data / "repo"
before_head = command("git", "-C", str(project), "rev-parse", "HEAD")
before_status = command("git", "-C", str(project), "status", "--porcelain")
before_hash = digest(project / "Makefile")
assert not before_status
report_data = read(handoff)["data"]
report_data["findings"] = [
    item for item in report_data["findings"] if item["dependency"] != "config.h"
]
diff, _ = patch(project, report_data)
assert diff
patchfile = output / "C5-incomplete.patch"
patchfile.write_text(diff)
verdict = validate(project, patchfile, output / "C5-rejected")
assert verdict["checks"]["patch_applies"] and verdict["checks"]["build"]
assert not verdict["checks"]["no_missing"]
assert verdict["accepted"] is False and verdict["rollback"] and verdict["source_unchanged"]
after_head = command("git", "-C", str(project), "rev-parse", "HEAD")
after_status = command("git", "-C", str(project), "status", "--porcelain")
after_hash = digest(project / "Makefile")
assert (before_head, before_status, before_hash) == (after_head, after_status, after_hash)
save(output / "C5-original-state.json", {
    "before_head": before_head, "after_head": after_head,
    "before_makefile": before_hash, "after_makefile": after_hash,
    "before_status": before_status, "after_status": after_status,
})

probe = output / "C6-probe.log"
probe.write_text('api_key = "' + 'sk-' + 'demo1234567890abcdefghijk"\n')
scans = {}
for name, expected in (("hit", 1), ("clean", 0)):
    if name == "clean":
        probe.write_text("sanitized fixture\n")
    with (output / f"C6-{name}.txt").open("w") as log:
        run = subprocess.run([sys.executable, "labs/e13e14/scan_runtime_logs.py", str(probe)], stdout=log)
    assert run.returncode == expected
    scans[name] = {"exit": run.returncode, "sha256": digest(probe)}
save(output / "C6-scan.json", scans)

_, failed = run_case("C7-failed", dict(e11a, base="0" * 40), 1, "COMMAND_FAILED")
good_dir, good = run_case("C7-success", e11a)
verify(good_dir)
assert failed["job_id"] != good["job_id"] and failed["trace_id"] != good["trace_id"]
save(output / "summary.json", {"C1": "local-live-handoff", "C2": "stale-rejected",
     "C3": "hash-rejected", "C4": "timeout", "C5": "rollback",
     "C6": "blocked-then-clean", "C7": "isolated", "C8": "see E12 API client evidence"})
