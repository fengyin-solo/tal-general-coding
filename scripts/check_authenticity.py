#!/usr/bin/env python3
"""检查 General Coding 提交物中的真实性、内部术语、AI 文风与模板化风险。

两级判定：
  ERROR = 硬证据（跨题近重复句、流水线骨架短语、单模板数据生成器、内部术语、虚构经历）。
          命中即阻断，必须重写；不接受“看起来还行”的解释。
  WARN  = 统计型文风指标（代码块契约占比、判定词密度、句长均匀度）。
          属于“必须修改或人工复核”，默认不改变退出码，供 review skill 记为 REVIEW；
          加 --strict-style 时与 ERROR 同等阻断。

用法：
  python3 check_authenticity.py <task_dir> [<task_dir> ...] [--json-out out.json] [--strict-style]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

PUBLIC_DOCS = ("instruction.md", "submission_notes.md")
SOURCE_SUFFIXES = {".py", ".sh", ".js", ".ts", ".rb", ".go"}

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

# 流水线骨架短语：单题命中过多，或跨题共用，都判定为模板化产物。
BOILERPLATE_PHRASES = (
    ("固定运行方式", re.compile(r"固定运行方式\s*[:：]")),
    ("Python3.13标准库", re.compile(r"Python\s*3\.13\s*标准库")),
    ("输入契约标题", re.compile(r"(?m)^#+\s*输入契约\s*$")),
    ("输出契约标题", re.compile(r"(?m)^#+\s*输出契约\s*$")),
    ("发布契约标题", re.compile(r"(?m)^#+\s*发布(?:契约|journal)")),
    ("固定seed", re.compile(r"固定\s*seed")),
    ("不代表真实", re.compile(r"不代表真实")),
    ("同一输入重复运行", re.compile(r"同一输入和相同起始状态")),
    ("请检查现场", re.compile(r"请检查现场")),
    ("DATA_SOURCE说明", re.compile(r"DATA_SOURCE\.txt")),
    ("逐字节一致", re.compile(r"逐字节一致")),
    ("恢复式标题", re.compile(r"(?m)^#\s*恢复")),
)
BOILERPLATE_TASK_THRESHOLD = 4   # 单题命中 >= 4 条骨架短语即阻断
BOILERPLATE_SHARED_THRESHOLD = 3  # 跨题共用 >= 3 条骨架短语即阻断

AI_STYLE_TERMS = re.compile(r"恰好|必须等于|精确键集合|任一|依次|逐字节|非零退出|不得|必须")

# 平台「易错小贴士」第 2 条：避免把具体执行做法写进任务描述。命中即为剧透 + 不自然。
IMPLEMENTATION_HINTS = (
    (re.compile(r"(?:使用|调用|借助|用)\s*(?:openpyxl|pandas|numpy|requests|sqlite3|asyncio|re\b|正则)", re.IGNORECASE),
     "题面点名实现库或手段"),
    (re.compile(r"(?:先|首先)[^。；\n]{2,30}(?:然后|再)[^。；\n]{2,30}(?:最后|之后)"),
     "题面写成先-然后-最后的操作步骤"),
    (re.compile(r"第[一二三四五]步|步骤\s*[1-9１-９]"),
     "题面给出分步操作清单"),
)
STYLE_DENSITY_LIMIT = 1.60        # 判定词每百字上限（实测模板题 2.22 / 1.16）
STYLE_CODE_BLOCK_LIMIT = 0.45     # 代码块契约占比上限（实测模板题 0.52 / 0.82 / 0.92）
STYLE_SENTENCE_CV_LIMIT = 0.30    # 句长变异系数下限，越低越像机器节拍
MIN_SENTENCE_CHARS = 12
MIN_LITERAL_CHARS = 8
SIMILAR_SENTENCE_RATIO = 0.85      # 硬证据：近似到近乎同一句
MIN_SIMILAR_SENTENCE_PAIRS = 1
REVIEW_SENTENCE_RATIO = 0.60       # 统计型：同骨架换名词
MIN_REVIEW_SENTENCE_PAIRS = 3


def line_number(text, offset):
    return text.count("\n", 0, offset) + 1


class Findings:
    def __init__(self):
        self.items = []

    def add(self, level, task, path, line, message, excerpt=""):
        self.items.append({
            "level": level, "task": task, "path": path, "line": line,
            "message": message, "excerpt": excerpt[:160],
        })

    def errors(self):
        return [item for item in self.items if item["level"] == "ERROR"]

    def warnings(self):
        return [item for item in self.items if item["level"] == "WARN"]


def strip_code_blocks(text):
    return re.sub(r"```.*?```", " ", text, flags=re.DOTALL)


def code_block_fraction(text):
    compact_total = len(re.sub(r"\s", "", text))
    blocks = "".join(re.findall(r"```.*?```", text, flags=re.DOTALL))
    if not compact_total:
        return 0.0
    return len(re.sub(r"\s", "", blocks)) / compact_total


def scan_public_docs(task, findings, allow_personal_claims):
    for filename in PUBLIC_DOCS:
        path = task / filename
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for pattern, message in INTERNAL_PATTERNS:
            for match in pattern.finditer(text):
                findings.add("ERROR", task.name, str(path.relative_to(task)),
                             line_number(text, match.start()), message, match.group(0))
        if not allow_personal_claims:
            for match in PERSONAL_CLAIMS.finditer(text):
                findings.add("ERROR", task.name, str(path.relative_to(task)),
                             line_number(text, match.start()),
                             "出现未经确认的个人或公司经历；只有用户明确提供时才可保留", match.group(0))
        for match in REVIEW_VOICE.finditer(text):
            findings.add("ERROR", task.name, str(path.relative_to(task)),
                         line_number(text, match.start()),
                         "使用评测人员口吻，应改写为自然业务事实", match.group(0))


def scan_boilerplate(task, findings):
    """单题内骨架短语命中数量。"""
    instruction = task / "instruction.md"
    if not instruction.is_file():
        return set()
    text = instruction.read_text(encoding="utf-8")
    hits = set()
    for name, pattern in BOILERPLATE_PHRASES:
        match = pattern.search(text)
        if match:
            hits.add(name)
            continue
    if len(hits) >= BOILERPLATE_TASK_THRESHOLD:
        findings.add("ERROR", task.name, "instruction.md", 0,
                     f"命中 {len(hits)} 条流水线骨架短语，题面是按模板生成的，需重写叙述结构",
                     ", ".join(sorted(hits)))
    return hits


def scan_style_density(task, findings):
    """统计型文风指标，命中记为 WARN（必须修改或人工复核）。"""
    instruction = task / "instruction.md"
    if not instruction.is_file():
        return
    text = instruction.read_text(encoding="utf-8")
    compact_total = len(re.sub(r"\s", "", text))
    if compact_total:
        density = len(AI_STYLE_TERMS.findall(text)) / compact_total * 100
        if density >= STYLE_DENSITY_LIMIT:
            findings.add("WARN", task.name, "instruction.md", 0,
                         f"判定词密度 {density:.2f}/百字，超过 {STYLE_DENSITY_LIMIT}，句式呈清单化",
                         f"命中 {len(AI_STYLE_TERMS.findall(text))} 次")
    ratio = code_block_fraction(text)
    if ratio >= STYLE_CODE_BLOCK_LIMIT:
        findings.add("WARN", task.name, "instruction.md", 0,
                     f"题面 {ratio:.0%} 的内容放在代码块契约里，像流水线产物而非业务方交办",
                     "")
    for pattern, message in IMPLEMENTATION_HINTS:
        for match in pattern.finditer(text):
            findings.add("WARN", task.name, "instruction.md", line_number(text, match.start()),
                         message + "；平台要求「避免在任务描述里将具体执行做法写得过细」",
                         match.group(0))

    prose = strip_code_blocks(text)
    sentences = [s for s in re.split(r"[。！？；\n]+", prose) if len(re.sub(r"\s", "", s)) >= 8]
    lengths = [len(re.sub(r"\s", "", s)) for s in sentences]
    if len(lengths) >= 8:
        cv = statistics.pstdev(lengths) / statistics.mean(lengths) if statistics.mean(lengths) else 0.0
        if cv <= STYLE_SENTENCE_CV_LIMIT:
            findings.add("WARN", task.name, "instruction.md", 0,
                         f"句长变异系数 {cv:.2f}，句子长度过于均匀，节拍像机器生成",
                         f"句数={len(lengths)}")


def scan_large_generators(task, findings):
    """识别单模板数据生成器。

    覆盖小数据量题目（此前 `range(N)` 且 N>=1000 的门槛会整体跳过这类文件），
    判据是同一生成器内同时出现两类以上“指针化”信号：
      1. 取模循环写入实体字段   `CREWS[index % len(CREWS)]`
      2. 递增编号拼进标识符     `f"D{index:04d}"`
      3. 序号直接乘常数生成时间 `index * 137`
    """
    environment = task / "environment"
    if not environment.is_dir():
        return
    for path in sorted(environment.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        signals = []
        for match in re.finditer(r"\[\s*\w+\s*%\s*len\s*\(", text):
            signals.append(("取模循环写入实体字段", match))
        for match in re.finditer(r"\{\s*(?:index|idx|i|n|row_?id|record_?id)\s*(?::[^}]*)?\}", text):
            signals.append(("递增编号拼进标识符", match))
        for match in re.finditer(r"(?:index|idx|i|n)\s*\*\s*\d{2,}", text):
            signals.append(("序号乘以常数生成时间或偏移", match))
        classes = {name for name, _ in signals}
        if len(classes) >= 2:
            first = signals[0][1]
            findings.add("ERROR", task.name, str(path.relative_to(task)),
                         line_number(text, first.start()),
                         "数据生成器由同一个循环加取模与连续编号驱动（" + "、".join(sorted(classes))
                         + "），属单模板扩增；需改为多个业务数据族并给出分布统计",
                         first.group(0))


def substantive(normalized_sentence: str) -> bool:
    """表格行等纯占位句不算模板证据：去掉占位符与结构字符后要有足够实义内容。"""
    literal = re.sub(r"<技术项>|<数字>|[|｜\s:：;；,，.。、\-—()（）]", "", normalized_sentence)
    return len(literal) >= MIN_LITERAL_CHARS


def normalized_sentences(text):
    text = strip_code_blocks(text)
    text = re.sub(r"^>\s*题目类型：.*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"`[^`]+`", "<技术项>", text)
    text = re.sub(r"^#+\s+.*$", " ", text, flags=re.MULTILINE)
    result = []
    for sentence in re.split(r"[。！？\n]+", text):
        normalized = re.sub(r"\s+", "", sentence)
        normalized = re.sub(r"\d+(?:\.\d+)*", "<数字>", normalized)
        if len(normalized) >= MIN_SENTENCE_CHARS and substantive(normalized):
            result.append(normalized)
    return result


def char_ngrams(text, size=5):
    text = strip_code_blocks(text)
    text = re.sub(r"^>\s*题目类型：.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"`[^`]+`", "<技术项>", text)
    text = re.sub(r"^#+\s+.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"[\s\d\W_]+", "", text, flags=re.UNICODE)
    return {text[index:index + size] for index in range(max(0, len(text) - size + 1))}


def jaccard(left, right):
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def scan_cross_task_similarity(tasks, findings):
    if len(tasks) < 2:
        return
    sentences_by_task = {}
    grams_by_task = {}
    for task in tasks:
        sentences = []
        for filename in PUBLIC_DOCS:
            path = task / filename
            if path.is_file():
                sentences.extend(normalized_sentences(path.read_text(encoding="utf-8")))
        sentences_by_task[task.name] = sentences
        notes = task / "submission_notes.md"
        grams_by_task[task.name] = {
            "instruction.md": char_ngrams((task / "instruction.md").read_text(encoding="utf-8"))
            if (task / "instruction.md").is_file() else set(),
            "submission_notes.md": char_ngrams(notes.read_text(encoding="utf-8")) if notes.is_file() else set(),
        }

    names = sorted(sentences_by_task)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            hard_hits = []
            soft_hits = []
            for left_sentence in sentences_by_task[left]:
                for right_sentence in sentences_by_task[right]:
                    if abs(len(left_sentence) - len(right_sentence)) > max(len(left_sentence), len(right_sentence)) * 0.5:
                        continue
                    ratio = SequenceMatcher(None, left_sentence, right_sentence).ratio()
                    if ratio >= SIMILAR_SENTENCE_RATIO:
                        hard_hits.append((round(ratio, 2), left_sentence))
                        break
                    if ratio >= REVIEW_SENTENCE_RATIO:
                        soft_hits.append((round(ratio, 2), left_sentence))
                        break
            if len(hard_hits) >= MIN_SIMILAR_SENTENCE_PAIRS:
                findings.add("ERROR", f"{left}, {right}", "instruction.md/submission_notes.md", 0,
                             f"两题共用 {len(hard_hits)} 句近乎相同的措辞（阈值 {SIMILAR_SENTENCE_RATIO}），属批量模板痕迹",
                             " | ".join(h[1][:40] for h in hard_hits[:3]))
            elif len(soft_hits) >= MIN_REVIEW_SENTENCE_PAIRS:
                findings.add("WARN", f"{left}, {right}", "instruction.md/submission_notes.md", 0,
                             f"两题有 {len(soft_hits)} 句同骨架换名词（相似度 {REVIEW_SENTENCE_RATIO}–{SIMILAR_SENTENCE_RATIO}），需人工比较后改写",
                             " | ".join(h[1][:40] for h in soft_hits[:3]))
            for filename in PUBLIC_DOCS:
                similarity = jaccard(grams_by_task[left][filename], grams_by_task[right][filename])
                limit = 0.42 if filename == "submission_notes.md" else 0.30
                if similarity >= limit:
                    findings.add("ERROR", f"{left}, {right}", filename, 0,
                                 f"两题 {filename} 文本相似度过高（5 字符片段 Jaccard={similarity:.2f}）",
                                 "")

    phrase_owners = defaultdict(set)
    for task in tasks:
        instruction = task / "instruction.md"
        if not instruction.is_file():
            continue
        text = instruction.read_text(encoding="utf-8")
        for name, pattern in BOILERPLATE_PHRASES:
            if pattern.search(text):
                phrase_owners[name].add(task.name)
    shared = {name: owners for name, owners in phrase_owners.items() if len(owners) >= 2}
    if len(shared) >= BOILERPLATE_SHARED_THRESHOLD:
        findings.add("ERROR", ", ".join(sorted({t for owners in shared.values() for t in owners})),
                     "instruction.md", 0,
                     f"本批题目共用 {len(shared)} 条流水线骨架短语，属跨任务模板化",
                     ", ".join(sorted(shared)))


def skeleton_summary(task):
    instruction = task / "instruction.md"
    if not instruction.is_file():
        return {}
    text = instruction.read_text(encoding="utf-8")
    headings = [h.strip() for h in re.findall(r"^#+\s*(.+)$", text, re.MULTILINE)]
    return {
        "title": headings[0] if headings else "",
        "headings": headings,
        "code_block_fraction": round(code_block_fraction(text), 3),
        "boilerplate_hits": sorted(name for name, pattern in BOILERPLATE_PHRASES if pattern.search(text)),
    }


def main():
    parser = argparse.ArgumentParser(description="检查题目产物中的真实性、AI 文风和模板化风险")
    parser.add_argument("task_dirs", nargs="+", help="一个或多个题目目录；批量出题时应一次传入全部目录")
    parser.add_argument("--allow-personal-claims", action="store_true",
                        help="仅当用户明确提供且已人工核实个人经历时使用；不会跳过其它检查")
    parser.add_argument("--json-out", type=Path, help="把结构化结论写入 JSON，供门禁与 review skill 消费")
    parser.add_argument("--strict-style", action="store_true",
                        help="把统计型文风 WARN 也按阻断处理（用于交付前的自查）")
    args = parser.parse_args()

    tasks = [Path(value).expanduser().resolve() for value in args.task_dirs]
    missing = [str(path) for path in tasks if not path.is_dir()]
    if missing:
        for path in missing:
            print(f"ERROR: 目录不存在: {path}")
        return 2

    findings = Findings()
    for task in tasks:
        scan_public_docs(task, findings, args.allow_personal_claims)
        scan_boilerplate(task, findings)
        scan_style_density(task, findings)
        scan_large_generators(task, findings)
    scan_cross_task_similarity(tasks, findings)

    for item in findings.items:
        location = f"{item['task']}/{item['path']}" + (f":{item['line']}" if item["line"] else "")
        print(f"{item['level']}: {location}: {item['message']}")
        if item["excerpt"]:
            print(f"  -> {item['excerpt']}")

    errors = findings.errors()
    warnings = findings.warnings()
    if args.json_out:
        payload = {
            "schema_version": 1,
            "tasks": [str(task) for task in tasks],
            "errors": errors,
            "warnings": warnings,
            "skeletons": {task.name: skeleton_summary(task) for task in tasks},
            "verdict": "ERROR" if errors or (args.strict_style and warnings) else ("WARN" if warnings else "PASS"),
        }
        args.json_out.expanduser().resolve().write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not errors and not warnings:
        print("真实性与模板化自动扫描通过。仍需完成人工事实核对和横向阅读。")
        return 0
    if errors:
        print(f"\n共发现 {len(errors)} 个阻断项、{len(warnings)} 个文风提示；修复后重新扫描。")
        return 1
    print(f"\n共发现 {len(warnings)} 个文风提示（统计型，判为必须修改或人工复核）；加重 --strict-style 可阻断。")
    return 1 if args.strict_style else 0


if __name__ == "__main__":
    sys.exit(main())
