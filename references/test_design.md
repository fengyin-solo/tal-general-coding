# Verifier 设计模式（behavior_in_tests 质检要点）

## 核心原则

质检员评估 `behavior_in_tests` 时看 4 件事：

1. **tests 是否覆盖 instruction 里的所有硬要求**（脚本路径 / 可运行命令 / 输出文件名）
2. **tests 是否覆盖 instruction 里的所有结构性内容**（sheet 名 / 列名 / 指标名）
3. **tests 是否覆盖场景核心能力**（如脏数据格式处理 / 可重复处理 / 多步操作）
4. **instruction 的每条可判定规则是否都有可追踪的独立测试证据**，特别是过滤、忽略、计数、不计数、不回退、精确匹配等否定式或边界规则；综合 fixture 中“顺便覆盖”通常不能通过静态质检

---

## 强制工作流：从题面到零缺口覆盖

### 1. 先拆原子行为

以最终 `instruction.md` 为唯一范围，逐句提取所有能判定对错的要求。拆分单位不是段落或功能模块，而是“可以单独写错、其他行为仍然正确”的最小行为。例如“只处理第一层中扩展名精确为 `.json` 的普通文件，其它目录项忽略”至少包含：只看第一层、扩展名大小写精确、必须是普通文件、目录/软链/其它扩展名忽略。任何一项都可能单独实现错误，因此不能合成一行“文件过滤已覆盖”。

必须扫描这些容易遗漏的词及其同义表达：`只`、`仅`、`恰好`、`精确`、`不得`、`忽略`、`仍然`、`不计入`、`不回退`、`保持不变`、`全部清理`、`按……顺序`、`优先`、`超时`、`并发`、`重复运行`。还要逐项拆开枚举值、禁止格式、输出字段、表结构、计数来源、状态优先级和失败后的每个不变量。

### 2. 建立临时行为覆盖矩阵

矩阵放在项目目录外，例如临时目录中的 Markdown 或 TSV；提交前删除。每个原子行为一行：

| ID | 题面原文/位置 | 原子行为 | 区分性 fixture | 测试函数 | 直接断言 | 临时错误改动 | 实测结果 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F-03 | 输入批次第 1 段 | 软链不是候选输入 | 同名普通文件与软链同时存在 | `test_symlink_input_is_ignored` | 软链内容未进入输出且计数不变 | 去掉普通文件判断 | FAIL |

覆盖成立必须同时满足：

- 题面位置能精确定位，不能只写“输入规则”；
- fixture 中有正确输入作对照，也有只触发该规则的反例；
- 测试名直接描述行为，函数已注册到真实入口；
- 断言观察输出、退出码、持久化状态、文件系统状态或耗时等外部结果；
- 隔离反证中破坏该行为后，映射测试实际失败。

一项测试可以复用昂贵的环境搭建，但每个原子行为必须有独立可识别的断言和失败证据。只出现于共享 fixture、没有定向断言的行为仍算缺口。

### 3. 用反例证明测试有区分力

“正确实现通过”只能证明兼容，不能证明测试能发现错误。对矩阵每一行，在任务的隔离副本中临时制造一个最小错误，例如放宽精确匹配、删除一次计数、颠倒一层优先级、跳过回滚、改错一个字段或禁用锁，然后只运行映射测试并确认失败。恢复隔离副本后再处理下一项，不得改动最终交付目录。

若无法方便修改参考实现，可以制作一个只违反该行为的替代入口；关键是必须真实运行并得到失败结果，不能用“理论上会失败”代替。多个行为共用同一个错误改动时，只有能从测试输出明确看到每个对应断言分别失败，才可分别计为有效。

### 4. 正向、反向和入口三重核对

- 正向：完整参考解运行所有测试，矩阵每项对应测试均 PASS。
- 反向：逐项临时破坏行为，映射测试均出现预期 FAIL。
- 入口：从真实 verifier stdout 核对所有测试名都出现；定义但未注册、被提前退出跳过、动态生成但未收集的测试均按未覆盖处理。

NOP=0 只说明初始环境整体失败，不能替代逐项反证。固定样例的 golden 全量比较也只能兜底，不能替代矩阵中的直接断言。

### 5. 变更即失效

题面、参考解、fixture、测试入口或断言发生变更后，受影响矩阵项的旧证据立即失效。最终 Harbor 验证之后必须再逐句扫描一次题面；发现无法可靠测试的要求，应改写成可观察契约或删除，不能带着未验证承诺交付。

---

## 设计模式 1：脚本可运行性校验（必做）

如果 instruction 说"脚本写到 /app/convert.py 可直接 python3 运行"，**必须**加这 2 个测试：

