# Verifier 设计模式（behavior_in_tests 质检要点）

## 核心原则

质检员评估 `behavior_in_tests` 时看 4 件事：

1. **tests 是否覆盖 instruction 里的所有硬要求**（脚本路径 / 可运行命令 / 输出文件名）
2. **tests 是否覆盖 instruction 里的所有结构性内容**（sheet 名 / 列名 / 指标名）
3. **tests 是否覆盖场景核心能力**（如脏数据格式处理 / 可重复处理 / 多步操作）
4. **instruction 的每条可判定规则是否都有可追踪的独立测试证据**，特别是过滤、忽略、计数、不计数、不回退、精确匹配等否定式或边界规则；综合 fixture 中“顺便覆盖”通常不能通过静态质检

---

## 自动门禁如何判定“不是完整覆盖”

`contract_audit.py --strict` 与最终 `check_behavior_coverage.py` 不再只核对名称和哈希，还会硬失败于以下形状缺陷：

- 复合契约句只用一个宽 `source_text`/behavior 兜底，未拆开字段、枚举、边界、排序层级或失败不变量；
- 顶层测试函数没有有意义的直接断言，断言只藏在外部或嵌套 helper 中，或只有 `assert True`、固定常量、自比较；
- 同一测试映射多个行为却没有逐项唯一 `case_id`，或 `case_id` 没有真实出现在对应测试函数源码中；
- `source_text` 在题面中无法唯一定位，导致矩阵看似覆盖、实际不能证明对应哪条契约。

自动门禁只能拦截高风险形状，不能证明语义正确；仍须逐行为做最近合法对照、直接结果断言和隔离 mutation。

---

## 代码块契约与容器格式（强制前置）

`check_behavior_coverage.py` 的 `instruction_risk_units` 不读取 Markdown 代码块。因此代码块中的 `exact keys`、枚举、格式、大小/数量边界、路径拒绝规则和失败不变量不会被自动列为 risk unit，必须在 contract-A 阶段人工逐行展开：

- 每个代码块契约条目登记为独立行为 ID，不能只由非代码块 prose 的宽泛行为兜底。
- 精确键集合分别覆盖缺键、额外键、重复键和类型混淆；拒绝类逐项覆盖枚举值。
- 路径规则至少覆盖绝对路径、反斜杠、空段、`.`、`..`、中间 `.wh.`、父目录缺失，并配合法对照。
- 数量、字节大小、成员数等边界覆盖合法上界与最小越界；最大合法组合必须真实可运行。
- 声明具体归档/容器/编码格式时，参考解必须检查真实格式标记。测试至少加入一种不同格式反例，例如 GNU/PAX tar 对 POSIX ustar、ZIP 变体、多 gzip 成员；只检查成员类型或能否解析不算覆盖。
- 不同格式反例必须从干净合法基线只改变格式标记或结构，保持其它字段合法，直接断言非零退出与失败副作用。

## 业界测试设计方法（按场景选用）

这一节是测试设计的工具箱。**不要对所有题套用全部方法**，按下面两张表选用。

### 按问题特征选方法

| 情况 | 首选方法 | 理由 |
| --- | --- | --- |
| 离散输入分类 | **等价类划分（EP）** | 同类值行为一致，每类取一个代表即可 |
| 数值/长度/日期范围 | **边界值分析（BVA）** | 缺陷集中在边界；**这是性价比最高的单项技术** |
| 多条件 → 多结果 | **判定表** | 强制枚举组合，避免凭感觉漏组合 |
| 多参数、每个取值不多 | **成对组合（Pairwise）** | 见下方实证数据 |
| 有明确状态与迁移 | **状态迁移测试** | 覆盖合法迁移、非法迁移与序列 |
| 无法算出期望值 | **蜕变测试** | 检查多次执行之间的关系，无需 oracle |

### 成对组合的实证依据

Kuhn 等人的研究结论（这是我们用 pairwise 替代全笛卡尔积的依据）：

| 交互维度 | 累计发现缺陷比例 |
| --- | --- |
| 1-way（单变量） | 67% |
| **2-way（成对）** | **93%** |
| 3-way | 98% |
| 4-way | 99.5% |
| 超过 4-way | 极少有新发现 |

工业数据同样支持：医疗器械 97% 的缺陷在 ≤2-way，Web 服务器 95%，NASA 系统 93%。

**结论**：k 个二值维度，pairwise 约需 `2·log₂(k)` 组用例即可覆盖全部成对交互，而不是 `2^k` 组。所以矩阵里不要写「至少组合一次」这种模糊要求，而应列出**具体的成对组合集**并说明为什么这几组能区分各维度。

### 蜕变关系（没有 oracle 时的判定手段）

六类经典关系（Murphy 等），每条都能直接变成可判定的测试：

