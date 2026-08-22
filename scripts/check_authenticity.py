#!/usr/bin/env python3
"""检查 General Coding 提交物中的真实性、内部术语和模板化风险。"""

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path


PUBLIC_DOCS = ("instruction.md", "submission_notes.md")
INTERNAL_PATTERNS = (
    (re.compile(r"\b(?:ChatGPT|OpenAI|Claude|Codex)\b", re.IGNORECASE), "出现 AI 产品或工具名称"),
    (re.compile(r"\b(?:agent|starter|verifier|oracle|nop)\b", re.IGNORECASE), "出现内部评测术语"),
    (re.compile(r"\bcoverage[ _-]?gap\b|\bquality_check\b", re.IGNORECASE), "出现内部质检项名称"),
    (re.compile(r"(?:作为|身为).{0,8}(?:AI|人工智能|语言模型)|AI[ -]?generated", re.IGNORECASE), "出现生成式对话痕迹"),
)
PERSONAL_CLAIMS = re.compile(
    r"我们公司|我司|我之前|我曾经|我曾|我见过|我遇到过|我碰到过|以前碰到过|"
    r"被.{0,12}坑过|值班时.{0,12}(?:遇到|碰到|发现)|我做过"
)
REVIEW_VOICE = re.compile(
    r"验收会.{0,80}(?:替换|使用|检查|验证).{0,80}(?:写死|针对固定|蒙混)|"
    r"(?:不能|不要).{0,30}(?:针对样例|写死输出)|"
    r"(?:质检|评测).{0,30}(?:会|将会).{0,30}(?:判|检查|扫描)"
)
SOURCE_SUFFIXES = {".py", ".sh", ".js", ".ts", ".rb", ".go"}


def line_number(text, offset):
    return text.count("\n", 0, offset) + 1


def add_match(issues, level, task, path, match, message):
    issues.append((level, task.name, str(path.relative_to(task)), line_number(path.read_text(encoding="utf-8"), match.start()), message, match.group(0)))


def scan_public_docs(task, issues, allow_personal_claims):
    for filename in PUBLIC_DOCS:
        path = task / filename
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for pattern, message in INTERNAL_PATTERNS:
            for match in pattern.finditer(text):
                add_match(issues, "ERROR", task, path, match, message)
        if not allow_personal_claims:
            for match in PERSONAL_CLAIMS.finditer(text):
                add_match(issues, "ERROR", task, path, match, "出现未经确认的个人或公司经历；只有用户明确提供时才可保留")
        for match in REVIEW_VOICE.finditer(text):
            add_match(issues, "ERROR", task, path, match, "使用评测人员口吻，应改写为自然业务事实")


def scan_large_generators(task, issues):
    environment = task / "environment"
    if not environment.is_dir():
        return
    for path in environment.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        large_ranges = [
            match for match in re.finditer(r"\brange\(\s*(?:[A-Za-z_]\w*\s*,\s*)?(\d{4,})\s*\)", text)
            if int(match.group(1)) >= 1000
        ]
        if not large_ranges:
            continue
        sequential_id = re.search(
            r"\{\s*(?:index|idx|row_?id|record_?id|i|n)\s*(?::[^}]*)?\}|"
            r"(?:item|event|row|record|bulk|order|user|tenant)[_-]?\{",
            text,
            re.IGNORECASE,
        )
        modulo_fields = len(re.findall(r"%\s*\d+", text))
        constant_type_in_loop = re.search(r"[\"'](?:kind|type|status|category)[\"']\s*:\s*[\"'][^\"']+[\"']", text)
        if sequential_id or modulo_fields >= 2 or constant_type_in_loop:
            match = large_ranges[0]
            issues.append((
                "ERROR",
                task.name,
                str(path.relative_to(task)),
                line_number(text, match.start()),
                "大规模生成器呈现连续标识、取模字段或单一类型，属于单模板扩增风险；需改为多个业务数据族并提供分布统计",
                match.group(0),
            ))


def normalized_sentences(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"^>\s*题目类型：.*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"`[^`]+`", "<技术项>", text)
    text = re.sub(r"^#+\s+.*$", " ", text, flags=re.MULTILINE)
    result = []
    for sentence in re.split(r"[。！？\n]+", text):
        normalized = re.sub(r"\s+", "", sentence)
        normalized = re.sub(r"\d+(?:\.\d+)*", "<数字>", normalized)
        if len(normalized) >= 24:
            result.append(normalized)
    return result


def char_ngrams(text, size=5):
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"^>\s*题目类型：.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"`[^`]+`", "<技术项>", text)
    text = re.sub(r"^#+\s+.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"[\s\d\W_]+", "", text, flags=re.UNICODE)
    return {text[index:index + size] for index in range(max(0, len(text) - size + 1))}


def scan_cross_task_similarity(tasks, issues):
    if len(tasks) < 2:
        return
    sentence_owners = defaultdict(set)
    note_grams = {}
    for task in tasks:
        for filename in PUBLIC_DOCS:
            path = task / filename
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                for sentence in normalized_sentences(text):
                    sentence_owners[(filename, sentence)].add(task.name)
                if filename == "submission_notes.md":
                    note_grams[task.name] = char_ngrams(text)
    for (filename, sentence), owners in sorted(sentence_owners.items()):
        if len(owners) > 1:
            issues.append((
                "ERROR",
                ", ".join(sorted(owners)),
                filename,
                0,
                "多道题重复使用同一句长句，存在批量模板痕迹",
                sentence[:100],
            ))
    names = sorted(note_grams)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            union = note_grams[left] | note_grams[right]
            similarity = len(note_grams[left] & note_grams[right]) / len(union) if union else 0.0
            if similarity >= 0.42:
                issues.append((
                    "ERROR",
                    f"{left}, {right}",
                    "submission_notes.md",
                    0,
                    f"两份四件套文本相似度过高（5 字符片段 Jaccard={similarity:.2f}），需要按各题实际取舍重新组织",
                    "",
                ))


def main():
    parser = argparse.ArgumentParser(description="检查题目产物中的真实性和模板化风险")
    parser.add_argument("task_dirs", nargs="+", help="一个或多个题目目录；批量出题时应一次传入全部目录")
    parser.add_argument(
        "--allow-personal-claims",
        action="store_true",
        help="仅当用户明确提供且已人工核实个人经历时使用；不会跳过其它检查",
    )
    args = parser.parse_args()

    tasks = [Path(value).expanduser().resolve() for value in args.task_dirs]
    missing = [str(path) for path in tasks if not path.is_dir()]
    if missing:
        for path in missing:
            print(f"ERROR: 目录不存在: {path}")
        return 2

    issues = []
    for task in tasks:
        scan_public_docs(task, issues, args.allow_personal_claims)
        scan_large_generators(task, issues)
    scan_cross_task_similarity(tasks, issues)

    if not issues:
        print("真实性与模板化自动扫描通过。仍需完成人工事实核对和横向阅读。")
        return 0

    for level, task, path, line, message, excerpt in issues:
        location = f"{task}/{path}" + (f":{line}" if line else "")
        print(f"{level}: {location}: {message}")
        if excerpt:
            print(f"  -> {excerpt[:160]}")
    print(f"\n共发现 {len(issues)} 个阻断项；修复后重新扫描。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
