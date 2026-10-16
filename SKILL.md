---
name: tal-general-coding
description: Talents AI 平台 General coding / Env Zero 出题助手。基于 Terminal-Bench 2.0 / Harbor 标准设计自然、可信且可验证的评测题目，覆盖题目设计、数据生成、oracle、verifier、平台四件套、网页填写、项目验收和质检修复。当用户需要出 General coding 题、生成或填写 Prompt/环境思路/测试思路/参考解思路、检查实际运行结果或修复 quality_check fail 时使用。
---

# Talents General Coding 出题助手

给 Talents AI 平台出 **General coding（Env Zero）** 题，基于 **Terminal-Bench 2.0 / Harbor 标准**。目标是设计能难倒当前大模型的真实任务——故障现场、复杂部署、多源脏数据处理——评估 LLM Agent 在受限 Linux 终端下的操作能力。

- **结算**：L1=400 / L2=500 / **L3=600 元**（难度与金额绑定；以平台《General Coding（第二期）说明》为准，本地旧笔记的 600/700/800 已作废）
- **时效**：领题后 **96 小时内必须提交**
- **完成判据**：终端输出 `QUALITY_GATE_PASSED: stage=final`。其它任何形式的「应该没问题」都不算完成

## 本地环境

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
```

`local_env.sh` 会自定位并导出 `TAL_SKILL_ROOT`（本 skill 根目录）、`TAL_HARBOR_ROOT`（Harbor 0.5.0）、`TAL_UV_BIN`、`TAL_AGENTIC_TASK_ROOT`、`TAL_GENERAL_CODING_CACHE`。路径含空格与中文，**始终加双引号**。子命令是单数 `harbor trial start`。命令速查、`start-env` 交互调试与 checksum 计算见 [`references/local_environment.md`](references/local_environment.md)。

## 项目布局（交付区 / 过程区）

```text
<project>/
├── tasks/<task>/        交付物：题目包（Harbor dirhash 只覆盖这一层）
├── work/<task>/         过程文件：与题目一一对应，可整目录删除
│   ├── evidence/        coverage-matrix.json、mutations.jsonl、oracle/ nop/ agent/ t1-3600/
│   ├── data/            --dataset-root 生成数据
│   ├── gates/           <task>-authenticity.json、<task>-dataset-profile.json、<task>-manifest.json
│   └── notes/           人写记录：ai-style-review.md、确定性证据、阶段日志
├── review/<task>/       审核 skill 产物
└── inbox/               外部下载件（zip、参考包）
```

- 过程文件不进项目根、不进题目目录。题目目录内任何改动都会改变 Harbor dirhash（实测删一个 `.DS_Store` 就变了），证据必须放在目录外。
- **整体移动 / 改名题目目录不影响 checksum**（实测同一目录搬到 `tasks/` 后 `Task.checksum` 完全一致），所以可以放心把题目收进 `tasks/`。
- 目录解析不手写：`WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "$TASK" --init)"`；解析顺序 `--work-dir` → `$TAL_WORK_ROOT` → `tasks/<task>` 布局 → 平铺布局（旧项目）。
- 一次性临时文件仍可用 `/tmp`，但需要跨阶段复用的证据必须落在 `work/<task>/`；两者都不得落项目根。
- 门禁在 evidence 阶段对旧布局残留只警告，final 阶段阻断（历史题迁移可用 `--allow-legacy-placement` 临时降级）。

## 四阶段流程

```
design -> contract -> evidence -> final
```

**任何一处改动都会让下游证据失效，必须回到最早受影响的阶段重跑。** 不能用下一阶段的参数绕过前一阶段。

### design — 定场景、难度、数据方案、题目类型

接收出题请求时确定 4 项输入：业务场景 / 目标难度（默认 **L3-L4**，仅用户明确要求才降级）/ 数据方案 / 题目类型。用户未指定场景时，从推荐池给 3-5 个方向，每个标注建议类型并列出最相近历史题与差异。

推荐方向或创建题目之前必须：`task_cache.py sync` 更新缓存 → 为每个候选建概念 profile → `task_cache.py check`。`BLOCK` 不得推荐；`REVIEW` 需人工比较业务对象、故障机制、解题路径与输出，不能靠改名或换行业判为新题。