| 关系 | 定义 | 本类题目的典型用法 |
| --- | --- | --- |
| Permutative | 打乱输入顺序，输出不变 | 打乱列顺序/记录顺序，聚合结果必须不变 |
| Additive | 输入加一个正常量，输出单调变化 | 追加一条有效记录，计数 +1 |
| Multiplicative | 输入乘一个正常量，输出单调变化 | 金额整体翻倍，GMV 翻倍 |
| Invertive | 取反/取逆，输出反向变化 | 退款率与有效金额占比互补 |
| Inclusive | 增加元素，输出单调不减 | 增加记录，计数不减少 |
| Idempotent | 重复执行，结果一致 | 程序跑两次，产物字节相同 |

**对 `D.3 物理模拟`、数值计算、排序聚合类题目，至少使用 2 条蜕变关系**——这类题目常常算不出绝对期望值，蜕变关系是唯一可判定手段。数据清洗类题目不必强求。

### FAIL_TO_PASS / PASS_TO_PASS（SWE-bench 评测协议）

修复类题目必须**双向验证**，这是行业标准做法：

| kind | 含义 | 初始实现（NOP）表现 | 修复后表现 |
| --- | --- | --- | --- |
| `fail_to_pass` | 新行为生效 | **失败** | 通过 |
| `pass_to_pass` | 原有行为不回归 | **通过** | 通过 |

矩阵的每个 behavior 必须标注 `kind`（缺省为 `fail_to_pass`）。门禁会用 NOP stdout 做极性校验：

- `fail_to_pass` 的测试若在 NOP 中通过 → 报错（那不是新能力）
- `pass_to_pass` 的测试若在 NOP 中失败 → 报错（回归测试的定义就是修复前也通过）

题面含「修复动词 + 故障名词」时，必须有至少一条 `pass_to_pass`。确实不适用时，在矩阵写入 `regression_not_applicable_reason`（≥20 字具体理由）。

**为什么必须有**：只测「新行为生效」会漏掉一类真实失败——agent 为了让目标测试通过而破坏了相邻功能。`PASS_TO_PASS` 就是抓这个的。

### RTM：双向可追溯

业界的需求可追溯矩阵要求两个方向都成立：

- **正向**（题面 → 测试）：每条硬要求都有测试，无遗漏
- **反向**（测试 → 题面）：每个测试都对应题面，**无孤儿测试**

我们的双向契约审计就是这个东西，但产物不能只有机器审计的 JSON —— **质检员读的是测试代码**。所以要落到代码里：

1. 每个测试函数用 **docstring 原样引用题面原文**（用引号括起，门禁会校验能否在 `instruction.md` 中定位）
2. 测试文件名自解释，命名形如 `test_<行为>_<条件>_<预期>`

```python
def test_overview_counts_after_dedup():
    """题面：「总订单数为去重后的订单数」。

    构造：两条完全相同主键 + 一条不同主键。
    预期：总订单数 = 2（不是 3）。
    """
    rows = [row("A"), row("A"), row("B")]
    report = run_pipeline(rows)
    assert report["total_orders"] == 2
```

### 变异算子（让反证可复现、可审查）

反证不要「随便改一处代码」。使用固定的算子词表，并在证据里记录用了哪个：

| 算子 | 说明 |
| --- | --- |
| `constant_replacement` | 替换字面量/常量 |
| `statement_deletion` | 删除一条语句 |
| `relational_operator` | 改变比较符（`>` ↔ `>=`） |
| `branch_swap` | 交换条件分支 |
| `return_value` | 返回空值/默认值/错误值 |
| `boundary_shift` | 边界偏移（+1 / −1） |
| `condition_negation` | 条件取反 |
| `other` | 其它（须在 `mutation_description` 写清具体改法，≥20 字） |

**等价变异体**：有些变异不改变程序语义（例如改动死代码），任何测试都杀不死它。这是变异测试领域的经典难题，业界承认其存在。所以允许声明 `kind: "equivalent_mutant"` 并附 `equivalence_reason`（≥20 字），但**占比上限 10%**——超过就说明在用等价变异体掩盖反证缺失。声明为等价变异体的行为不计入「有效逐项反证」计数。

### 测试坏味道清单（写完自查）

业界成熟的 test smells，写完测试后逐项对照：

| 坏味道 | 表现 | 为什么有害 |
| --- | --- | --- |
| Fragile Test | 断言绑定内部函数名、私有属性、临时文件命名、日志措辞 | 换个正确实现就挂，制造假阴性 |
| Assertion Roulette | 一个函数堆大量无消息断言，或一条 `assert` 用 `and` 串联多维度 | 失败时不知道是哪一条挂了 |
| Eager Test | 一个函数断言多个不相关行为 | 职责不清，无法映射到题面单条规则 |
| Conditional Test Logic | 测试体内有 `if` / `try` / 循环内断言 | 断言可能被静默跳过，测试假通过 |
| Mystery Guest | 依赖外部文件/数据但函数内看不出含义 | 读者无法独立理解测试 |
| Weak Assertion | 只断言「存在/非空/能打开」 | 抓不到实际错误 |
| Duplication | 断言块大量复制粘贴 | 改一处要改十处，易漏改 |
| Test Order Dependency | 靠前一个测试留下的状态才能通过 | 单独运行失败，且掩盖真实缺陷 |

