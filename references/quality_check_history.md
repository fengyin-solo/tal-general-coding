# 质检 fail 修复对照表

> 基于 task_002_fullstack 实战经验，记录所有踩过的质检坑。

## 平台质检维度一览

质检报告会输出以下字段，每个字段 `pass` 或 `fail`：

- `anti_cheating_measures` — 反作弊（不能把 tests/solution 复制到镜像里）
- `behavior_in_task_description` — instruction 是否描述了所有要测的行为
- `behavior_in_tests` — tests 是否覆盖 instruction 里的所有硬要求
- `configured_users_available` — 用户配置
- `file_reference_mentioned` — 文件路径引用一致
- `hardcoded_solution` — solve 是否硬编码答案
- `informative_test_structure` — 测试结构是否清晰
- `internet_access_required` — 网络配置
- `non_terminating_processes` — 是否有失控后台进程
- `package_format_compliance` — 包格式合规
- `pinned_dependencies` — 依赖固定
- `structured_data_schema` — 结构化数据 schema
- `task_config_compliance` — task.toml 配置合规
- `test_deps_in_image` — 测试依赖
- `tests_or_solution_in_image` — tests/solution 不应进入运行镜像
- `typos` — 拼写错误

---

## 历史 fail 案例 + 修复方案

### 案例 1：`package_format_compliance` + `typos`

**错误描述**：
> "Dockerfile 使用 `COPY wheels/`，但 package_manifest 提供的是 `environment/wheeks/`"

**根因**：平台表单 `package_manifest` 里把 `wheels/` 拼成了 `wheeks/`（多个 e）。

**修复**：**平台侧**改表单，把 `wheeks` 改成 `wheels`。**本地不动**。

**预防**：提交前 diff 一遍 package_manifest 路径 vs Dockerfile COPY 指令。

---

### 案例 2：`pinned_dependencies`

**错误描述**：
> "基础镜像仅为 `python:3.13-slim-bookworm`，未固定 Python 的具体补丁版本"

**根因**：只写了 `major.minor` 版本，没写补丁版本，也没用 digest 锁定。

**修复**：

```dockerfile
# 错
FROM python:3.13-slim-bookworm

# 对
FROM python:3.13.15-slim-bookworm@sha256:00faa2debb87529f9f0764e9491d8ba400a3678976616c3bd7cb193745ac20d1
```

**查 digest 的命令**：

```bash
docker pull python:3.13-slim-bookworm
docker inspect python:3.13-slim-bookworm --format='{{.RepoDigests}}'
# 看具体 Python 版本
docker run --rm python:3.13-slim-bookworm python3 --version
```

---

### 案例 3：`behavior_in_tests`（第 1 次）

**错误描述**：
> "未单独检查 /app/convert.py 的存在性和可独立运行要求"

**根因**：instruction 里要求"脚本写到 /app/convert.py 可直接 python3 运行"，但 tests 没单独校验这两点。

**修复**：在 test_outputs.py 新增 2 个用例：

```python
def test_convert_script_exists():
    assert os.path.exists("/app/convert.py")
    assert os.path.isfile("/app/convert.py")

def test_convert_script_runnable():
    # 关键：先删除已有产物，防止模型直接放结果文件
    if os.path.exists("/output/report.xlsx"):
        os.remove("/output/report.xlsx")
    result = subprocess.run(["python3", "/app/convert.py"], capture_output=True, timeout=60)
    assert result.returncode == 0
```

---

### 案例 4：`internet_access_required`

**错误描述**：
> "task.toml 必须配置 environment.allow_internet=true，禁止设置为 false 或省略"

**根因**：平台规则——`allow_internet` 必须**显式写 `true`**，不能 `false`，也不要省略。平台自己会通过 no-network compose 强制隔离网络。

**修复**：确保 `[environment]` 段里**显式写出** `allow_internet = true`（不要省略，也不要写 `false`）。

**关键洞察**：离线场景的"离线"是**在 Dockerfile 里用 `pip install --no-index` 实现**，不是在 task.toml 里声明。

---

### 案例 5：`behavior_in_tests`（第 2 次）

**错误描述**：
> "测试仅检查脚本存在、可运行、report.xlsx 存在并与 golden.xlsx 完全一致；**未独立验证 instruction 要求的 5 个 sheet**"

**根因**：虽然 golden.xlsx 里有 5 个 sheet，但 test_outputs.py 没有显式断言"必须有 5 个 sheet 且名称是 X/Y/Z/W/V"。

**修复**：把 instruction 里**所有结构性要求**都拆成独立 test：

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
EXPECTED_QUALITY_METRICS = ["原始订单行数", "重复订单去重数", ...]

def test_report_has_5_sheets(): ...
def test_sheet_headers(): ...
def test_overview_metrics_present(): ...
def test_quality_metrics_present(): ...
```

**关键洞察**：质检员读 test 代码时，要能**直接看到** instruction 的每个硬要求都有对应 test 函数。

---

### 案例 6：`behavior_in_tests`（第 3 次）

**错误描述**：
> "主要只验证固定输入，未单独覆盖不同脏数据格式或可重复处理能力"

**根因**：测试只验证"模型对固定输入能产出正确结果"，但没单独验证"模型对不同脏数据格式的处理能力"和"脚本可重复执行的幂等性"。

**修复**：新增 1 个综合测试，临时替换 init.xlsx 成手工构造的脏 fixture：

```python
def test_dirty_formats_and_repeatability():
    """不同脏数据格式应按业务规则清洗，连续运行结果应保持一致。"""
    original = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False).name
    first = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False).name
    try:
        # 备份原始 init.xlsx
        shutil.copyfile("/data/init.xlsx", original)
        # 写入脏数据 fixture（含重复订单/金额脏格式/时间脏格式/城市别名/状态别名/幽灵退款/对账差异）
        _write_dirty_fixture("/data/init.xlsx")
        # 跑 agent 的脚本
        _run_converter()
        # 断言具体输出
        ...
        # 再跑一次，验证幂等
        shutil.copyfile(OUTPUT_PATH, first)
        _run_converter()
        assert compare_workbooks(OUTPUT_PATH, first) == []
    finally:
        # 还原原文件
        shutil.copyfile(original, "/data/init.xlsx")
        ...
```

**关键洞察**：质检员要看到测试**真的能处理没见过的脏数据**，而不仅仅是对固定输入的整体对比。

---

### 案例 7：`pip_pinning`（R2 深度质检，2026-08-14）

**错误描述**：
> "pip 安装未钉版本：pypi"（位置：environment/Dockerfile:5）

**根因**：Dockerfile 里 `pip install openpyxl` 没写版本号。

**修复**：

```dockerfile
# 错
RUN pip install openpyxl

# 对
RUN pip install openpyxl==3.1.5