```python
def test_convert_script_exists():
    """instruction 明确要求：脚本必须写到 /app/convert.py"""
    assert os.path.exists("/app/convert.py"), "/app/convert.py 不存在"
    assert os.path.isfile("/app/convert.py"), "/app/convert.py 不是一个文件"


def test_convert_script_runnable():
    """instruction 明确要求：python3 /app/convert.py 能直接运行"""
    # 关键：先删除已有产物，防止模型直接放结果文件而不写脚本
    if os.path.exists("/output/report.xlsx"):
        os.remove("/output/report.xlsx")
    result = subprocess.run(
        ["python3", "/app/convert.py"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (
        f"python3 /app/convert.py 运行失败 (rc={result.returncode})\n"
        f"stdout: {result.stdout[-500:]}\n"
        f"stderr: {result.stderr[-500:]}"
    )
```

**关键点**：`test_convert_script_runnable` 必须先 `os.remove` 删掉已有产物，再 `subprocess.run`，否则模型可以直接放结果文件而不写脚本。

---

## 设计模式 2：结构性内容逐项断言（必做）

如果 instruction 列出具体结构（如"5 个 sheet"、"每个 sheet 列名是 X/Y/Z"），**必须**逐项断言：

```python
EXPECTED_SHEETS = ["总览", "按类目", "按城市TOP10", "按支付方式", "数据质量报告"]

EXPECTED_HEADERS = {
    "总览": ["指标", "数值"],
    "按类目": ["商品类目", "订单数", "GMV", "GMV占比"],
    "按城市TOP10": ["客户城市", "订单数", "GMV"],
    "按支付方式": ["支付方式", "订单数", "GMV", "退款率"],
    "数据质量报告": ["质量指标", "数值"],
}

EXPECTED_OVERVIEW_METRICS = ["总订单数", "有效订单数", "总GMV", "有效GMV", "平均客单价"]


def test_report_has_5_sheets():
    """instruction 明确要求 5 个 sheet，顺序、名称必须一致"""
    wb = load_workbook("/output/report.xlsx", data_only=True)
    actual_sheets = wb.sheetnames
    assert actual_sheets == EXPECTED_SHEETS, (
        f"Sheet 列表不一致:\n"
        f"  actual   = {actual_sheets}\n"
        f"  expected = {EXPECTED_SHEETS}"
    )


def test_sheet_headers():
    """每个 sheet 的表头列名必须符合 instruction 规定"""
    wb = load_workbook("/output/report.xlsx", data_only=True)
    for sheet_name, expected_header in EXPECTED_HEADERS.items():
        assert sheet_name in wb.sheetnames, f"缺少 sheet: {sheet_name}"
        ws = wb[sheet_name]
        first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
        actual_header = [str(c).strip() if c is not None else "" for c in (first_row or [])]
        while actual_header and actual_header[-1] == "":
            actual_header.pop()
        assert actual_header == expected_header, (
            f"[{sheet_name}] 表头不一致:\n"
            f"  actual   = {actual_header}\n"
            f"  expected = {expected_header}"
        )


def test_overview_metrics_present():
    """总览 sheet 必须包含 instruction 列出的 5 个核心指标"""
    wb = load_workbook("/output/report.xlsx", data_only=True)
    ws = wb["总览"]
    actual_metrics = set()
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0] is not None:
            actual_metrics.add(str(row[0]).strip())
    missing = [m for m in EXPECTED_OVERVIEW_METRICS if m not in actual_metrics]
    assert not missing, f"总览 sheet 缺少必需指标: {missing}"
```

**关键点**：test 函数名要自解释（`test_report_has_5_sheets` 而不是 `test_content_1`），让质检员一眼看出覆盖的是什么。

---

## 设计模式 3：脏数据格式处理 + 可重复处理（多源合并场景必做）

如果题目是**多源脏数据合并**类，必须单独覆盖这两点。

### 推荐方案：临时替换 init.xlsx