这些已由 `scripts/check_test_quality.py` 静态检查覆盖（断言下沉、条件逻辑、脆弱断言、命名、共享路径、自比较、docstring 锚定）。静态检查只能拦形状，语义仍需人工读一遍。

### 结构化输出：按四层拆

不要用一个 `test_schema` 代表全部契约：

1. **对象集合**：文件 / sheet / 表 / JSON 键的集合是否精确，是否允许额外对象
2. **结构定义**：名称与顺序、字段/列集合、声明类型、约束（`NOT NULL` / 主键 / `UNIQUE` / 外键）
3. **运行时数据**：实际存储类型、JSON 类型（**特别注意 bool 与整数**）、null / 空串、值域、格式、跨字段关系
4. **序列化外观**：编码、紧凑格式、键顺序、尾换行、字节稳定、文件权限——**题面要求时才检查，未规定则不得锁死**

---

## 强制工作流：从题面到零缺口覆盖

写测试前还必须读取 `behavior_coverage_catalog.md`。原子拆解负责从题面正向枚举，覆盖目录负责按常见失败面反向查漏；两者缺一不可。

### 测试生成不可逆顺序

最终业务测试及其断言必须遵循 `冻结 instruction → 第一遍逐字矩阵 → 按矩阵写 tests → 第二遍双向复读 → strict audit`，不得调换：

1. `instruction.md` 未保存为本轮最终磁盘版本时，只能记录测试意图，不能编写或保留所谓最终业务 tests。
2. 第一遍必须逐字逐句读取整份最终题面，并在写任何最终业务测试代码前完成原子 behavior、原文位置、fixture、合法对照、直接断言、反例和计划测试/`case_id`。矩阵是测试实现的输入，不是 tests 写完后补交的说明。
3. tests 只能逐行实现矩阵；每完成一项立即回填实际注册名、稳定 `case_id` 和最终断言。不得从参考解、starter、旧题面、常识或测试便利反推隐藏契约。
4. 综合 case 只补充多行为交互，不得替代各原子行为的最小区分测试，也不得用一个宽泛测试名承接尚未拆开的复合句。
5. tests 完成后必须再次逐字读取整份题面，再逐个读取全部测试 fixture 和每条断言。任一题面、fixture、入口、注册或断言变化都会打破冻结：题面变化回到第 1 步，其它 tests 变化至少重做第 5 步；禁止只看 diff。
6. 两遍真实完成且哈希更新后才允许设置两个 reviewed 标志并执行 `contract_audit.py --strict`。自动扫描只能辅助找漏，不能代替两遍人工阅读。

### 双遍人工审题顺序

- **第一遍必须发生在编写 tests 之前**：直接打开磁盘上的最终 `instruction.md`，从首行读到末行。逐句判断是不可判定的背景说明，还是一个或多个可独立失败的公开行为；后者必须全部进入矩阵。不能用关键词扫描、自动抽取、旧矩阵或只读改动 diff 代替。
- **第二遍必须发生在 tests 全部生成之后**：再次从首行读到末行，逐项确认题面中的每个场景、字段、限定词、边界、分支和失败副作用都有 fixture、已注册测试/`case_id` 与直接断言；再反向阅读每个测试，删除或收窄找不到题面依据的断言。
- 两遍真实完成后，矩阵才可写入 `reviewed_instruction_word_by_word: true` 和 `reviewed_tests_after_authoring: true`。任一题面、fixture、测试入口或断言变化后，第二个标志立即失效，必须重新完成第二遍；题面变化还会使第一个标志失效。

### 1. 先拆原子行为

以最终 `instruction.md` 为唯一范围，逐句提取所有能判定对错的要求。拆分单位不是段落或功能模块，而是“可以单独写错、其他行为仍然正确”的最小行为。例如“只处理第一层中扩展名精确为 `.json` 的普通文件，其它目录项忽略”至少包含：只看第一层、扩展名大小写精确、必须是普通文件、目录/软链/其它扩展名忽略。任何一项都可能单独实现错误，因此不能合成一行“文件过滤已覆盖”。

必须扫描这些容易遗漏的词及其同义表达：`只`、`仅`、`恰好`、`精确`、`不得`、`忽略`、`仍然`、`不计入`、`不回退`、`保持不变`、`全部清理`、`按……顺序`、`优先`、`超时`、`并发`、`重复运行`。还要逐项拆开枚举值、禁止格式、输出字段、表结构、计数来源、状态优先级和失败后的每个不变量。

字段契约必须按等价类拆开。例如“1 到 100 的 JSON 整数，布尔值不算整数”至少包含：接受两个边界、拒绝边界外值、拒绝浮点数、字符串、布尔值和 null。表 schema 至少拆分表集合、列集合、列类型及关键约束；原子发布至少拆分验证失败、发布阶段失败、旧输出保持和临时文件清理。

