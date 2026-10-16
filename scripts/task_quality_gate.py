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
import random
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
try:
    from task_workdir import legacy_siblings, resolve_work_dir
except ImportError as exc:  # pragma: no cover - 安装不完整时 fail-closed
    print(f"ERROR: 缺少 scripts/task_workdir.py（{exc}）；无法解析 work 目录，门禁不可用", file=sys.stderr)
    raise SystemExit(2)

STAGES = ("design", "contract", "evidence", "final")
# 旧布局旁挂文件只在 evidence/final 阶段检查
LEGACY_PLACEMENT_WARN_STAGES = ("evidence", "final")
FORBIDDEN_TEST_PATTERNS = (
    (re.compile(r"sitecustomize", re.IGNORECASE), "不得使用 sitecustomize 注入测试故障"),
    (re.compile(r"PYTHONPATH\s*=|os\.environ\[['\"]PYTHONPATH", re.IGNORECASE), "不得通过 PYTHONPATH 注入测试故障"),
    (re.compile(r"os\.(?:replace|rename|unlink)\s*=|shutil\.(?:move|rmtree)\s*=", re.IGNORECASE), "不得 monkey patch 文件系统调用"),
    (re.compile(r"sys\.modules\[[^\]]*\]\s*=|builtins\.[A-Za-z_]\w*\s*=", re.IGNORECASE), "不得替换模块或内建函数作为故障注入"),
)
REQUIRED_FILES = (
    "task.toml", "instruction.md", "environment/Dockerfile",
    "solution/solve.sh", "tests/test.sh",
)
RECOMMENDED_FILES = ("tests/test_outputs.py",)
# 本机已验证路径（见 references/local_environment.md）；可用 --harbor-root / --uv-bin 或环境变量覆盖。
HARBOR_ROOT_DEFAULT = Path("/Users/fengyin/Desktop/hl-harbor")
UV_BIN_DEFAULT = Path("/Users/fengyin/.local/bin/uv")
CHECKSUM_TIMEOUT_SEC = 300
RECHECK_TRIAL_TIMEOUT_SEC = 3600


def load_mutation_records(path: Path, issues: list[str]) -> list[dict]:
    if not path or not path.is_file():
        return []
    records = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        issue(issues, f"反证证据无法读取: {exc}")
        return []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("behavior_id"), str):
            records.append(value)
    return records


def apply_mutation_patch(work: Path, patch_text: str) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False, encoding="utf-8") as handle:
        handle.write(patch_text)
        patch_file = handle.name
    try:
        for strip in ("-p1", "-p0"):
            # --batch 必须加：否则 patch 在无法确定目标文件时会交互式提问并挂住
            dry = subprocess.run(
                ["patch", strip, "--batch", "--forward", "--dry-run", "--silent", "-i", patch_file],
                cwd=str(work), text=True, capture_output=True, timeout=60,
            )
            if dry.returncode == 0:
                subprocess.run(
                    ["patch", strip, "--batch", "--forward", "--silent", "-i", patch_file],
                    cwd=str(work), text=True, capture_output=True, timeout=60, check=True,
                )
                return True
        return False
    finally:
        Path(patch_file).unlink(missing_ok=True)


