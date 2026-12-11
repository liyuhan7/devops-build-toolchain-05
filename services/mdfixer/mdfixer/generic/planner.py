"""基于源码 span 声明图与 DIS 分类的确定性显式 Makefile 缺失依赖修复规划器。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import difflib
from fnmatch import fnmatch
import hashlib
import posixpath
import re
from typing import Any, Literal

RepairStatus = Literal["PLANNED", "SKIPPED", "REPAIR_REJECTED"]
DeclarationStyle = Literal["TARGET", "PURE_MACRO", "HYBRID"]

MACRO_ASSIGN_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(:=|\+=|=)\s*(.*)$")
MACRO_REF_RE = re.compile(r"\$\(([A-Za-z_][A-Za-z0-9_]*)\)|\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
DYNAMIC_FUNC_RE = re.compile(r"\$\(\s*(wildcard|shell|eval|foreach|call|patsubst|subst|abspath|realpath|findstring)\b")
SUFFIX_RULE_RE = re.compile(r"^\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?$")


@dataclass
class LogicalLine:
    start_line: int  # 0-based inclusive
    end_line: int    # 0-based inclusive
    joined_text: str


@dataclass
class MacroDefinition:
    name: str
    operator: str
    value: str
    start_line: int
    end_line: int
    file_path: str


@dataclass
class RuleDeclaration:
    targets: list[str]
    regular_raw: str
    order_only_raw: str
    start_line: int
    end_line: int
    file_path: str
    is_implicit: bool
    is_dynamic: bool
    macro_refs: list[str] = field(default_factory=list)


@dataclass
class TargetRepairAction:
    target: str
    missing_dependency: str
    file_path: str
    style: DeclarationStyle
    dis_score: int
    strategy: str
    derived_macro: str | None = None


@dataclass
class RepairPlanResult:
    status: RepairStatus
    reason_code: str | None
    message: str
    scope: Literal["current_missing", "introduced_only"]
    actions: list[TargetRepairAction] = field(default_factory=list)
    rejected_items: list[dict[str, Any]] = field(default_factory=list)
    updated_files: dict[str, str] = field(default_factory=dict)
    unified_diff: str = ""
    patch_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason_code": self.reason_code,
            "message": self.message,
            "scope": self.scope,
            "actions": [asdict(item) for item in self.actions],
            "rejected_items": self.rejected_items,
            "changed_files": sorted(self.updated_files.keys()),
            "patch_sha256": self.patch_sha256,
            "unified_diff": self.unified_diff,
        }


def _collect_logical_lines(lines: list[str]) -> list[LogicalLine]:
    result: list[LogicalLine] = []
    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        if raw.startswith("\t") or not raw.strip() or raw.lstrip().startswith("#"):
            idx += 1
            continue
        start = idx
        parts: list[str] = []
        while idx < len(lines):
            cur = lines[idx].rstrip("\r\n")
            if cur.endswith("\\"):
                parts.append(cur[:-1].rstrip())
                idx += 1
            else:
                parts.append(cur)
                break
        result.append(LogicalLine(start_line=start, end_line=idx, joined_text=" ".join(parts)))
        idx += 1
    return result


def _extract_macro_refs(text: str) -> list[str]:
    refs: list[str] = []
    for match in MACRO_REF_RE.finditer(text):
        name = match.group(1) or match.group(2)
        if name and name not in refs:
            refs.append(name)
    return refs


def parse_makefile_declarations(file_path: str, content: str) -> tuple[dict[str, list[MacroDefinition]], list[RuleDeclaration]]:
    """解析 Makefile 的宏定义与显式/隐式规则，保留物理行号 span。"""
    lines = content.splitlines(keepends=True)
    logical_lines = _collect_logical_lines(lines)
    macros: dict[str, list[MacroDefinition]] = {}
    rules: list[RuleDeclaration] = []

    for item in logical_lines:
        text = item.joined_text
        # 跳过条件指令块头（后续由多定义检查拦住模糊宏）
        first_word = text.lstrip().split(None, 1)[0] if text.strip() else ""
        if first_word in {"ifeq", "ifneq", "ifdef", "ifndef", "else", "endif", "include", "-include", "sinclude", "override", "export", "define", "endef"}:
            continue

        macro_match = MACRO_ASSIGN_RE.match(text)
        if macro_match:
            name, op, value = macro_match.group(1), macro_match.group(2), macro_match.group(3).strip()
            macros.setdefault(name, []).append(
                MacroDefinition(
                    name=name,
                    operator=op,
                    value=value,
                    start_line=item.start_line,
                    end_line=item.end_line,
                    file_path=file_path,
                )
            )
            continue

        # 排除目标特定变量赋值 (target: VAR = val)
        if ":" in text and not text.lstrip().startswith("."):
            lhs, rhs = text.split(":", 1)
            if rhs.startswith("="):
                continue
            if re.match(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*(:=|\+=|=)", rhs):
                continue
            regular_raw, _, order_only_raw = rhs.partition("|")
            # 去掉行尾注释但保留前导主体
            regular_clean = regular_raw.split("#", 1)[0].strip()
            order_only_clean = order_only_raw.split("#", 1)[0].strip()
            targets = [t.strip() for t in lhs.split() if t.strip()]
            if not targets:
                continue
            is_implicit = any("%" in t or SUFFIX_RULE_RE.match(t) for t in targets)
            is_dynamic = bool(DYNAMIC_FUNC_RE.search(text))
            rules.append(
                RuleDeclaration(
                    targets=targets,
                    regular_raw=regular_clean,
                    order_only_raw=order_only_clean,
                    start_line=item.start_line,
                    end_line=item.end_line,
                    file_path=file_path,
                    is_implicit=is_implicit,
                    is_dynamic=is_dynamic,
                    macro_refs=_extract_macro_refs(regular_clean),
                )
            )
        elif ":" in text and text.lstrip().startswith("."):
            lhs = text.split(":", 1)[0].strip()
            if SUFFIX_RULE_RE.match(lhs):
                rules.append(
                    RuleDeclaration(
                        targets=[lhs],
                        regular_raw="",
                        order_only_raw="",
                        start_line=item.start_line,
                        end_line=item.end_line,
                        file_path=file_path,
                        is_implicit=True,
                        is_dynamic=False,
                    )
                )

    return macros, rules


def _expand_tokens(raw_text: str, macros: dict[str, list[MacroDefinition]], depth: int = 0) -> set[str]:
    if depth > 6:
        return set(raw_text.split())
    expanded = raw_text
    for match in MACRO_REF_RE.finditer(raw_text):
        name = match.group(1) or match.group(2)
        defs = macros.get(name, [])
        if len(defs) == 1:
            expanded = expanded.replace(match.group(0), defs[0].value)
    if expanded != raw_text:
        return _expand_tokens(expanded, macros, depth + 1)
    return {posixpath.normpath(tok) for tok in expanded.split() if tok}


def _classify_rule_style(rule: RuleDeclaration) -> tuple[DeclarationStyle, int]:
    """依据 ASE '25 声明距离分数 (DIS) 分类显式声明风格。"""
    refs = rule.macro_refs
    stripped = MACRO_REF_RE.sub("", rule.regular_raw).strip()
    if not refs:
        return "TARGET", 1
    if not stripped:
        return "PURE_MACRO", 2
    return "HYBRID", 2