```python
def _write_dirty_fixture(path):
    """手工构造一份含所有脏数据维度的 fixture"""
    wb = Workbook()
    orders = wb.active
    orders.title = "订单主表"
    orders.append(["订单号", "下单时间", "客户城市", "商品类目", "商品名称", "单价", "数量", "实付金额", "订单状态", "支付方式", "最后更新时间"])
    # 重复订单（ORD-1 两条，更新时间不同）
    orders.append(["ORD-1", "2024-05-01 10:30:00", "北京", "电子", "旧记录", 10, 1, 10, "已完成", "微信支付", "2024-05-01 11:00:00"])
    orders.append(["ORD-1", "2024/05/01 10:30:00", "BJ", "电子", "新记录", 20, 1, "¥20", "Complete", "微信支付", "2024-05-02 11:00:00"])
    # 金额脏格式 + 状态别名
    orders.append(["ORD-2", "May 1, 2024 10:30", "上海市", "家居", "商品B", 1234.56, 1, "1,234.56元", "Cancelled", "支付宝", "2024-05-01 11:00:00"])
    # 金额完全无法解析
    orders.append(["ORD-3", "2024.05.01 10:30:00", "广州市", "食品", "商品C", 1, 1, "not-an-amount", "已完成", "银行卡", "2024-05-01 11:00:00"])
    # 时间完全无法解析
    orders.append(["ORD-4", "not-a-time", "杭州市", "食品", "商品D", 30, 1, 30, "已完成", "银行卡", "2024-05-01 11:00:00"])
    # 城市完全无法归一化
    orders.append(["ORD-5", "2024年05月01日 10:30", "未知城市", "食品", "商品E", 40, 1, 40, "已完成", "银行卡", "2024-05-01 11:00:00"])
    # 状态完全无法识别
    orders.append(["ORD-6", "2024-05-01 10:30:00", "成都", "食品", "商品F", 50, 1, 50, "处理中", "银行卡", "2024-05-01 11:00:00"])

    refunds = wb.create_sheet("退款流水")
    refunds.append(["退款单号", "关联订单号", "退款金额", "退款申请时间", "退款状态"])
    refunds.append(["R-1", "ORD-1", 5, "2024-05-03 10:00:00", "已退款"])
    refunds.append(["R-2", "ORD-1", 3, "2024-05-03 11:00:00", "已退款"])
    refunds.append(["R-3", "ORD-2", 10, "2024-05-03 12:00:00", "审核中"])
    # 幽灵退款
    refunds.append(["R-4", "MISSING", 8, "2024-05-03 13:00:00", "已退款"])

    recon = wb.create_sheet("支付渠道对账")
    recon.append(["订单号", "实付金额(财务)", "支付渠道", "对账状态"])
    # 对账差异
    recon.append(["ORD-1", 21, "微信支付", "差异"])
    recon.append(["ORD-2", 1234.56, "支付宝", "已对账"])
    wb.save(path)


def test_dirty_formats_and_repeatability():
    """不同脏数据格式应按业务规则清洗，连续运行结果应保持一致。"""
    original = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False).name
    first = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False).name
    original_output = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False).name
    had_output = os.path.exists("/output/report.xlsx")
    try:
        # 备份原始 init.xlsx 和 report.xlsx
        shutil.copyfile("/data/init.xlsx", original)
        if had_output:
            shutil.copyfile("/output/report.xlsx", original_output)

        # 写入脏数据 fixture
        _write_dirty_fixture("/data/init.xlsx")

        # 跑 agent 的脚本
        _run_converter()

        # 断言具体输出
        wb = load_workbook("/output/report.xlsx", data_only=True)
        overview = {row[0]: row[1] for row in wb["总览"].iter_rows(min_row=2, values_only=True) if row[0]}
        assert overview == {"总订单数": 2, "有效订单数": 1, "总GMV": 1255.56, "有效GMV": 21, "平均客单价": 21}

        quality = {row[0]: row[1] for row in wb["数据质量报告"].iter_rows(min_row=2, values_only=True) if row[0]}
        assert quality == {"原始订单行数": 7, "重复订单去重数": 1, "金额无法解析条数": 1, "时间无法解析条数": 1, "城市无法归一化条数": 1, "状态无法识别条数": 1, "幽灵退款条数": 1, "对账金额差异条数": 1}

        # 再跑一次，验证幂等
        shutil.copyfile("/output/report.xlsx", first)
        _run_converter()
        assert compare_workbooks("/output/report.xlsx", first) == []
    finally:
        # 还原原文件
        shutil.copyfile(original, "/data/init.xlsx")
        if had_output:
            shutil.copyfile(original_output, "/output/report.xlsx")
        elif os.path.exists("/output/report.xlsx"):
            os.remove("/output/report.xlsx")
        for path in (original, first, original_output):
            if os.path.exists(path):
                os.remove(path)
```

**关键点**：
- fixture 必须覆盖**所有脏数据维度**（重复 / 金额格式 / 时间格式 / 城市别名 / 状态别名 / 幽灵记录 / 对账差异）
- 用 `try/finally` 保证恢复原文件
- 断言**具体输出值**（不只是"结构正确"）
- 加**幂等性测试**（连续跑两次结果一致）

---

## 设计模式 4：整体对比 golden（兜底）

最后再加一个"整体对比 golden.xlsx"作为兜底：

```python
def test_report_content():
    """/output/report.xlsx 与 golden.xlsx 逐 cell 完全一致"""
    errors = compare_workbooks("/output/report.xlsx", "/tests/golden.xlsx")
    assert not errors, "report.xlsx 与 golden.xlsx 不一致：\n" + "\n".join(errors[:20])
```