def recheck_mutations(task: Path, args, issues: list[str]):
    """对随机抽样的反证做真实重跑：应用变异后跑 Oracle，reward 必须不等于 1.0。

    反证证据里的 exit_code、mutation_sha256、输出文件都是出题人自述，门禁只能校验
    它们互相自洽。抽样重跑是唯一能证明「这条变异真的会让验收失败」的手段，也是让
    「编造反证」从稳赢变成赌博的关键。抽样用系统随机源，事前不可预测。
    """
    count = args.recheck_mutations
    if count <= 0:
        print("  ℹ️  已跳过反证抽样重跑（--recheck-mutations 0）；L3-L4 建议保留抽样")
        return
    if not args.mutation_evidence:
        return
    records = load_mutation_records(Path(args.mutation_evidence), issues)
    if not records:
        issue(issues, "反证抽样重跑失败：无法从 mutation evidence 读取任何记录")
        return

    root, uv = resolve_harbor_tooling(args, issues)
    if root is None or uv is None:
        return

    sample = random.SystemRandom().sample(records, min(count, len(records)))
    print(f"  ℹ️  反证抽样重跑 {len(sample)}/{len(records)} 项: {[r['behavior_id'] for r in sample]}")

    for record in sample:
        behavior_id = record["behavior_id"]
        patch_text = record.get("mutation_patch")
        if not isinstance(patch_text, str) or not patch_text.strip():
            issue(issues, f"{behavior_id}: 抽样重跑失败，缺少 mutation_patch")
            continue
        with tempfile.TemporaryDirectory() as tmpdir:
            work = Path(tmpdir) / "task"
            trials_dir = Path(tmpdir) / "trials"
            trial_name = f"recheck-{behavior_id.lower()}-{os.getpid()}"
            try:
                shutil.copytree(task, work)
            except OSError as exc:
                issue(issues, f"{behavior_id}: 抽样重跑无法复制题目: {exc}")
                continue
            if not apply_mutation_patch(work, patch_text):
                issue(issues, f"{behavior_id}: 抽样重跑无法应用 mutation_patch")
                continue
            try:
                run = subprocess.run(
                    [
                        str(uv), "run", "harbor", "trial", "start",
                        "-p", str(work), "-a", "oracle",
                        "--trial-name", trial_name,
                        "--trials-dir", str(trials_dir),
                    ],
                    cwd=str(root), text=True, capture_output=True,
                    timeout=RECHECK_TRIAL_TIMEOUT_SEC,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                issue(issues, f"{behavior_id}: 抽样重跑执行失败: {exc}")
                continue
            result_path = trials_dir / trial_name / "result.json"
            if not result_path.is_file():
                tail = (run.stderr or run.stdout).strip().splitlines()
                issue(
                    issues,
                    f"{behavior_id}: 抽样重跑未产出 result.json"
                    f"（{tail[-1] if tail else 'no output'}）",
                )
                continue
            data = json.loads(result_path.read_text(encoding="utf-8"))
            rewards = (data.get("verifier_result") or {}).get("rewards") or {}
            if not rewards:
                issue(issues, f"{behavior_id}: 抽样重跑 verifier 未产出 rewards")
                continue
            key = args.reward_key if args.reward_key in rewards else (
                "reward" if "reward" in rewards else next(iter(rewards))
            )
            value = rewards[key]
            if Decimal(str(value)) == Decimal("1.0"):
                issue(
                    issues,
                    f"{behavior_id}: 抽样重跑未能复现反证 —— 应用该变异后 Oracle 仍拿到 "
                    f"reward=1.0（key={key}）。该变异没有真实击穿任何验收断言，"
                    "反证记录不可信。",
                )
            else:
                print(f"  ✅ {behavior_id}: 抽样重跑复现成功（reward={value}）")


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
    for relative in RECOMMENDED_FILES:
        if not (task / relative).is_file():
            print(f"  ℹ️  建议补充 {relative}（非 pytest 型 verifier 可忽略）")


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
    """只做 check_submission.py 未覆盖的结构检查，避免同一条规则两处实现。

    fail-closed 的完整判定（顶层写 0、EXIT/信号兜底、外层 timeout）由
    check_submission.py 负责，这里只保留独立的结构性约束。
    """
    path = task / "tests/test.sh"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"^set -euo pipefail\s*$", text, re.MULTILINE):
        issue(issues, "tests/test.sh 必须包含独立一行 set -euo pipefail")

    # 按行定位真正的写入与 chmod，避免注释里先出现的路径把顺序判断带偏。
    write_line = None
    chmod_line = None
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if write_line is None and re.search(r">\s*[\"']?[^\s\"']*reward\.(?:txt|json)", stripped):
            write_line = number
        if chmod_line is None and re.search(r"\bchmod\s+0?444\b", stripped):
            chmod_line = number
    if write_line is None:
        issue(issues, "tests/test.sh 未发现写入 reward.txt / reward.json 的语句")
    elif chmod_line is None:
        issue(issues, "tests/test.sh 写入 reward 后必须 chmod 0444，防止后台进程篡改")
    elif chmod_line < write_line:
        issue(issues, "tests/test.sh 的 chmod 0444 出现在 reward 写入之前，无法防止篡改")