### 契约预算

每个硬要求都需要 fixture、断言和反证。原子行为超过 40 项时先删减不影响业务目标的格式限制；确需保留则完整测试，不能把复杂题面本身当作 L3-L4 难度。测试函数数量不是覆盖率，综合测试数量也不能代替行为数量。

默认 L3-L4 题还要单独审核三个核心难点簇：每簇至少两个方向不同的定向 case，且至少一个组合 case 同时经过两个以上难点。组合 case 不能代替各簇的最小 case；各簇的最小 case 也不能代替组合影响。NOP/初始程序的完整测试输出必须能看到三个难点簇分别失败，若测试遇到第一个失败就停止，应改为继续收集全部 case 或分别运行三簇测试。

### 2. 建立临时行为覆盖矩阵

矩阵放在项目目录外，使用 JSON 以便自动审计；提交前删除。基本格式：

```json
{
  "version": 2,
  "target_difficulty": "L3-L4",
  "core_challenges": [
    {
      "id": "CORE-1",
      "capability": "独立核心能力",
      "initial_defect": "初始实现中可观察的缺陷",
      "direct_tests": ["test_core_case_a", "test_core_case_b"],
      "counterexamples": "能击穿最小错误实现的反例",
      "combination_case": "test_cross_core_combination"
    }
  ],
  "instruction_sha256": "最终 instruction.md 的 SHA-256",
  "tests_sha256": "最终 tests/test_outputs.py 的 SHA-256",
  "oracle_stdout_sha256": "本次 Oracle verifier/test-stdout.txt 的 SHA-256",
  "reviewed_instruction_word_by_word": true,
  "reviewed_tests_after_authoring": true,
  "reviewed_atomicity": true,
  "reviewed_category_mapping": true,
  "coverage_packages": {
    "json_text": {"applicable": true, "behavior_ids": ["JSON-01"]},
    "filesystem": {"applicable": false, "reason": "题目不扫描文件系统候选"},
    "database": {"applicable": false, "reason": "题目不读取或生成数据库"},
    "time_selection": {"applicable": false, "reason": "没有时间或优先级选择契约"},
    "atomic_publish": {"applicable": true, "behavior_ids": ["PUB-01"]},
    "http_network": {"applicable": false, "reason": "没有网络服务"},
    "initial_baseline": {"applicable": true, "behavior_ids": ["BASE-01"]}
  },
  "behaviors": [
    {
      "id": "PUB-01",
      "location": "输出与失败恢复第 2 段",
      "source_text": "替换失败时保持旧输出不变。",
      "behavior": "目标替换失败不改变旧输出",
      "category": "atomic_publish",
      "fixture": "旧输出 + 不可写父目录 + 可成功处理的输入",
      "test_name": "test_replace_failure_preserves_old_output",
      "case_id": "PUB-01",
      "assertion": "非零退出；旧输出字节和类型不变；无临时文件",
      "counterexample": "允许程序运行至真实发布步骤后制造替换失败",
      "mutation": "绕过发布失败后的恢复分支"
    }
  ]
}
```

行为 `id` 必须匹配 `[A-Z][A-Z0-9_-]*-[0-9]{2,}`，例如 `JSON-01`、`FILE-03`、`PUB-01`、`BASE-01`；`B001`、纯数字或无连字符 ID 均不合法。该 ID 在 `behaviors`、`coverage_packages.*.behavior_ids` 与逐项反证 JSONL 的 `behavior_id` 中必须完全一致。

`case_id` 在多个行为复用参数化测试时必填，并须稳定打印到 Oracle 与反证 stdout。普通一行为一个测试函数时可以省略。

逐项反证证据使用 JSONL，每行一项：

```json
{"behavior_id":"PUB-01","test_name":"test_replace_failure_preserves_old_output","kind":"isolated_mutation","mutation_description":"禁用第二个目标安装失败后的旧输出恢复","mutation_sha256":"64 位小写 SHA-256","exit_code":1,"output_file":"mutation-PUB-01.txt"}
```

`kind` 只允许 `isolated_mutation` 或 `counterexample_impl`。`mutation_sha256` 是实际变异实现或补丁的 SHA-256，不是输出文件哈希；`output_file` 相对 JSONL 所在目录，必须每个 behavior 独立，保存真实命令输出，并包含映射测试或 case ID 的 `FAIL`/`ERROR`。NOP、未修改 starter、Oracle/NOP 整体 trial 输出都不是逐项反证。不能只写结论，也不能把同一份失败日志登记给多项行为。

人工工作时也可用下表理解每行含义：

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

同一个测试映射多个行为时，每个行为都必须有不等于测试名且彼此唯一的稳定 `case_id`，Oracle 输出逐项显示 PASS，反证输出逐项显示 FAIL。`test_invalid_fields`、`test_schema_validation`、`test_atomic_failure`、`test_gateway_errors` 等宽泛名称不能在没有 case ID 的情况下承接大量规则。