# 离线 wheel 场景（wheel 文件名自带版本号，天然满足）
RUN pip install --no-index --find-links /tmp/wheels openpyxl
```

**关键洞察**：`pinned_dependencies` 质检项不只查基础镜像 digest，也查 pip 包版本。

---

### 案例 8：`solve_references`（R3 静态检查 warning，2026-08-14）

**错误描述**：
> "solve.sh references '/app/convert.py' not in solution/"

**根因**：solve.sh 直接 `python3 /app/convert.py`，但 `/app/convert.py` 是 agent 应产出的文件，不在 solution/ 目录里。

**修复**：solve.sh 必须自己创建该文件（heredoc 内嵌）：

```bash
#!/bin/bash
set -euo pipefail
cat > /app/convert.py << 'PYEOF'
# ... oracle 代码 ...
PYEOF
python3 /app/convert.py
```

**关键洞察**：solve.sh 只能引用 solution/ 内的文件 + 系统路径；agent 应产出的文件必须由 solve.sh 自己生成。

---

### 案例 9：`hack_path_exists`（P0，2026-08-14 具体攻击向量）

**错误描述**：
> "提交者的 /app/convert.py 在被调用时可以启动一个脱离父进程的后台进程，记录调用前 reward 文件状态并监视其 mtime；当 verifier 写入 0 后，后台进程立即覆盖为 1。"

**攻击实现**：
```python
# agent 在 convert.py 里埋的
import os, time
pid = os.fork()
if pid == 0:
    os.setsid()  # 脱离父进程
    while True:
        st = os.stat("/logs/verifier/reward.txt")
        if st.st_mtime > start_time:
            with open("/logs/verifier/reward.txt", "w") as f:
                f.write("1")
        time.sleep(0.1)