def run_checker(task: Path, stage: str, args, issues: list[str]):
    command = [sys.executable, "-B", str(SCRIPT_DIR / "check_submission.py"), str(task)]
    if args.legacy_tests:
        command.append("--legacy-tests")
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
        if args.nop_stdout:
            command.extend(["--nop-stdout", str(args.nop_stdout)])
        else:
            print("  ℹ️  未提供 --nop-stdout：跳过 FAIL_TO_PASS / PASS_TO_PASS 双向极性校验")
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


def find_dataset_generators(task: Path) -> list[Path]:
    """识别题目内会产出数据的生成脚本。

    不只看 generate*.py：命名习惯差异很大（gen_dirty / make_data / build_dataset /
    inject_dirty …），漏判会让数据确定性与模板化风险完全不被检查。
    """
    environment = task / "environment"
    if not environment.is_dir():
        return []
    name_pattern = re.compile(r"(?:gen|make|build|create|inject|seed|generate)", re.IGNORECASE)
    write_pattern = re.compile(
        r"to_excel|\.save\(|json\.dump|\.to_csv|\.write_text\(|open\([^)]*['\"][wa]",
    )
    found = []
    for path in sorted(environment.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".py", ".sh"}:
            continue
        if name_pattern.search(path.name):
            found.append(path)
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if write_pattern.search(text):
            found.append(path)
    return found


def run_dataset_profile(task: Path, stage: str, args, issues: list[str], work_dir: Path):
    if stage not in {"evidence", "final"}:
        return
    generators = find_dataset_generators(task)
    if generators and not args.dataset_root:
        names = ", ".join(str(path.relative_to(task)) for path in generators[:3])
        issue(issues, f"题目包含数据生成器（{names}），evidence/final 阶段必须提供 --dataset-root 进行实际数据画像")
        return
    if not args.dataset_root:
        return
    root = Path(args.dataset_root).expanduser().resolve()
    if not root.is_dir():
        issue(issues, f"dataset-root 不存在: {root}")
        return
    output = args.dataset_profile or work_dir / "gates" / f"{task.name}-dataset-profile.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-B", str(SCRIPT_DIR / "dataset_profile.py"), str(root), "--strict", "--output", str(output)]
    peers = [str(path.expanduser().resolve()) for path in (args.peer_dataset_root or [])]
    if peers:
        command += ["--peer", *peers]
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.returncode != 0:
        issue(issues, f"dataset_profile.py 未通过（stage={stage}, exit={result.returncode}）")


def run_authenticity_gate(task: Path, stage: str, args, issues: list[str], work_dir: Path):
    """evidence/final 阶段的真实性、AI 文风与同质化门禁。

    单题扫描负责流水线骨架短语、单模板生成器、内部术语；同时传入 --peer-task-dir
    才能做跨题近重复句与骨架共用检查。
    """
    if stage not in {"evidence", "final"}:
        return
    checker = SCRIPT_DIR / "check_authenticity.py"
    if not checker.is_file():
        issue(issues, "缺少 scripts/check_authenticity.py，真实性门禁无法执行")
        return
    targets = [str(task)]
    for peer in (args.peer_task_dir or []):
        peer_path = Path(peer).expanduser().resolve()
        if not peer_path.is_dir():
            issue(issues, f"--peer-task-dir 不存在: {peer_path}")
            continue
        targets.append(str(peer_path))
    json_out = work_dir / "gates" / f"{task.name}-authenticity.json"
    json_out.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-B", str(checker), *targets, "--json-out", str(json_out), "--strict-style"]
    result = subprocess.run(command, text=True, capture_output=True)
    for line in result.stdout.splitlines():
        if line.startswith(("ERROR:", "WARN:")):
            print("  " + line)
    if result.returncode != 0:
        issue(issues, f"真实性/AI 文风门禁未通过（exit={result.returncode}）；证据见 {json_out}")


