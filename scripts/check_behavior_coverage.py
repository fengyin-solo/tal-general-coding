#!/usr/bin/env python3
"""Audit instruction-to-test coverage and executed counterexample evidence."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from contract_audit import (
    direct_assertion_quality,
    discover_tests as discover_test_nodes,
    find_occurrences,
    instruction_risk_units as semantic_risk_units,
    is_compound_contract,
    test_source_segment,
)


PACKAGES = {
    "json_text",
    "filesystem",
    "database",
    "time_selection",
    "atomic_publish",
    "http_network",
    "initial_baseline",
}
REQUIRED_BEHAVIOR_FIELDS = {
    "id",
    "location",
    "source_text",
    "behavior",
    "category",
    "fixture",
    "test_name",
    "assertion",
    "counterexample",
    "mutation",
}
FAIL_MARKERS = re.compile(r"\b(?:FAIL|FAILED|ERROR)\b", re.IGNORECASE)
PASS_MARKERS = re.compile(r"\b(?:PASS|PASSED|OK)\b", re.IGNORECASE)
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
ALLOWED_EVIDENCE_KINDS = {"isolated_mutation", "counterexample_impl"}
EQUIVALENT_MUTANT_KIND = "equivalent_mutant"
# 业界标准变异算子（Stryker / PIT / mutmut 的常用算子集）。
# 要求记录算子，是为了让反证可复现、可审查，而不是随意改一处代码。
MUTATION_OPERATORS = {
    "constant_replacement",   # 替换字面量/常量
    "statement_deletion",     # 删除一条语句
    "relational_operator",    # 改变比较符（> <-> >=）
    "branch_swap",            # 交换条件分支
    "return_value",           # 返回空值/默认值/错误值
    "boundary_shift",         # 边界偏移（+1 / -1）
    "condition_negation",     # 条件取反
    "other",
}
EQUIVALENT_MUTANT_RATIO_LIMIT = 0.10
BASELINE_SIGNALS = re.compile(r"固定\s*seed|确定性(?:初始)?数据|完整初始数据|initial dataset", re.IGNORECASE)
PATCH_TIMEOUT_SEC = 60

# FAIL_TO_PASS / PASS_TO_PASS（SWE-bench 评测协议）：
#   fail_to_pass —— 修复前失败、修复后必须通过，验证新行为生效
#   pass_to_pass —— 修复前后都通过，验证原有正常行为没有被破坏
VALID_BEHAVIOR_KINDS = {"fail_to_pass", "pass_to_pass"}
DEFAULT_BEHAVIOR_KIND = "fail_to_pass"

# 题面出现「修复动词 + 故障名词」时视为修复类题目，必须包含回归测试
REPAIR_VERB_RE = re.compile(r"修复|修好|改正|纠正|排查|解决|\bfix|\brepair|\bresolve", re.IGNORECASE)
REPAIR_FAULT_RE = re.compile(
    r"故障|缺陷|错误行为|不工作|无法运行|跑不通|崩溃|报错|结果不对|结果错误"
    r"|\bbug\b|\bbroken\b|\bfault\b|\bcrash|\bdefect\b|\bregression\b",
    re.IGNORECASE,
)
REGRESSION_EXEMPT_KEY = "regression_not_applicable_reason"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def strict_pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ValueError(f"重复 JSON 键: {key}")
        result[key] = value
    return result


def load_json(path, label, issues):
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=strict_pairs)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        issues.append(f"{label} 无法读取: {exc}")
        return None


def load_evidence(path, issues):
    records = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(f"反证证据无法读取: {exc}")
        return records
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line, object_pairs_hook=strict_pairs)
        except (json.JSONDecodeError, ValueError) as exc:
            issues.append(f"反证证据第 {line_number} 行不是合法 JSON: {exc}")
            continue
        if not isinstance(value, dict) or not isinstance(value.get("behavior_id"), str):
            issues.append(f"反证证据第 {line_number} 行缺少 behavior_id")
            continue
        behavior_id = value["behavior_id"]
        if behavior_id in records:
            issues.append(f"反证证据重复 behavior_id: {behavior_id}")
            continue
        records[behavior_id] = value
    return records


def appears(output, token, positive=True):
    lines = [line for line in output.splitlines() if token in line]
    marker = PASS_MARKERS if positive else FAIL_MARKERS
    return any(marker.search(line) for line in lines)


def verify_mutation_patch(task, record, behavior_id, issues):
    """校验反证补丁能干净应用，且应用后的文件哈希与记录一致。

    只校验 JSONL 里的 exit_code 与输出文件，等于完全信任出题人自述 —— 手写一个带
    FAIL 字样的文本就能通过。要求提供可应用的 unified diff 并核对变异后哈希，
    才能挡住「凭空编造一条反证记录」。
    """
    target = record.get("mutation_target")
    patch_text = record.get("mutation_patch")
    expected = record.get("mutation_sha256")
    task_root = Path(task).resolve()

    if not isinstance(target, str) or not target.strip():
        issues.append(f"{behavior_id}: 反证缺少 mutation_target（相对题目目录的变异文件路径）")
        return False
    if not isinstance(patch_text, str) or len(patch_text.strip()) < 20:
        issues.append(f"{behavior_id}: 反证缺少 mutation_patch（unified diff 文本）")
        return False
    if "---" not in patch_text or "+++" not in patch_text:
        issues.append(f"{behavior_id}: mutation_patch 不是 unified diff（缺少 --- / +++ 头）")
        return False

    target_path = (task_root / target).resolve()
    if not target_path.is_relative_to(task_root):
        issues.append(f"{behavior_id}: mutation_target 越出题目目录: {target}")
        return False
    if not target_path.is_file():
        issues.append(f"{behavior_id}: mutation_target 在当前题目中不存在: {target}")
        return False

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            work = Path(tmpdir) / "task"
            shutil.copytree(task_root, work)
            patch_file = Path(tmpdir) / "mutation.patch"
            patch_file.write_text(patch_text, encoding="utf-8")

            applied = False
            for strip in ("-p1", "-p0"):
                # --batch 必须加：否则 patch 在无法确定目标文件时会交互式提问并挂住
                dry = subprocess.run(
                    ["patch", strip, "--batch", "--forward", "--dry-run", "--silent", "-i", str(patch_file)],
                    cwd=str(work), text=True, capture_output=True, timeout=PATCH_TIMEOUT_SEC,
                )
                if dry.returncode == 0:
                    subprocess.run(
                        ["patch", strip, "--batch", "--forward", "--silent", "-i", str(patch_file)],
                        cwd=str(work), text=True, capture_output=True,
                        timeout=PATCH_TIMEOUT_SEC, check=True,
                    )
                    applied = True
                    break
            if not applied:
                issues.append(f"{behavior_id}: mutation_patch 无法干净应用到当前题目（-p1/-p0 均失败）")
                return False

            mutated = work / target
            if not mutated.is_file():
                issues.append(f"{behavior_id}: 应用补丁后 mutation_target 不存在: {target}")
                return False
            actual = sha256(mutated)
            if actual != expected:
                issues.append(
                    f"{behavior_id}: 应用补丁后的 {target} 哈希与 mutation_sha256 不一致"
                    f"（实际 {actual[:12]}…，记录 {str(expected)[:12]}…）"
                )
                return False
    except (OSError, subprocess.SubprocessError) as exc:
        issues.append(f"{behavior_id}: 校验 mutation_patch 时出错: {exc}")
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description="审计 General Coding 题面行为覆盖证据")
    parser.add_argument("task_dir")
    parser.add_argument("--matrix", required=True, help="项目目录外的 coverage-matrix.json")
    parser.add_argument("--oracle-stdout", required=True, help="Harbor Oracle verifier/test-stdout.txt")
    parser.add_argument("--mutation-evidence", required=True, help="逐项反证 JSONL")
    parser.add_argument(
        "--nop-stdout",
        help="Harbor NOP 的 verifier/test-stdout.txt；提供后校验 fail_to_pass 在 NOP 中失败、"
             "pass_to_pass 在 NOP 中通过",
    )
    args = parser.parse_args()

    task = Path(args.task_dir).expanduser().resolve()
    instruction = task / "instruction.md"
    tests_path = task / "tests" / "test_outputs.py"
    matrix_path = Path(args.matrix).expanduser().resolve()
    oracle_path = Path(args.oracle_stdout).expanduser().resolve()
    mutation_path = Path(args.mutation_evidence).expanduser().resolve()
    nop_path = Path(args.nop_stdout).expanduser().resolve() if args.nop_stdout else None
    issues = []

    for path, label in ((instruction, "instruction.md"), (tests_path, "tests/test_outputs.py")):
        if not path.is_file():
            issues.append(f"缺少 {label}: {path}")
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}")
        return 2

    matrix = load_json(matrix_path, "覆盖矩阵", issues)
    if not isinstance(matrix, dict):
        matrix = {}
    evidence = load_evidence(mutation_path, issues)
    try:
        oracle_stdout = oracle_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        issues.append(f"Oracle stdout 无法读取: {exc}")
        oracle_stdout = ""
    nop_stdout = None
    if nop_path is not None:
        if not nop_path.is_file():
            issues.append(f"NOP stdout 无法读取: {nop_path}")
        else:
            try:
                nop_stdout = nop_path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                issues.append(f"NOP stdout 无法读取: {exc}")

    if matrix.get("version") != 2:
        issues.append("覆盖矩阵 version 必须为 2")
    if matrix.get("reviewed_instruction_word_by_word") is not True:
        issues.append("覆盖矩阵必须记录 reviewed_instruction_word_by_word=true，确认写测试前已逐字逐句审阅最终题面")
    if matrix.get("reviewed_tests_after_authoring") is not True:
        issues.append("覆盖矩阵必须记录 reviewed_tests_after_authoring=true，确认测试生成后已完成 Prompt→Tests 与 Tests→Prompt 全量复检")
    if matrix.get("reviewed_atomicity") is not True:
        issues.append("覆盖矩阵必须记录 reviewed_atomicity=true，确认已人工复核原子拆分")
    if matrix.get("reviewed_category_mapping") is not True:
        issues.append("覆盖矩阵必须记录 reviewed_category_mapping=true，确认已人工复核语义分类")
    if matrix.get("instruction_sha256") != sha256(instruction):
        issues.append("覆盖矩阵 instruction_sha256 与最终 instruction.md 不一致")
    if matrix.get("tests_sha256") != sha256(tests_path):
        issues.append("覆盖矩阵 tests_sha256 与最终 test_outputs.py 不一致")
    if oracle_path.is_file() and matrix.get("oracle_stdout_sha256") != sha256(oracle_path):
        issues.append("覆盖矩阵 oracle_stdout_sha256 与本次 Oracle stdout 不一致")

    packages = matrix.get("coverage_packages")
    if not isinstance(packages, dict) or set(packages) != PACKAGES:
        issues.append(f"coverage_packages 必须恰好包含: {sorted(PACKAGES)}")
        packages = {}

    behaviors = matrix.get("behaviors")
    if not isinstance(behaviors, list) or not behaviors:
        issues.append("覆盖矩阵 behaviors 必须是非空数组")
        behaviors = []

    try:
        test_source = tests_path.read_text(encoding="utf-8")
        discovered = discover_test_nodes(tests_path)
    except (SyntaxError, OSError) as exc:
        issues.append(f"无法解析测试文件: {exc}")
        test_source = ""
        discovered = {}

    instruction_text = instruction.read_text(encoding="utf-8")
    behavior_ids = []
    source_spans = []
    test_to_categories = defaultdict(set)
    test_to_behaviors = defaultdict(list)
    output_to_behaviors = defaultdict(list)
    case_to_behavior = {}
    behavior_kinds = {}
    equivalent_ids = set()
    missing_test_ids = set()
    missing_oracle_ids = set()
    invalid_evidence_ids = set()
    for index, behavior in enumerate(behaviors, 1):
        label = behavior.get("id", f"第 {index} 项") if isinstance(behavior, dict) else f"第 {index} 项"
        if not isinstance(behavior, dict):
            issues.append(f"{label}: behavior 必须是对象")
            continue
        missing = sorted(REQUIRED_BEHAVIOR_FIELDS - set(behavior))
        if missing:
            issues.append(f"{label}: 缺少字段 {missing}")
            continue
        behavior_id = behavior["id"]
        if not isinstance(behavior_id, str) or not re.fullmatch(r"[A-Z][A-Z0-9_-]*-[0-9]{2,}", behavior_id):
            issues.append(f"{label}: id 应类似 JSON-01、PUB-03")
            continue
        behavior_ids.append(behavior_id)
        kind = behavior.get("kind", DEFAULT_BEHAVIOR_KIND)
        if kind not in VALID_BEHAVIOR_KINDS:
            issues.append(f"{behavior_id}: kind 只能是 {sorted(VALID_BEHAVIOR_KINDS)}，实际为 {kind!r}")
            kind = DEFAULT_BEHAVIOR_KIND
        behavior_kinds[behavior_id] = kind
        invalid_fields = [
            field for field in REQUIRED_BEHAVIOR_FIELDS - {"id"}
            if not isinstance(behavior[field], str) or not behavior[field].strip()
        ]
        for field in invalid_fields:
            issues.append(f"{behavior_id}: {field} 必须是非空字符串")
        if invalid_fields:
            missing_test_ids.add(behavior_id)
            missing_oracle_ids.add(behavior_id)
            invalid_evidence_ids.add(behavior_id)
            continue
        source = behavior.get("source_text", "")
        occurrences = find_occurrences(instruction_text, source)
        if not occurrences:
            issues.append(f"{behavior_id}: source_text 无法在最终 instruction.md 中定位")
        elif len(occurrences) > 1:
            issues.append(f"{behavior_id}: source_text 在题面出现 {len(occurrences)} 次，必须改为可唯一定位的原文")
        else:
            source_spans.append((occurrences[0], occurrences[0] + len(source), behavior_id))
        test_name = behavior.get("test_name", "")
        test_to_behaviors[test_name].append(behavior)
        category = behavior.get("category")
        if category not in PACKAGES:
            issues.append(f"{behavior_id}: category 必须来自七个覆盖包")
        else:
            package = packages.get(category)
            if isinstance(package, dict):
                if not package.get("applicable") or behavior_id not in package.get("behavior_ids", []):
                    issues.append(f"{behavior_id}: 未列入对应覆盖包 {category} 的 behavior_ids")
        if test_name not in discovered:
            issues.append(f"{behavior_id}: test_name 未在 tests/test_outputs.py 中发现: {test_name}")
            missing_test_ids.add(behavior_id)
        else:
            valid, reason = direct_assertion_quality(discovered[test_name])
            if not valid:
                issues.append(f"{behavior_id}: {test_name} {reason}")
                missing_test_ids.add(behavior_id)
        token = behavior.get("case_id") or test_name
        if not isinstance(token, str) or not token:
            issues.append(f"{behavior_id}: case_id/test_name 无法作为运行证据标识")
        elif not appears(oracle_stdout, token, positive=True):
            issues.append(f"{behavior_id}: Oracle stdout 中没有该测试/case 的 PASS 证据: {token}")
            missing_oracle_ids.add(behavior_id)
        record = evidence.get(behavior_id)
        if not record:
            issues.append(f"{behavior_id}: 缺少逐项反证证据")
            invalid_evidence_ids.add(behavior_id)
        else:
            if record.get("test_name") != test_name:
                issues.append(f"{behavior_id}: 反证 test_name 与矩阵不一致")
                invalid_evidence_ids.add(behavior_id)
            record_kind = record.get("kind")
            is_equivalent = record_kind == EQUIVALENT_MUTANT_KIND
            if record_kind not in ALLOWED_EVIDENCE_KINDS and not is_equivalent:
                issues.append(
                    f"{behavior_id}: 反证 kind 只能是 {sorted(ALLOWED_EVIDENCE_KINDS | {EQUIVALENT_MUTANT_KIND})}，"
                    "NOP/starter 输出无效"
                )
                invalid_evidence_ids.add(behavior_id)
            description = record.get("mutation_description")
            if not isinstance(description, str) or len(description.strip()) < 8:
                issues.append(f"{behavior_id}: 反证缺少具体 mutation_description")
                invalid_evidence_ids.add(behavior_id)
            operator = record.get("mutation_operator")
            if operator not in MUTATION_OPERATORS:
                issues.append(
                    f"{behavior_id}: mutation_operator 必须是 {sorted(MUTATION_OPERATORS)} 之一，"
                    "实际为 " + repr(operator)
                )
                invalid_evidence_ids.add(behavior_id)
            elif operator == "other" and len(str(description or "").strip()) < 20:
                issues.append(f"{behavior_id}: mutation_operator=other 时 mutation_description 必须写清具体改法（≥20 字）")
                invalid_evidence_ids.add(behavior_id)
            if is_equivalent:
                reason = record.get("equivalence_reason")
                if not isinstance(reason, str) or len(reason.strip()) < 20:
                    issues.append(
                        f"{behavior_id}: 声明等价变异体必须提供 equivalence_reason（≥20 字，"
                        "说明为什么该变异不改变语义）"
                    )
                    invalid_evidence_ids.add(behavior_id)
                else:
                    equivalent_ids.add(behavior_id)
            mutation_hash = record.get("mutation_sha256")
            if not isinstance(mutation_hash, str) or not SHA256_RE.fullmatch(mutation_hash):
                issues.append(f"{behavior_id}: mutation_sha256 必须是 64 位小写 SHA-256")
                invalid_evidence_ids.add(behavior_id)
            elif not verify_mutation_patch(task, record, behavior_id, issues):
                invalid_evidence_ids.add(behavior_id)
            if not is_equivalent:
                if type(record.get("exit_code")) is not int or record["exit_code"] == 0:
                    issues.append(f"{behavior_id}: 反证命令必须实际非零退出")
                    invalid_evidence_ids.add(behavior_id)
            output_file = record.get("output_file")
            if not isinstance(output_file, str) or not output_file:
                if not is_equivalent:
                    issues.append(f"{behavior_id}: 反证证据缺少 output_file")
                    invalid_evidence_ids.add(behavior_id)
            else:
                output_to_behaviors[output_file].append(behavior_id)
                output_path = (mutation_path.parent / output_file).resolve()
                try:
                    output = output_path.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    issues.append(f"{behavior_id}: 无法读取反证输出 {output_path}: {exc}")
                    invalid_evidence_ids.add(behavior_id)
                else:
                    negative_token = behavior.get("case_id") or test_name
                    if not appears(output, negative_token, positive=False):
                        issues.append(f"{behavior_id}: 反证输出没有该测试/case 的 FAIL/ERROR 证据")
                        invalid_evidence_ids.add(behavior_id)
        test_to_categories[test_name].add(behavior.get("category"))

        case_id = behavior.get("case_id")
        if case_id:
            if case_id == test_name:
                issues.append(f"{behavior_id}: case_id 不能与 test_name 相同，必须标识独立 case")
            elif case_id in case_to_behavior:
                issues.append(f"{behavior_id}: case_id 与 {case_to_behavior[case_id]} 重复: {case_id}")
            else:
                case_to_behavior[case_id] = behavior_id
                if case_id not in test_source:
                    issues.append(f"{behavior_id}: case_id 未出现在测试源码，无法证明会输出独立运行标识: {case_id}")
                    missing_test_ids.add(behavior_id)

    duplicates = [item for item, count in Counter(behavior_ids).items() if count > 1]
    if duplicates:
        issues.append(f"行为 ID 重复: {duplicates}")
    extra_evidence = sorted(set(evidence) - set(behavior_ids))
    if extra_evidence:
        issues.append(f"反证证据包含矩阵外行为: {extra_evidence}")
    for name, ids in sorted(output_to_behaviors.items()):
        if len(ids) > 1:
            issues.append(f"反证输出文件被多个行为复用: {name} -> {ids}")
            invalid_evidence_ids.update(ids)

    behavior_set = set(behavior_ids)
    for name in PACKAGES:
        value = packages.get(name)
        if not isinstance(value, dict) or type(value.get("applicable")) is not bool:
            issues.append(f"覆盖包 {name} 必须声明布尔 applicable")
            continue
        if value["applicable"]:
            ids = value.get("behavior_ids")
            if not isinstance(ids, list) or not ids:
                issues.append(f"覆盖包 {name} 适用时必须列出 behavior_ids")
            elif not set(ids) <= behavior_set:
                issues.append(f"覆盖包 {name} 引用了不存在的行为 ID")
        elif not isinstance(value.get("reason"), str) or len(value["reason"].strip()) < 8:
            issues.append(f"覆盖包 {name} 不适用时必须写具体 reason")

    for line_number, start, end, sentence in semantic_risk_units(instruction_text):
        mapped_ids = {behavior_id for span_start, span_end, behavior_id in source_spans if span_start < end and start < span_end}
        if not mapped_ids:
            issues.append(f"instruction.md:{line_number}: 高风险契约语句未映射行为: {sentence[:100]}")
        elif is_compound_contract(sentence) and len(mapped_ids) < 2:
            issues.append(
                f"instruction.md:{line_number}: 复合契约疑似仅由一个行为兜底，需拆分字段/枚举/边界/排序层级: {sentence[:100]}"
            )

    baseline = packages.get("initial_baseline")
    if BASELINE_SIGNALS.search(instruction_text) and isinstance(baseline, dict) and not baseline.get("applicable"):
        issues.append("题面声明固定 seed/确定性初始数据，initial_baseline 不能标记为不适用")

    for test_name, mapped in sorted(test_to_behaviors.items()):
        if len(mapped) > 1 and any(not item.get("case_id") for item in mapped):
            issues.append(f"{test_name}: 映射 {len(mapped)} 个行为但缺少逐项唯一 case_id")
        if len(mapped) > 1 and test_name in discovered:
            segment = test_source_segment(discovered[test_name], test_source)
            absent = [item.get("case_id") for item in mapped if item.get("case_id") and item["case_id"] not in segment]
            if absent:
                issues.append(f"{test_name}: case_id 未在该测试函数源码中逐项出现: {absent}")
                missing_test_ids.update(item["id"] for item in mapped if item.get("case_id") in absent)

    # ---- FAIL_TO_PASS / PASS_TO_PASS 双向校验 ----
    by_id = {item.get("id"): item for item in behaviors if isinstance(item, dict)}
    fail_ids = [bid for bid, kind in behavior_kinds.items() if kind == "fail_to_pass"]
    pass_ids = [bid for bid, kind in behavior_kinds.items() if kind == "pass_to_pass"]

    if nop_stdout is not None:
        for behavior_id in fail_ids:
            token = by_id.get(behavior_id, {}).get("case_id") or by_id.get(behavior_id, {}).get("test_name") or ""
            if not token:
                continue
            if appears(nop_stdout, token, positive=True):
                issues.append(
                    f"{behavior_id}: 标为 fail_to_pass 的测试在 NOP 中通过了（{token}）——"
                    "修复前就已通过的行为不算新能力，请改标 pass_to_pass 或加强断言"
                )
            elif not appears(nop_stdout, token, positive=False):
                issues.append(
                    f"{behavior_id}: 标为 fail_to_pass 的测试在 NOP stdout 中既未通过也未失败（{token}）——"
                    "无法证明它能区分修复前状态，请确认测试已注册并真实执行"
                )
        for behavior_id in pass_ids:
            token = by_id.get(behavior_id, {}).get("case_id") or by_id.get(behavior_id, {}).get("test_name") or ""
            if not token:
                continue
            if not appears(nop_stdout, token, positive=True):
                issues.append(
                    f"{behavior_id}: 标为 pass_to_pass 的测试在 NOP 中未通过（{token}）——"
                    "回归测试的定义是修复前也通过，请核对初始实现是否真的已具备该能力"
                )
    else:
        print("  ℹ️  未提供 --nop-stdout，跳过 fail_to_pass / pass_to_pass 的双向极性校验")

    # 修复类题目必须包含回归测试
    repair_signal = bool(REPAIR_VERB_RE.search(instruction_text)) and bool(REPAIR_FAULT_RE.search(instruction_text))
    if repair_signal and not pass_ids:
        exempt = matrix.get(REGRESSION_EXEMPT_KEY)
        if isinstance(exempt, str) and len(exempt.strip()) >= 20:
            print(f"  ℹ️  修复类题目未设 pass_to_pass，已声明理由: {exempt.strip()}")
        else:
            issues.append(
                "题面含修复语义但没有 pass_to_pass 行为：必须补回归测试，证明原有正常行为未被破坏"
                f"（SWE-bench 的 PASS_TO_PASS 协议）；若确实不适用，请在矩阵写入 {REGRESSION_EXEMPT_KEY}"
                "（≥20 字具体理由）"
            )

    # 等价变异体占比上限（防止把「做不出反证」整体包装成等价变异体）
    if behaviors:
        ratio = len(equivalent_ids) / len(behaviors)
        if ratio > EQUIVALENT_MUTANT_RATIO_LIMIT:
            issues.append(
                f"等价变异体声明 {len(equivalent_ids)}/{len(behaviors)}（{ratio:.0%}）超过上限 "
                f"{EQUIVALENT_MUTANT_RATIO_LIMIT:.0%}；多数行为应当能被某个测试杀死，"
                "请检查是否用等价变异体掩盖了反证缺失"
            )

    print(f"题面原子行为: {len(behaviors)}")
    print(f"  fail_to_pass: {len(fail_ids)} | pass_to_pass: {len(pass_ids)}")
    print(f"已映射测试: {len(behaviors) - len(missing_test_ids)}/{len(behaviors)}")
    print(f"Oracle 执行证据: {len(behaviors) - len(missing_oracle_ids)}/{len(behaviors)}")
    print(f"有效逐项反证: {len(behaviors) - len(invalid_evidence_ids) - len(equivalent_ids)}/{len(behaviors)}")
    if equivalent_ids:
        print(f"  其中等价变异体声明: {len(equivalent_ids)}（{sorted(equivalent_ids)}）")
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}")
        print(f"行为覆盖审计失败，共 {len(issues)} 项。")
        return 1
    print("行为覆盖审计通过。原子行为、测试映射、Oracle 执行与逐项反证数量一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