def _make_derived_macro_name(target: str, existing_macros: set[str]) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", target).strip("_").upper() or "TARGET"
    base = f"{stem}_DEPS"
    candidate = base
    suffix = 2
    while candidate in existing_macros:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def _insert_dep_into_line_preserving_eol(line: str, dep: str, *, before_pipe: bool = False) -> str:
    eol = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
    body = line[: -len(eol)] if eol else line
    comment = ""
    if "#" in body:
        body, hash_sep, rest = body.partition("#")
        comment = hash_sep + rest

    if before_pipe and "|" in body:
        left, pipe, right = body.partition("|")
        updated = f"{left.rstrip()} {dep} {pipe}{right}"
    else:
        updated = f"{body.rstrip()} {dep}"
    if comment:
        updated = f"{updated.rstrip()} {comment}"
    return updated + eol


def _is_path_allowed(file_path: str, allowed_patterns: list[str]) -> bool:
    norm = posixpath.normpath(file_path)
    return any(fnmatch(norm, pat) or norm == pat for pat in allowed_patterns)


def plan_and_generate_patch(
    *,
    makefiles: dict[str, str],
    findings: list[dict[str, Any]],
    existing_source_files: set[str],
    allowed_declaration_paths: list[str],
    maximum_changed_files: int = 3,
    scope: Literal["current_missing", "introduced_only"] = "current_missing",
    introduced_keys: set[tuple[str, str, str, str, str | None]] | None = None,
) -> RepairPlanResult:
    """对授权范围内的 MISSING 依赖执行确定性显式修复并生成标准 Unified Diff。"""
    missing_items = [item for item in findings if item.get("category") == "MISSING"]
    if scope == "introduced_only" and introduced_keys is not None:
        filtered: list[dict[str, Any]] = []
        for item in missing_items:
            key = (
                str(item["category"]),
                str(item["target"]),
                str(item.get("ecosystem", "make")),
                str(item["dependency"]),
                item.get("scope"),
            )
            if key in introduced_keys:
                filtered.append(item)
        missing_items = filtered

    if not missing_items:
        return RepairPlanResult(
            status="SKIPPED",
            reason_code="NO_MISSING_DEPENDENCY",
            message="当前授权范围内不存在需要修复的缺失依赖",
            scope=scope,
        )

    # 按文件解析声明图，并建立全局宏引用计数（用于共享宏保护）
    working_contents = dict(makefiles)
    actions: list[TargetRepairAction] = []
    rejected: list[dict[str, Any]] = []

    for item in missing_items:
        target = posixpath.normpath(str(item["target"]))
        dep = posixpath.normpath(str(item["dependency"]))

        if dep not in existing_source_files:
            rejected.append(
                {"target": target, "dependency": dep, "reason_code": "MISSING_INPUT", "message": f"缺失输入文件不存在于源码树: {dep}"}
            )
            continue

        # 每次按当前文件内容重新解析，保证同一文件多次修复时行号与宏名绝对准确
        matched_rules: list[tuple[str, RuleDeclaration, dict[str, list[MacroDefinition]], list[RuleDeclaration]]] = []
        implicit_candidates: list[str] = []

        for mf_path, mf_content in sorted(working_contents.items()):
            macros, rules = parse_makefile_declarations(mf_path, mf_content)
            for rule in rules:
                if rule.is_implicit:
                    if any(
                        target.endswith(t.split("%", 1)[1])
                        for t in rule.targets
                        if "%" in t
                    ) or any(SUFFIX_RULE_RE.match(t) for t in rule.targets):
                        implicit_candidates.append(mf_path)
                    continue
                if target in [posixpath.normpath(t) for t in rule.targets]:
                    matched_rules.append((mf_path, rule, macros, rules))

        if not matched_rules:
            code = "IMPLICIT_RULE_UNSUPPORTED" if implicit_candidates else "AMBIGUOUS_DECLARATION"
            msg = (
                f"目标 {target} 仅由隐式模式或后缀规则声明，MVP 确定性引擎拒绝修改隐式规则"
                if implicit_candidates
                else f"未在受控 Makefile 中找到目标 {target} 的显式声明"
            )
            rejected.append({"target": target, "dependency": dep, "reason_code": code, "message": msg})
            continue

        if len(matched_rules) > 1:
            rejected.append(
                {
                    "target": target,
                    "dependency": dep,
                    "reason_code": "AMBIGUOUS_DECLARATION",
                    "message": f"目标 {target} 在多处显式规则中出现，拒绝模糊修改",
                }
            )
            continue

        mf_path, rule, macros, all_rules = matched_rules[0]
        if not _is_path_allowed(mf_path, allowed_declaration_paths):
            rejected.append(
                {
                    "target": target,
                    "dependency": dep,
                    "reason_code": "POLICY_VIOLATION",
                    "message": f"声明文件 {mf_path} 不在允许修改白名单中",
                }
            )
            continue
        if rule.is_dynamic or len(rule.targets) > 1:
            rejected.append(
                {
                    "target": target,
                    "dependency": dep,
                    "reason_code": "AMBIGUOUS_DECLARATION",
                    "message": f"目标 {target} 使用了动态 Make 函数或多目标共享规则，拒绝猜测修改",
                }
            )
            continue

        # 展开去重检查：若已通过宏或显式声明包含，则保持幂等
        already_declared = _expand_tokens(rule.regular_raw, macros)
        if dep in already_declared:
            continue

        style, dis = _classify_rule_style(rule)
        lines = working_contents[mf_path].splitlines(keepends=True)

        if style == "PURE_MACRO" and len(rule.macro_refs) == 1:
            macro_name = rule.macro_refs[0]
            defs = macros.get(macro_name, [])
            # 统计该宏在当前 Makefile 中被多少个不同目标引用（共享宏保护）
            ref_targets = {
                posixpath.normpath(t)
                for r in all_rules
                if macro_name in r.macro_refs
                for t in r.targets
            }
            authorized_targets = {posixpath.normpath(str(x["target"])) for x in missing_items}
            macro_is_dynamic = any(DYNAMIC_FUNC_RE.search(d.value) for d in defs)

            if len(defs) == 1 and not macro_is_dynamic and ref_targets <= authorized_targets and len(ref_targets) == 1:
                mdef = defs[0]
                lines[mdef.end_line] = _insert_dep_into_line_preserving_eol(lines[mdef.end_line], dep)
                working_contents[mf_path] = "".join(lines)
                actions.append(
                    TargetRepairAction(
                        target=target,
                        missing_dependency=dep,
                        file_path=mf_path,
                        style="PURE_MACRO",
                        dis_score=dis,
                        strategy="UPDATE_EXCLUSIVE_MACRO",
                        derived_macro=macro_name,
                    )
                )
                continue

            # 共享宏保护：不修改被其他目标共享的原宏，派生目标专用宏并接入当前显式目标
            derived_name = _make_derived_macro_name(target, set(macros.keys()))
            eol = "\r\n" if lines[rule.start_line].endswith("\r\n") else "\n"
            lines[rule.end_line] = _insert_dep_into_line_preserving_eol(
                lines[rule.end_line], f"$({derived_name})", before_pipe=True
            )
            lines.insert(rule.start_line, f"{derived_name} := {dep}{eol}")
            working_contents[mf_path] = "".join(lines)
            actions.append(
                TargetRepairAction(
                    target=target,
                    missing_dependency=dep,
                    file_path=mf_path,
                    style="PURE_MACRO",
                    dis_score=dis,
                    strategy="DERIVE_DEDICATED_MACRO_FOR_SHARED_MACRO",
                    derived_macro=derived_name,
                )
            )
            continue

        # TARGET 直接追加或 HYBRID 原子追加（确保插入在 order-only '|' 之前）
        lines[rule.end_line] = _insert_dep_into_line_preserving_eol(
            lines[rule.end_line], dep, before_pipe=True
        )
        working_contents[mf_path] = "".join(lines)
        actions.append(
            TargetRepairAction(
                target=target,
                missing_dependency=dep,
                file_path=mf_path,
                style=style,
                dis_score=dis,
                strategy="APPEND_TARGET_PREREQUISITE" if style == "TARGET" else "APPEND_HYBRID_ATOMIC_DEP",
            )
        )

    changed_files = {
        path: new_text
        for path, new_text in working_contents.items()
        if new_text != makefiles[path]
    }

    if rejected:
        primary_code = rejected[0]["reason_code"]
        return RepairPlanResult(
            status="REPAIR_REJECTED",
            reason_code=primary_code,
            message=f"存在 {len(rejected)} 项无法安全确定性修复的声明 ({primary_code})",
            scope=scope,
            actions=actions,
            rejected_items=rejected,
        )

    if len(changed_files) > maximum_changed_files:
        return RepairPlanResult(
            status="REPAIR_REJECTED",
            reason_code="POLICY_VIOLATION",
            message=f"修改文件数 ({len(changed_files)}) 超过上限 ({maximum_changed_files})",
            scope=scope,
            actions=actions,
            rejected_items=[{"reason_code": "POLICY_VIOLATION", "changed_files": sorted(changed_files.keys())}],
        )

    diff_chunks: list[str] = []
    for path in sorted(changed_files.keys()):
        before_lines = makefiles[path].splitlines(keepends=True)
        after_lines = changed_files[path].splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
            )
        )
        diff_chunks.extend(diff_lines)

    unified_diff = "".join(diff_chunks)
    patch_sha = hashlib.sha256(unified_diff.encode("utf-8")).hexdigest() if unified_diff else ""
    return RepairPlanResult(
        status="PLANNED",
        reason_code=None,
        message=f"已为 {len(actions)} 项缺失依赖生成确定性显式修复补丁",
        scope=scope,
        actions=actions,
        updated_files=changed_files,
        unified_diff=unified_diff,
        patch_sha256=patch_sha,
    )