自动脚本只能标出高风险句和检查证据结构，不能替代语义判断。矩阵生成后必须人工完成两项复核并在顶层记录 `reviewed_atomicity: true` 与 `reviewed_category_mapping: true`：一是复合句、枚举、优先级和失败不变量是否拆到可独立失败；二是 category、fixture、测试和断言是否语义一致。禁止用入口可运行性测试兜底未知行为，或仅因测试执行过某段代码就建立映射。

### 结构化 schema 的字段级审计

“键恰好为”“字段恰好为”“三种结构之一”“结果完全一致”这类文字必须进一步展开，不能只登记一个“schema 合法”行为。对每个对象层级分别列清：完整合法对象、每个必填字段缺失、额外字段、该层和每个嵌套对象的重复键、每个字段的错误 JSON 类型、数值等于边界与最小越界、字符串/枚举的合法和非法值，以及适用的跨字段关系。顶层 envelope、数组元素、嵌套 constraint、持久化 record、record 内的 result variant、certificate/blocked_by 和最终输出对象都要单独检查。

联合结果结构必须按每个状态分支建矩阵。测试 `status` 为未知值、测试 record 顶层额外字段，不能代表 `sat`、`unsat`、`blocked` 内部字段的缺失/额外/类型/序列语义；缓存结构校验与缓存复用校验也要分开，分别验证“结构合法但陈旧/错误不复用”和“结构非法在最长前缀处停止”。复用反例至少覆盖每个 result variant，不能只构造一个 `sat` 错误结果。

每个字段族至少需要一个只违反该维度的反例实现：删除某个字段校验、允许某个嵌套 extra/duplicate key、放宽某个类型或某个边界、跳过某个 result variant 的字段比较。一个 `bad_payloads` 列表、一条综合测试或一次关闭整个 schema 校验的 mutation，只能证明其中实际触发的维度，不能向同一行为下的其它字段外推。`behavior_in_tests` 的 `N/N` 是登记和证据数量一致的必要条件，不是字段级完整覆盖的证明；交付前必须保留一份人工核对的 schema 维度清单，并以真实变异输出逐项闭合。

### 3. 用反例证明测试有区分力

“正确实现通过”只能证明兼容，不能证明测试能发现错误。对矩阵每一行，在任务的隔离副本中临时制造一个最小错误，例如放宽精确匹配、删除一次计数、颠倒一层优先级、跳过回滚、改错一个字段或禁用锁，然后只运行映射测试并确认失败。恢复隔离副本后再处理下一项，不得改动最终交付目录。

若无法方便修改参考实现，可以制作一个只违反该行为的替代入口；关键是必须真实运行并得到失败结果，不能用“理论上会失败”代替。多个行为共用同一个错误改动时，只有能从测试输出明确看到每个对应断言分别失败，才可分别计为有效。

#### 单故障归因

负例测试的失败必须能归因到映射行为，而不是被另一个更早的校验抢先拒绝。每个 case 从同一份已知合法基线重新构造，原则上只引入一个非法维度；参数化循环每轮都重新加载基线，不得在上一轮变异后的对象上继续修改。若业务上必须组合多个条件，先为各单项建立独立 case，再把组合作为额外交互测试，不能用组合失败替代单项证据。

拒绝类规则还要配最近的合法对照：范围检查同时验证边界值可接受和最小越界被拒绝；枚举检查至少验证每个合法分支能运行；类型检查验证允许类型确实成功。只有非法输入失败会放过“无论输入是什么都失败”的实现，也无法判断失败来自目标规则还是无关前置条件。

测试输出若没有稳定错误码或公开错误分类，不要靠 stderr 私有文案证明归因。应通过最小化 fixture、合法对照和隔离变异共同证明；若题面公开了错误分类，再直接断言该公开字段。

#### 完整对象与选中子集

当流程分成“枚举/声明全部对象 → 全局校验 → 选择目标子集 → 业务处理”时，四层必须分开测试：

- 合法但未选中的对象不进入结果；
- 未选中对象的结构错误仍会被发现；
- 未选中对象的文件类型、摘要、引用或权限错误仍会被发现；
- 图、依赖、唯一性、环、分叉或连续性等全局不变量在目标路径之外违反时仍会失败。

只破坏最终选中对象，无法证明实现确实校验了全体；只检查未选对象不进入结果，也无法证明它在进入选择前完成了必要校验。矩阵中应分别记录“全局校验范围”和“业务参与范围”，避免把二者合并成一个综合 case。

### 原子发布的反证要求

题面出现“原子替换”“失败保持不变”时，输入校验失败不能代替发布失败。必须让正确输入运行到发布阶段，再用非 root 用户和不可写父目录、只读挂载、容量限制、目标类型冲突或独立故障包装器制造至少一个真实失败。直接断言至少包括：非零退出、旧输出字节不变、目录项类型不变、输入未改写、无临时或备份残留。只看到源码使用 `os.replace` 不算证据。

### 4. 正向、反向和入口三重核对

