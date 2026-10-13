#!/usr/bin/env python3
"""Profile generated task data and detect synthetic-template risks.

判定分两级：
  risks   = 硬证据（等频实体列、连续 ID、恒定时间步、重复文件、模板化命名、
            缺失或模板化的 DATA_SOURCE）。--strict 下返回码非 0。
  notices = 统计型提示（英文流水线式来源说明、低基数列偏多、数值列过整），
            需要人工复核，不单独阻断。

旧版只统计文件层面的重复率与文件名连续性，会把“每个实体正好出现 N 次、ID 严格连续、
时间戳等差推进”的典型单模板数据判为通过；新版按列统计，能直接命中这类痕迹。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

TEXT_SUFFIXES = {".txt", ".log", ".json", ".jsonl", ".csv", ".tsv", ".md"}
TABLE_SUFFIXES = {".json", ".jsonl", ".csv", ".tsv"}
ID_PATTERN = re.compile(r"(?:^|[-_])(\d{2,})(?:$|[-_.])")
NUMBERED_ID = re.compile(r"^(?P<prefix>[A-Za-z_][A-Za-z_\-]{0,15}?)[-_]?(?P<number>\d{2,})$")
ISO_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$")
MIN_ROWS_FOR_FREQUENCY = 9
MIN_UNIFORM_DISTINCT = 3
MIN_ROWS_FOR_CARDINALITY = 20
UNIFORM_ID_STEP_MIN = 0.85
CONSTANT_STEP_MIN = 0.80


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_line(line: str) -> str:
    line = line.strip().casefold()
    line = re.sub(r"\b[0-9a-f]{8,}\b", "<hex>", line)
    line = re.sub(r"\b\d+(?:\.\d+)?\b", "<num>", line)
    return re.sub(r"\s+", " ", line)


def normalized_record(value):
    """Replace scalar values while retaining the record's structural shape."""
    if isinstance(value, dict):
        return {key: normalized_record(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [normalized_record(item) for item in value[:8]]
    if isinstance(value, bool):
        return "<bool>"
    if value is None:
        return "<null>"
    if isinstance(value, (int, float)):
        return "<number>"
    return "<text>"


def load_records(path: Path):
    """Return the list of structured records a table-like file contains."""
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    if suffix == ".json":
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            return []
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
        if isinstance(value, dict):
            return [value]
        return []
    if suffix == ".jsonl":
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
        return rows
    if suffix in {".csv", ".tsv"}:
        delimiter = "," if suffix == ".csv" else "\t"
        try:
            return [row for row in csv.DictReader(text.splitlines(), delimiter=delimiter)]
        except csv.Error:
            return []
    return []


def column_values(records):
    columns: dict[str, list] = {}
    for row in records:
        for key, value in row.items():
            columns.setdefault(str(key), []).append(value)
    return columns


def column_profile(name: str, values: list) -> dict:
    scalars = [value for value in values if isinstance(value, (str, int, float)) and not isinstance(value, bool)]
    profile = {
        "column": name,
        "rows": len(values),
        "scalar_rows": len(scalars),
        "distinct": len({str(value) for value in scalars}),
        "uniform_frequency": False,
        "frequency_min": 0,
        "frequency_max": 0,
        "sequential_id_ratio": 0.0,
        "constant_step_ratio": 0.0,
        "constant_value": False,
    }
    if not scalars:
        return profile

    counts = Counter(str(value) for value in scalars)
    profile["frequency_min"] = min(counts.values())
    profile["frequency_max"] = max(counts.values())
    profile["constant_value"] = len(counts) == 1 and len(scalars) >= MIN_ROWS_FOR_FREQUENCY
    profile["uniform_frequency"] = bool(
        len(counts) >= MIN_UNIFORM_DISTINCT
        and len(scalars) >= MIN_ROWS_FOR_FREQUENCY
        and profile["frequency_min"] == profile["frequency_max"]
        and profile["frequency_max"] >= 2   # 全唯一值属于正常主键，不计入等频实体
        and len(scalars) % len(counts) == 0
    )

    matched = [NUMBERED_ID.match(str(value)) for value in scalars]
    matched = [item for item in matched if item]
    if matched and len(matched) >= max(4, int(len(scalars) * 0.8)):
        prefixes = Counter(item.group("prefix") for item in matched)
        prefix, prefix_count = prefixes.most_common(1)[0]
        if prefix_count == len(matched):
            numbers = sorted({int(item.group("number")) for item in matched})
            if len(numbers) >= 4:
                adjacent = sum(1 for left, right in zip(numbers, numbers[1:]) if right == left + 1)
                profile["sequential_id_ratio"] = round(adjacent / (len(numbers) - 1), 4)

    stamps = []
    for value in scalars:
        text = str(value)
        if ISO_DATETIME.match(text):
            try:
                stamps.append(datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T", 1)))
            except ValueError:
                continue
    if len(stamps) >= 4:
        ordered = sorted(stamps)
        deltas = [int((right - left).total_seconds()) for left, right in zip(ordered, ordered[1:])]
        nonzero = [delta for delta in deltas if delta]
        if nonzero:
            most_common, count = Counter(nonzero).most_common(1)[0]
            profile["constant_step_ratio"] = round(count / len(nonzero), 4)
    return profile


def table_risks(tables):
    """Return (risk_messages, notices, column_profiles)."""
    risks = []
    notices = []
    profiles = []
    if len(tables) >= 2:
        merged = [row for records in tables.values() for row in records]
        tables = {**tables, "全部记录（跨文件合并）": merged}
    for label, records in tables.items():
        if len(records) < MIN_ROWS_FOR_FREQUENCY:
            continue
        columns = column_values(records)
        table_profiles = [column_profile(name, values) for name, values in sorted(columns.items())]
        profiles.extend({"table": label, **item} for item in table_profiles)

        uniform = [item for item in table_profiles if item["uniform_frequency"] and item["distinct"] > 1]
        sequential = [item for item in table_profiles if item["sequential_id_ratio"] >= UNIFORM_ID_STEP_MIN]
        stepped = [item for item in table_profiles if item["constant_step_ratio"] >= CONSTANT_STEP_MIN]
        constant = [item for item in table_profiles if item["constant_value"]]
        low_cardinality = [
            item for item in table_profiles
            if item["rows"] >= MIN_ROWS_FOR_CARDINALITY
            and 1 < item["distinct"] <= 3
            and item["scalar_rows"] == item["rows"]
        ]

        evidence_classes = 0
        details = []
        if uniform:
            evidence_classes += 1
            details.append("等频实体列 " + ", ".join(f"{item['column']}({item['distinct']}类×{item['frequency_max']}次)" for item in uniform[:3]))
        if sequential:
            evidence_classes += 1
            details.append("连续编号列 " + ", ".join(f"{item['column']}({item['sequential_id_ratio']:.0%}连续)" for item in sequential[:3]))
        if stepped:
            evidence_classes += 1
            details.append("恒定时间步列 " + ", ".join(f"{item['column']}({item['constant_step_ratio']:.0%}同一步长)" for item in stepped[:3]))
        if evidence_classes >= 2:
            risks.append(f"{label}: 数据由单模板循环生成（" + "；".join(details) + "）")
        if len(constant) >= 1 and len(records) >= MIN_ROWS_FOR_CARDINALITY:
            notices.append(f"{label}: 存在恒值列 " + ", ".join(item["column"] for item in constant[:3]))
        if len(low_cardinality) >= 3:
            notices.append(f"{label}: 低基数列偏多（" + ", ".join(f"{item['column']}={item['distinct']}" for item in low_cardinality[:4]) + "）")
    return risks, notices, profiles


def file_profile(root: Path):
    files = [path for path in sorted(root.rglob("*")) if path.is_file() and path.suffix != ".pyc"]
    hashes = Counter()
    sizes = []
    names = []
    text_templates = Counter()
    tables = {}
    records = 0
    for path in files:
        raw = path.read_bytes()
        hashes[digest(path)] += 1
        sizes.append(len(raw))
        names.append(path.name)
        if path.suffix.lower() in TABLE_SUFFIXES:
            rows = load_records(path)
            if rows:
                label = str(path.relative_to(root))
                tables[label] = rows
                records += len(rows)
                continue
        if path.suffix.lower() in TEXT_SUFFIXES:
            text = raw.decode("utf-8", errors="replace")
            lines = [line for line in text.splitlines() if line.strip()]
            records += len(lines)
            text_templates.update(normalized_line(line) for line in lines)
        elif path.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            try:
                with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
                    tables_found = [row[0] for row in db.execute("select name from sqlite_master where type='table'")]
                    for table in tables_found:
                        records += int(db.execute(f"select count(*) from \"{table.replace(chr(34), chr(34) * 2)}\"").fetchone()[0])
                        text_templates.update([f"sqlite-table:{table}"])
            except sqlite3.Error:
                pass
    duplicate_files = sum(count - 1 for count in hashes.values() if count > 1)
    duplicate_ratio = duplicate_files / len(files) if files else 0.0
    repeated_templates = sum(count for value, count in text_templates.items() if value and count > 1)
    template_ratio = repeated_templates / records if records else 0.0
    numeric_names = [int(match.group(1)) for name in names if (match := ID_PATTERN.search(name))]
    sequential_name_ratio = 0.0
    if len(numeric_names) >= 4:
        unique = sorted(set(numeric_names))
        adjacent = sum(1 for left, right in zip(unique, unique[1:]) if right == left + 1)
        sequential_name_ratio = adjacent / max(1, len(unique) - 1)
    return {
        "file_count": len(files),
        "record_count": records,
        "total_bytes": sum(sizes),
        "size_min": min(sizes) if sizes else 0,
        "size_max": max(sizes) if sizes else 0,
        "size_unique": len(set(sizes)),
        "duplicate_file_count": duplicate_files,
        "duplicate_file_ratio": round(duplicate_ratio, 6),
        "repeated_template_ratio": round(template_ratio, 6),
        "sequential_name_ratio": round(sequential_name_ratio, 6),
        "unique_hash_count": len(hashes),
        "tables": sorted(tables),
        "top_templates": text_templates.most_common(10),
    }, tables


# 英文机器口径的来源说明模板：seed=/generator=/distribution=/real_data= 这类键值对，
# 连续出现 3 条以上即视为流水线残留（自然的来源说明不会写成配置项清单）。
ENGLISH_PIPELINE_SOURCE = re.compile(
    r"(?im)^\s*(?:seed|generator|distribution|real_data|duplicate[ _]?policy)\s*[=:：]",
    re.MULTILINE)


def source_profile(root: Path):
    source = root / "DATA_SOURCE.txt"
    result = {"exists": source.is_file()}
    if source.is_file():
        text = source.read_text(encoding="utf-8", errors="replace")
        result["has_seed"] = bool(re.search(
            r"\bseed\s*[=:：]\s*\d+|(?:随机)?种子\s*[=:：]?\s*\d+", text, re.IGNORECASE))
        result["has_generator"] = bool(re.search(
            r"generator\s*=|生成脚本|生成器|generate_data|simulate|gen_[a-z_]+", text, re.IGNORECASE))
        result["has_distribution"] = bool(re.search(
            r"(?:distribution|family|count|frequency|ratio|percent|length)",
            text, re.IGNORECASE) or re.search(r"分布|占比|权重|比例|长尾|头部", text))
        result["declares_duplicates"] = bool(re.search(r"duplicate|重复", text, re.IGNORECASE))
        result["declares_real"] = bool(re.search(r"real_data\s*=\s*true|真实(?:用户|交易|业务)数据", text, re.IGNORECASE))
        result["english_pipeline_template"] = len(ENGLISH_PIPELINE_SOURCE.findall(text)) >= 3
        result["declared_lines"] = len(text.splitlines())
        result["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        result["text"] = text
    return result


def peer_source_similarity(sources: dict[str, dict]):
    """跨题比较 DATA_SOURCE.txt，识别同款来源说明模板。"""
    from difflib import SequenceMatcher

    shared = []
    names = sorted(name for name, item in sources.items() if item.get("exists"))
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            left_text = sources[left].get("text", "")
            right_text = sources[right].get("text", "")
            ratio = SequenceMatcher(None, left_text, right_text).ratio()
            if ratio >= 0.6:
                shared.append(f"{left} 与 {right} 的 DATA_SOURCE.txt 相似度 {ratio:.2f}")
    return shared


def main() -> int:
    parser = argparse.ArgumentParser(description="统计生成数据并检查合成模板风险")
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--peer", type=Path, nargs="*", default=[],
                        help="同批其它数据目录，用于横向比较 DATA_SOURCE.txt 是否同款模板")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        print(f"ERROR: 数据目录不存在: {root}")
        return 2
    profile, tables = file_profile(root)
    profile["source"] = source_profile(root)
    risks = []
    notices = []
    if profile["file_count"] >= 8 and profile["duplicate_file_ratio"] >= 0.20 and not profile["source"].get("declares_duplicates"):
        risks.append("duplicate_file_ratio >= 0.20")
    if profile["record_count"] >= 100 and profile["repeated_template_ratio"] >= 0.80:
        risks.append("repeated_template_ratio >= 0.80")
    if profile["file_count"] >= 8 and profile["size_unique"] / profile["file_count"] <= 0.20:
        risks.append("文件尺寸过度同质化")
    if profile["file_count"] >= 8 and profile["sequential_name_ratio"] >= 0.90:
        risks.append("文件名数字高度连续")

    table_risk_messages, table_notices, column_profiles = table_risks(tables)
    risks.extend(table_risk_messages)
    notices.extend(table_notices)
    profile["column_profiles"] = column_profiles

    source = profile["source"]
    if profile["file_count"] >= 1 and not source["exists"]:
        risks.append("存在数据文件但缺少 DATA_SOURCE.txt")
    if source.get("exists") and not (source.get("has_seed") and source.get("has_generator") and source.get("has_distribution")):
        risks.append("DATA_SOURCE.txt 缺少 seed、generator 或分布说明")
    if source.get("declares_real"):
        risks.append("DATA_SOURCE.txt 声称真实数据；生成数据不得描述成真实采集")
    if source.get("english_pipeline_template"):
        notices.append("DATA_SOURCE.txt 使用英文流水线模板（seed=/generator=/real_data=），建议改为业务方口吻的来源说明")

    sources = {root.name: source}
    for peer in args.peer:
        peer_root = peer.expanduser().resolve()
        if peer_root.is_dir():
            sources[peer_root.name] = source_profile(peer_root)
    peer_similarity = peer_source_similarity(sources)
    if peer_similarity:
        risks.append("跨题 DATA_SOURCE.txt 同款模板：" + "；".join(peer_similarity))

    profile.pop("source", None)
    profile["source"] = {key: value for key, value in source.items() if key != "text"}
    profile["peer_source_similarity"] = peer_similarity
    profile["risks"] = risks
    profile["notices"] = notices

    if args.output:
        args.output.expanduser().resolve().write_text(
            json.dumps(profile, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(profile, ensure_ascii=False, indent=2, sort_keys=True))
    for notice in notices:
        print("DATASET_PROFILE_NOTICE: " + notice)
    if risks:
        print("DATASET_PROFILE_RISKS: " + "; ".join(risks))
        return 1 if args.strict else 0
    print("DATASET_PROFILE_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
