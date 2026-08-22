#!/usr/bin/env python3
"""基于当前 init.xlsx 重新生成 golden.xlsx 并同步到 tests/

用法：
    python regen_golden.py <task_dir>

示例：
    python regen_golden.py /Users/fengyin/项目/TalentsAI/generalCoding/task_002_fullstack

会做 3 件事：
1. 用 solution/oracle_convert.py 处理 environment/sheet/init.xlsx
2. 覆盖生成 solution/golden.xlsx
3. 同步到 tests/golden.xlsx
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task_dir", help="题目目录（如 task_002_fullstack）")
    args = parser.parse_args()

    task_dir = os.path.abspath(args.task_dir)
    init_xlsx = os.path.join(task_dir, "environment", "sheet", "init.xlsx")
    oracle_py = os.path.join(task_dir, "solution", "oracle_convert.py")
    golden_sol = os.path.join(task_dir, "solution", "golden.xlsx")
    golden_test = os.path.join(task_dir, "tests", "golden.xlsx")

    # 检查文件存在
    for p in [init_xlsx, oracle_py]:
        if not os.path.exists(p):
            print(f"❌ 文件不存在: {p}")
            sys.exit(1)

    # 用临时目录做工作区
    with tempfile.TemporaryDirectory() as work:
        data_dir = os.path.join(work, "data")
        output_dir = os.path.join(work, "output")
        os.makedirs(data_dir, exist_ok=True)
        os.makedirs(output_dir, exist_ok=True)

        # 拷贝 init.xlsx
        shutil.copy(init_xlsx, os.path.join(data_dir, "init.xlsx"))

        # patch oracle 路径
        src = open(oracle_py).read()
        src = src.replace('SRC = "/data/init.xlsx"', f'SRC = "{data_dir}/init.xlsx"')
        src = src.replace('DST = "/output/report.xlsx"', f'DST = "{output_dir}/report.xlsx"')
        src = src.replace('os.makedirs("/output", exist_ok=True)', f'os.makedirs("{output_dir}", exist_ok=True)')
        patched_py = os.path.join(work, "convert_local.py")
        open(patched_py, "w").write(src)

        # 跑 oracle
        print(f"=== 跑 oracle ===")
        r = subprocess.run(
            [sys.executable, patched_py],
            capture_output=True, text=True,
        )
        print(r.stdout)
        if r.returncode != 0:
            print(f"❌ oracle 跑失败:\n{r.stderr}")
            sys.exit(1)

        # 拷贝产出
        report = os.path.join(output_dir, "report.xlsx")
        if not os.path.exists(report):
            print(f"❌ oracle 没产出 report.xlsx")
            sys.exit(1)

        shutil.copy(report, golden_sol)
        shutil.copy(report, golden_test)

        print(f"=== golden.xlsx 已重新生成 ===")
        print(f"  solution/golden.xlsx <- {os.path.getsize(golden_sol)} bytes")
        print(f"  tests/golden.xlsx    <- {os.path.getsize(golden_test)} bytes")

        # 简单展示一下报表关键数字
        from openpyxl import load_workbook
        wb = load_workbook(golden_sol, data_only=True)
        print(f"\n=== 报表预览 ===")
        for name in wb.sheetnames:
            ws = wb[name]
            print(f"\n[{name}] ({ws.max_row} rows)")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i > 5:
                    print(f"  ... ({ws.max_row - 6} more)")
                    break
                print(" ", row)


if __name__ == "__main__":
    main()