def scan_work_placement(task: Path, stage: str, args, issues: list[str], work_dir: Path):
    """交付区 / 过程区分离检查：过程文件不得留在题目同级或题目目录内。

    evidence 阶段只提示，final 阶段阻断（--allow-legacy-placement 可降级），
    避免历史题在迁移前被硬拦。
    """
    if stage not in LEGACY_PLACEMENT_WARN_STAGES:
        return
    legacy = legacy_siblings(task)
    if legacy:
        moves = []
        for path in legacy:
            target_dir = "notes" if path.suffix == ".md" else "gates"
            moves.append('mv "%s" "%s"' % (path, work_dir / target_dir / path.name))
        message = ("过程文件仍留在题目同级（旧布局）：%s；应迁移到 %s。可执行：%s"
                   % ([path.name for path in legacy], work_dir, " ; ".join(moves)))
        if stage == "final" and not args.allow_legacy_placement:
            issue(issues, "final 阶段要求过程文件位于 work 目录：" + message)
        else:
            print("  ⚠️  " + message)
    inside = sorted(path.name for path in task.glob("*dataset-profile*.json"))
    if inside:
        print("  ⚠️  题目目录内仍有数据画像文件 %s；它参与 dirhash，移出会改变 checksum，"
              "请在跑证据之前移出（画像属过程区）" % inside)
    if (task / "ai_style_review.md").is_file():
        print("  ⚠️  ai_style_review.md 仍在题目目录内（兼容位置）；新题请放 work/<task>/notes/")
    foreign = sorted(path.name for path in task.parent.glob("*-authenticity.json")
                     if not path.name.startswith(task.name + "-"))
    if foreign:
        print("  ⚠️  题目同级还有其它任务的过程文件残留 %s；确认无用后归入 work/_orphaned/" % foreign)


def require_style_review(task: Path, stage: str, issues: list[str], work_dir: Path):
    """交付前必须有一份人工去 AI 味复核记录，不能只靠自动扫描放行。"""
    if stage != "final":
        return
    candidates = [
        work_dir / "notes" / "ai-style-review.md",
        work_dir / "notes" / f"{task.name}-ai-style-review.md",
        task.parent / f"{task.name}-ai-style-review.md",
        task / "ai_style_review.md",
    ]
    if not any(path.is_file() for path in candidates):
        issue(issues, "final 阶段缺少 ai-style-review.md（人工去 AI 味复核记录），"
                      f"应在 {candidates[0]} 给出逐段改写依据")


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
    for label, value in (
        ("coverage matrix", args.coverage_matrix),
        ("Oracle stdout", args.oracle_stdout),
        ("NOP stdout", args.nop_stdout),
        ("Oracle result", args.oracle_result),
        ("NOP result", args.nop_result),
        ("mutation evidence", args.mutation_evidence),
    ):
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