默认 L3-L4 需冻结**三个核心难点簇**，并在目录外记录 `core_challenges`：彼此可独立失败、至少一个组合场景同时穿过两个以上、难度来自推理路径而非堆字段。每簇至少两个方向不同的定向 case，另有一个组合 case。少于三个有效难点不得进入 contract。详见 [`references/scenarios.md`](references/scenarios.md)；D.3 物理题另读 [`references/physics_task_design.md`](references/physics_task_design.md)。

**先写业务叙事，再冻结契约**：动笔写 `instruction.md` 之前，先按 [`references/ai_style_playbook.md`](references/ai_style_playbook.md) 用一两句话写下「谁、什么时候、为什么现在要处理」，并显式选出本题的叙述结构（小标题集合、契约表达方式、收尾方式）。同批题目一律先横向比过这五项再落字，禁止直接套用上一题的骨架。批量出题时把同批目录一起交给 `check_authenticity.py`，跨题共用骨架短语或近似措辞会直接阻断。

### contract — 冻结题面，再写测试

顺序不可逆，两步之间不得来回：

1. 写并收敛 `instruction.md`，确认本轮不再改契约，记录 SHA-256
2. **第一遍逐字逐句审题**：直接重开磁盘文件，从首行读到末行，把每个可独立失败的条件登记为原子行为
3. 填完矩阵（原文位置 / fixture / 最近合法对照 / 直接断言 / 反例 / 计划测试名或 `case_id`）才允许写 tests
4. 按矩阵逐行实现 tests，立即回填真实注册名
5. **第二遍整篇复读**：Prompt→Tests，再逐个测试做 Tests→Prompt；漏测就补，隐藏断言就删
6. **第三遍去 AI 味复读**：按 [`references/ai_style_playbook.md`](references/ai_style_playbook.md) 逐条查五种机器结构，并把改写依据写进 `work/<task>/notes/ai-style-review.md`（final 阶段门禁会检查该文件是否存在）
7. 运行 `contract_audit.py --strict`

行为 ID 必须匹配 `[A-Z][A-Z0-9_-]*-[0-9]{2,}`（如 `JSON-01`）。细则见 [`references/test_design.md`](references/test_design.md) 与 [`references/behavior_coverage_catalog.md`](references/behavior_coverage_catalog.md)。

### evidence — 无缓存构建 + Oracle + NOP + 反证 + 数据画像

所有证据放在题目目录外。Oracle/NOP 默认顺序执行，每次用全局唯一的 `--trial-name` 与独立 `--trials-dir`（不同任务并行复用同名 trial 会导致 Docker Compose 容器/镜像冲突并串题）。门禁会校验 checksum 绑定、反证抽样重跑与难度校准。

### final — 重跑全部证据并生成 manifest

必须使用同一份未修改题目。需要用户显式提供正式编号（`--project-id`）；没有编号时只能报告「evidence 已通过、待编号 final」。

## 硬门禁清单

每条都是硬失败，不能解释放行。细则见括号内文档。

**证据完整性**
1. Oracle reward **严格 = 1.0**；NOP reward **严格 = 0.0**，任何正分都不放行
2. Oracle/NOP 的 `task_checksum` 必须一致，**且等于当前题目目录的 dirhash**——跑完验证再改题一律重跑（`quality_gate.md`）
3. 覆盖闭环成立：原子行为数 = 已映射测试数 = Oracle PASS 数 + 等价变异体声明数
4. 反证必须提供 `mutation_target` + `mutation_patch`（unified diff）+ `mutation_operator` + 应用后哈希；补丁不可应用或哈希不符即判无效。等价变异体须附理由，占比上限 10%
5. evidence/final 随机抽 3 条反证**真实重跑**，reward 必须 ≠ 1.0（`--recheck-mutations`）
6. **难度校准证据（`--agent-result`，不是门禁）**：可选提供；门禁只校验它与当前题目 checksum 是否自洽并打印 reward 供留痕。**2026-10-15 起不再要求 L3-L4 必须附「真实 agent 未满分」**（用户决定：难度由平台自带的 Agent evals 评定，本地不以 agent reward 阻断交付）。NOP=0 仍然只证明「不做拿不到分」。
7. 每个行为标注 `kind`：`fail_to_pass`（修复前失败）或 `pass_to_pass`（修复前也通过）。门禁用 NOP stdout 校验极性：`fail_to_pass` 在 NOP 中通过即报错，`pass_to_pass` 在 NOP 中失败即报错

