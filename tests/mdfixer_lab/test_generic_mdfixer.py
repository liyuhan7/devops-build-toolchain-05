"""通用 MDFixer 规划器与六步门禁验证器测试：Target/独享宏/共享宏保护/Hybrid/隐式拒修与回滚。"""

from __future__ import annotations

import sys
from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
MDFIXER_ROOT = REPO_ROOT / "services" / "mdfixer"
if str(MDFIXER_ROOT) not in sys.path:
    sys.path.insert(0, str(MDFIXER_ROOT))

from mdfixer.generic.planner import plan_and_generate_patch  # noqa: E402
from mdfixer.generic.validator import (  # noqa: E402
    HeaderProbeResult,
    RecheckOutcome,
    verify_repair_patch,
)


class GenericMDFixerPlannerTests(unittest.TestCase):
    def test_target_direct_with_order_only_and_idempotency(self) -> None:
        makefile = (
            "build/format.o: src/format.c include/ops.h | build\n"
            "\t$(CC) -c src/format.c -o build/format.o\n"
        )
        findings = [{"category": "MISSING", "target": "build/format.o", "dependency": "include/version.h"}]
        plan = plan_and_generate_patch(
            makefiles={"Makefile": makefile},
            findings=findings,
            existing_source_files={"src/format.c", "include/ops.h", "include/version.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(plan.status, "PLANNED")
        self.assertEqual(plan.actions[0].style, "TARGET")
        updated = plan.updated_files["Makefile"]
        # 必须插在 order-only '|' 之前
        self.assertIn("build/format.o: src/format.c include/ops.h include/version.h | build", updated)

        # 二次运行保持幂等（无 diff）
        again = plan_and_generate_patch(
            makefiles={"Makefile": updated},
            findings=findings,
            existing_source_files={"src/format.c", "include/ops.h", "include/version.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(again.status, "PLANNED")
        self.assertEqual(again.unified_diff, "")

    def test_exclusive_macro_updated_and_shared_macro_protected(self) -> None:
        # 1) 独享宏：直接更新原宏
        exclusive_mk = (
            "FMT_DEPS := src/format.c include/ops.h\n"
            "build/format.o: $(FMT_DEPS)\n"
            "\t$(CC) -c src/format.c -o build/format.o\n"
        )
        plan1 = plan_and_generate_patch(
            makefiles={"Makefile": exclusive_mk},
            findings=[{"category": "MISSING", "target": "build/format.o", "dependency": "include/version.h"}],
            existing_source_files={"src/format.c", "include/ops.h", "include/version.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(plan1.status, "PLANNED")
        self.assertEqual(plan1.actions[0].strategy, "UPDATE_EXCLUSIVE_MACRO")
        self.assertIn("FMT_DEPS := src/format.c include/ops.h include/version.h", plan1.updated_files["Makefile"])

        # 2) 共享宏：不修改被 main.o 共享的原 COMMON_HDRS，自动派生专用宏
        shared_mk = (
            "COMMON_HDRS := include/ops.h\n"
            "build/main.o: $(COMMON_HDRS)\n"
            "\t$(CC) -c src/main.c -o build/main.o\n"
            "build/format.o: $(COMMON_HDRS)\n"
            "\t$(CC) -c src/format.c -o build/format.o\n"
        )
        plan2 = plan_and_generate_patch(
            makefiles={"Makefile": shared_mk},
            findings=[{"category": "MISSING", "target": "build/format.o", "dependency": "include/version.h"}],
            existing_source_files={"include/ops.h", "include/version.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(plan2.status, "PLANNED")
        self.assertEqual(plan2.actions[0].strategy, "DERIVE_DEDICATED_MACRO_FOR_SHARED_MACRO")
        updated = plan2.updated_files["Makefile"]
        self.assertIn("COMMON_HDRS := include/ops.h\n", updated)
        self.assertIn("BUILD_FORMAT_O_DEPS := include/version.h\n", updated)
        self.assertIn("build/format.o: $(COMMON_HDRS) $(BUILD_FORMAT_O_DEPS)", updated)

    def test_rejects_implicit_rules_and_skips_when_no_missing(self) -> None:
        implicit_mk = "%.o: %.c\n\t$(CC) -c $< -o $@\n"
        plan = plan_and_generate_patch(
            makefiles={"Makefile": implicit_mk},
            findings=[{"category": "MISSING", "target": "main.o", "dependency": "extra.h"}],
            existing_source_files={"extra.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(plan.status, "REPAIR_REJECTED")
        self.assertEqual(plan.reason_code, "IMPLICIT_RULE_UNSUPPORTED")

        skipped = plan_and_generate_patch(
            makefiles={"Makefile": implicit_mk},
            findings=[{"category": "REDUNDANT", "target": "main.o", "dependency": "unused.h"}],
            existing_source_files={"unused.h"},
            allowed_declaration_paths=["Makefile"],
        )
        self.assertEqual(skipped.status, "SKIPPED")
        self.assertEqual(skipped.reason_code, "NO_MISSING_DEPENDENCY")


class GenericMDFixerValidatorTests(unittest.TestCase):
    def test_six_gate_validation_accepts_and_rolls_back_on_failure(self) -> None:
        class GoodExecutor:
            discarded = False

            def apply_patch(self, unified_diff: str):
                return True, "ok"

            def run_fresh_build(self):
                return True, "ok"

            def run_tests(self):
                return True, "ok"

            def run_noop_make(self, targets: list[str]):
                return True, "nothing to do"

            def probe_header_incremental_rebuild(self, header: str, targets: list[str]):
                return [
                    HeaderProbeResult(
                        header=header,
                        target=t,
                        old_mtime_ns=100,
                        new_mtime_ns=200,
                        header_hash_unchanged=True,
                        rebuilt_observed=True,
                        exit_code=0,
                    )
                    for t in targets
                ]

            def run_full_recheck(self):
                return RecheckOutcome(status="SUCCEEDED", remaining_missing=0, remaining_redundant=1)

            def discard_sandbox(self) -> None:
                self.discarded = True

        good = GoodExecutor()
        report = verify_repair_patch(
            unified_diff="--- a/Makefile\n+++ b/Makefile\n",
            build_command=["make", "-j1", "all"],
            repaired_pairs=[("build/format.o", "include/version.h")],
            executor=good,
        )
        self.assertEqual(report.outcome, "ACCEPTED")
        self.assertFalse(good.discarded)
        self.assertTrue(all(report.gates.values()))
        self.assertEqual(report.remaining_redundant, 1)

        # build_command 带 -B 时必须拒绝增量验证并回滚
        bad_cmd_exec = GoodExecutor()
        rejected = verify_repair_patch(
            unified_diff="--- a/Makefile\n+++ b/Makefile\n",
            build_command=["make", "-B", "all"],
            repaired_pairs=[("build/format.o", "include/version.h")],
            executor=bad_cmd_exec,
        )
        self.assertEqual(rejected.outcome, "REJECTED")
        self.assertEqual(rejected.reason_code, "FRESHNESS_BUILD_CMD_UNSUPPORTED")
        self.assertTrue(bad_cmd_exec.discarded)
        self.assertTrue(rejected.rolled_back)


if __name__ == "__main__":
    unittest.main()