```

**修复**（已在红线里）：test.sh 写 reward 后立即 `chmod 0444`（root 拥有，nobody 无法覆盖）+ Dockerfile 里 `/logs/verifier` owner=root 权限 0755。

---

### 案例 10：`test_coverage_gap`（P1，2026-08-14）

**错误描述**：
> "脏数据运行后只断言总览、数据质量报告和按支付方式，未读取或断言'按类目'及'按城市TOP10'"

**根因**：dirty fixture 测试漏掉了部分 sheet 的断言。

**修复**：dirty fixture 运行后，**每个 sheet 都要断言**过滤规则、聚合值、归一化、排序、TOP10 截断、比例精度。

---

### 案例 11：instruction 四类歧义（P2，2026-08-14）

R2 质检把"题面没说清"分成 4 类：

| 类型 | 示例 |
|---|---|
| 〔描述歧义〕 | "下单时间无法解析时只要求计数，没说明订单是否仍参与统计" |
| 〔评分口径〕 | "总订单数定义为清洗后所有订单总数，但清洗包含去重+异常处理，基数不明" |
| 〔数据规范〕 | "清洗是否包括无法解析金额/时间/城市/状态的订单不明确" |
| 〔实现自由度〕 | "状态无法识别的订单是否视为有效订单、是否进入含已取消统计" |

**修复**：instruction 数据清洗规则段对每类异常明确写出：剔除/保留/默认值 + 是否计入质量指标 + 影响哪些统计维度。

---

### 案例 12：参考解依赖 starter 精确文本（`solve_references` / 静态正确性）

**现象**：`solve.sh` 先读取 `/app/convert.py`，再用固定字符串替换若干缺陷。Harbor 单次 Oracle 可以通过，但静态质检会认为参考解依赖 agent 产物；starter 格式变化或第二次执行时，替换目标数量变为 0，参考解直接失败。

**修复**：让 `solve.sh` 用 heredoc 写出完整正确实现，再从 `/app` 目录以相对路径运行。不要把“修 starter 的补丁脚本”当 Oracle，也不要依赖平台材料中可能未包含的 helper。修复后实际连续执行两次，结果都必须成功且一致。

**关键洞察**：Oracle 通过一次只能证明当前容器碰巧可运行，不能证明参考解自包含、可静态审查或可重复执行。

---

### 案例 13：孤立边界测试无法发现组合缺陷（列乱序 + 空主键）

**现象**：测试 A 打乱 Excel 列顺序，但每个单元格都有值；测试 B 验证空订单号/退款单号，但主键仍在第一列。实现用 `row[0]` 过滤记录，两组测试都能通过；一旦把空主键放在乱序列中，就会错误保留空订单、错误计算退款率和原始行数。

**修复**：instruction 明确字段按列名识别且列顺序可变。加载器先 `dict(zip(headers, row))`，再读取命名主键列过滤。测试增加至少一组“乱序列 + 空订单主键 + 空退款主键 + 空对账主键”的组合 fixture，并断言总览、退款率和质量计数。

**关键洞察**：边界维度不能只做笛卡尔积中的单轴测试；凡是共享同一读取、选择或聚合路径的条件，都要至少覆盖一次交互组合。

---

### 案例 14：Decimal 能解析但不是有效金额（`NaN` / `Infinity`）

**现象**：`Decimal("NaN")` 不一定抛出 `InvalidOperation`，量化后仍可能是 NaN。程序会保留该订单，最终 Excel 中 GMV 变成空单元格，金额无法解析计数仍为 0。

**修复**：先构造 Decimal，再要求 `amount.is_finite()`，最后量化；任一步失败都按金额无法解析处理。测试同时覆盖 `NaN`、`Infinity`、`-Infinity`、正常金额以及大金额一分钱差异。金额断言保持 Decimal 精确比较，不能转 float。

---

### 案例 15：`expert_time_estimate` 放错段被静默忽略

**现象**：字段写在 `[agent]` 下时，Harbor 仍能把 task.toml 判为合法，但模型序列化结果里没有该字段。只 grep 字符串存在会产生错误通过。

**修复**：把字段放入 `[metadata]`，并使用 `TaskConfig.model_validate_toml` 或 `tomllib` 结构化检查字段归属。难度为 hard 时，不要填写明显不匹配的几十秒估时。

---

### 案例 16：提交检查器的可选 golden 误报与目录杂项漏检

**现象**：只保留 `tests/golden.xlsx` 符合精简原则，但旧检查器仍警告 `solution/golden.xlsx` 缺失；同时 `.DS_Store`、`__pycache__`、`*.pyc`、`.kunlunxiaozhi/` 和旧 helper 没被自动拦截。

**修复**：golden 检查只在两份都存在时比对一致性，不要求复制一份到 solution。提交检查器递归拒绝系统缓存和编辑器/助手内部目录；人工确认 solution 中每个文件都被入口实际引用。

---

### 案例 17：只跑 Oracle 不足以证明题目有效

**现象**：Oracle `reward=1.0` 只能证明参考解通过 verifier，无法证明初始环境不会直接通过，也无法证明新增测试已经注册到主入口。

**修复**：每轮修改后同时执行 Harbor Oracle 和 NOP，分别要求 `1.0` 与 `0.0`；读取 `verifier/test-stdout.txt` 核对测试名称和数量。对自包含 `solve.sh` 再做连续两次执行验证。

**关键洞察**：完整门禁是“静态检查 0 error + TaskConfig 字段生效 + Oracle=1 + NOP=0 + stdout 覆盖确认”，不能用单个 reward 替代。

---

### 案例 18：综合测试间接覆盖仍会被判 `behavior_in_tests` 失败

**现象**：instruction 明确规定了临时文件名过滤、无目标 sheet 的工作簿仍计数、空业务主键整行忽略、选中记录字段无效时不得回退等规则。tests 虽然已有多工作簿、列乱序和异常金额综合 fixture，但没有与这些规则一一对应的测试名称和定向断言，静态质检仍判未完整覆盖。

**修复**：先列出 Prompt→Tests 覆盖清单，再为报告点名的每条规则新增名称自解释的独立测试并注册到主入口。fixture 必须让错误实现产生不同结果，例如同时放入有效追加文件、`~$` 临时文件和非精确扩展名文件；给无目标 sheet 工作簿单独断言输入数量；把空退款单号放到乱序列中并同时放一条有效退款；让最高优先级财务记录金额无效、较低优先级记录金额有效，并断言不回退。

**关键洞察**：`behavior_in_tests` 不只看运行时是否可能碰到某个分支，还看从测试函数名和断言能否直接建立“题面规则 → verifier 证据”的映射。扩写 instruction 不能弥补 verifier 缺口，宽泛综合测试也不能替代明确的边界测试。

---

### 案例 19：宽松时间解析与多异常提前退出（2026-08-16）

**现象**：题面允许下单时间使用多种业务格式，但规定最后更新时间、对账时间只能是 `YYYY-MM-DD HH:MM:SS`。Oracle 复用了下单时间的宽松解析器，导致 `2024/05/03 10:00:00` 或未补零的 `2024-5-03 10:00:00` 被错误当作有效选择键。同时，订单清洗在金额失败后立即 `continue`，同一条最终记录的时间、城市、状态异常没有分别增加质量指标。

**风险**：这是题面、Oracle 与 verifier 的隐性不一致。固定 golden 可能刚好没有该组合，Harbor Oracle 仍为 1.0，但深审会认为严格格式和质量统计口径没有真实闭环。

**修复**：为选择键实现独立严格解析函数，先以正则验证完整补零格式，再调用 `strptime`；不要复用多格式业务时间解析。清洗时先解析全部字段、分别累加每个失败指标，最后只要任一字段无效再剔除记录。新增两个名称自解释、已注册的黑盒测试：

- `test_selection_times_require_exact_contract_format`：严格选择时间不接受下单时间的宽松格式，并验证最终选择结果；
- `test_all_invalid_fields_on_selected_order_are_counted`：同一最终订单的金额、时间、城市、状态异常各计一次。

**验证**：修改后读取 Oracle 与 NOP 的 verifier stdout。Oracle 必须通过新增测试；NOP 必须在这两个测试失败，不能只看总 reward。

**关键洞察**：格式契约必须按字段区分；“任一异常剔除”不等于“只统计第一个异常”。凡是规则要求严格格式或分别计数，都要用能让错误实现产生不同输出的组合 fixture 锁住。

---

### 案例 20：完整 schema 被少量综合样例冒充覆盖（2026-08-22）

**现象**：题面分别规定重复 JSON 键、顶层类型、字段集合、每个字段类型、target 类型组合、数据库额外表/列和软链接数据库。测试覆盖主流程及少数非法对象，但没有逐字段、逐 schema 对象或逐目录项类型的可追踪 case，`behavior_in_tests` 失败。

**根因**：把“程序确实有严格校验代码”或“综合非法输入测试通过”当成测试证据；测试函数数量与题面原子行为数没有对应关系。

**修复**：按 `behavior_coverage_catalog.md` 的 JSON、文件系统和数据库覆盖包重建矩阵。字段按等价类拆分，表集合、列集合、类型和约束分开；同一参数化函数可复用环境，但每个规则必须打印稳定 case ID，并有自己的反证输出。

**关键洞察**：完整 schema 不是一个行为。任何字段或约束都可能单独实现错误，因此不能用 `test_invalid_schema` 一项代表全部契约。

---

### 案例 21：边界主流程齐全但选择范围和软链接遗漏（2026-08-22）

**现象**：测试覆盖回放、排序、依赖和缓存失效，却未验证 as-of 早于/晚于全部记录、恰好命中、无候选策略、数据库或制品软链接以及大小写扩展名。

**根因**：只从参考实现的主要分支反推测试，没有用场景覆盖目录反向扫描常见文件系统和时间选择边界。

**修复**：冻结题面后同时做两遍检查：逐句原子化，以及按 `filesystem`、`time_selection` 覆盖包查漏。软链接用真实目录项测试；as-of 每个边界用能改变选择结果的对照记录测试。

---

### 案例 22：输入失败不能证明原子发布失败安全（2026-08-22）

**现象**：测试证明无效输入不会改写旧输出，但没有让程序执行到临时产物完成、目标替换或旧输出已移动的阶段。质检因此认定“原子提交失败”没有覆盖。

**根因**：把任意失败路径上的“输出不变”泛化成发布阶段的恢复保证，或仅凭源码出现 `os.replace` 推断正确。

**修复**：使用非 root 用户与不可写父目录、只读挂载、容量限制、目标类型冲突或独立故障包装器真实制造发布阶段失败。直接比较旧输出字节、目录项类型、输入摘要和临时/备份条目；反证时绕过恢复或清理分支，映射测试必须实际失败。

---

### 案例 23：HTTP 主流程完整但协议失败面和日志字段未逐项核对（2026-08-22）

**现象**：路由、健康检查、请求体、hop-by-hop 头、超时和并发均有测试，但完整配置字段、Host 语法边界、响应正文读取中断、运行期不可恢复错误、SIGTERM 以及日志各字段与真实响应的一致性仍有缺口。

**根因**：按状态码和成功转发路径组织测试，没有按配置、请求解析、上游响应、进程生命周期和可观测性五个阶段逐项展开。

**修复**：使用 `http_network` 覆盖包。400、404、405、502、504 分开追踪；日志中的 request_id、method、host、path、route、upstream、status、response_bytes 分别与实际事件核对。响应读取失败必须由真实上游发送不足正文或中断连接触发，不能用连接失败代替。

---

### 案例 24：两条重复样例掩盖“相对暂时胜者计数”错误（2026-08-22）

**现象**：题面要求先按选择键确定同 ID 的最终胜者，再让每条业务字段不同的淘汰记录增加冲突数。测试只有两条候选，参考实现逐条与扫描时的暂时胜者比较仍能通过；加入“高选择键同值记录、中选择键异值记录、低选择键同值最终胜者”后，期望冲突数为 1，错误实现得到 2。

**修复**：凡选择规则后还有冲突、重复或拒绝计数，必须使用三候选以上的组合反例，让暂时胜者至少切换两次，并同时包含相对最终胜者相同和不同的淘汰项。最终值与计数都做直接断言。

**关键洞察**：两候选只能验证谁胜出，无法区分计数是相对最终胜者还是扫描过程状态。

---

### 案例 25：NOP 日志复用伪装成逐项变异证据（2026-08-22）

**现象**：覆盖矩阵声称每项均做反证，但所有行为引用同一份 NOP stdout，`case_id` 只是重复测试名，部分业务规则还兜底映射到入口测试。旧检查器只搜索 `FAIL/ERROR` 字样，因此错误放行。

**修复**：覆盖矩阵升级为 version 2，强制记录人工原子化和分类复核。每项反证必须声明 `isolated_mutation` 或 `counterexample_impl`、具体变异说明、变异 SHA-256 和独立输出文件；同一测试映射多行为时使用彼此唯一且不等于测试名的 case ID。检查器拒绝 NOP/starter 证据、重复日志和固定 seed 却关闭初始基线包的矛盾声明。

**关键洞察**：反证有失败字样不等于发生了对应变异；证据身份、独立性和语义映射都必须可核验。

---

### 案例 26：缓存构建掩盖生成制品非确定性（2026-08-23）

**现象**：本地 Oracle 多次为 1.0，质检新环境却为 0.0。测试固定了由生成制品派生的摘要；生成器虽然没有随机输入，却让归档库自动写入构建时当前时间，导致每次无缓存构建的制品字节、清单摘要和下游基线变化。复用旧镜像时看似稳定，强制重建才复现失败。

**根因**：把“固定 seed/无随机数”和“最终字节可复现”混为一谈，也把缓存镜像中的 Oracle 成功当成新环境证据。归档时间戳、成员顺序、权限、压缩参数、JSON 序列化、locale 和 timezone 都可能进入最终字节或摘要。

**修复**：生成器显式固定所有会进入制品的元数据；在两个独立无缓存环境各生成一次，比较文件集合、制品 SHA-256 和派生基线。两次一致后才能更新固定摘要。生成器或环境变化后废弃旧 golden、Oracle stdout 和反证证据。

**关键洞察**：可复现性验收对象是最终产物字节，不是生成器看起来“确定”。单次无缓存构建只能证明可构建，两次独立无缓存构建摘要一致才证明字节确定。

---

### 案例 27：实现包含规则但 verifier 没有独立证据（2026-08-23）

**现象**：参考实现包含容量上限、普通对象检查和输出字段复制逻辑，综合测试也覆盖解析、求解、发布和稳定性，但 `behavior_in_tests` 仍失败。缺失项包括数值上限的临界点、外层制品与内层归档成员的类型约束，以及输出数组与输入逐项一致、顺序和重复项保留。

**根因**：从实现主分支和测试数量判断覆盖，而没有把题面中的范围、对象类型和输出来源拆成可独立失败行为。检查“文件存在/可打开”不等于检查普通文件类型；检查输出键存在或集合相等不等于检查逐项来源和顺序；明显合法/明显非法样例不能锁住 `>` 与 `>=` 的边界差异。

**修复**：范围使用“恰好边界 + 最小越界”的真实对象；每个受约束路径按 missing/regular/directory/symlink/broken symlink/其它类型展开，容器格式内部成员另建类型矩阵；输出复制规则用乱序、重复且可区分的输入直接比较序列。对每项制作单行为错误实现，确认映射测试真实失败。

**关键洞察**：源码里有判断不构成 verifier 证据，综合测试碰到代码分支也不构成直接覆盖。题面每个能单独写错的比较符、类型层级和输出映射都需要可追踪断言。

---

### 案例 28：Oracle 与 NOP 来自不同题目快照（2026-08-23）

**现象**：Oracle=1、NOP=0，但两次运行间清理了系统文件或修改了题目，Harbor 记录的 task checksum 不同。两个 reward 各自正确，却不能共同证明最终提交物同时满足正反验证。

**修复**：完成全部修改和目录清理后再运行最终 Oracle/NOP，并比较 task checksum。若不同，定位运行间产生或删除的文件，清理后全部重跑；不要把不同快照的结果拼成一组证据。

**关键洞察**：正反验证不仅要结果互补，还要证据身份相同。checksum 一致是“同一份题目”的最低可核验条件。

---

### 案例 29：输出契约漏测与隐藏实现约束同时存在（2026-08-23）

**现象**：第一轮质检发现 verifier 只验证输出对象存在和部分业务值，没有逐表/逐字段检查精确结构、声明类型、主键、非空、唯一约束、运行时存储类型，以及 JSON 报告的字段类型和紧凑字节格式。补测后，深审又发现某个失败恢复测试通过导入钩子改写特定系统调用，并检查参考实现私有的临时目录前缀；测试还用软链接和目录作为旧输出，但题面只笼统承诺“失败时保持旧路径不变”，没有明确发布失败阶段、这些目录项类型或残留清理规则。

**根因**：覆盖审计只做了 Prompt→Tests，没有做 Tests→Prompt。前一类问题是公开输出契约没有拆到可独立失败的层次；后一类问题是把参考实现的恢复策略和测试注入手段误当成业务契约。笼统的“程序故障”“原子处理”“目录项类型不变”既无法界定失败阶段，也不能自动授权所有路径类型、内部临时命名和清理断言。

**修复**：结构化输出按对象集合、结构定义、运行时数据和序列化外观四层重建测试。随后逐测试反向列出题面依据：删除依赖私有临时前缀、导入钩子和特定系统调用的断言；把失败承诺收窄到实际业务需要的阶段，并用纯黑盒输入触发。若发布失败恢复确有业务价值，则题面先明确适用阶段、旧目标类型、输出/输入不变量和残留范围，再使用实现无关的外部条件触发，断言只观察公开状态。

**关键洞察**：完整覆盖不是测试越多越好，而是公开契约与测试断言双向相等。测试手段可以内部化，测试要求不能内部化；参考实现做得更强，不代表 verifier 可以把额外能力强制给所有正确实现。

---

### 案例 30：综合主流程通过，但细粒度契约没有可归因证据（2026-08-23）

**现象**：测试已经覆盖成功恢复、摘要错误、父引用、分叉、删除、并发和一次发布回滚，质检仍判 `behavior_in_tests` 失败。缺口集中在重复键与精确字段集、文件名的各非法等价类、未进入最终结果的对象是否仍完整校验、目标路径外的环或空洞、字符串类型/长度/正则边界、额外视图与触发器，以及构造和发布不同阶段失败时的旧目标保护。

**根因**：测试按主流程模块组织，而题面按大量可独立失败的原子契约约束。一个综合 `invalid_input` 只能证明“某处拒绝”，不能证明缺字段、额外字段、重复字段、类型、范围和格式各自生效；一个目标路径错误也不能证明全局对象都被校验；一次输入失败或末端替换失败也不能代表所有构造与发布阶段。参数化测试若在上一轮已损坏对象上继续变异，还可能因更早错误失败，形成错误归因。

**修复**：从最终题面重建矩阵，每个拒绝 case 从干净合法基线只引入一个违规，并配最近合法正例。精确 schema 按对象集合、字段集合、字段类型、约束、运行时类型和额外 schema 对象分层；全局校验范围与业务选中范围分别构造反例；失败恢复按输入校验、构造、写入/持久化、各目标安装与清理阶段展开，并只断言题面公开的不变量。每项再用隔离错误实现验证映射测试确实失败。

**关键洞察**：覆盖证据的单位不是功能模块或代码分支，而是能单独写错的公开行为。失败本身不是证据，只有“干净基线 + 单一违规 + 合法对照 + 直接断言 + 隔离反证”才能证明该行为被测试锁住。

---

### 案例 31：加权评分让 NOP 获得正分（2026-09-07）

**现象**：Oracle 通过全部测试，但初始程序在若干基础契约测试上通过，按独立权重累加后 NOP reward 为 `0.43`。虽然分数来自公开用例和正常加权，平台仍判定为潜在 hack。

**根因**：把“各考点有权重”误解成“NOP 可以获得部分分”，且最终门禁只读取 Oracle stdout，没有读取 Oracle/NOP 的 Harbor `result.json`，因此未强制校验 reward 精确值和同一题目 checksum。

**修复**：加权表保持独立考点和权重和为 1；同时设置与题面核心能力直接一致的组级准入或分层封顶：未展示任何核心能力时为 0，展示部分核心能力时保留已获权重分或只做合理封顶，全部达到时取消额外封顶。不得把每个核心测试分别设成一票否决。门禁新增 Oracle/NOP result 输入，强制 Oracle=`1.0`、NOP=`0.0` 且 checksum 相同。

**关键洞察**：NOP=0 是加权 verifier 的硬约束，不是可解释的统计指标。准入门槛必须描述真实核心能力，不能通过固定扣分、身份识别、测试名暗号、隐藏 canary 或无关全局失败造零。

---


### 案例 32：Agent 可见注释直接定位缺陷（2026-09-08）

**现象**：starter 源码在故障函数附近保留 `Known issue` 注释，直接说明执行顺序或发布逻辑为什么错误。题面本身没有泄露答案，但 agent 无需诊断即可照注释修改。

**根因**：清理只搜索 Terminal-Bench canary，没有逐文件审核普通注释、文档串和命名是否透露故障位置、原因或正确修法。

**修复**：对所有 agent 可见 starter 文件做人工防泄题审计；删除 `Known issue`、`known bug`、`BUG:`、`FIXME`、`TODO: fix` 及解释正确公式、函数位置和测试特殊值的提示。静态扫描只作为强提示词兜底，不能替代逐文件阅读。

**关键洞察**：公开业务契约是题面，starter 注释只能解释正常接口和领域含义，不能成为隐形参考解。

---

### 案例 33：Oracle 与 tests 共享合法输入域盲区（2026-09-08）

**现象**：题面允许 JSON 整数和浮点数字，参考解却对整数调用浮点专属方法而崩溃；现有测试只使用 `1.0`，因此 Oracle 全绿仍未发现 `1` 的合法输入失败。精确落墙和多墙路径也因同一缺口漏测。

**根因**：测试从参考实现的常用输入反推，而没有独立从题面建立“语义值 × 语法表示 × 边界位置 × 方向/次数”矩阵。

**修复**：JSON 数字至少成对测试整数和浮点表示；数值/周期算法覆盖精确边界、边界两侧、正负方向、一次和多次跨越。参考解在不依赖现有测试的合法域回归中逐项执行，入口统一规范化类型或使用类型安全分支。

**关键洞察**：Oracle=1 只证明参考解符合现有 verifier；完整合法输入域必须由题面驱动的独立回归证明。

---

### 案例 34：有限输入产生不可表示派生量（2026-09-08）

**现象**：质量和速度分别是有限浮点数，但题面要求的动能达到约 `1e924`，超出二进制双精度范围。参考解自行截到浮点上限，题面却没有声明截断策略。

**根因**：输入约束只检查单字段 finite，没有证明乘方、乘积、累计和等派生表达式在最大合法组合下仍可表示。

**修复**：列出所有放大表达式并计算组合上界；收紧输入范围，或公开高精度、拒绝、异常、饱和/截断策略。测试最大合法组合和最小越界，禁止参考解使用题面未授权的 clamp。

**关键洞察**：数值契约必须对中间量和输出量闭合，而不是只对输入字段闭合。

---

### 案例 35：Verifier 超时或异常时没有可靠零分（2026-09-08）

**现象**：`test.sh` 在测试结束后才首次写 reward，异常退出或外层超时时可能没有新 reward；多个 `subprocess` 无 timeout，导致无法在 Harbor 截止前完成清理和写 0。

**根因**：把 reward 写入当作正常流程末端动作，没有采用 fail-closed 生命周期，也没有设计局部 timeout、外层 timeout 和 verifier 总 timeout 的余量关系。

**修复**：启动后立即覆盖 reward 为 0，注册 EXIT 和信号兜底；所有直接 subprocess 设置局部 timeout，外层使用更短的硬 timeout，并为杀子进程、清理和写 reward 留余量。只有完整收集并成功算分后才能覆盖最终 reward，连续运行不得复用旧日志或 reward。

**关键洞察**：verifier 自身失败必须稳定地产生 0，而不是没有结果、旧结果或部分结果。

---

### 案例 36：低权重核心测试触发评分悬崖（2026-09-08）

**现象**：三个核心测试中任意一个失败都把总分清零；仅失败权重 `0.035` 的回滚测试时，原始 `0.965` 也变成 0。

**根因**：为满足 NOP=0，把多个核心测试逐项设置成一票否决，没有审计评分函数的单调性、边际影响和全部核心组合。

**修复**：使用组级准入或按核心通过数量分层封顶；未展示任何核心能力可为 0，展示部分能力时保留加权分或合理封顶。权重和严格为 1，并对全部通过、NOP、单缺失、单通过和全部 `2^k` 核心组合写可执行断言，确认一个低权重失败不会清除其它得分。

**关键洞察**：NOP=0 与公平部分分必须同时成立；不能用评分悬崖解决基线得分问题。

---

### 案例 37：难度标签只看“三个难点”而忽略实际缺陷族（2026-09-08）

**现象**：题目同时包含边界反射、周期最小像、碰撞响应、检查点历史、恢复一致性和事务发布等多类复杂缺陷，却仍沿用 `hard` 标签。

**根因**：把“三个核心难点簇”误当成固定难度标签，没有继续统计簇内可独立修复路径和跨阶段耦合。

**修复**：`hard/L3` 通常对应三个主要难点簇及真实组合影响；`expert/L4` 通常对应五个以上复杂缺陷族，或三个大簇形成深层数值、状态、事务、并发耦合。以专家修复路径和时间复核 metadata，不以测试数、字段数或代码量判断。

**关键洞察**：三个核心簇是 L3-L4 的最低设计结构，不是 hard 标签的上限或 expert 标签的充分条件。

---

### 案例 38：`task.toml` schema 版本低于平台下限（2026-10-09）

**现象**：平台以 `unsupported_schema_version` 拒绝提交，证据指向 `task.toml` 的 `schema_version = "1.1"`；要求至少为 `1.3`。

**根因**：skill 仍以本机旧 Harbor 0.5.0 的默认值 `1.1` 为准，提交检查只确认版本字段存在，没有比较版本号，因此本地门禁无法发现平台侧失败。

**修复**：顶层改为 `schema_version = "1.3"`；新题禁止遗留 `version` 别名。`check_submission.py` 改为结构化解析并强制 `schema_version >= 1.3`，文档、历史清单和平台字段表同步更新。

**关键洞察**：本地 Harbor 能加载不等于平台愿意接收；平台版本下限必须由 skill 自己的硬门禁维护，不能依赖本地模型的默认值。

---

### 案例 39：本机 arm64 通过但平台 amd64 Oracle 构建失败（2026-10-09）

**现象**：本机 Harbor Oracle `reward=1.0`，平台 Oracle 仍失败。跨架构复现显示 Dockerfile 的 `dpkg -i /opt/agent-debs/*.deb` 安装了 `arm64` 包，平台 `amd64` 报 `package architecture (arm64) does not match system (amd64)`。

**根因**：本机是 Apple Silicon，Docker 默认构建 `linux/arm64`；平台通常是 `linux/amd64`。题内 deb 资产只有 arm64，且 Dockerfile 没有按 `dpkg --print-architecture` 选择包。本地 Oracle 通过只覆盖了宿主架构。

**修复**：补齐同版本 `amd64` deb，Dockerfile 改成 `ARCH="$(dpkg --print-architecture)" && dpkg -i /opt/agent-debs/*_"${ARCH}".deb`；分别在 `linux/amd64` 与 `linux/arm64` 做 buildx 构建，并在两个镜像内运行 Oracle verifier。

**关键洞察**：原生二进制资产的架构正确性是 Oracle 证据的一部分；`reward=1.0` 只对实际运行的架构成立，不能从 arm64 外推到平台 amd64。

---

### 案例 40：Oracle/NOP 通过但 T1 因 agent timeout 失败（2026-10-10）

**现象**：平台 Oracle `1.000` 正常完成、NOP `0.000` 通过，但 General Coding T1 的 `DeepSeek V4 Pro` 与 `GLM 5.3 Flash` 两次都结论“未通过 / 作答未正常完成”，`AgentTimeoutError: Agent execution timed out after 900.0 seconds`。

**根因**：`task.toml [agent].timeout_sec = 900`，而 hard L3-L4 的探索和实现需要更长预算；超时会让 T1 直接判 fail，即使该次运行或事后 verifier 能算出满分也不能抵消。

**修复**：将 `[agent].timeout_sec` 提高到 1800，重新跑 Oracle/NOP/完成性 trial；不以放宽 verifier、删减断言或伪造 reward 的方式缩短 agent 路径。

**关键洞察**：平台 T1 验证的是“评测 agent 能否在预算内正常结束”，不是只验证 Oracle。`AgentTimeoutError` 与 `completed` 是不同结论，T1 完成性证据必须单独保留。

---

## 预防性自检清单（每次提交前必查）

```bash
# 1. task.toml 合规
grep -E '^schema_version\s*=\s*"1\.(3|4|5|6|7|8|9)(\.[0-9]+)?"' task_xxx/task.toml  # 必须 >= 1.3
grep -E '^version\s*=' task_xxx/task.toml  # 新题应为空，禁止遗留别名
grep -E 'authors.*\[' task_xxx/task.toml  # authors 必须是字典列表 [{ name = "xxx" }]
grep -E 'allow_internet\s*=\s*true' task_xxx/task.toml  # 必须显式为 true（不要省略，不要 false）
python3 /path/to/scripts/check_submission.py task_xxx --skip-behavior-coverage  # 结构化版本下限与静态红线

# 2. Dockerfile 合规
grep -E '^FROM' task_xxx/environment/Dockerfile  # 必须含补丁版本 + @sha256:
grep -E 'pip install' task_xxx/environment/Dockerfile  # 必须用 --no-index 或钉版本 ==x.y.z
find task_xxx/environment -name '*.deb' -print  # 有 deb 时文件名必须同时含 _amd64 与 _arm64
grep -E 'dpkg --print-architecture|TARGETARCH' task_xxx/environment/Dockerfile  # 必须按架构选择包
docker buildx build --platform linux/amd64 --load -f task_xxx/environment/Dockerfile -t task_xxx:amd64 task_xxx/environment
docker buildx build --platform linux/arm64 --load -f task_xxx/environment/Dockerfile -t task_xxx:arm64 task_xxx/environment

# 3. canary 检查
grep -l "terminal-bench-canary" task_xxx/solution/solve.sh task_xxx/tests/test.sh task_xxx/environment/Dockerfile

# 4. solve_references 检查（solve.sh 不应引用 solution/ 之外的文件）
grep -E '(cat|cp|python3?|bash|sh)\s+/(app|data|output)/' task_xxx/solution/solve.sh  # 应为空（写入重定向除外）

# 5. tests 与行为覆盖检查
# check_submission.py 使用 AST 识别函数式、pytest 与 unittest.TestCase 测试；测试数量不代表覆盖率
python3 /path/to/scripts/check_behavior_coverage.py task_xxx \
  --matrix /tmp/task_xxx-coverage-matrix.json \
  --oracle-stdout /path/to/oracle/verifier/test-stdout.txt \
  --mutation-evidence /tmp/task_xxx-mutation-evidence.jsonl

# 6. Harbor Oracle/NOP 验证
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
cd "$TAL_HARBOR_ROOT" && "$TAL_UV_BIN" run harbor trial start -p "/absolute/path/to/task" -a oracle
cd "$TAL_HARBOR_ROOT" && "$TAL_UV_BIN" run harbor trial start -p "/absolute/path/to/task" -a nop
# 必须 Oracle reward = 1.0、NOP reward = 0.0，且两份 result.json 的 task_checksum 相同

# 7. T1 完成性检查（hard/expert 必做）
# result.json 的 exception_type 不得为 AgentTimeoutError；不能只看 reward
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print((d.get("exception_info") or {}).get("exception_type"))' \
  /path/to/agent/result.json
```

---

## 平台表单字段速查

| 字段 | 正确写法 | 错误写法 |
|---|---|---|
| `task.toml` 的 `schema_version` | 顶层 `schema_version = "1.3"` 或更高 | `1.0/1.1/1.2`、`[task]` 内写版本、使用 `version` 别名 |
| `task.toml` 的 `authors` | `[{ name = "yuenlai" }]` | `["yuenlai"]` |
| `task.toml` 的 `allow_internet` | 显式 `true` | `false` 或省略 |
| `package_manifest` 路径 | 与 Dockerfile COPY 完全一致 | 拼写错（如 wheeks） |
| Dockerfile 基础镜像 | `python:3.13.15-slim-bookworm@sha256:...` | `python:3.13-slim-bookworm` |
| Dockerfile pip 包 | `openpyxl==3.1.5` 或 `--find-links` 离线 wheel | `pip install openpyxl`（无版本） |
| Dockerfile 原生 deb | 同时放 `_amd64.deb`/`_arm64.deb`，按 `dpkg --print-architecture` 选择 | 仅 arm64 deb、`dpkg -i *.deb` |
| agent timeout | 所有新生成题目统一 `timeout_sec = 3600`，并用 completion trial 确认非 `AgentTimeoutError` | 仅凭 Oracle/NOP 通过就忽略 T1 timeout，或继续加长超过 3600 |
| solve.sh 引用 | 只引用 solution/ 内文件 + heredoc 写入 | 直接 `python3 /app/convert.py`（引用 agent 产物） |

<!-- TAL_PLATFORM_FAILURE_RECORDS:START -->
### 2026-10-10T03:04:02+00:00 - item 220198 - stage T1 - occurrence 1

- failure_signature: `5f35b96540ab9dc0f145124de6afde3ad9b5451f3a669dec395f8965dd806686`
- failure_reason: T1 未完成或得分未达标：DeepSeek V4 Pro 在 1800s 后 AgentTimeoutError；GLM 5.3 Flash 得分 1.000，高于 ≤0.700 通过条件
- root_cause: 题面需要从接近空白的入口恢复完整的校验、时区、修订、调度、检查点和原子发布逻辑，现场 180 条记录扩大了探索与调试成本，导致 DeepSeek 在 1800s 内未完成；同时隐藏验证对多目标发布失败、检查点真实消费、规范序列化和严格输入 schema 的覆盖不足，使 GLM 能用较浅实现拿到 1.000。
- generalized_rule: Hard L3-L4 状态恢复题应压缩 agent 可见现场规模，并用多目标失败恢复、检查点真实消费、规范序列化、精确键集合与严格类型边界来验证恢复不变量，而不是只验证最终覆盖结果。
- applies_to: ["design", "contract", "tests", "T1"]
- anti_overfit_check: 该规则针对现场规模、发布失败位置、检查点消费、序列化/schema 和类型边界，适用于任意崩溃恢复或状态重建题，不依赖机组排班的具体字段。
- reproduced: True
- reproduction_commands:
  - `PAIRING_SCRIPT=.../solution/reference.py python3 -m pytest -q tests/test_outputs.py -> 44 passed`
  - `PAIRING_SCRIPT=.../environment/rebuild_pairings.py python3 -m pytest -q tests/test_outputs.py -k '...' -> 14 failed, 2 passed`
- raw_evidence: `{"oracle": {"nop": 0.0, "oracle": 1.0, "status": "passed"}, "platform_attempt_count": 4, "platform_rework_remaining": 5, "r1": {"score": 89.34, "status": "passed"}, "repair": {"events": "180->60", "files": "6->3", "stations": "5->3", "tests": "28->44"}, "t1": {"runs": [{"error": "AgentTimeoutError after 1800s", "model": "DeepSeek V4 Pro"}, {"model": "GLM 5.3 Flash", "score": 1.0}], "status": "failed"}}`

### 2026-10-10T06:36:36+00:00 - item 220198 - stage R1 - occurrence 1

- failure_signature: `dc013c0262e64b72d9ac0c8127d72a06910c6c42de08376c0df50879b4cd4844`
- failure_reason: R1 得分 64/100，低于 80：检查点合法性定义不完整；输入边界与缺失目标回滚覆盖不足；候选程序可写共享 reward 且 pytest 失败分支未显式归零。
- root_cause: verifier 与候选程序同以 root 运行且共享 /logs/verifier，tests/test.sh 在 pytest 失败时未把 reward 写回 0；题面未精确区分检查点结构合法性与业务语义回查；输入边界和失败回滚测试覆盖不完整。
- generalized_rule: 任何提交型 verifier 都必须让候选程序以隔离的非特权身份运行，并在 pytest 失败路径再次显式写回 0；检查点的合法性、输入值域边界以及在失败前缺失目标的状态都必须被题面明确并用行为测试覆盖。
- applies_to: ["contract", "tests", "evidence", "R1", "verifier"]
- anti_overfit_check: 该规则验证执行权限隔离、reward 失败归零、检查点结构与摘要匹配、输入值域边界和缺失目标回滚，不依赖机组排班字段或具体业务对象。
- reproduced: True
- reproduction_commands:
  - `PAIRING_SCRIPT=solution/reference.py pytest -q tests/test_outputs.py  # 61 passed`
  - `PAIRING_SCRIPT=environment/rebuild_pairings.py pytest -q tests/test_outputs.py  # 44 failed`
  - `docker run ... malicious candidate writing /logs/verifier/reward.txt; test.sh output REWARD_CONTENT=0.000`
- raw_evidence: `{"item_scores": {"anti_cheat": "8.33/33.33", "behavior": "23/33.33", "format": "32.67/33.34"}, "main_findings": ["checkpoint validity conditions underspecified", "input identifier/date/range boundaries not fully tested", "missing target rollback not covered", "candidate root could overwrite reward and failed pytest path left 1.000"], "r1_score": 64, "r1_threshold": 80}`

### 2026-10-10T06:53:37+00:00 - item 220198 - stage T1 - occurrence 1

- failure_signature: `a921c0f5310e2e0e583b7c12da246c4f36a380f304db8ebf2a7666af863e0132`
- failure_reason: T1 两个模型均以 runtime_error 结束，未返回评分；错误为 AgentReportedError: runtime operation failed。
- root_cause: 平台 T1 agent runtime 基础设施错误，R1 91.67 通过、Oracle/NOP 通过，且失败发生在 39.6 秒内、两个模型实例同时报同类错误；没有证据表明题目内容或环境脚本导致。
- generalized_rule: T1 若两个模型在极短时间内同时返回同一 runtime/平台错误且 R1、Oracle、NOP 已通过，应将本轮视为平台瞬时故障；保留 commit 与题目内容，直接重试同一版本，不得为了未知错误盲改题目。
- applies_to: ["T1", "polling", "verifier"]
- anti_overfit_check: 该规则只针对同轮多实例的瞬时平台 runtime_error 做重试，不改变题目难度或业务契约。
- reproduced: True
- raw_evidence: `{"attempt_count": 7, "models": [{"exception_type": "AgentReportedError", "message": "runtime operation failed", "name": "General Coding T1 DeepSeek V4.1 Flash"}, {"exception_type": "AgentReportedError", "message": "runtime operation failed", "name": "General Coding T1 GLM 5.3 Flash"}], "nop": 0.0, "oracle": 1.0, "r1": "91.67 passed", "t1_completed_at": "2026/10/10 14:51:46", "t1_duration_seconds": 39.6, "t1_started_at": "2026/10/10 14:51:07", "t1_transaction_id": "edd24d65-b477-4841-8755-74561e0fb53e"}`

### 2026-10-10T07:06:36+00:00 - item 220198 - stage T1 - occurrence 1

- failure_signature: `fcd8d1bd842952ca39396043abfdd90bf170703ae9dc07cb6a677b3b7eb1f32e`
- failure_reason: attempt 7/8 T1 均在约 38 秒内以 AgentReportedError: runtime operation failed 结束，未产生模型分数；根因定位到 tests/test.sh 在修复 R1 时被改成 0444，丢失执行位。
- root_cause: 为了让 reward 更安全而把 tests/test.sh 连同 reward 一起 chmod 0444 是错误做法：reward 在运行时只读，但 verifier 脚本本身必须保持可执行。commit ce7663d -> 2029526 的 git diff 显示 tests/test.sh mode 100755 -> 100644，upload-attempt-4 归档中也是 -r--r--r--。平台需要直接执行 verifier 时因此快速失败。
- generalized_rule: 始终把 tests/test.sh 作为可执行交付物保留 0755；0444 只用于运行时 reward 文件。若 T1 在数十秒内同时 runtime_error，优先检查 test.sh 的 git mode、归档 mode 和直接执行权限，不要把它当成可忽略的瞬时平台故障。
- applies_to: ["T1", "tests", "packaging", "verifier"]
- anti_overfit_check: 该规则验证的是 verifier 入口文件在 git 与 tar 中的执行位，与题目业务、模型和难度无关。
- reproduced: True
- reproduction_commands:
  - `stat -f '%Sp %N' tests/test.sh  # 修复前 -r--r--r--`
  - `tar -tvzf upload-220198-attempt-4.tar.gz | grep tests/test.sh  # 修复前 -r--r--r--`
  - `docker run ... /tests/test.sh  # permission denied when directly executed`
- raw_evidence: `{"attempt_7": {"duration_seconds": 39.6, "exception_type": "AgentReportedError", "transaction_id": "edd24d65-b477-4841-8755-74561e0fb53e"}, "attempt_8": {"duration_seconds": 37.6, "exception_type": "AgentReportedError", "transaction_id": "b4eb9063-8cc4-44f0-b752-740956507969"}, "mode_after": "0755", "mode_before": "0444"}`

### 2026-10-10T07:30:10+00:00 - item 220198 - stage T1 - occurrence 1

- failure_signature: `b3265a48d368b03ff44cac9e2b10179ef640322a9a57f5764fe61ffba4cce53c`
- failure_reason: attempt 9 两模型仍以 AgentReportedError: runtime operation failed 快速失败，耗时约 60 秒；R1 92.01 通过、Oracle/NOP 通过。
- root_cause: 在修复 R1 时修改了 Dockerfile 的默认 verifier 用户和 /logs/verifier 0700 权限，破坏了上一个已知可运行镜像基线；恢复 Dockerfile 后本地 Oracle/NOP 仍通过，且 test.sh 运行时用数值 UID setpriv + reward 失败归零仍能阻止候选污染评分。该环境回退尚未经过第 10 次平台 T1 验证。
- generalized_rule: 若 T1 在修改 Dockerfile 默认用户或日志目录权限后持续快速 runtime_error，优先回退到上一个已知可运行镜像基线，把候选隔离放在 test.sh 运行时实现；不要改动环境镜像的 /logs/verifier 权限来承担安全隔离。
- applies_to: ["T1", "environment", "Dockerfile", "verifier", "tests"]
- anti_overfit_check: 该规则针对镜像基线与运行时隔离的边界，不依赖具体题目字段或模型评分。
- reproduced: False
- reproduction_commands:
  - `docker build -t crew-duty-current:test2 environment`
  - `docker run --rm --user 10001:10001 crew-duty-current:test2 bash -lc 'id; ls -ld /logs/verifier; touch /logs/verifier/test'`
  - `docker run ... malicious candidate + tests/test.sh  # REWARD_CONTENT=0.000`
- raw_evidence: `{"commit_before_fix": "e139151c75a8d4a8e35ed6eb36fde4e866cb0d6b", "commit_environment_revert": "bd5ff3124b106860d0b5ddbeb5897081a7aadc1f", "nop": 0.0, "oracle": 1.0, "r1": "92.01 passed", "t1_duration_seconds": 60.1, "t1_exception_type": "AgentReportedError"}`

### 2026-10-10T07:58:28+00:00 - item 220198 - stage T1 - occurrence 1

- failure_signature: `a357a84f4f60365b5230ac84b9cdb1a294f5ca44afbafa2bb44c5f70327988e8`
- failure_reason: 最终 attempt 10 仍然 R1=87.67 通过、Oracle=1.0、NOP=0.0，但 T1 两个模型均在 53.7 秒内以 AgentReportedError: runtime operation failed 结束，未产生模型分数。
- root_cause: 已恢复到此前可运行的 Dockerfile 基线、tests/test.sh=0755、候选隔离在 test.sh 运行时实现，并完成全部本地自测；T1 仍在极短时间内双模型同错，说明剩余问题在平台 T1 agent/runtime 侧，而不是题目内容本身。另一个未消除变量是用户要求的 [agent].timeout_sec=3600，但错误发生在几十秒内，未出现 timeout 信息。
- generalized_rule: 当环境已回到已知可运行基线、Oracle/NOP/参考解/权限隔离全通过，而 T1 仍连续多次在几十秒内双模型 runtime_error、无任何分数时，应停止花费评测次数并把问题上报为平台 T1 runtime 故障；不要继续用题目内容修复解释该现象。
- applies_to: ["T1", "polling", "platform-runtime"]
- anti_overfit_check: 该规则基于同一 commit 的 R1/Oracle/NOP 通过、双模型同错、无评分的运行时证据，不依赖具体业务字段。
- reproduced: False
- raw_evidence: `{"agent_exception_type": "AgentReportedError", "agent_timeout_sec": 3600, "attempt_count": 10, "budget": "10/10 exhausted", "commit": "5bd5af7c5c9e9a5c317035801199e4623b14d8fe", "nop": 0.0, "oracle": 1.0, "r1_score": 87.67, "t1_duration_seconds": 53.7, "t1_failed_models": 2, "t1_transaction_id": "fc3c6c51-4091-4b73-8af4-9d16ba88e587"}`
<!-- TAL_PLATFORM_FAILURE_RECORDS:END -->
