#!/usr/bin/env python3
"""Audit the semantic shape of an instruction-to-tests coverage matrix."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path


RISK_WORDS = re.compile(
    r"必须|只|仅|恰好|精确|不得|忽略|仍然|不计入|不回退|保持不变|全部清理|"
    r"按.+顺序|字典序|排序|优先|超时|并发|重复运行|软链|符号链接|额外表|额外列|"
    r"上下界|边界|字段|schema|原子|替换失败|读取失败|SIGTERM|as-of|"
    r"\bonly\b|\bexact(?:ly)?\b|\bmust\b|\bignore\b|\bsort(?:ed|ing)?\b",
    re.IGNORECASE,
)
REQUIRED = {"id", "location", "source_text", "behavior", "category", "fixture", "test_name", "assertion", "counterexample", "mutation"}
PACKAGES = {"json_text", "filesystem", "database", "time_selection", "atomic_publish", "http_network", "initial_baseline"}
GENERIC_TEST_NAMES = {
    "test_all", "test_behavior", "test_behaviors", "test_edge_cases", "test_invalid_fields",
    "test_main", "test_output", "test_outputs", "test_schema", "test_validation",
}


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


class _DirectAssertionVisitor(ast.NodeVisitor):
    """Collect assertions in a test body without crediting nested helper bodies."""

    def __init__(self, root: ast.AST):
        self.root = root
        self.meaningful = 0
        self.trivial = 0

    @staticmethod
    def _same(left: ast.AST, right: ast.AST) -> bool:
        return ast.dump(left, include_attributes=False) == ast.dump(right, include_attributes=False)

    @staticmethod
    def _constant_truth(node: ast.AST) -> bool | None:
        if isinstance(node, ast.Constant):
            return bool(node.value)
        return None

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node is self.root:
            self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        if node is self.root:
            self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        return

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return

    def visit_Assert(self, node: ast.Assert) -> None:
        truth = self._constant_truth(node.test)
        if truth is not None:
            self.trivial += 1
        elif isinstance(node.test, ast.Compare) and len(node.test.comparators) == 1 and self._same(node.test.left, node.test.comparators[0]):
            self.trivial += 1
        else:
            self.meaningful += 1
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        name = node.func.id if isinstance(node.func, ast.Name) else ""
        if attr.startswith("assert"):
            trivial = False
            if attr in {"assertTrue", "assertFalse"} and node.args:
                trivial = self._constant_truth(node.args[0]) is not None
            elif attr in {"assertEqual", "assertNotEqual"} and len(node.args) >= 2:
                trivial = self._same(node.args[0], node.args[1])
            if trivial:
                self.trivial += 1
            else:
                self.meaningful += 1
        elif name == "raises" or attr == "raises":
            self.meaningful += 1
        self.generic_visit(node)


def direct_assertion_quality(node: ast.AST) -> tuple[bool, str]:
    visitor = _DirectAssertionVisitor(node)
    visitor.visit(node)
    if visitor.meaningful:
        return True, ""
    if visitor.trivial:
        return False, "只有固定常量或自比较等无效断言"
    return False, "断言只在外部/嵌套 helper 中，或没有可识别的直接断言"


def test_source_segment(node: ast.AST, source: str) -> str:
    return ast.get_source_segment(source, node) or ""


def find_occurrences(text: str, needle: str) -> list[int]:
    if not needle:
        return []
    result: list[int] = []
    start = 0
    while True:
        offset = text.find(needle, start)
        if offset < 0:
            return result
        result.append(offset)
        start = offset + max(1, len(needle))


def instruction_risk_units(text: str) -> list[tuple[int, int, int, str]]:
    """Return line/start/end/text for risky prose sentences outside code fences."""
    units: list[tuple[int, int, int, str]] = []
    in_fence = False
    offset = 0
    for line_number, raw_line in enumerate(text.splitlines(keepends=True), 1):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            offset += len(raw_line)
            continue
        if not in_fence and stripped and not stripped.startswith("#"):
            content_start = offset + len(raw_line) - len(raw_line.lstrip())
            content = raw_line.strip("\r\n").strip()
            for match in re.finditer(r"[^。！？!?]+[。！？!?]?", content):
                sentence = match.group(0).strip()
                if sentence and RISK_WORDS.search(sentence):
                    local = content.find(sentence, match.start())
                    start = content_start + local
                    units.append((line_number, start, start + len(sentence), sentence))
        offset += len(raw_line)
    return units


def is_compound_contract(text: str) -> bool:
    """Conservatively identify prose that likely contains independently fail-able obligations."""
    semicolon_parts = [part.strip() for part in re.split(r"[；;]", text) if len(part.strip()) >= 6]
    if len(semicolon_parts) >= 2:
        return True
    if text.count("、") >= 2:
        return True
    if len(re.findall(r"`[^`]+`", text)) >= 3 and re.search(r"字段|列|键|文件|输出|包含|拒绝", text):
        return True
    dimensions = sum(bool(re.search(pattern, text, re.IGNORECASE)) for pattern in (
        r"排序|顺序|字典序|优先|tie",
        r"边界|上下界|范围|最小|最大|超过|不少于|不多于",
        r"拒绝|忽略|不得|失败|退出码|保持不变|清理|回滚",
        r"字段|schema|列名|类型|缺少|额外",
        r"重复运行|幂等|确定性|seed|来源|provenance",
    ))
    if dimensions >= 2:
        return True
    comma_parts = [part.strip() for part in re.split(r"[，,]", text) if len(part.strip()) >= 5]
    return len(comma_parts) >= 3 and bool(re.search(r"分别|以下|包括|以及|同时|并且|并需|且", text))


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
    warnings: list[str] = []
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
    target_difficulty = matrix.get("target_difficulty")
    if target_difficulty not in {"L1", "L2", "L3-L4"}:
        issues.append("target_difficulty 必须为 L1、L2 或 L3-L4；未明确降级时默认 L3-L4")
    core_challenges = matrix.get("core_challenges")
    if target_difficulty == "L3-L4":
        if not isinstance(core_challenges, list) or len(core_challenges) < 3:
            issues.append("L3-L4 必须至少冻结三个 core_challenges")
        else:
            challenge_ids: set[str] = set()
            combination_tests: set[str] = set()
            for index, challenge in enumerate(core_challenges, 1):
                label = f"core_challenges[{index}]"
                if not isinstance(challenge, dict):
                    issues.append(f"{label} 必须是 object")
                    continue
                challenge_id = challenge.get("id")
                if not isinstance(challenge_id, str) or not challenge_id.strip() or challenge_id in challenge_ids:
                    issues.append(f"{label}.id 必须是非空唯一字符串")
                else:
                    challenge_ids.add(challenge_id)
                for field in ("capability", "initial_defect", "counterexamples"):
                    if not isinstance(challenge.get(field), str) or not challenge[field].strip():
                        issues.append(f"{label}.{field} 必须为非空字符串")
                direct_tests = challenge.get("direct_tests")
                if not isinstance(direct_tests, list) or len(set(direct_tests)) < 2:
                    issues.append(f"{label}.direct_tests 至少包含两个不同测试")
                else:
                    for test_name in direct_tests:
                        if not isinstance(test_name, str) or test_name not in tests:
                            issues.append(f"{label}.direct_tests 包含未发现测试: {test_name}")
                combination_case = challenge.get("combination_case")
                if not isinstance(combination_case, str) or combination_case not in tests:
                    issues.append(f"{label}.combination_case 必须指向已发现的组合测试")
                else:
                    combination_tests.add(combination_case)
            if not combination_tests:
                issues.append("L3-L4 必须至少提供一个已注册 combination_case")
    elif target_difficulty in {"L1", "L2"}:
        reason = matrix.get("difficulty_exception_reason")
        if not isinstance(reason, str) or not reason.strip():
            issues.append("L1/L2 必须记录用户明确降级的 difficulty_exception_reason")
    if matrix.get("version") != 2:
        issues.append("matrix version 必须为 2")
    if matrix.get("instruction_sha256") != sha256(instruction):
        issues.append("instruction_sha256 不匹配")
    if matrix.get("tests_sha256") != sha256(tests_path):
        issues.append("tests_sha256 不匹配")
    if matrix.get("reviewed_instruction_word_by_word") is not True:
        issues.append("写测试前必须逐字逐句审阅最终 instruction.md，并确认 reviewed_instruction_word_by_word=true")
    if matrix.get("reviewed_tests_after_authoring") is not True:
        issues.append("测试生成后必须重新逐句复检 Prompt→Tests 与 Tests→Prompt，并确认 reviewed_tests_after_authoring=true")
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
    mapped_spans: list[tuple[int, int, str]] = []
    test_map: defaultdict[str, list[dict]] = defaultdict(list)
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
        if not isinstance(behavior_id, str) or not re.fullmatch(r"[A-Z][A-Z0-9_-]*-[0-9]{2,}", behavior_id):
            issues.append(f"{label}: id 应类似 JSON-01、PUB-03")
            continue
        if behavior_id in ids:
            issues.append(f"重复 behavior id: {behavior_id}")
        ids.add(behavior_id)
        invalid_fields = [
            field for field in REQUIRED - {"id"}
            if not isinstance(item[field], str) or not item[field].strip()
        ]
        for field in invalid_fields:
            issues.append(f"{behavior_id}: {field} 必须为非空字符串")
        if invalid_fields:
            continue
        source_text = item["source_text"]
        occurrences = find_occurrences(instruction_source, source_text)
        if not occurrences:
            issues.append(f"{behavior_id}: source_text 不在最终 instruction 中")
        elif len(occurrences) > 1:
            issues.append(f"{behavior_id}: source_text 在题面出现 {len(occurrences)} 次，必须缩短/扩展到可唯一定位的原文")
        else:
            mapped_spans.append((occurrences[0], occurrences[0] + len(source_text), behavior_id))
        category = item["category"]
        if category not in PACKAGES:
            issues.append(f"{behavior_id}: 非法覆盖包 {category}")
        elif not isinstance(packages.get(category), dict) or behavior_id not in packages[category].get("behavior_ids", []):
            issues.append(f"{behavior_id}: 未列入覆盖包 {category}")
        test_name = item["test_name"]
        test_map[test_name].append(item)
        if test_name not in tests:
            issues.append(f"{behavior_id}: test_name 未发现 {test_name}")
        else:
            valid, reason = direct_assertion_quality(tests[test_name])
            if not valid:
                issues.append(f"{behavior_id}: {test_name} {reason}")
        case_id = item.get("case_id")
        if case_id:
            if not isinstance(case_id, str) or not case_id.strip() or case_id == test_name or case_id in case_ids:
                issues.append(f"{behavior_id}: case_id 必须是非空唯一字符串且不能等于 test_name")
            else:
                case_ids.add(case_id)
                if case_id not in tests_source:
                    issues.append(f"{behavior_id}: case_id 未出现在 tests/test_outputs.py，无法证明会输出独立运行标识: {case_id}")

    risk_units = instruction_risk_units(instruction_source)
    for line_number, start, end, sentence in risk_units:
        mapped_ids = {behavior_id for span_start, span_end, behavior_id in mapped_spans if span_start < end and start < span_end}
        if not mapped_ids:
            issues.append(f"instruction:{line_number}: 高风险语句未映射行为: {sentence[:100]}")
        elif is_compound_contract(sentence) and len(mapped_ids) < 2:
            message = f"instruction:{line_number}: 复合契约疑似仅由一个行为兜底，需拆分字段/枚举/边界/排序层级: {sentence[:100]}"
            (issues if args.strict else warnings).append(message)

    for test_name, mapped in sorted(test_map.items()):
        if len(mapped) <= 1:
            continue
        missing_cases = [item["id"] for item in mapped if not item.get("case_id")]
        if missing_cases:
            issues.append(f"{test_name}: 映射 {len(mapped)} 个行为但缺少逐项唯一 case_id: {missing_cases}")
            continue
        if test_name in tests:
            segment = test_source_segment(tests[test_name], tests_source)
            absent = [item["case_id"] for item in mapped if item["case_id"] not in segment]
            if absent:
                issues.append(f"{test_name}: case_id 未在该测试函数源码中逐项出现: {absent}")
        if test_name in GENERIC_TEST_NAMES:
            warnings.append(f"{test_name}: 测试名过宽；已要求逐项 case_id，优先拆成名称自解释的原子测试")

    print(f"原子行为: {len(behaviors)}")
    print(f"测试映射: {len(ids)}/{len(behaviors)}")
    print(f"高风险语句: {len(risk_units)}")
    for item in warnings:
        print("WARNING: " + item)
    if issues:
        for item in issues:
            print("ERROR: " + item)
        print(f"CONTRACT_AUDIT_FAILED: {len(issues)}")
        return 1
    print("CONTRACT_AUDIT_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
