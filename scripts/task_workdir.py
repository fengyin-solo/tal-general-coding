#!/usr/bin/env python3
"""解析（并按需创建）单道题的「过程区」工作目录。

交付区 / 过程区分离：

    <project>/tasks/<task>/     交付物：题目包（Harbor dirhash 只覆盖这一层）
    <project>/work/<task>/      过程文件：evidence / data / gates / notes

解析顺序是确定性的，不猜：

1. ``--work-dir PATH``
2. 环境变量 ``TAL_WORK_ROOT`` → ``$TAL_WORK_ROOT/<task>``
3. 题目目录的父目录名为 ``tasks`` → ``<project>/work/<task>``
4. 其它布局（题目平铺在项目根） → ``<task 的父目录>/work/<task>``

用法::

    WORK="$(python3 task_workdir.py "/abs/path/to/tasks/draft_task_x" --init)"
    python3 task_workdir.py "/abs/path/to/tasks/draft_task_x" --json

只打印工作目录路径（不加 --json 时），方便在 shell 里直接赋值。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

SUBDIRS = ("evidence", "data", "gates", "notes")

# 过程文件在旧布局里的旁挂名字（题目目录同级）
LEGACY_SIBLING_SUFFIXES = (
    "-authenticity.json",
    "-provenance.json",
    "-dataset-profile.json",
    "-ai-style-review.md",
)


def resolve_work_dir(
    task_dir: str | os.PathLike[str],
    work_dir: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None,
) -> tuple[Path, str, Path]:
    """返回 ``(work_dir, layout, project_root)``。

    layout ∈ {explicit, env, tasks-dir, flat}
    """
    task = Path(task_dir).expanduser().resolve()
    env = os.environ if env is None else env

    if work_dir:
        return Path(work_dir).expanduser().resolve(), "explicit", task.parent
    env_root = (env.get("TAL_WORK_ROOT") or "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve() / task.name, "env", task.parent
    if task.parent.name == "tasks":
        project_root = task.parent.parent
        return project_root / "work" / task.name, "tasks-dir", project_root
    return task.parent / "work" / task.name, "flat", task.parent


def work_subdirs(work_dir: Path) -> dict[str, Path]:
    return {name: work_dir / name for name in SUBDIRS}


def ensure_work_dir(work_dir: Path) -> dict[str, Path]:
    work_dir.mkdir(parents=True, exist_ok=True)
    paths = work_subdirs(work_dir)
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def purge_ds_store(root: Path, skip: Path | None = None) -> list[Path]:
    """删除 root 下的 .DS_Store。

    ``skip`` 指向要跳过的子树（通常是题目目录本身）：删题目目录内文件会改变 Harbor
    dirhash，默认一律跳过，只有显式要求时才清理。
    """
    removed: list[Path] = []
    if not root.is_dir():
        return removed
    for path in sorted(root.rglob(".DS_Store")):
        if skip is not None and _is_relative_to(path, skip):
            continue
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(path)
    return removed


def _is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.resolve().relative_to(Path(other).resolve())
    except ValueError:
        return False
    return True


def legacy_siblings(task_dir: str | os.PathLike[str]) -> list[Path]:
    """题目目录同级里仍然存在的旧布局过程文件。"""
    task = Path(task_dir).expanduser().resolve()
    found = []
    for suffix in LEGACY_SIBLING_SUFFIXES:
        candidate = task.parent / f"{task.name}{suffix}"
        if candidate.is_file():
            found.append(candidate)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="解析单道题的 work 目录（交付区/过程区分离）")
    parser.add_argument("task_dir", help="题目目录绝对路径（tasks/<task> 或平铺布局都支持）")
    parser.add_argument("--work-dir", type=Path, help="显式指定 work 目录；优先于环境变量与布局推导")
    parser.add_argument("--init", action="store_true", help="创建 work 目录及 evidence/data/gates/notes 子目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON（含各子目录与旧布局残留）")
    parser.add_argument("--purge-ds-store", action="store_true",
                        help="清理项目根与 work 目录下的 .DS_Store（默认不碰题目目录内的）")
    parser.add_argument("--include-task-dir", action="store_true",
                        help="配合 --purge-ds-store：同时清理题目目录内的 .DS_Store（会改变 dirhash，需重跑证据）")
    args = parser.parse_args()

    task = Path(args.task_dir).expanduser().resolve()
    if not task.is_dir():
        print(f"ERROR: 题目目录不存在: {task}", file=sys.stderr)
        return 2

    work_dir, layout, project_root = resolve_work_dir(task, args.work_dir)
    paths = ensure_work_dir(work_dir) if args.init else work_subdirs(work_dir)
    legacy = legacy_siblings(task)

    removed: list[Path] = []
    if args.purge_ds_store:
        skip = None if args.include_task_dir else task
        removed += purge_ds_store(project_root, skip=skip)
        if work_dir.is_dir() and not _is_relative_to(work_dir, project_root):
            removed += purge_ds_store(work_dir, skip=skip)
        if args.include_task_dir:
            removed += purge_ds_store(task)

    if args.json:
        payload = {
            "task": str(task),
            "layout": layout,
            "project_root": str(project_root),
            "work_dir": str(work_dir),
            "subdirs": {name: str(path) for name, path in paths.items()},
            "legacy_siblings": [str(path) for path in legacy],
            "removed_ds_store": [str(path) for path in removed],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if legacy:
        print("WARN: 题目同级仍有旧布局过程文件，建议迁移到 work 目录：", file=sys.stderr)
        for path in legacy:
            print(f"  {path}", file=sys.stderr)
    print(work_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