- 正向：完整参考解运行所有测试，矩阵每项对应测试均 PASS。
- 反向：逐项临时破坏行为，映射测试均出现预期 FAIL。
- 入口：从真实 verifier stdout 核对所有测试名都出现；定义但未注册、被提前退出跳过、动态生成但未收集的测试均按未覆盖处理。

NOP=0 只说明初始环境整体失败，不能替代逐项反证。反证证据必须来自有明确身份的隔离变异或单行为错误实现；即使 NOP stdout 中恰好出现对应测试失败，也不得登记为 mutation evidence。固定样例的 golden 全量比较也只能兜底，不能替代矩阵中的直接断言。

#### 反证证据格式（必填字段）

逐项反证写成 JSONL，每个行为一行。**字段全部是必填**，缺一项即判无效：

| 字段 | 说明 |
| --- | --- |
| `behavior_id` | 对应矩阵中的行为 ID |
| `test_name` | 必须是矩阵中登记的测试名 |
| `kind` | `isolated_mutation` / `counterexample_impl` / `equivalent_mutant`（NOP/starter 输出无效） |
| `mutation_description` | 具体说明改了什么（≥8 字符；算子为 `other` 时 ≥20 字符） |
| `mutation_operator` | 变异算子，取自固定词表（见「变异算子」一节） |
| `mutation_target` | 被变异文件相对题目目录的路径 |
| `mutation_patch` | **unified diff 文本**（必须含 `---` / `+++` 头） |
| `mutation_sha256` | **应用补丁后** `mutation_target` 的 SHA-256 |
| `exit_code` | 反证命令的真实非零退出码（`equivalent_mutant` 不需要） |
| `output_file` | 独立输出文件路径（相对 JSONL 所在目录；`equivalent_mutant` 不需要） |
| `equivalence_reason` | 仅 `equivalent_mutant` 需要，≥20 字说明为何该变异不改变语义 |

```json
{"behavior_id":"JSON-01","test_name":"test_rejects_duplicate_top_level_key","kind":"isolated_mutation","mutation_description":"删除顶层重复键检测，使重复键被静默接受","mutation_operator":"statement_deletion","mutation_target":"solution/solve.py","mutation_patch":"--- a/solution/solve.py\n+++ b/solution/solve.py\n@@ -12,3 +12,3 @@\n-    if duplicate:\n-        raise ValueError(\"duplicate key\")\n+    pass\n","mutation_sha256":"3f2a…","exit_code":1,"output_file":"mut-JSON-01.txt"}
```

**门禁会做什么**：把题目复制到临时目录 → 用 `patch --batch -p1`（失败则 `-p0`）实际应用 `mutation_patch` → 核对 `mutation_target` 的 SHA-256 是否等于 `mutation_sha256`。补丁不可应用或哈希不符，该条反证直接判无效。

**为什么必须提供补丁**：`exit_code`、`output_file`、`mutation_sha256` 都是出题人自己写的。只校验这些字段自洽，等于完全信任自述 —— 手写一个含 `FAIL` 字样的文本就能通过。补丁让"这条变异确实存在且确实作用在该文件上"变成可验证的事实。

**抽样重跑**：evidence/final 阶段门禁还会随机抽 3 条反证（`--recheck-mutations`，用系统随机源，事前不可预测），真实应用变异后跑一次 Oracle trial，要求 `reward != 1.0`。这是证明"该变异真的能击穿验收"的唯一手段。抽样重跑较慢，但正是它让"编造反证"从稳赢变成赌博。

### 选择与计数的组合反例

题面同时存在“先按优先级选最终记录”和“对淘汰记录计数”时，两条候选不足以证明计数口径。至少加入一个三候选以上 fixture，使扫描过程中的暂时胜者发生两次或以上变化，并让淘汰记录同时包含：与最终胜者业务字段完全相同的记录、与最终胜者不同的记录、选择键并列时靠下一层规则决胜的记录。直接断言最终胜者以及相对最终胜者计算的每个计数，防止实现逐条与当时胜者比较而多计或漏计。

### 目录项类型与阶段故障矩阵

凡题面约束某个输入或旧输出的目录项类型，都要按“路径 × 类型”列矩阵。对每个受约束路径判断 missing、regular file、directory、symlink、broken symlink 和可构造的其它类型（如 FIFO）是否适用，并分别测试；不能只测数据库软链后宣称所有目录项类型已覆盖。多目标发布还要覆盖旧目标类型不同的组合。

失败恢复按真实执行阶段拆解：输入打开、临时创建、写入、flush/fsync、旧目标备份、首个目标安装、中间目标安装、末个目标安装和清理。只登记题面实际承诺的阶段，但每个适用阶段都必须用正确输入运行到该点后注入失败。每项直接核对退出码、各旧输出的 `lstat` 类型、软链目标、普通文件字节或目录树、输入摘要、权限（题面要求时）以及临时/备份残留。只用 `read_bytes()` 无法证明目录或软链类型保持。

完成三重核对后运行：

