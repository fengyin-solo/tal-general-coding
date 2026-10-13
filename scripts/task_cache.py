#!/usr/bin/env python3
"""Maintain a persistent concept cache for Talents General Coding tasks."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path


SCHEMA_VERSION = 1
DEFAULT_CACHE = Path.home() / ".codex/state/tal-general-coding/task-cache.json"
PROFILE_FIELDS = (
    "scenario", "objective", "environment", "data_shapes",
    "failure_modes", "operations", "outputs", "constraints",
)
FIELD_WEIGHTS = {
    "scenario": 0.18, "objective": 0.18, "environment": 0.05,
    "data_shapes": 0.10, "failure_modes": 0.19, "operations": 0.14,
    "outputs": 0.09, "constraints": 0.07,
}
REQUIRED_PROFILE_FIELDS = ("scenario", "objective", "failure_modes", "operations")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def flatten(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return " ".join(flatten(item) for item in value)
    if isinstance(value, dict):
        return " ".join(f"{key} {flatten(item)}" for key, item in sorted(value.items()))
    return str(value)


def normalize(text: str) -> str:
    text = text.casefold()
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"^>\s*题目类型：.*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"[/\\][\w./\\-]+", " <path> ", text)
    text = re.sub(r"\b\d+(?:\.\d+)*\b", " <num> ", text)
    return re.sub(r"\s+", " ", text).strip()


def grams(text: str, size: int = 3) -> set[str]:
    compact = re.sub(r"[^\w\u3400-\u9fff]+", "", normalize(text), flags=re.UNICODE)
    if not compact:
        return set()
    if len(compact) <= size:
        return {compact}
    return {compact[index:index + size] for index in range(len(compact) - size + 1)}


def tokens(text: str) -> set[str]:
    normalized = normalize(text)
    latin = re.findall(r"[a-z][a-z0-9_+.-]{2,}", normalized)
    chinese = re.findall(r"[\u3400-\u9fff]{2,}", normalized)
    chinese_bigrams = {
        value[index:index + 2]
        for value in chinese
        for index in range(len(value) - 1)
    }
    return set(latin) | chinese_bigrams


def set_scores(left: set[str], right: set[str]) -> tuple[float, float]:
    if not left or not right:
        return 0.0, 0.0
    overlap = len(left & right)
    return overlap / len(left | right), overlap / min(len(left), len(right))


def text_similarity(left: str, right: str) -> float:
    left = normalize(left)
    right = normalize(right)
    if not left or not right:
        return 0.0
    gram_jaccard, gram_containment = set_scores(grams(left), grams(right))
    token_jaccard, token_containment = set_scores(tokens(left), tokens(right))
    sequence = SequenceMatcher(None, left[:4000], right[:4000]).ratio()
    return max(
        gram_jaccard,
        0.65 * gram_containment + 0.35 * gram_jaccard,
        0.60 * token_containment + 0.40 * token_jaccard,
        sequence if max(len(left), len(right)) <= 800 else 0.0,
    )


def canonical_profile(raw: dict, source: str) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("profile 顶层必须是 JSON object")
    profile = {field: flatten(raw.get(field, "")).strip() for field in PROFILE_FIELDS}
    profile["name"] = flatten(raw.get("name", "")).strip()
    profile["category"] = flatten(raw.get("category", "")).strip()
    profile["source"] = source
    return profile


def validate_candidate_profile(profile: dict) -> None:
    missing = [field for field in REQUIRED_PROFILE_FIELDS if not profile.get(field)]
    if missing:
        raise ValueError("候选概念缺少必填字段: " + ", ".join(missing))


def combined_profile_text(profile: dict) -> str:
    return " ".join(profile.get(field, "") for field in PROFILE_FIELDS if profile.get(field))


def compare_profiles(candidate: dict, existing: dict) -> tuple[float, list[tuple[str, float]]]:
    details = []
    weighted = 0.0
    weight_sum = 0.0
    for field in PROFILE_FIELDS:
        left = candidate.get(field, "")
        right = existing.get(field, "")
        if not left or not right:
            continue
        score = text_similarity(left, right)
        weight = FIELD_WEIGHTS[field]
        weighted += score * weight
        weight_sum += weight
        details.append((field, score))
    structured = weighted / weight_sum if weight_sum else 0.0
    overall = text_similarity(combined_profile_text(candidate), combined_profile_text(existing))
    score = max(structured, overall * 0.92)
    if candidate.get("category") and candidate["category"] == existing.get("category"):
        score = min(1.0, score + 0.025)
    return score, sorted(details, key=lambda item: item[1], reverse=True)


def empty_cache() -> dict:
    return {"schema_version": SCHEMA_VERSION, "updated_at": now_iso(), "entries": []}


def read_cache(path: Path) -> dict:
    if not path.exists():
        return empty_cache()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"缓存无法读取: {path}: {exc}") from exc
    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("entries"), list):
        raise ValueError(f"不支持的缓存格式: {path}")
    return data


def write_cache(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = now_iso()
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class CacheLock:
    def __init__(self, cache_path: Path):
        self.path = cache_path.with_suffix(cache_path.suffix + ".lock")
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+", encoding="utf-8")
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, traceback):
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()


def read_task_profile(task_dir: Path) -> tuple[dict, str]:
    instruction = task_dir / "instruction.md"
    if not instruction.is_file():
        raise ValueError(f"题目缺少 instruction.md: {task_dir}")
    parts = [instruction.read_text(encoding="utf-8")]
    notes = task_dir / "submission_notes.md"
    if notes.is_file():
        parts.append(notes.read_text(encoding="utf-8"))
    task_toml = task_dir / "task.toml"
    category = ""
    if task_toml.is_file():
        toml_text = task_toml.read_text(encoding="utf-8")
        match = re.search(r'^category\s*=\s*["\']([^"\']+)', toml_text, re.MULTILINE)
        category = match.group(1) if match else ""
        parts.append(toml_text)
    document_text = "\n".join(parts)
    profile = canonical_profile(
        {"name": task_dir.name, "category": category, "objective": document_text},
        "task-extraction",
    )
    digest = hashlib.sha256(document_text.encode("utf-8")).hexdigest()
    return profile, digest


def load_profile(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    profile = canonical_profile(raw, "concept-profile")
    validate_candidate_profile(profile)
    return profile


def entry_id(task_path: str) -> str:
    return hashlib.sha256(task_path.encode("utf-8")).hexdigest()[:20]


def make_entry(task_dir: Path, profile: dict, content_sha256: str, status: str, project_id: str | None = None) -> dict:
    resolved = str(task_dir.expanduser().resolve())
    entry = {
        "id": entry_id(resolved), "task_path": resolved, "task_name": task_dir.name,
        "status": status, "content_sha256": content_sha256, "profile": profile,
        "registered_at": now_iso(),
    }
    if project_id:
        entry["project_id"] = project_id.strip()
    return entry


def upsert(cache: dict, entry: dict) -> bool:
    for index, existing in enumerate(cache["entries"]):
        if existing.get("task_path") == entry["task_path"]:
            entry["registered_at"] = existing.get("registered_at", entry["registered_at"])
            changed = existing != entry
            cache["entries"][index] = entry
            return changed
    cache["entries"].append(entry)
    return True


def merge_synced_entry(cache: dict, entry: dict) -> bool:
    """Refresh task content without downgrading a curated concept profile."""
    for existing in cache["entries"]:
        if existing.get("task_path") != entry["task_path"]:
            continue
        if existing.get("profile", {}).get("source") == "concept-profile":
            refreshed = dict(existing)
            refreshed["content_sha256"] = entry["content_sha256"]
            refreshed["task_name"] = entry["task_name"]
            return upsert(cache, refreshed)
        return upsert(cache, entry)
    return upsert(cache, entry)


def discover_tasks(root: Path):
    for instruction in sorted(root.rglob("instruction.md")):
        if any(part.startswith(".") for part in instruction.relative_to(root).parts):
            continue
        yield instruction.parent


def ranked_matches(profile: dict, entries: list[dict], exclude_path: str | None = None):
    matches = []
    for entry in entries:
        if exclude_path and entry.get("task_path") == exclude_path:
            continue
        score, details = compare_profiles(profile, entry.get("profile", {}))
        matches.append((score, details, entry))
    return sorted(matches, key=lambda item: item[0], reverse=True)


def print_matches(matches, top: int, review_threshold: float, block_threshold: float) -> int:
    shown = matches[:top]
    for score, details, entry in shown:
        strongest = ", ".join(f"{field}={value:.2f}" for field, value in details[:3]) or "全文回退比较"
        print(f"{score:.3f}\t{entry.get('task_name')}\t{entry.get('task_path')}\t{strongest}")
    highest = shown[0][0] if shown else 0.0
    if highest >= block_threshold:
        print(f"BLOCK: 最高相似度 {highest:.3f} >= {block_threshold:.3f}；必须换题或由用户明确接受后记录理由。")
        return 11
    if highest >= review_threshold:
        print(f"REVIEW: 最高相似度 {highest:.3f} >= {review_threshold:.3f}；需人工比较业务目标、故障机制和解题路径。")
        return 10
    print(f"PASS: 最高相似度 {highest:.3f} < {review_threshold:.3f}。自动检查未发现高相似候选，仍需人工复核。")
    return 0


def command_sync(args) -> int:
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"题库根目录不存在: {root}")
    with CacheLock(args.cache):
        cache = read_cache(args.cache)
        scanned = changed = 0
        for task_dir in discover_tasks(root):
            profile, digest = read_task_profile(task_dir)
            entry = make_entry(task_dir, profile, digest, args.status)
            changed += int(merge_synced_entry(cache, entry))
            scanned += 1
        write_cache(args.cache, cache)
    print(f"SYNCED: 扫描 {scanned} 道题，新增或更新 {changed} 条，缓存共 {len(cache['entries'])} 条。")
    print(args.cache)
    return 0


def command_check(args) -> int:
    profiles = [(path, load_profile(path)) for path in args.profile]
    cache = read_cache(args.cache)
    outcome = 0
    for index, (path, profile) in enumerate(profiles):
        candidate_entries = []
        for other_index, (other_path, other_profile) in enumerate(profiles):
            if index == other_index:
                continue
            candidate_entries.append({
                "task_name": other_profile.get("name") or other_path.stem,
                "task_path": f"<candidate:{other_path}>",
                "profile": other_profile,
            })
        print(f"CANDIDATE: {profile.get('name') or path.stem} ({path})")
        result = print_matches(
            ranked_matches(profile, cache["entries"] + candidate_entries),
            args.top, args.review_threshold, args.block_threshold,
        )
        outcome = max(outcome, result)
    return outcome


def command_register(args) -> int:
    task_dir = args.task_dir.expanduser().resolve()
    project_id = args.project_id.strip() if args.project_id else None
    if args.status == "submitted" and not project_id:
        raise ValueError("status=submitted 必须提供用户明确给出的 --project-id；草稿不得登记为正式提交")
    if project_id and project_id.lower().startswith(("draft_", "draft-", "placeholder")):
        raise ValueError("--project-id 不能使用草稿或占位名称")
    task_toml = task_dir / "task.toml"
    if project_id and task_toml.is_file():
        text = task_toml.read_text(encoding="utf-8", errors="replace")
        section = re.search(r"(?ms)^\[metadata\]\s*(.*?)(?=^\[|\Z)", text)
        declared = re.search(r"(?m)^project_id\s*=\s*[\"']([^\"']+)[\"']\s*$", section.group(1)) if section else None
        if declared and declared.group(1).strip() != project_id:
            raise ValueError("--project-id 与 task.toml [metadata].project_id 不一致")
    _, digest = read_task_profile(task_dir)
    profile = load_profile(args.profile)
    with CacheLock(args.cache):
        cache = read_cache(args.cache)
        matches = ranked_matches(profile, cache["entries"], str(task_dir))
        outcome = print_matches(matches, args.top, args.review_threshold, args.block_threshold)
        if outcome and not args.override_reason:
            print("NOT REGISTERED: 使用 --override-reason 记录用户明确接受相似性的原因，或先重设计。")
            return outcome
        entry = make_entry(task_dir, profile, digest, args.status, project_id)
        if args.override_reason:
            entry["similarity_override_reason"] = args.override_reason.strip()
        upsert(cache, entry)
        write_cache(args.cache, cache)
    print(f"REGISTERED: {task_dir.name} -> {args.cache}")
    return 0


def command_similar(args) -> int:
    """把一个已有题目目录与缓存中的历史题做相似度比较（不写入缓存）。"""
    task_dir = args.task_dir.expanduser().resolve()
    profile, _ = read_task_profile(task_dir)
    cache = read_cache(args.cache)
    print(f"SIMILAR: {task_dir.name}")
    return print_matches(
        ranked_matches(profile, cache["entries"], str(task_dir)),
        args.top, args.review_threshold, args.block_threshold,
    )


def command_list(args) -> int:
    cache = read_cache(args.cache)
    for entry in sorted(cache["entries"], key=lambda item: item.get("registered_at", ""), reverse=True):
        print(f"{entry.get('status', '')}\t{entry.get('task_name', '')}\t{entry.get('task_path', '')}")
    print(f"TOTAL: {len(cache['entries'])}")
    return 0


def add_threshold_args(parser):
    parser.add_argument("--review-threshold", type=float, default=0.35)
    parser.add_argument("--block-threshold", type=float, default=0.68)
    parser.add_argument("--top", type=int, default=5)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="General Coding 题目概念缓存与相似题检查")
    default = (os.environ.get("TAL_AGENTIC_CODING_CACHE")
               or os.environ.get("TAL_GENERAL_CODING_CACHE")
               or str(DEFAULT_CACHE))
    parser.add_argument("--cache", type=Path, default=Path(default))
    subparsers = parser.add_subparsers(dest="command", required=True)
    sync = subparsers.add_parser("sync", help="从已有题库增量同步历史题")
    sync.add_argument("--root", type=Path, required=True)
    sync.add_argument("--status", default="historical")
    sync.set_defaults(func=command_sync)
    check = subparsers.add_parser("check", help="检查候选概念 profile")
    check.add_argument("--profile", type=Path, nargs="+", required=True)
    add_threshold_args(check)
    check.set_defaults(func=command_check)
    register = subparsers.add_parser("register", help="将冻结题目和概念 profile 写入缓存")
    register.add_argument("--task-dir", type=Path, required=True)
    register.add_argument("--profile", type=Path, required=True)
    register.add_argument("--status", default="frozen")
    register.add_argument("--project-id", help="用户认领后提供的正式项目编号；status=submitted 时必填")
    register.add_argument("--override-reason", help="仅记录用户明确接受相似题的具体原因")
    add_threshold_args(register)
    register.set_defaults(func=command_register)
    similar = subparsers.add_parser("similar", help="把某个题目目录与缓存中的历史题做相似度比较")
    similar.add_argument("--task-dir", type=Path, required=True)
    add_threshold_args(similar)
    similar.set_defaults(func=command_similar)
    listing = subparsers.add_parser("list", help="列出缓存条目")
    listing.set_defaults(func=command_list)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if hasattr(args, "review_threshold"):
        if not 0 <= args.review_threshold < args.block_threshold <= 1:
            parser.error("阈值必须满足 0 <= review-threshold < block-threshold <= 1")
    try:
        return args.func(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