**题面与测试**
8. `instruction.md` 是唯一契约；tests 与 solution 都只对它负责，彼此不派生
9. 题面每条硬要求都要有名称自解释的测试 + **函数体内直接断言** + 题面原文依据；不得有题面未授权的断言
10. **新题必须用 pytest 运行测试**（失败定位、参数化、`-k` 选择、断言回溯）；历史题目用 `--legacy-tests` 过渡
11. **断言不得下沉到 helper**：测试函数体内必须有顶层直接断言；断言全在嵌套块内同样算失败
12. **测试体内不得有 `if` / `try`，循环内不得有断言**——它们会让断言静默跳过。参数化改用 `@pytest.mark.parametrize`，跳过改用 `pytest.skip`
13. 每个测试函数用 **docstring 原样引用题面原文**（引号括起），供质检直接建立映射
14. 不得使用写死的共享路径（`/tmp/<固定名>`）；用 `tmp_path` fixture 或每测试独立目录
15. 结构化输出按四层拆：对象集合 / 结构定义 / 运行时类型与值域 / 序列化外观
16. 输入域闭合：公开可执行上限，覆盖合法上界与最小越界，并证明最大合法组合可运行
17. `instruction.md` 中代码块、表格和枚举同样是硬契约；`check_behavior_coverage.py` 只扫描非代码块 prose，不能因为自动风险扫描读不到就漏出矩阵。每个字段集合、枚举、格式、边界、路径/格式拒绝类与失败不变量都必须先展开成原子行为再写测试；
18. 题面声明具体归档、容器或编码格式时，参考解必须验证真实格式标记；测试至少包含一种不同格式反例（如 GNU/PAX vs ustar、ZIP 变体、多 gzip 成员），不能只测成员类型或“能被解析”；
19. 同一复合契约中的路径拒绝、精确键集合、类型与边界必须按等价类分别测试；只有一个代表值（例如只测 `..`）不得判为覆盖。每类都要有最近合法对照。

**环境与验收**
20. `test.sh` fail-closed：任何测试前先覆盖 reward 为 0，注册 EXIT 与 INT/TERM/HUP 兜底，写入后立即 `chmod 0444`
21. 所有 subprocess 调用带局部 timeout；外层硬 timeout 明显短于 `[verifier].timeout_sec`，为清理与写 reward 留余量
22. Dockerfile 基础镜像双重锁定（补丁版本 + digest），pip 包钉版本，离线 wheel 文件名自带版本号；含 `.deb`/原生二进制时必须同时覆盖 `amd64` 与 `arm64`，并按 `dpkg --print-architecture` 或 `TARGETARCH` 选择当前架构，禁止 `dpkg -i *.deb`
23. agent 可见文件不得含 `Known issue` / `BUG:` / `FIXME` / 正确公式等定位提示；测试与参考解不进 agent 镜像
24. 参考解自包含：只引用 `solution/` 内文件，不依赖 agent 产物，连续执行两次都成功
25. `task.toml` 顶层必须使用 `schema_version`，规范化版本必须 `>= 1.3`；禁止 `1.0/1.1/1.2` 和遗留 `version` 别名，否则平台报 `unsupported_schema_version`

**交付与合规**
26. `submission_notes.md` 首部保留唯一的 `> 题目类型：<完整类型>`，取值必须来自 [`references/task_categories.md`](references/task_categories.md) 的完整类型清单，逐字一致
27. 项目编号不得自行生成；草稿用 `draft_task_<slug>`，正式编号由用户提供后才写入元数据与 manifest
28. 题目目录无 `.DS_Store` / `__pycache__` / `.pyc` / `review/` / 编辑器目录；manifest 与证据都在目录外的 `work/<task>/`（见「项目布局」）
29. 生成数据必须确定性：两个独立无缓存环境产出同一份字节摘要；不得把生成数据描述成真实数据
30. **题面不得是流水线骨架**：`check_authenticity.py` 报出的骨架短语、近似措辞、单模板生成器问题必须清零；判定词密度 ≥1.6/百字、代码块占比 ≥45%、句长变异系数 ≤0.30 属必须修改项
31. **同批题目必须横向错开**：标题句式、首句、小标题集合、契约表达方式、收尾句五项逐项比较，任一撞车即重写；批量出题必须一次性把所有目录传给 `check_authenticity.py`
32. **数据不得一眼假**：等频实体列、连续编号列、恒定时间步列命中两类以上即阻断；`dataset_profile.py --strict` 必须通过，实体频次须给出 min/median/P95/max 自证，来源说明用业务语气而非 `seed=`/`generator=` 配置清单
33. **交付前必须有 `ai-style-review.md`**（`work/<task>/notes/ai-style-review.md`；旧位置仍兼容）：逐段改写依据 + 同批横向比较 + 数据分布自证；缺失时 `--stage final` 直接判未完成验证
34. **过程文件必须落在 `work/<task>/`**：`<task>-authenticity.json` / `<task>-provenance.json` / `<task>-dataset-profile.json` / `ai-style-review.md` 一律不得留在项目根或题目目录内；evidence 阶段只警告，final 阶段直接失败（历史题迁移期可用 `--allow-legacy-placement`）。

