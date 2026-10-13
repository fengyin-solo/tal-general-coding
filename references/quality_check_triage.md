# 质检结果分流与行为可达性复核

本文件在收到完整质检 JSON、JSON 片段、平台文字或截图转录时读取。用户只给打回原因也足以开始，不要求补齐完整报告。先按 `repair_scope_expansion.md` 扩展同根因、同类契约和相邻边界，再用最小实验确认测试是否真的证明公开行为；避免盲目重做无关产物，但不得把点名样例当作修复范围上限。

## 1. 先按结果分流

把报告整理成“维度 / outcome / 可复现证据 / 本地或平台动作”四列，只处理 `outcome=fail`：

- `behavior_in_tests`：本地 tests、fixture、断言和行为矩阵；重点检查目标分支是否可达。
- `package_format_compliance`、`pinned_dependencies`、`task_config_compliance`、`file_reference_mentioned`、`typos`：先做静态路径、结构化 TOML 和无缓存 Docker 构建。若报 `unsupported_schema_version`，直接检查顶层 `schema_version >= 1.3` 且不是遗留 `version` 别名；若平台 Oracle 构建失败，必须额外做 `linux/amd64` 构建，检查 deb/原生二进制是否按 `dpkg --print-architecture` 选择，不能只以 Apple Silicon 本地 arm64 Oracle 为准。
- `structured_data_schema`、`behavior_in_task_description`：逐字段对照 instruction 和输出解析；不要用“文件可打开”代替 schema 证据。
- `anti_cheating_measures`、`hardcoded_solution`、`tests_or_solution_in_image`、`test_deps_in_image`、`non_terminating_processes`：检查镜像边界、入口依赖和进程生命周期，不要因行为测试失败而修改这些已通过项。
- `configured_users_available`、`internet_access_required`、`informative_test_structure`：仅在报告明确失败时处理，保留已有配置和测试组织。
- T1/平台测评报告 `Agent execution timed out after N seconds`：这是完成性 fail，不是 Oracle fail。先核对 `task.toml [agent].timeout_sec` 是否为 3600，再用同一 agent/模型跑完成性 trial；必须确认 `exception_info.exception_type != AgentTimeoutError`，不能只看 verifier reward。3600 秒仍超时时，应缩小任务或改善契约。

报告中全部为 `pass` 的维度视为回归基线。除非本次修复直接影响它们，否则不改其实现；任何文件改动仍会使旧 evidence 失效，必须从受影响阶段重跑。

## 2. `behavior_in_tests` 的最小证明模板

测试数量、Oracle reward 或源码中存在校验代码都不是行为证据。每个被质疑行为至少需要以下链条：

1. 从干净合法基线构造 fixture，只引入当前行为的一个变化；另有最近合法对照。
2. 明确记录测试实际进入的分支或状态。对恢复、回滚、幂等等状态行为，不能只比较最终对象。
3. 断言直接观察题面结果，并能让常见错误实现产生不同结果。
4. 用隔离的单行为错误实现运行同一测试，确认该测试非零失败。

### 题面逐字对照

把最终 `instruction.md` 当作唯一业务契约，按原文顺序建立清单：每个句子的每个条件、范围、字段、顺序要求、否定词和失败副作用都必须落到测试或唯一 `case_id`。测试不能因为参考实现这样做、测试更容易写或“通常应该如此”而增加隐藏断言；反向审计找不到题面原文或必然外部不变量的断言，应删除或收窄。题面、测试、fixture 或参考实现变更后，旧矩阵和 evidence 一律作废。

### 有效检查点恢复

恢复测试必须证明“检查点被消费”，而不是证明“检查点文件存在”或“无效时能回退”：

- 生成中间状态时，最终运行的配置原始字节必须完全相同；`steps`、粒子、边界等任一字段改变都会改变 `config_sha256`，不能拿这种文件直接当有效检查点。
- 独立重算 `config_sha256`、`state_sha256`、种子、步数、粒子 ID 和字段类型，先确认 fixture 本身合法。
- 选择一个会改变最终可观察结果的合法中间状态；直接断言恢复后的初始诊断、起始粒子状态或最终状态使用了该状态。
- 增加一个“同一状态摘要但故意不使用检查点/无条件回退”的对照，或者篡改粒子状态并同步摘要后断言结果发生变化，击穿无条件回退实现。
- 另外保留摘要错误、字段错误等无效检查点用例，确认它们仍按题面回退；有效恢复和无效回退必须是两条独立证据。

### 多目标发布失败

若题面声明发布失败恢复，至少分别验证：首个目标替换失败；首个目标已替换后后续目标失败。后者必须比较所有旧目标的原始字节、题面约束的目录项类型和声明的临时文件清理。输入解析失败不能代替发布阶段故障。故障注入应使用不可写目录、权限或目标类型冲突等外部条件，不绑定 `os.replace`、导入钩子、环境变量或私有临时文件名。

### 严格 schema 与解析

按“对象集合、字段集合、字段类型、值域/格式、摘要/跨字段关系、原始序列化字节”建立小矩阵。每个拒绝项从同一合法基线独立变异，并配一个最近合法值；顶层重复键、嵌套重复键、非法 UTF-8、缺字段、额外字段和布尔冒充整数不能由一个综合样例代替。

## 3. 修复后的高效回归顺序

1. 先运行映射到修改行为的定向测试，确认新 fixture 真正区分正确实现和回退/错误实现。
2. 更新 instruction/tests 哈希和目录外 coverage matrix，运行 `contract_audit.py --strict`。
3. 无缓存构建并运行完整 verifier；确认 stdout 中每个新增测试实际执行。
4. 运行 `check_submission.py`、`check_authenticity.py`，再按可用性运行 Oracle、NOP 和逐项 mutation evidence。
5. 只有在所有证据来自同一最终快照时，才继续 `task_quality_gate.py --stage final`；不能把旧 Oracle、NOP 或反证日志拼接到新版本。

## 4. 返修结论模板

逐项报告：打回原因、真实复现命令与结果、直接修复、同根因检查、同类契约检查、相邻边界检查、verifier/scorer 回归，以及来自同一最终快照的门禁证据。未复现的现象必须明确写“未复现”并附实际结果；没有真实运行证据时不得声称覆盖完整或返修完成。
