#!/usr/bin/env python3
"""Profile generated task data and detect synthetic-template risks."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path


TEXT_SUFFIXES = {".txt", ".log", ".json", ".jsonl", ".csv", ".tsv", ".md"}
ID_PATTERN = re.compile(r"(?:^|[-_])(\d{2,})(?:$|[-_.])")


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


def file_profile(root: Path):
    files = [path for path in sorted(root.rglob("*")) if path.is_file() and path.suffix != ".pyc"]
    hashes = Counter()
    sizes = []
    names = []
    text_templates = Counter()
    records = 0
    for path in files:
        raw = path.read_bytes()
        hashes[digest(path)] += 1
        sizes.append(len(raw))
        names.append(path.name)
        if path.suffix.lower() in TEXT_SUFFIXES:
            text = raw.decode("utf-8", errors="replace")
            if path.suffix.lower() == ".json":
                try:
                    value = json.loads(text)
                    rows = value if isinstance(value, list) else [value]
                    records += len(rows)
                    text_templates.update(json.dumps(normalized_record(row), sort_keys=True, ensure_ascii=False) for row in rows)
                except json.JSONDecodeError:
                    lines = [line for line in text.splitlines() if line.strip()]
                    records += len(lines)
                    text_templates.update(normalized_line(line) for line in lines)
            else:
                lines = [line for line in text.splitlines() if line.strip()]
                records += len(lines)
                text_templates.update(normalized_line(line) for line in lines)
        elif path.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            try:
                with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
                    tables = [row[0] for row in db.execute("select name from sqlite_master where type='table'")]
                    for table in tables:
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
        "top_templates": text_templates.most_common(10),
    }


def source_profile(root: Path):
    source = root / "DATA_SOURCE.txt"
    result = {"exists": source.is_file()}
    if source.is_file():
        text = source.read_text(encoding="utf-8", errors="replace")
        result["has_seed"] = bool(re.search(r"\bseed\s*=\s*\d+", text, re.IGNORECASE))
        result["has_generator"] = bool(re.search(r"generator\s*=", text, re.IGNORECASE))
        result["has_distribution"] = bool(re.search(r"(?:distribution|family|count|frequency|ratio|percent|length)", text, re.IGNORECASE))
        result["declares_duplicates"] = bool(re.search(r"duplicate|重复", text, re.IGNORECASE))
        result["declared_lines"] = len(text.splitlines())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="统计生成数据并检查合成模板风险")
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        print(f"ERROR: 数据目录不存在: {root}")
        return 2
    profile = file_profile(root)
    profile["source"] = source_profile(root)
    risks = []
    if profile["file_count"] >= 8 and profile["duplicate_file_ratio"] >= 0.20 and not profile["source"].get("declares_duplicates"):
        risks.append("duplicate_file_ratio >= 0.20")
    if profile["record_count"] >= 100 and profile["repeated_template_ratio"] >= 0.80:
        risks.append("repeated_template_ratio >= 0.80")
    if profile["file_count"] >= 8 and profile["size_unique"] / profile["file_count"] <= 0.20:
        risks.append("文件尺寸过度同质化")
    if profile["file_count"] >= 8 and profile["sequential_name_ratio"] >= 0.90:
        risks.append("文件名数字高度连续")
    source = profile["source"]
    if profile["file_count"] >= 1 and not source["exists"]:
        risks.append("存在数据文件但缺少 DATA_SOURCE.txt")
    if source.get("exists") and not (source.get("has_seed") and source.get("has_generator") and source.get("has_distribution")):
        risks.append("DATA_SOURCE.txt 缺少 seed、generator 或分布说明")
    profile["risks"] = risks
    if args.output:
        args.output.expanduser().resolve().write_text(json.dumps(profile, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(profile, ensure_ascii=False, indent=2, sort_keys=True))
    if risks:
        print("DATASET_PROFILE_RISKS: " + "; ".join(risks))
        return 1 if args.strict else 0
    print("DATASET_PROFILE_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
