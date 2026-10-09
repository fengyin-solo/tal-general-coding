#!/usr/bin/env python3
"""测试代码质量静态检查（业界测试反模式清单）。

检查对象：`<task>/tests/` 下的 Python 测试文件与 `test.sh`。

规则来源：
- xUnit Test Patterns 的 test smells（Fragile Test / Assertion Roulette /
  Eager Test / Conditional Test Logic / Mystery Guest）
- 需求可追溯性矩阵（RTM）的双向追溯要求
- 平台质检的 `behavior_in_tests` 与 `informative_test_structure` 维度

用法：
    python3 check_test_quality.py <task_dir> [--legacy-tests]

`--legacy-tests` 把全部 ERROR 降级为 WARNING、WARNING 降级为 INFO，
用于过渡期检查历史题目；新题不要使用。
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ERROR = "❌"
WARNING = "⚠️"
INFO = "  ℹ️"

# 断言等价形式：ast.Assert、pytest.raises/warns 上下文、assert 风格调用、pytest.fail
ASSERT_CALL_RE = re.compile(r"^(?:self\.)?assert\w*$|^pytest\.fail$|^fail$")
RAISES_NAMES = {"raises", "warns", "deprecated_call"}
CONTROL_FLOW_NODES = (ast.If, ast.Try)
LOOP_NODES = (ast.For, ast.AsyncFor, ast.While)
SHARED_PATH_RE = re.compile(r"^/(?:tmp|var/tmp)/[A-Za-z0-9_.\-]+$")
LONG_STRING_THRESHOLD = 40
MIN_NAME_SEGMENTS = 3
MIN_QUOTE_LEN = 6
HELPER_ASSERT_RATIO_LIMIT = 0.30

# 显然不自解释的测试名（只列举最明确的，避免误伤）
VAGUE_NAME_RE = re.compile(
    r"^test_(?:\d+|case\d*|output|result|check|run|main|test\d*|example\d*)$"
)


class TestFunction:
    def __init__(self, node: ast.AST, qualname: str, source: str):
        self.node = node
        self.qualname = qualname
        self.lineno = node.lineno
        self.docstring = ast.get_docstring(node) or ""
        self.top_level_asserts: list[int] = []
        self.nested_asserts: list[int] = []
        self.control_flow: list[tuple[str, int]] = []
        self.loop_asserts: list[tuple[str, int]] = []
        self.long_string_eq: list[int] = []
        self.float_eq: list[int] = []
        self.opaque_compare: list[int] = []
        self.shared_paths: list[tuple[str, int]] = []
        self.self_compare: list[int] = []
        self.uses_tmp_path = False
        self._source = source
        self._analyse()

    # ---- 断言识别 ----

    @staticmethod
    def _is_assert(node: ast.AST) -> bool:
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.With):
            for item in node.items:
                ctx = item.context_expr
                if (
                    isinstance(ctx, ast.Call)
                    and isinstance(ctx.func, ast.Attribute)
                    and ctx.func.attr in RAISES_NAMES
                ):
                    return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = None
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = f"{getattr(func.value, 'id', '')}.{func.attr}".lstrip(".")
            if name and ASSERT_CALL_RE.match(name):
                return True
        return False

    def _analyse(self):
        body = getattr(self.node, "body", [])
        for statement in body:
            if self._is_assert(statement):
                self.top_level_asserts.append(statement.lineno)
            self._walk(statement, nested=False)

    def _walk(self, node: ast.AST, nested: bool):
        for child in ast.iter_child_nodes(node):
            if self._is_assert(child):
                (self.nested_asserts if nested else self.top_level_asserts).append(child.lineno)
            if isinstance(child, CONTROL_FLOW_NODES):
                kind = "if" if isinstance(child, ast.If) else "try"
                self.control_flow.append((kind, child.lineno))
                self._walk(child, nested=True)
                continue
            if isinstance(child, LOOP_NODES):
                kind = "for" if isinstance(child, (ast.For, ast.AsyncFor)) else "while"
                self.control_flow.append((kind, child.lineno))
                if any(self._is_assert(inner) for inner in ast.walk(child)):
                    self.loop_asserts.append((kind, child.lineno))
                self._walk(child, nested=True)
                continue
            if isinstance(child, ast.Compare):
                self._check_compare(child)
            if isinstance(child, ast.Assert) and isinstance(child.test, ast.Compare):
                compare = child.test
                if (
                    len(compare.comparators) == 1
                    and isinstance(compare.left, ast.Call)
                    and isinstance(compare.comparators[0], ast.Call)
                ):
                    self.opaque_compare.append(child.lineno)
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                if SHARED_PATH_RE.match(child.value):
                    self.shared_paths.append((child.value, child.lineno))
            if isinstance(child, ast.Name) and child.id in {"tmp_path", "tmp_path_factory"}:
                self.uses_tmp_path = True
            if isinstance(child, ast.Attribute) and child.attr in {"mkdtemp", "TemporaryDirectory"}:
                self.uses_tmp_path = True
            self._walk(child, nested=nested)

    def _check_compare(self, node: ast.Compare):
        for op, comparator in zip(node.ops, node.comparators):
            if not isinstance(op, ast.Eq):
                continue
            left = node.left
            for side, other in ((left, comparator), (comparator, left)):
                if isinstance(side, ast.Constant) and isinstance(side.value, str):
                    if len(side.value) > LONG_STRING_THRESHOLD:
                        self.long_string_eq.append(node.lineno)
                if isinstance(side, ast.Constant) and isinstance(side.value, float):
                    self.float_eq.append(node.lineno)
                if isinstance(side, ast.Call) and isinstance(side.func, ast.Name) and side.func.id == "float":
                    self.float_eq.append(node.lineno)
        # 自比较：assert x == x
        if len(node.comparators) == 1 and isinstance(node.ops[0], ast.Eq):
            try:
                if ast.unparse(node.left) == ast.unparse(node.comparators[0]):
                    self.self_compare.append(node.lineno)
            except (ValueError, AttributeError):
                pass


def discover(path: Path, source: str):
    """返回 (测试函数列表, 全部函数列表)。"""
    tree = ast.parse(source, filename=str(path))
    tests: list[TestFunction] = []
    helpers: list[tuple[str, ast.AST]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                tests.append(TestFunction(node, node.name, source))
            else:
                helpers.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    tests.append(TestFunction(child, f"{node.name}.{child.name}", source))
    return tests, helpers


def name_segments(name: str) -> list[str]:
    bare = name.split(".")[-1]
    if bare.startswith("test_"):
        bare = bare[len("test_"):]
    return [part for part in bare.split("_") if part and not part.isdigit()]


def check_tests_file(path: Path, instruction: str, findings: list[tuple[str, str]], stats: dict):
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        findings.append((ERROR, f"{path.name}: 无法读取: {exc}"))
        return
    try:
        tests, helpers = discover(path, source)
    except SyntaxError as exc:
        findings.append((ERROR, f"{path.name}: 语法错误，无法做静态分析: {exc}"))
        return

    helper_asserts = sum(1 for _, node in helpers for inner in ast.walk(node) if isinstance(inner, ast.Assert))
    test_asserts = sum(
        len(t.top_level_asserts) + len(t.nested_asserts) for t in tests
    )
    stats["tests"] += len(tests)
    stats["helper_asserts"] += helper_asserts
    stats["test_asserts"] += test_asserts

    for test in tests:
        where = f"{path.name}:{test.lineno}"

        # 规则 1：断言必须直接出现在测试函数体内
        if not test.top_level_asserts and not test.nested_asserts:
            findings.append(
                (ERROR, f"{where} {test.qualname}: 函数体内没有断言，断言被下沉到 helper；"
                        "质检无法从测试函数建立「题面规则 → 证据」映射，必须把断言移回函数体")
            )
        elif not test.top_level_asserts:
            findings.append(
                (ERROR, f"{where} {test.qualname}: 所有断言都在嵌套块内，没有顶层直接断言；"
                        "嵌套块可能不执行，导致测试静默通过")
            )

        # 规则 2：条件测试逻辑（if / try 可能静默跳过断言）
        for kind, lineno in test.control_flow:
            if kind in {"if", "try"}:
                findings.append(
                    (ERROR, f"{path.name}:{lineno} {test.qualname}: 测试体内出现 `{kind}`，"
                            "断言可能被静默跳过；请改用 @pytest.mark.parametrize 或 pytest.skip")
                )

        # 规则 3：循环内断言（零次迭代 = 静默通过）
        for kind, lineno in test.loop_asserts:
            findings.append(
                (ERROR, f"{path.name}:{lineno} {test.qualname}: `{kind}` 循环体内含断言，"
                        "循环零次迭代时测试静默通过；请改为 parametrize 或显式断言长度")
            )

        # 规则 4：脆弱字符串断言
        for lineno in test.long_string_eq:
            findings.append(
                (WARNING, f"{path.name}:{lineno} {test.qualname}: 与超长字符串字面量做相等比较，"
                          "易因格式/精度微差误判；除非题面明确要求字节稳定，否则请逐字段断言")
            )

        # 规则 4b：两侧都是 helper 调用，期望值不可见
        for lineno in test.opaque_compare:
            findings.append(
                (WARNING, f"{path.name}:{lineno} {test.qualname}: 断言两侧均为函数调用，"
                          "读代码看不出期望值是什么，质检无法判断断言是否合理；"
                          "请让期望值在测试函数内可见（或把差异信息写进断言消息）")
            )

        # 规则 5：浮点相等
        for lineno in test.float_eq:
            findings.append(
                (WARNING, f"{path.name}:{lineno} {test.qualname}: 浮点相等比较，"
                          "应使用 pytest.approx 或显式容差")
            )

        # 规则 6：共享固定路径
        if not test.uses_tmp_path:
            for value, lineno in test.shared_paths:
                findings.append(
                    (ERROR, f"{path.name}:{lineno} {test.qualname}: 使用写死的共享路径 {value}，"
                            "测试间会互相污染；请改用 tmp_path fixture 或每测试独立目录")
                )

        # 规则 7：自比较
        for lineno in test.self_compare:
            findings.append(
                (ERROR, f"{path.name}:{lineno} {test.qualname}: 断言两侧表达式相同，恒真无意义")
            )

        # 规则 8：命名
        segments = name_segments(test.qualname)
        if VAGUE_NAME_RE.match(test.qualname.split(".")[-1]):
            findings.append(
                (WARNING, f"{where} {test.qualname}: 测试名不自解释，无法对应题面规则")
            )
        elif len(segments) < MIN_NAME_SEGMENTS:
            findings.append(
                (WARNING, f"{where} {test.qualname}: 测试名仅 {len(segments)} 段语义，"
                          f"建议 `test_<行为>_<条件>_<预期>`（≥{MIN_NAME_SEGMENTS} 段）")
            )

        # 规则 9 / 10：docstring 与契约锚定
        if not test.docstring.strip():
            findings.append(
                (WARNING, f"{where} {test.qualname}: 缺少 docstring；"
                          "请写明对应的题面原文，供质检直接建立映射")
            )
        else:
            quoted = re.findall(r"[`「『“\"]([^`」』”\"]{6,})[`」』”\"]", test.docstring)
            anchored = any(fragment.strip() and fragment.strip() in instruction for fragment in quoted)
            if not anchored:
                findings.append(
                    (WARNING, f"{where} {test.qualname}: docstring 未原样引用题面原文；"
                              "请用引号引用 instruction.md 中的原句，便于双向追溯")
                )

    if helper_asserts and test_asserts + helper_asserts > 0:
        ratio = helper_asserts / (helper_asserts + test_asserts)
        stats["helper_ratio"] = max(stats.get("helper_ratio", 0.0), ratio)
        if ratio > HELPER_ASSERT_RATIO_LIMIT:
            findings.append(
                (WARNING, f"{path.name}: {ratio:.0%} 的断言位于 helper 中"
                          f"（上限 {HELPER_ASSERT_RATIO_LIMIT:.0%}），失败定位成本高")
            )


def check_pytest_usage(task: Path, findings: list[tuple[str, str]]):
    test_sh = task / "tests" / "test.sh"
    if not test_sh.is_file():
        return
    text = test_sh.read_text(encoding="utf-8", errors="replace")
    if re.search(r"\bpytest\b", text):
        return
    findings.append(
        (ERROR, "tests/test.sh 未使用 pytest。新题必须用 pytest 运行测试"
                "（获得失败定位、参数化、-k 选择与断言回溯）；"
                "历史题目可用 --legacy-tests 跳过本项")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="测试代码质量静态检查")
    parser.add_argument("task_dir")
    parser.add_argument(
        "--legacy-tests",
        action="store_true",
        help="过渡期模式：全部 ERROR 降级为 WARNING、WARNING 降级为 INFO（仅用于历史题目）",
    )
    args = parser.parse_args()

    task = Path(args.task_dir).expanduser().resolve()
    tests_dir = task / "tests"
    if not tests_dir.is_dir():
        print(f"❌ 缺少 tests 目录: {tests_dir}")
        return 1

    instruction_path = task / "instruction.md"
    instruction = instruction_path.read_text(encoding="utf-8") if instruction_path.is_file() else ""
    if not instruction:
        print("  ℹ️  未找到 instruction.md，跳过 docstring 契约锚定检查")

    findings: list[tuple[str, str]] = []
    stats: dict = {"tests": 0, "helper_asserts": 0, "test_asserts": 0}
    py_files = sorted(tests_dir.rglob("*.py"))
    if not py_files:
        print("❌ tests 目录下没有 Python 测试文件")
        return 1
    for path in py_files:
        check_tests_file(path, instruction, findings, stats)
    check_pytest_usage(task, findings)

    if args.legacy_tests:
        downgrade = {ERROR: WARNING, WARNING: INFO}
        findings = [(downgrade.get(sev, sev), msg) for sev, msg in findings]

    errors = [msg for sev, msg in findings if sev == ERROR]
    warnings = [msg for sev, msg in findings if sev == WARNING]
    infos = [msg for sev, msg in findings if sev == INFO]

    print(f"=== 测试代码质量检查: {task} ===")
    print(
        f"  测试函数 {stats['tests']} 个 | 函数体内断言 {stats['test_asserts']} 处 | "
        f"helper 内断言 {stats['helper_asserts']} 处"
    )
    if args.legacy_tests:
        print("  ℹ️  已启用 --legacy-tests：错误降级为警告，仅用于历史题目")

    for sev, msg in findings:
        print(f"{sev} {msg}")

    print()
    if errors:
        print(f"测试代码质量检查失败：错误 {len(errors)} / 警告 {len(warnings)}")
        return 1
    print(f"测试代码质量检查通过（警告 {len(warnings)} / 提示 {len(infos)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