## 关键命令

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
cd "$TAL_HARBOR_ROOT"
TASK="/abs/path/tasks/draft_task_<slug>"
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "$TASK" --init)"

# 0. task.toml 与静态红线预检（schema_version < 1.3 必须立即修复）
python3 "$TAL_SKILL_ROOT/scripts/check_submission.py" "$TASK" --skip-behavior-coverage

# 1. 环境交互调试（写 solution/tests 之前先跑，最省返工）
"$TAL_UV_BIN" run harbor task start-env -p "$TASK" -e docker -a -i

# 2. Oracle（必须 reward = 1.0）
"$TAL_UV_BIN" run harbor trial start -p "$TASK" -a oracle \
  --trial-name "<slug>-oracle-<date>" --trials-dir "$WORK/evidence/oracle"

# 3. NOP（必须 reward = 0.0）
"$TAL_UV_BIN" run harbor trial start -p "$TASK" -a nop \
  --trial-name "<slug>-nop-<date>" --trials-dir "$WORK/evidence/nop"

# 4. 难度校准（可选，不是门禁；提供时只记录 reward 与 checksum 自洽性）
"$TAL_UV_BIN" run harbor trial start -p "$TASK" -a terminus-2 -m "<model>" \
  --trial-name "<slug>-agent-<date>" --trials-dir "$WORK/evidence/agent"

# 5. 最终门禁
python3 "$TAL_SKILL_ROOT/scripts/task_quality_gate.py" "$TASK" \
  --stage final \
  --coverage-matrix "$WORK/evidence/coverage-matrix.json" \
  --oracle-stdout  "$WORK/evidence/oracle/<trial>/verifier/test-stdout.txt" \
  --nop-stdout     "$WORK/evidence/nop/<trial>/verifier/test-stdout.txt" \
  --oracle-result  "$WORK/evidence/oracle/<trial>/result.json" \
  --nop-result     "$WORK/evidence/nop/<trial>/result.json" \
  --agent-result   "$WORK/evidence/agent/<trial>/result.json" \
  --mutation-evidence "$WORK/evidence/mutations.jsonl" \
  --manifest "$WORK/gates/<slug>-manifest.json"
