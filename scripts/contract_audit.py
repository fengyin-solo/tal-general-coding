#!/usr/bin/env python3
"""Audit the semantic shape of an instruction-to-tests coverage matrix."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


RISK_WORDS = re.compile(
    r"只|仅|恰好|精确|不得|忽略|仍然|不计入|不回退|保持不变|全部清理|"
    r"按.+顺序|优先|超时|并发|重复运行|软链|符号链接|额外表|额外列|"
    r"上下界|原子|替换失败|读取失败|SIGTERM|as-of|\bonly\b|\bexact(?:ly)?\b|\bmust\b|\bignore\b",
    re.IGNORECASE,
)
REQUIRED = {"id", "location", "source_text", "behavior", "category", "fixture", "test_name", "assertion", "counterexample", "mutation"}
PACKAGES = {"json_text", "filesystem", "database", "time_selection", "atomic_publish", "http_network", "initial_baseline"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover_tests(path: Path) -> dict[str, ast.AST]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    found[child.name] = child
                    found[f"{node.name}.{child.name}"] = child
    return found


def has_direct_assertion(node: ast.AST, source: str) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Assert):
            return True
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            if child.func.attr.startswith("assert"):
                return True
    segment = ast.get_source_segment(source, node) or ""
    return bool(re.search(r"\bassert\b|\.assert(?:Equal|True|False|NotEqual|In|Raises)\b", segment))


def risk_units(text: str):
    units = []
    for line_number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("```"):
            continue
        for sentence in re.split(r"(?<=[。！？；])", stripped):
            sentence = sentence.strip()
            if sentence and RISK_WORDS.search(sentence):
                units.append((line_number, sentence))
    return units


def load_matrix(path: Path):
    try:
        matrix = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"覆盖矩阵无法读取: {exc}") from exc
    if not isinstance(matrix, dict):
        raise ValueError("覆盖矩阵顶层必须是 object")
    return matrix


def main() -> int:
    parser = argparse.ArgumentParser(description="双向审计题面、测试和行为矩阵")
    parser.add_argument("task_dir", type=Path)
    parser.add_argument("--matrix", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    task = args.task_dir.expanduser().resolve()
    instruction = task / "instruction.md"
    tests_path = task / "tests/test_outputs.py"
    issues: list[str] = []
    if not instruction.is_file() or not tests_path.is_file():
        print("ERROR: instruction.md 和 tests/test_outputs.py 都必须存在")
        return 2
    try:
        matrix = load_matrix(args.matrix.expanduser().resolve())
        tests_source = tests_path.read_text(encoding="utf-8")
        tests = discover_tests(tests_path)
    except (OSError, SyntaxError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2
    instruction_source = instruction.read_text(encoding="utf-8")
    behaviors = matrix.get("behaviors")
    if matrix.get("version") != 2:
        issues.append("matrix version 必须为 2")
    if matrix.get("instruction_sha256") != sha256(instruction):
        issues.append("instruction_sha256 不匹配")
    if matrix.get("tests_sha256") != sha256(tests_path):
        issues.append("tests_sha256 不匹配")
    if matrix.get("reviewed_atomicity") is not True:
        issues.append("必须人工确认 reviewed_atomicity=true")
    if matrix.get("reviewed_category_mapping") is not True:
        issues.append("必须人工确认 reviewed_category_mapping=true")
    if not isinstance(behaviors, list) or not behaviors:
        issues.append("behaviors 必须是非空数组")
        behaviors = []
    packages = matrix.get("coverage_packages")
    if not isinstance(packages, dict) or set(packages) != PACKAGES:
        issues.append(f"coverage_packages 必须恰好包含 {sorted(PACKAGES)}")
        packages = {}

    ids: set[str] = set()
    mapped_risk_spans: list[tuple[int, int]] = []
    test_map: defaultdict[str, list[str]] = defaultdict(list)
    case_ids: set[str] = set()
    for index, item in enumerate(behaviors, 1):
        label = item.get("id", f"BEHAVIOR-{index}") if isinstance(item, dict) else f"BEHAVIOR-{index}"
        if not isinstance(item, dict):
            issues.append(f"{label}: 必须是 object")
            continue
        missing = sorted(REQUIRED - set(item))
        if missing:
            issues.append(f"{label}: 缺少字段 {missing}")
            continue
        behavior_id = item["id"]
        if behavior_id in ids:
            issues.append(f"重复 behavior id: {behavior_id}")
        ids.add(behavior_id)
        for field in REQUIRED - {"id"}:
            if not isinstance(item[field], str) or not item[field].strip():
                issues.append(f"{behavior_id}: {field} 必须为非空字符串")
        source_text = item["source_text"]
        offset = instruction_source.find(source_text)
        if offset < 0:
            issues.append(f"{behavior_id}: source_text 不在最终 instruction 中")
        else:
            mapped_risk_spans.append((offset, offset + len(source_text)))
        category = item["category"]
        if category not in PACKAGES:
            issues.append(f"{behavior_id}: 非法覆盖包 {category}")
        elif not isinstance(packages.get(category), dict) or behavior_id not in packages[category].get("behavior_ids", []):
            issues.append(f"{behavior_id}: 未列入覆盖包 {category}")
        test_name = item["test_name"]
        test_map[test_name].append(behavior_id)
        if test_name not in tests:
            issues.append(f"{behavior_id}: test_name 未发现 {test_name}")
        elif not has_direct_assertion(tests[test_name], tests_source):
            issues.append(f"{behavior_id}: {test_name} 没有可识别的直接断言")
        case_id = item.get("case_id")
        if len(test_map[test_name]) > 1 and not case_id:
            issues.append(f"{behavior_id}: 一个测试映射多个行为时必须提供唯一 case_id")
        if case_id:
            if case_id == test_name or case_id in case_ids:
                issues.append(f"{behavior_id}: case_id 必须唯一且不能等于 test_name")
            case_ids.add(case_id)

    for line_number, sentence in risk_units(instruction_source):
        offset = instruction_source.find(sentence)
        if not any(start <= offset < end or (offset <= start < offset + len(sentence)) for start, end in mapped_risk_spans):
            issues.append(f"instruction:{line_number}: 高风险语句未映射行为: {sentence[:100]}")

    broad = [(name, ids_for_test) for name, ids_for_test in test_map.items() if len(ids_for_test) >= 4]
    for name, ids_for_test in broad:
        issues.append(f"{name}: 单个测试承接 {len(ids_for_test)} 个行为，必须拆分或为每项提供独立 case_id")

    print(f"原子行为: {len(behaviors)}")
    print(f"测试映射: {len(set(sum(test_map.values(), [])))}/{len(behaviors)}")
    print(f"高风险语句: {len(risk_units(instruction_source))}")
    if issues:
        for item in issues:
            print("ERROR: " + item)
        print(f"CONTRACT_AUDIT_FAILED: {len(issues)}")
        return 1
    print("CONTRACT_AUDIT_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