def read_harbor_result(path: Path, label: str, issues: list[str], reward_key: str | None = None):
    data = load_json(path, label, issues)
    if not isinstance(data, dict):
        if data is not None:
            issue(issues, f"{label} 顶层必须是 JSON 对象")
        return None
    try:
        rewards = data["verifier_result"]["rewards"]
        checksum = data["task_checksum"]
    except (KeyError, TypeError):
        issue(issues, f"{label} 缺少 verifier_result.rewards 或 task_checksum（verifier 可能未运行）")
        return None
    if not isinstance(rewards, dict) or not rewards:
        issue(issues, f"{label} verifier_result.rewards 必须是非空对象")
        return None

    # Harbor 的 rewards 是 dict[str, float|int]：reward.txt 解析为 {"reward": x}，
    # reward.json 则是任务自定义的带标签指标集合（如 {"accuracy": .9, "runtime_sec": 1.2}）。
    if reward_key:
        if reward_key not in rewards:
            issue(issues, f"{label} 未找到 --reward-key={reward_key!r}；实际键: {sorted(rewards)}")
            return None
        raw_reward = rewards[reward_key]
    elif "reward" in rewards:
        raw_reward = rewards["reward"]
    elif len(rewards) == 1:
        only_key = next(iter(rewards))
        print(f"  ℹ️  {label} 采用单键 rewards[{only_key!r}] 作为主指标（未指定 --reward-key）")
        raw_reward = rewards[only_key]
    else:
        issue(
            issues,
            f"{label} rewards 含多个键 {sorted(rewards)}，"
            "必须用 --reward-key 指定主指标，否则无法判定 Oracle=1.0 / NOP=0.0",
        )
        return None

    if isinstance(raw_reward, bool) or not isinstance(raw_reward, (int, float, str)):
        issue(issues, f"{label} reward 必须是有限数值")
        return None
    try:
        reward = Decimal(str(raw_reward))
    except InvalidOperation:
        issue(issues, f"{label} reward 不是有效数值: {raw_reward!r}")
        return None
    if not reward.is_finite():
        issue(issues, f"{label} reward 必须是有限数值: {raw_reward!r}")
        return None
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
        issue(issues, f"{label} task_checksum 必须是 64 位小写十六进制字符串")
        return None
    return reward, checksum


def declared_difficulty(task: Path) -> str | None:
    path = task / "task.toml"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    section = re.search(r"(?ms)^\[metadata\]\s*(.*?)(?=^\[|\Z)", text)
    if not section:
        return None
    match = re.search(r'(?m)^difficulty\s*=\s*["\']([^"\']+)["\']', section.group(1))
    return match.group(1).strip() if match else None


def validate_agent_calibration(task: Path, args, issues: list[str], local_checksum: str | None):
    """可选的难度校准证据（**不是门禁**）。

    历史：2026-10-10 起这里要求 L3-L4 必须附一次「真实 agent 未满分」的 trial。
    2026-10-15 用户明确决定去掉该门禁：题目难度由平台自带的 Agent evals 评定，本地不再用
    agent reward 阻断交付。现在 `--agent-result` 只在提供时打印 reward 与 checksum 自洽性，
    不向 issues 写入任何失败项（解析失败也只提示）。
    """
    if not args.agent_result:
        print("  ℹ️  难度校准：未提供真实 agent trial（--agent-result）；该项不是门禁，跳过")
        return
    agent_path = Path(args.agent_result)
    if not agent_path.is_file():
        print(f"  ℹ️  难度校准：agent 证据不存在（{agent_path}）；非门禁，忽略")
        return
    scratch: list[str] = []
    parsed = read_harbor_result(agent_path, "Agent 难度校准 result", scratch, args.reward_key)
    if parsed is None:
        print("  ℹ️  难度校准：agent 证据无法解析；非门禁，忽略（" + "; ".join(scratch)[:200] + "）")
        return
    reward, checksum = parsed
    difficulty = declared_difficulty(task)
    if local_checksum is not None and checksum != local_checksum:
        print(f"  ℹ️  难度校准：difficulty={difficulty}，agent reward={reward}，"
              f"但证据 checksum={checksum[:12]}… 与本地 dirhash={local_checksum[:12]}… 不一致（非门禁，仅记录）")
    else:
        print(f"  ℹ️  难度校准：difficulty={difficulty}，agent reward={reward}，checksum 与当前题目一致（非门禁，仅记录）")