```

`--nop-stdout` 用于 FAIL_TO_PASS / PASS_TO_PASS 的双向极性校验，evidence/final 阶段必填。
`--reward-key` 用于 rewards 含多个键时指定主指标（reward.txt 解析为 `{"reward": x}`；reward.json 则是自定义指标集合）。
`--work-dir` 覆盖过程区目录（默认按 `tasks/` 或平铺布局自动推导，见「项目布局」）；`--allow-legacy-placement` 只在历史题迁移期临时用，正式交付前必须把过程文件迁进 `work/<task>/`。
`--legacy-tests` 仅用于历史题目过渡，新题不要使用。

## 质检返修

用户只发送打回原因、JSON 片段或截图即视为信息充足，**不得反问**，也不要求补齐完整报告。流程：

1. 读 [`references/repair_scope_expansion.md`](references/repair_scope_expansion.md) 扩展同根因、同类契约与相邻边界范围（报告里的「例如/包括」只是样例，不是范围上限）
2. 用工具真实复现点名项；无法复现要如实记录命令与结果，不得声称「已复现」
3. 从最终 `instruction.md` 重建覆盖矩阵，扫描同一复合句、同字段等价类、同排序链、同 schema 层级、同失败阶段
4. 修复后从**最早受影响阶段**重跑全部证据；只补点名样例、只改说明文字、只让 Oracle 变绿都不算完成
5. 重新运行 `task_quality_gate.py --stage final`

历史 fail 对照见 [`references/quality_check_history.md`](references/quality_check_history.md) 与 [`references/r1_r3_deep_review.md`](references/r1_r3_deep_review.md)；分流见 [`references/quality_check_triage.md`](references/quality_check_triage.md)。

### T1 / 平台测评中的 agent timeout

平台 T1/测评阶段会真实执行评测 agent；`Agent execution timed out after N seconds` 属于 fail，不能用 Oracle/NOP/本地 final 通过来抵消。若平台报告超时，必须：

1. 以平台实际使用的模型和 agent 重跑一次“完成性 trial”，确认 `result.json` 的 `exception_info` 不是 `AgentTimeoutError`；
2. 新生成题目统一使用 `[agent].timeout_sec = 3600`；不要按难度下调到 300/600/900/1800，也不要超过 3600；
3. 如果 3600 秒仍超时，检查环境启动耗时、agent 是否陷入无关探索、题面是否让正常完成路径不可达，并缩小任务或明确可验证的收口条件；不能通过继续加长 timeout 或放宽 verifier 来伪造完成；
4. 保留超时 trial 与成功完成 trial 两份 `result.json`，最终报告写清模型、agent、`timeout_sec`、`exception_type` 和 reward。

本地 Oracle `reward=1.0` 只证明参考解可运行；T1 完成性证据必须额外证明评测 agent **正常结束**。

## References

按需加载，不要一次全读。

| 文档 | 何时读 |
| --- | --- |
| `local_environment.md` | 执行 Harbor、缓存同步、验收前 |
| `rules.md` | 完整任务规则、结算、难度设计原则 |
| `scenarios.md` | 设计业务场景、评估难度 |
| `physics_task_design.md` | 题目类型为 D.3 物理模拟时 |
| `task_categories.md` | 推荐方向或创建新题前（题目类型清单与选择规则） |
| `task_cache.md` | 推荐新题、冻结题面、最终交付时的查重 |
| `task_toml_schema.md` | 写 `task.toml`、排查字段被静默忽略 |
| `test_design.md` | 写 `instruction.md` 与 tests 前（矩阵、反证、schema 审计、业界测试设计方法） |
| `behavior_coverage_catalog.md` | 冻结题面后（七个场景覆盖包） |
| `quality_gate.md` | 运行分阶段门禁、排查硬失败 |
| `authenticity.md` | 创建题目、写四件套时（真实性、去模板化） |
| `ai_style_playbook.md` | 落笔写题面之前、同批横向去重时（去 AI 味五种机器结构 + 数据一眼假三种形态 + `ai_style_review.md` 写法） |
| `platform_four_fields.md` | 生成或填写平台四段正文时 |
| `repair_scope_expansion.md` | 质检返修时（默认扩展范围） |
| `quality_check_triage.md` | 质检返修时（fail 分流与可达性复核） |
| `quality_check_history.md` | 质检返修时（历史 fail 对照） |
| `r1_r3_deep_review.md` | 质检返修时（R1/R2/R3 深度复盘） |

## Scripts

| 脚本 | 作用 |
| --- | --- |
| `local_env.sh` | 自定位并导出本机已验证路径变量 |
| `task_workdir.py` | 解析/创建单题过程区目录 `work/<task>/{evidence,data,gates,notes}`；可 `--init`、`--json`、`--purge-ds-store` |
| `task_quality_gate.py` | 分阶段门禁：静态红线、checksum 绑定、反证抽样重跑、难度校准、manifest、真实性/AI 文风（`--peer-task-dir`）与数据画像（`--peer-dataset-root`） |
| `check_submission.py` | 提交前红线检查（task.toml / Dockerfile / tests / 真实性 / 题目类型） |
| `check_test_quality.py` | 测试代码质量静态检查（断言下沉、条件逻辑、脆弱断言、命名、docstring 契约锚定、共享路径） |
| `check_behavior_coverage.py` | 审计题面哈希、原子行为矩阵、测试发现、Oracle/NOP stdout 与逐项反证 |
| `contract_audit.py` | 对 instruction、tests 与矩阵做双向语义形状审计 |
| `check_authenticity.py` | 扫描内部术语、虚构经历、AI 文风、流水线骨架短语、跨题近似措辞、单模板数据生成器；`--json-out` 出结构化结论，`--strict-style` 把统计型文风也当阻断 |
| `task_cache.py` | 历史题概念指纹：`sync` / `check` / `register` |
| `dataset_profile.py` | 按列统计生成数据：等频实体、连续编号、恒定时间步、恒值列、低基数列、重复文件与来源说明；`--peer` 横向比较同批 `DATA_SOURCE.txt` |
| `gen_dirty_excel.py` / `inject_dirty.py` / `regen_golden.py` | 脏数据注入与 golden 重生成 |

## 维护

- 改过 `check_authenticity.py` / `dataset_profile.py` / `task_workdir.py` / `task_quality_gate.py` 的 work 目录逻辑之后必须跑回归：`bash tests/run_authenticity_regression.sh` 与 `bash tests/test_task_workdir.sh`。断言是「干净样本不误报、模板样本必被拦」；新增检查项要同时补正反两个 fixture（`tests/fixtures/clean_*` 与 `tests/fixtures/templated_*`）。
- 本项目历史题目（含已判通过的包）在新检查下会被报出问题，这是预期结果：它们是负例，不是回归基线。新的正例只以 `tests/fixtures/clean_*` 为准。
- 每次平台以「AI 检测 / 合成数据 / 同质化」为由打回，都要往 `references/ai_style_playbook.md` 补一条判例（现象 → 本地应拦的检查项 → 改写写法）。

## 平台自动学习规则（自动维护）

<!-- TAL_PLATFORM_AUTO_LESSONS:START -->
- [2026-10-10] Hard L3-L4 状态恢复题应压缩 agent 可见现场规模，并用多目标失败恢复、检查点真实消费、规范序列化、精确键集合与严格类型边界来验证恢复不变量，而不是只验证最终覆盖结果。（阶段：T1；适用范围：design、contract、tests、T1；反过拟合：该规则针对现场规模、发布失败位置、检查点消费、序列化/schema 和类型边界，适用于任意崩溃恢复或状态重建题，不依赖机组排班的具体字段。；signature：5f35b96540ab）

- [2026-10-10] 任何提交型 verifier 都必须让候选程序以隔离的非特权身份运行，并在 pytest 失败路径再次显式写回 0；检查点的合法性、输入值域边界以及在失败前缺失目标的状态都必须被题面明确并用行为测试覆盖。（阶段：R1；适用范围：contract、tests、evidence、R1、verifier；反过拟合：该规则验证执行权限隔离、reward 失败归零、检查点结构与摘要匹配、输入值域边界和缺失目标回滚，不依赖机组排班字段或具体业务对象。；signature：dc013c0262e6）


- [2026-10-10] 始终把 tests/test.sh 作为可执行交付物保留 0755；0444 只用于运行时 reward 文件。若 T1 在数十秒内同时 runtime_error，优先检查 test.sh 的 git mode、归档 mode 和直接执行权限，不要把它当成可忽略的瞬时平台故障。（阶段：T1；适用范围：T1、tests、packaging、verifier；反过拟合：该规则验证的是 verifier 入口文件在 git 与 tar 中的执行位，与题目业务、模型和难度无关。；signature：fcd8d1bd8429）

- [2026-10-10] 若 T1 在修改 Dockerfile 默认用户或日志目录权限后持续快速 runtime_error，优先回退到上一个已知可运行镜像基线，把候选隔离放在 test.sh 运行时实现；不要改动环境镜像的 /logs/verifier 权限来承担安全隔离。（阶段：T1；适用范围：T1、environment、Dockerfile、verifier、tests；反过拟合：该规则针对镜像基线与运行时隔离的边界，不依赖具体题目字段或模型评分。；signature：b3265a48d368）

- [2026-10-10] 当环境已回到已知可运行基线、Oracle/NOP/参考解/权限隔离全通过，而 T1 仍连续多次在几十秒内双模型 runtime_error、无任何分数时，应停止花费评测次数并把问题上报为平台 T1 runtime 故障；不要继续用题目内容修复解释该现象。（阶段：T1；适用范围：T1、polling、platform-runtime；反过拟合：该规则基于同一 commit 的 R1/Oracle/NOP 通过、双模型同错、无评分的运行时证据，不依赖具体业务字段。；signature：a357a84f4f60）
<!-- TAL_PLATFORM_AUTO_LESSONS:END -->