```bash
python3 scripts/check_behavior_coverage.py <task_dir> \
  --matrix "$WORK/evidence/coverage-matrix.json" \
  --oracle-stdout /path/to/oracle/verifier/test-stdout.txt \
  --mutation-evidence "$WORK/evidence/mutations.jsonl"
```

退出码不是 0 时不得交付。

### 5. 变更即失效

题面、参考解、fixture、测试入口或断言发生变更后，受影响矩阵项的旧证据立即失效。最终 Harbor 验证之后必须再逐句扫描一次题面；发现无法可靠测试的要求，应改写成可观察契约或删除，不能带着未验证承诺交付。

Oracle 与 NOP 还必须属于同一份最终题目。运行后比较 Harbor 记录的 task checksum；若不同，说明两次 trial 之间发生了源码修改、基线更新、缓存文件生成或目录清理，二者不能组成交付证据。清理目录后重新运行，直到 Oracle reward 严格等于 1.0、NOP reward 严格等于 0.0 且 checksum 相同；加权评分下的任何 NOP 正分也不能放行。需要部分分时，只能用与题面核心能力一致的自然准入门槛，禁止固定扣除基线分、识别 NOP 身份或设置无关失败。

加权评分还要单独做函数级审计：权重和严格为 1，全部通过为 1，评分对通过集合单调；核心测试不得逐项一票否决。核心数 `k` 较小时穷举全部 `2^k` 个组合，至少断言 NOP、全通过、分别单缺失和分别单通过。若采用封顶，封顶差额必须与公开能力重要性相称，不能让一个低权重失败把接近满分清零。评分断言应直接放进 scorer 或独立回归脚本，不能只写在说明文档中。

### 6. 四类跨场景遗漏扫描

完成题面原子化后，再按以下维度反向扫描。它们经常隐藏在一句复合要求中，不能因为实现代码存在相应判断或固定基线碰巧覆盖就登记为已测。

#### 范围与容量

每个 `<=`、`<`、`>=`、`>`、区间、最大长度、文件大小、记录数、超时或资源限制，分别构造等于边界、最小越界和必要的另一侧。测试应生成真实对象达到目标值，并直接断言接受/拒绝行为。例如总大小上限应构造“恰好上限”和“上限加最小单位”，不能用远小于/远大于的两个普通样例代替。

#### 外层路径与内层对象类型

文件系统路径按 missing、regular、directory、symlink、broken symlink、FIFO/其它可构造类型展开。ZIP/tar/镜像/数据库等容器格式若自身携带对象类型，还要对内部成员再做同样的语义拆分；验证外层路径是普通文件，不能证明内部成员也是普通文件。fixture 必须真实创建该目录项或成员类型，静态搜索 `is_file()`、`S_ISREG` 等调用不算证据。

#### 输出字段的来源与序列语义

题面要求输出字段逐项来自输入、保持顺序、保留重复项或精确复制时，fixture 要故意使用与自然排序不同的顺序、重复元素和可区分值。断言必须比较序列本身；转成集合、排序后比较、只查字段存在，都会放过擅自排序、去重或重建默认值的错误实现。输出 schema、字段来源、顺序和重复语义是可独立失败的行为，应分开映射。

#### 生成数据的字节确定性

固定随机 seed 不能固定归档成员时间戳、权限、顺序、压缩参数、JSON 序列化、locale 或 timezone。凡测试固定摘要、golden 或由生成制品派生的 lock/index，先在两个独立无缓存环境各生成一次并比较文件清单与 SHA-256。若不同，先修生成器；禁止只把测试中的期望哈希更新为某次构建结果。生成器变化后，旧 golden、Oracle stdout 和变异证据全部失效。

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
- 这个综合 fixture 只负责组合回归；其中每个可独立失败的格式、过滤和计数规则仍须有独立测试或稳定 case ID、直接断言和逐项反证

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
set -euo pipefail

LOG_DIR=/logs/verifier
REWARD_FILE="$LOG_DIR/reward.txt"
TEST_LOG="$LOG_DIR/test-stdout.txt"
completed=0
mkdir -p "$LOG_DIR"

write_reward() {
  local value="$1"
  chmod 0644 "$REWARD_FILE" 2>/dev/null || true
  printf '%s\n' "$value" > "$REWARD_FILE"
  chmod 0444 "$REWARD_FILE"
}

on_exit() {
  if [ "$completed" -ne 1 ]; then
    write_reward 0.000
  fi
}
on_signal() {
  write_reward 0.000
  completed=1
  exit 0
}

# 在任何测试工作前覆盖旧 reward，避免异常/外层超时暴露上次结果。
write_reward 0.000
trap on_exit EXIT
trap on_signal INT TERM HUP

# 该硬 timeout 必须明显短于 task.toml 的 verifier.timeout_sec。
set +e
timeout --signal=TERM --kill-after=10s 300s \
  python3 -u /tests/test_outputs.py 2>&1 | tee "$TEST_LOG"