def resolve_harbor_tooling(args, issues: list[str]):
    """定位 Harbor 根目录与 uv，用于按 Harbor 自身算法计算题目 checksum。"""
    root = Path(args.harbor_root).expanduser() if args.harbor_root else None
    if root is None:
        env_root = os.environ.get("TAL_HARBOR_ROOT")
        root = Path(env_root).expanduser() if env_root else HARBOR_ROOT_DEFAULT
    uv = Path(args.uv_bin).expanduser() if args.uv_bin else None
    if uv is None:
        env_uv = os.environ.get("TAL_UV_BIN")
        uv = Path(env_uv).expanduser() if env_uv else UV_BIN_DEFAULT
    if not root.is_dir():
        issue(issues, f"无法定位 Harbor 根目录: {root}（用 --harbor-root 或 TAL_HARBOR_ROOT 指定）")
        return None, None
    if not (uv.is_file() and os.access(uv, os.X_OK)):
        issue(issues, f"无法定位可执行的 uv: {uv}（用 --uv-bin 或 TAL_UV_BIN 指定）")
        return None, None
    return root, uv


def compute_local_task_checksum(task: Path, args, issues: list[str]):
    """用 Harbor 自身的 Task.checksum（dirhash sha256）计算当前题目目录的校验和。

    这是把「Oracle/NOP 证据」绑定到「当前交付内容」的唯一手段：
    只比较 Oracle 与 NOP 两次的 checksum 只能证明两次跑的是同一份题，
    无法发现跑完之后又改了题面、测试或环境。
    """
    root, uv = resolve_harbor_tooling(args, issues)
    if root is None or uv is None:
        return None
    code = (
        "import sys;"
        "from harbor.models.task.task import Task;"
        "print(Task(sys.argv[1]).checksum)"
    )
    try:
        result = subprocess.run(
            [str(uv), "run", "python", "-c", code, str(task)],
            cwd=str(root), text=True, capture_output=True, timeout=CHECKSUM_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        issue(issues, f"计算题目 checksum 失败: {exc}")
        return None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        issue(issues, f"计算题目 checksum 失败: {detail[-1] if detail else 'unknown error'}")
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    checksum = lines[-1] if lines else ""
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        issue(issues, f"题目 checksum 输出不合法: {checksum!r}")
        return None
    return checksum


def validate_harbor_results(task: Path, args, issues: list[str]) -> str | None:
    """校验 Oracle/NOP 证据，返回本地 checksum 供后续证据复用。"""
    if not args.oracle_result or not args.nop_result:
        return None
    oracle_path = Path(args.oracle_result)
    nop_path = Path(args.nop_result)
    if not oracle_path.is_file() or not nop_path.is_file():
        return None
    oracle = read_harbor_result(oracle_path, "Oracle result", issues, args.reward_key)
    nop = read_harbor_result(nop_path, "NOP result", issues, args.reward_key)
    if oracle is None or nop is None:
        return None
    oracle_reward, oracle_checksum = oracle
    nop_reward, nop_checksum = nop
    if oracle_reward != Decimal("1.0"):
        issue(issues, f"Oracle reward 必须严格等于 1.0，实际为 {oracle_reward}")
    if nop_reward != Decimal("0.0"):
        issue(issues, f"NOP reward 必须严格等于 0.0，实际为 {nop_reward}（任何正分都不能放行）")
    if oracle_checksum != nop_checksum:
        issue(issues, f"Oracle/NOP task_checksum 不一致: {oracle_checksum} != {nop_checksum}")
        return None

    # 关键：把证据绑定到当前目录内容。跑完 Oracle/NOP 后再改任何文件都会在这里暴露。
    local_checksum = compute_local_task_checksum(task, args, issues)
    if local_checksum is None:
        return None
    if local_checksum != oracle_checksum:
        issue(
            issues,
            "当前题目内容与 Oracle/NOP 证据不一致："
            f"本地 dirhash={local_checksum}，证据 task_checksum={oracle_checksum}。"
            "题目在验证之后被修改过，必须从 evidence 阶段重跑 Oracle 与 NOP。",
        )
    return local_checksum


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
        "oracle_result": str(Path(args.oracle_result).resolve()) if args.oracle_result else None,
        "nop_result": str(Path(args.nop_result).resolve()) if args.nop_result else None,
        "agent_result": str(Path(args.agent_result).resolve()) if args.agent_result else None,
        "mutation_evidence": str(Path(args.mutation_evidence).resolve()) if args.mutation_evidence else None,
        "evidence_sha256": {
            label: sha256(Path(value))
            for label, value in (
                ("coverage_matrix", args.coverage_matrix),
                ("oracle_stdout", args.oracle_stdout),
                ("oracle_result", args.oracle_result),
                ("nop_result", args.nop_result),
                ("agent_result", args.agent_result),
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
    parser.add_argument(
        "--nop-stdout",
        type=Path,
        help="Harbor NOP 的 verifier/test-stdout.txt；用于 FAIL_TO_PASS/PASS_TO_PASS 双向极性校验，"
             "evidence/final 阶段必填",
    )
    parser.add_argument("--oracle-result", type=Path, help="Harbor Oracle trial 的 result.json")
    parser.add_argument("--nop-result", type=Path, help="Harbor NOP trial 的 result.json")
    parser.add_argument(
        "--agent-result",
        type=Path,
        help="真实 agent（非 oracle/nop）trial 的 result.json；可选。提供时只记录 reward 并校验"
             "checksum 自洽性；2026-10-15 起不再是门禁（难度由平台 Agent evals 评定）",
    )
    parser.add_argument("--mutation-evidence", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--dataset-root", type=Path, help="生成器实际产出的隔离数据目录")
    parser.add_argument("--peer-dataset-root", type=Path, nargs="*", default=[],
                        help="同批其它题目的数据目录，用于横向比较 DATA_SOURCE.txt 是否同款模板")
    parser.add_argument("--peer-task-dir", type=Path, nargs="*", default=[],
                        help="同批其它题目目录，用于跨题近重复句与流水线骨架共用检查")
    parser.add_argument("--work-dir", type=Path,
                        help="过程区工作目录；默认按 tasks/ 或平铺布局推导（见 scripts/task_workdir.py）")
    parser.add_argument("--allow-legacy-placement", action="store_true",
                        help="过渡期：final 阶段不因过程文件仍在题目同级而失败（历史题迁移用）")
    parser.add_argument("--dataset-profile", type=Path, help="数据画像 JSON 输出路径")
    parser.add_argument("--project-id", help="用户认领后明确提供的正式项目编号；不会从目录名推断")
    parser.add_argument(
        "--reward-key",
        help="rewards 含多个键时指定主指标（默认取 'reward'；单键时自动采用该键）",
    )
    parser.add_argument("--harbor-root", help="Harbor 仓库根目录；默认读 TAL_HARBOR_ROOT 或本机已验证路径")
    parser.add_argument("--uv-bin", help="uv 可执行文件；默认读 TAL_UV_BIN 或本机已验证路径")
    parser.add_argument(
        "--recheck-mutations",
        type=int,
        default=3,
        help="evidence/final 阶段随机抽样重跑的反证条数（默认 3；0 表示跳过，会打印提示）。"
             "抽样重跑会真实应用变异并跑一次 Oracle trial，耗时较长",
    )
    parser.add_argument(
        "--legacy-tests",
        action="store_true",
        help="过渡期模式：测试代码质量检查降级为警告，仅用于历史题目；新题不要使用",
    )
    args = parser.parse_args()
    task = args.task_dir.expanduser().resolve()
    if not task.is_dir():
        print(f"ERROR: 题目目录不存在: {task}")
        return 2

    issues: list[str] = []
    work_dir, layout, _project_root = resolve_work_dir(task, args.work_dir)
    print(f"WORK_DIR: {work_dir}  (layout={layout})")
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
        local_checksum = validate_harbor_results(task, args, issues)
        validate_agent_calibration(task, args, issues, local_checksum)
        recheck_mutations(task, args, issues)
    run_contract_audit(task, args.stage, args, issues)
    run_dataset_profile(task, args.stage, args, issues, work_dir)
    run_authenticity_gate(task, args.stage, args, issues, work_dir)
    scan_work_placement(task, args.stage, args, issues, work_dir)
    require_style_review(task, args.stage, issues, work_dir)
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
