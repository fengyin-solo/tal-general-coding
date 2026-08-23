#!/usr/bin/env python3
"""Stage-aware quality gate for General Coding task directories.

The gate is intentionally conservative: a task may be inspected in an
intermediate stage, but only the final stage can produce a submission manifest.
It never mutates the task directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
STAGES = ("design", "contract", "evidence", "final")
FORBIDDEN_TEST_PATTERNS = (
    (re.compile(r"sitecustomize", re.IGNORECASE), "不得使用 sitecustomize 注入测试故障"),
    (re.compile(r"PYTHONPATH\s*=|os\.environ\[['\"]PYTHONPATH", re.IGNORECASE), "不得通过 PYTHONPATH 注入测试故障"),
    (re.compile(r"os\.(?:replace|rename|unlink)\s*=|shutil\.(?:move|rmtree)\s*=", re.IGNORECASE), "不得 monkey patch 文件系统调用"),
    (re.compile(r"sys\.modules\[|builtins\.[A-Za-z_]\w*\s*=", re.IGNORECASE), "不得替换模块或内建函数作为故障注入"),
)
REQUIRED_FILES = (
    "task.toml", "instruction.md", "environment/Dockerfile",
    "solution/solve.sh", "tests/test.sh", "tests/test_outputs.py",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def task_files(task: Path):
    ignored = {".DS_Store", "__pycache__"}
    for path in sorted(task.rglob("*")):
        if not path.is_file() or any(part in ignored for part in path.relative_to(task).parts):
            continue
        if path.suffix == ".pyc":
            continue
        yield path


def issue(issues: list[str], message: str):
    issues.append("ERROR: " + message)


def scan_required_files(task: Path, issues: list[str]):
    for relative in REQUIRED_FILES:
        if not (task / relative).is_file():
            issue(issues, f"缺少必需文件: {relative}")


def scan_forbidden_artifacts(task: Path, issues: list[str]):
    for path in task.rglob("*"):
        relative = path.relative_to(task)
        if path.name == ".DS_Store" or path.suffix == ".pyc":
            issue(issues, f"提交目录含系统或字节码文件: {relative}")
        if path.is_dir() and path.name in {"__pycache__", ".kunlunxiaozhi", ".idea", ".vscode", "review"}:
            issue(issues, f"提交目录含禁止目录: {relative}")


def scan_test_injection(task: Path, issues: list[str]):
    for path in (task / "tests").rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".sh"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern, message in FORBIDDEN_TEST_PATTERNS:
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                issue(issues, f"{path.relative_to(task)}:{line}: {message}")


def scan_test_shell(task: Path, issues: list[str]):
    path = task / "tests/test.sh"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"^set -euo pipefail\s*$", text, re.MULTILINE):
        issue(issues, "tests/test.sh 必须包含独立一行 set -euo pipefail")
    reward = text.find("reward.txt")
    chmod = text.find("chmod 0444")
    if reward < 0 or chmod < 0 or chmod < reward:
        issue(issues, "tests/test.sh 必须在写入 reward.txt 后立即 chmod 0444")
    if "trap" in text and "write_reward 0.0" not in text and "reward" in text:
        issue(issues, "tests/test.sh 有 reward 写入但没有明确失败兜底")


def run_checker(task: Path, stage: str, args, issues: list[str]):
    command = [sys.executable, "-B", str(SCRIPT_DIR / "check_submission.py"), str(task)]
    if stage in {"design", "contract"}:
        command.append("--skip-behavior-coverage")
    else:
        if not all((args.coverage_matrix, args.oracle_stdout, args.mutation_evidence)):
            issue(issues, "evidence/final 阶段必须同时提供 coverage matrix、Oracle stdout 和 mutation evidence")
            return
        command.extend([
            "--coverage-matrix", str(args.coverage_matrix),
            "--oracle-stdout", str(args.oracle_stdout),
            "--mutation-evidence", str(args.mutation_evidence),
        ])
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout.rstrip())
        if stage == "final":
            for line in result.stdout.splitlines():
                if line.startswith("⚠️"):
                    issue(issues, f"最终门禁不允许 warning: {line[1:].strip()}")
    if result.returncode != 0:
        issue(issues, f"check_submission.py 未通过（stage={stage}, exit={result.returncode}）")


def run_contract_audit(task: Path, stage: str, args, issues: list[str]):
    if stage not in {"contract", "evidence", "final"}:
        return
    if not args.coverage_matrix or not Path(args.coverage_matrix).is_file():
        issue(issues, "contract/evidence/final 阶段必须提供 coverage matrix 并完成双向契约审计")
        return
    command = [
        sys.executable, "-B", str(SCRIPT_DIR / "contract_audit.py"), str(task),
        "--matrix", str(args.coverage_matrix), "--strict",
    ]
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.returncode != 0:
        issue(issues, f"contract_audit.py 未通过（stage={stage}, exit={result.returncode}）")


def run_dataset_profile(task: Path, stage: str, args, issues: list[str]):
    if stage not in {"evidence", "final"}:
        return
    generators = list((task / "environment").glob("generate*.py")) if (task / "environment").is_dir() else []
    if generators and not args.dataset_root:
        issue(issues, "题目包含生成器，evidence/final 阶段必须提供 --dataset-root 进行实际数据画像")
        return
    if not args.dataset_root:
        return
    root = Path(args.dataset_root).expanduser().resolve()
    if not root.is_dir():
        issue(issues, f"dataset-root 不存在: {root}")
        return
    output = args.dataset_profile or root.parent / (root.name + "-dataset-profile.json")
    command = [sys.executable, "-B", str(SCRIPT_DIR / "dataset_profile.py"), str(root), "--strict", "--output", str(output)]
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.returncode != 0:
        issue(issues, f"dataset_profile.py 未通过（stage={stage}, exit={result.returncode}）")


def load_json(path: Path, label: str, issues: list[str]):
    if not path:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        issue(issues, f"{label} 无法读取: {exc}")
        return None


def declared_project_id(task: Path) -> str | None:
    """Read only an explicit metadata project_id; never infer it from paths."""
    path = task / "task.toml"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    section = re.search(r"(?ms)^\[metadata\]\s*(.*?)(?=^\[|\Z)", text)
    if not section:
        return None
    match = re.search(r"(?m)^project_id\s*=\s*[\"']([^\"']+)[\"']\s*$", section.group(1))
    return match.group(1).strip() if match else None


def validate_project_id(task: Path, stage: str, supplied: str | None, issues: list[str]):
    declared = declared_project_id(task)
    if supplied is not None and not supplied.strip():
        issue(issues, "--project-id 不能是空字符串")
        supplied = None
    if stage == "final" and supplied is None:
        print("DRAFT_ONLY: final 阶段必须等待用户提供正式项目编号（--project-id）")
        issue(issues, "final 阶段缺少用户显式提供的 --project-id；不会把目录名或日期当作编号")
    if supplied and declared and supplied.strip() != declared:
        issue(issues, f"--project-id 与 task.toml [metadata].project_id 不一致: {supplied!r} != {declared!r}")
    if supplied and supplied.lower().startswith(("draft_", "draft-", "placeholder")):
        issue(issues, "--project-id 不能使用草稿或占位名称")
    return supplied.strip() if supplied else declared


def scan_evidence_paths(args, issues: list[str]):
    for label, value in (("coverage matrix", args.coverage_matrix), ("Oracle stdout", args.oracle_stdout), ("mutation evidence", args.mutation_evidence)):
        if not value or not Path(value).is_file():
            issue(issues, f"缺少 {label}: {value or '<未提供>'}")
    if args.coverage_matrix:
        matrix = load_json(Path(args.coverage_matrix), "coverage matrix", issues)
        if isinstance(matrix, dict) and matrix.get("version") != 2:
            issue(issues, "coverage matrix version 必须为 2")
        if isinstance(matrix, dict) and not matrix.get("reviewed_atomicity"):
            issue(issues, "coverage matrix 必须记录 reviewed_atomicity=true")
        if isinstance(matrix, dict) and not matrix.get("reviewed_category_mapping"):
            issue(issues, "coverage matrix 必须记录 reviewed_category_mapping=true")


def write_manifest(task: Path, args, issues: list[str], project_id: str | None):
    if not args.manifest:
        issue(issues, "final 阶段必须指定 --manifest，不能只在终端报告通过")
        return
    manifest_path = Path(args.manifest).expanduser().resolve()
    if manifest_path.is_relative_to(task):
        issue(issues, "manifest 必须放在题目目录外")
        return
    files = {str(path.relative_to(task)): sha256(path) for path in task_files(task)}
    data = {
        "schema_version": 1,
        "task_path": str(task),
        "project_id": project_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        "coverage_matrix": str(Path(args.coverage_matrix).resolve()) if args.coverage_matrix else None,
        "oracle_stdout": str(Path(args.oracle_stdout).resolve()) if args.oracle_stdout else None,
        "mutation_evidence": str(Path(args.mutation_evidence).resolve()) if args.mutation_evidence else None,
        "evidence_sha256": {
            label: sha256(Path(value))
            for label, value in (
                ("coverage_matrix", args.coverage_matrix),
                ("oracle_stdout", args.oracle_stdout),
                ("mutation_evidence", args.mutation_evidence),
            )
            if value and Path(value).is_file()
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"MANIFEST: {manifest_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="General Coding 分阶段质量门禁")
    parser.add_argument("task_dir", type=Path)
    parser.add_argument("--stage", choices=STAGES, required=True)
    parser.add_argument("--coverage-matrix", type=Path)
    parser.add_argument("--oracle-stdout", type=Path)
    parser.add_argument("--mutation-evidence", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--dataset-root", type=Path, help="生成器实际产出的隔离数据目录")
    parser.add_argument("--dataset-profile", type=Path, help="数据画像 JSON 输出路径")
    parser.add_argument("--project-id", help="用户认领后明确提供的正式项目编号；不会从目录名推断")
    args = parser.parse_args()
    task = args.task_dir.expanduser().resolve()
    if not task.is_dir():
        print(f"ERROR: 题目目录不存在: {task}")
        return 2

    issues: list[str] = []
    project_id = validate_project_id(task, args.stage, args.project_id, issues)
    scan_required_files(task, issues)
    scan_forbidden_artifacts(task, issues)
    scan_test_injection(task, issues)
    scan_test_shell(task, issues)
    if args.stage in {"contract", "evidence", "final"}:
        if not (task / "instruction.md").is_file():
            issue(issues, "contract 阶段需要最终 instruction.md")
    if args.stage in {"evidence", "final"}:
        scan_evidence_paths(args, issues)
    run_contract_audit(task, args.stage, args, issues)
    run_dataset_profile(task, args.stage, args, issues)
    run_checker(task, args.stage, args, issues)
    if args.stage == "final" and not issues:
        write_manifest(task, args, issues, project_id)

    if issues:
        for item in issues:
            print(item)
        print(f"QUALITY_GATE_FAILED: {len(issues)}")
        return 1
    print(f"QUALITY_GATE_PASSED: stage={args.stage}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