RC=${PIPESTATUS[0]}
set -e

if [ "$RC" -eq 0 ]; then
  write_reward 1.000
else
  write_reward 0.000
fi
completed=1
exit 0
```

**关键点**：
- 不留 canary 或任何直接解释 starter 缺陷的注释。
- 在运行测试前先覆盖 reward 为 0，并同时设置 EXIT 与信号兜底。
- 测试进程有外层硬 timeout；测试代码里的每个直接 subprocess 还要有更短的局部 timeout。
- 外层硬 timeout 必须给子进程终止、清理和最终写 0 留出余量。
- 只有测试完整结束并成功算分后才能覆盖最终 reward；连续运行不能复用旧日志或 reward。
- 写 reward 后立即 `chmod 0444`，并使用 `set -euo pipefail`。

---

## 检查清单

写完 tests 后自查：

- [ ] 有 `test_convert_script_exists` 和 `test_convert_script_runnable`（如果 instruction 要求脚本路径）
- [ ] `test_convert_script_runnable` 先 `os.remove` 再 `subprocess.run`
- [ ] instruction 列出的**每个结构性要求**都有对应的独立 test 函数
- [ ] 建立 Prompt→Tests 覆盖清单；instruction 中每条可判定硬规则都有名称自解释且已注册的 test，不能只靠综合测试间接覆盖
- [ ] 七个场景覆盖包逐项声明适用性；适用包的边界均已进入 JSON 矩阵
- [ ] 每个数值、容量、长度、数量和时间范围都覆盖等于边界与最小越界，并使用真实达到边界的对象
- [ ] 文件系统外层路径和归档/镜像/数据库内层对象类型分别展开；外层普通文件测试没有被用来代替内部普通成员测试
- [ ] 逐项复制、保序、重复项保留和输入来源字段使用非规范顺序/重复项直接比较，未退化为集合或排序后比较
- [ ] 最终 instruction 已按“可独立失败”粒度拆成行为覆盖矩阵，复合句、枚举项、否定式要求、优先级各层和失败不变量均没有合并漏项
- [ ] 矩阵每行都有区分性 fixture、直接断言、真实入口中的测试名称和正向 PASS 证据
- [ ] 矩阵每行都做过隔离反证：临时破坏该行为后映射测试实际 FAIL；不能用推测或 NOP 总结果代替
- [ ] 从最终 verifier stdout 反向核对矩阵中的全部测试都实际执行，没有只定义未注册、前序失败后跳过或 helper 无断言
- [ ] 参数化测试为每个原子行为打印稳定 case ID；一个宽泛测试名没有承接未区分的异构规则
- [ ] 文件过滤、空主键忽略、特殊计数口径、无效候选不回退等否定式规则分别有“错误实现会产生不同结果”的 fixture 和断言
- [ ] 严格格式的选择键（如更新时间、对账时间）与可多格式解析的业务时间分别测试；fixture 至少包含一个宽松解析器会错误接受的值（斜杠日期或缺少补零）
- [ ] 一条记录可以同时触发多项质量问题时，fixture 必须逐项断言所有相关计数；不能因为第一个失败字段提前 `continue` 而漏记其余异常
- [ ] test 函数名自解释（`test_xxx_yyy` 不是 `test_1` `test_2`）
- [ ] 如果场景涉及脏数据，有 `test_dirty_formats_and_repeatability` 或类似的覆盖
- [ ] 有幂等性测试（连续跑两次结果一致）
- [ ] 有 golden 整体对比作为兜底
- [ ] 确定性初始数据的完整结果已核对全部业务结构和关键值，不只检查输出存在
- [ ] 程序生成制品已在两个独立无缓存环境中比较文件集合与 SHA-256；固定 seed 之外的字节元数据已固定
- [ ] 原子发布题真实注入了发布阶段失败，并核对旧输出类型/字节、输入和临时文件不变量
- [ ] 无冗余测试（每个测试都需要 agent 真的动手才能通过）
- [ ] `check_behavior_coverage.py` 使用最终文件哈希、Oracle stdout 和逐项反证 JSONL 运行通过
- [ ] Harbor Oracle 跑过且 reward = 1.0，stdout 中矩阵全部测试为 PASS；NOP 跑过且 reward = 0.0。每个行为的反向 FAIL 证据来自隔离反证，不要求初始实现必然在每一项都失败
- [ ] verifier 在任何测试前覆盖 reward 为 0，注册 EXIT/信号兜底；所有直接 subprocess 有局部 timeout，外层硬 timeout 小于 verifier 总 timeout
- [ ] 加权评分权重和为 1、对通过集合单调、全通过为 1；核心组合已穷举或完整覆盖，单个低权重核心失败不会清零
- [ ] agent 可见 starter 已逐文件清除 Known issue、BUG/FIXME/TODO: fix、正确公式、故障函数和特殊测试值等泄题提示
- [ ] 最终 Oracle 与 NOP 的 task checksum/内容哈希一致；任何清理或文件变化后均已重跑
