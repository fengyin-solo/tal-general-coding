#!/usr/bin/env python3
"""Audit instruction-to-test coverage and executed counterexample evidence."""

import argparse
import ast
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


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
RISK_WORDS = re.compile(
    r"只|仅|恰好|精确|不得|忽略|仍然|不计入|不回退|保持不变|"
    r"全部清理|按.+顺序|优先|超时|并发|重复运行|软链|符号链接|"
    r"额外表|额外列|上下界|原子|替换失败|读取失败|SIGTERM|as-of|"
    r"\bonly\b|\bexact(?:ly)?\b|\bmust\b|\bignore\b",
    re.IGNORECASE,
)
FAIL_MARKERS = re.compile(r"\b(?:FAIL|FAILED|ERROR)\b", re.IGNORECASE)
PASS_MARKERS = re.compile(r"\b(?:PASS|PASSED|OK)\b", re.IGNORECASE)
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
ALLOWED_EVIDENCE_KINDS = {"isolated_mutation", "counterexample_impl"}
BASELINE_SIGNALS = re.compile(r"固定\s*seed|确定性(?:初始)?数据|完整初始数据|initial dataset", re.IGNORECASE)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover_tests(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    tests = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            tests.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    tests.add(child.name)
                    tests.add(f"{node.name}.{child.name}")
    return tests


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


def instruction_risk_units(text):
    units = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped.startswith("#"):
            continue
        for sentence in re.split(r"(?<=[。！？；])", stripped):
            sentence = sentence.strip()
            if sentence and RISK_WORDS.search(sentence):
                units.append((number, sentence))
    return units


def appears(output, token, positive=True):
    lines = [line for line in output.splitlines() if token in line]
    marker = PASS_MARKERS if positive else FAIL_MARKERS
    return any(marker.search(line) for line in lines)


def main():
    parser = argparse.ArgumentParser(description="审计 General Coding 题面行为覆盖证据")
    parser.add_argument("task_dir")
    parser.add_argument("--matrix", required=True, help="项目目录外的 coverage-matrix.json")
    parser.add_argument("--oracle-stdout", required=True, help="Harbor Oracle verifier/test-stdout.txt")
    parser.add_argument("--mutation-evidence", required=True, help="逐项反证 JSONL")
    args = parser.parse_args()

    task = Path(args.task_dir).expanduser().resolve()
    instruction = task / "instruction.md"
    tests_path = task / "tests" / "test_outputs.py"
    matrix_path = Path(args.matrix).expanduser().resolve()
    oracle_path = Path(args.oracle_stdout).expanduser().resolve()
    mutation_path = Path(args.mutation_evidence).expanduser().resolve()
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

    if matrix.get("version") != 2:
        issues.append("覆盖矩阵 version 必须为 2")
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
        discovered = discover_tests(tests_path)
    except (SyntaxError, OSError) as exc:
        issues.append(f"无法解析测试文件: {exc}")
        discovered = set()

    instruction_text = instruction.read_text(encoding="utf-8")
    behavior_ids = []
    source_spans = []
    test_to_categories = defaultdict(set)
    test_to_behaviors = defaultdict(list)
    output_to_behaviors = defaultdict(list)
    case_to_behavior = {}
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
        for field in REQUIRED_BEHAVIOR_FIELDS - {"id"}:
            if not isinstance(behavior[field], str) or not behavior[field].strip():
                issues.append(f"{behavior_id}: {field} 必须是非空字符串")
        source = behavior.get("source_text", "")
        if source and source not in instruction_text:
            issues.append(f"{behavior_id}: source_text 无法在最终 instruction.md 中定位")
        else:
            start = instruction_text.find(source) if source else -1
            source_spans.append((start, start + len(source), behavior_id))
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
            if record.get("kind") not in ALLOWED_EVIDENCE_KINDS:
                issues.append(f"{behavior_id}: 反证 kind 只能是 {sorted(ALLOWED_EVIDENCE_KINDS)}，NOP/starter 输出无效")
                invalid_evidence_ids.add(behavior_id)
            description = record.get("mutation_description")
            if not isinstance(description, str) or len(description.strip()) < 8:
                issues.append(f"{behavior_id}: 反证缺少具体 mutation_description")
                invalid_evidence_ids.add(behavior_id)
            mutation_hash = record.get("mutation_sha256")
            if not isinstance(mutation_hash, str) or not SHA256_RE.fullmatch(mutation_hash):
                issues.append(f"{behavior_id}: mutation_sha256 必须是 64 位小写 SHA-256")
                invalid_evidence_ids.add(behavior_id)
            if type(record.get("exit_code")) is not int or record["exit_code"] == 0:
                issues.append(f"{behavior_id}: 反证命令必须实际非零退出")
                invalid_evidence_ids.add(behavior_id)
            output_file = record.get("output_file")
            if not isinstance(output_file, str) or not output_file:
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

    for line_number, sentence in instruction_risk_units(instruction_text):
        offset = instruction_text.find(sentence)
        if not any(start <= offset < end or (offset <= start < offset + len(sentence)) for start, end, _ in source_spans):
            issues.append(f"instruction.md:{line_number}: 高风险契约语句未映射行为: {sentence[:100]}")

    baseline = packages.get("initial_baseline")
    if BASELINE_SIGNALS.search(instruction_text) and isinstance(baseline, dict) and not baseline.get("applicable"):
        issues.append("题面声明固定 seed/确定性初始数据，initial_baseline 不能标记为不适用")

    for test_name, mapped in sorted(test_to_behaviors.items()):
        if len(mapped) > 1 and any(not item.get("case_id") for item in mapped):
            issues.append(f"{test_name}: 映射 {len(mapped)} 个行为但缺少逐项唯一 case_id")

    print(f"题面原子行为: {len(behaviors)}")
    print(f"已映射测试: {len(behaviors) - len(missing_test_ids)}/{len(behaviors)}")
    print(f"Oracle 执行证据: {len(behaviors) - len(missing_oracle_ids)}/{len(behaviors)}")
    print(f"有效逐项反证: {len(behaviors) - len(invalid_evidence_ids)}/{len(behaviors)}")
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}")
        print(f"行为覆盖审计失败，共 {len(issues)} 项。")
        return 1
    print("行为覆盖审计通过。原子行为、测试映射、Oracle 执行与逐项反证数量一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