**关键点**：这个测试是**兜底**，不是替代品。前面的结构性断言和能力覆盖测试才是质检员要看的。

---

## 测试入口模板（test_outputs.py 主入口）

```python
if __name__ == "__main__":
    failed = []
    tests = [
        # A. 脚本存在性与可运行性
        ("test_convert_script_exists", test_convert_script_exists),
        ("test_convert_script_runnable", test_convert_script_runnable),
        ("test_report_exists", test_report_exists),
        # B. 输出文件结构
        ("test_report_has_5_sheets", test_report_has_5_sheets),
        ("test_sheet_headers", test_sheet_headers),
        ("test_overview_metrics_present", test_overview_metrics_present),
        ("test_quality_metrics_present", test_quality_metrics_present),
        # C. 脏数据格式处理 + 可重复处理
        ("test_dirty_formats_and_repeatability", test_dirty_formats_and_repeatability),
        # D. golden 对比
        ("test_report_content", test_report_content),
    ]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as e:
            print(f"FAIL {name}: {e}")
            failed.append(name)
        except Exception as e:
            print(f"ERROR {name}: {type(e).__name__}: {e}")
            failed.append(name)
    sys.exit(1 if failed else 0)
```

---

## test.sh 模板

```bash
#!/bin/bash
# 注意：不要在这里保留 terminal-bench canary（R3 质检会判"模板化流水线残留"）

set -euo pipefail

# 关键 1：reward 目录由 root 拥有，先建好
mkdir -p /logs/verifier

# 关键 2：在显式分支中跑 verifier，避免 set -e 在失败时跳过 reward 写入
if python3 /tests/test_outputs.py; then
  RC=0
else
  RC=$?
fi

# 关键 3：写入 reward 后立即收紧权限（防 reward hack）
if [ $RC -eq 0 ]; then
  echo 1 > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
chmod 0444 /logs/verifier/reward.txt

if [ $RC -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "SOME CHECKS FAILED"
fi

exit 0
```

**关键点**：
- 不留 canary（R3 质检会判合成风险）
- 写 reward 后立即 `chmod 0444`（防 agent 启动后台进程篡改 reward）
- 用 `set -euo pipefail`

---

## 检查清单

写完 tests 后自查：

- [ ] 有 `test_convert_script_exists` 和 `test_convert_script_runnable`（如果 instruction 要求脚本路径）
- [ ] `test_convert_script_runnable` 先 `os.remove` 再 `subprocess.run`
- [ ] instruction 列出的**每个结构性要求**都有对应的独立 test 函数
- [ ] 建立 Prompt→Tests 覆盖清单；instruction 中每条可判定硬规则都有名称自解释且已注册的 test，不能只靠综合测试间接覆盖
- [ ] 最终 instruction 已按“可独立失败”粒度拆成行为覆盖矩阵，复合句、枚举项、否定式要求、优先级各层和失败不变量均没有合并漏项
- [ ] 矩阵每行都有区分性 fixture、直接断言、真实入口中的测试名称和正向 PASS 证据
- [ ] 矩阵每行都做过隔离反证：临时破坏该行为后映射测试实际 FAIL；不能用推测或 NOP 总结果代替
- [ ] 从最终 verifier stdout 反向核对矩阵中的全部测试都实际执行，没有只定义未注册、前序失败后跳过或 helper 无断言
- [ ] 文件过滤、空主键忽略、特殊计数口径、无效候选不回退等否定式规则分别有“错误实现会产生不同结果”的 fixture 和断言
- [ ] 严格格式的选择键（如更新时间、对账时间）与可多格式解析的业务时间分别测试；fixture 至少包含一个宽松解析器会错误接受的值（斜杠日期或缺少补零）
- [ ] 一条记录可以同时触发多项质量问题时，fixture 必须逐项断言所有相关计数；不能因为第一个失败字段提前 `continue` 而漏记其余异常
- [ ] test 函数名自解释（`test_xxx_yyy` 不是 `test_1` `test_2`）
- [ ] 如果场景涉及脏数据，有 `test_dirty_formats_and_repeatability` 或类似的覆盖
- [ ] 有幂等性测试（连续跑两次结果一致）
- [ ] 有 golden 整体对比作为兜底
- [ ] 无冗余测试（每个测试都需要 agent 真的动手才能通过）
- [ ] Harbor Oracle 跑过且 reward = 1.0，stdout 中矩阵全部测试为 PASS；NOP 跑过且 reward = 0.0。每个行为的反向 FAIL 证据来自隔离反证，不要求初始实现必然在每一项都失败
