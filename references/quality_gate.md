# 分阶段质量门禁

出题流程必须按阶段运行。`check_submission.py --skip-behavior-coverage` 只允许设计和契约中间态，不能作为最终检查。项目编号不由 skill 生成：没有用户明确提供的编号时，题目仍必须完成所有与编号无关的验证并通过 evidence，只能跳过 final、正式 manifest 与 submitted 登记。

## 阶段

```text
design -> contract -> evidence -> final
```

每个阶段失败都要先修复；不能用下一阶段的参数绕过前一阶段。

### 修复回归原则

质检修复不是局部豁免。任何本地文件、题面、测试、环境、参考解、数据或元数据改动，都必须按影响范围使旧证据失效，并从受影响的最早阶段重跑；修复一个 fail 后出现其它规则 fail，视为修复未完成。不得通过删除测试、放宽断言、关闭扫描器、使用 skip 参数或保留旧证据来制造“通过”。最终必须重新完成全量静态检查、契约双向审计、数据画像（适用时）、Oracle、NOP、反证和 final manifest。

### design

完成场景、难度、数据方案、合法题目类型和题目概念查重。此阶段可以没有最终 tests，但不能创建最终交付物之外的伪题目目录。

```bash
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "/absolute/path/to/task" --init)"
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage design
```

### contract

contract 在执行顺序上强制分为两个子阶段；这是同一公开 stage 内的工作流门禁，不新增可绕过的 CLI stage：

- **contract-A（写 tests 前）**：完成并冻结磁盘上的最终 `instruction.md`，记录哈希；从首行第一个字到末行最后一个字完成第一遍人工审读，把每个可独立失败条件登记为 behavior，并先写清原文位置、fixture、合法对照、直接断言、反例和计划测试/`case_id`。覆盖目录的适用性也必须先完成。矩阵有未分类句子、空 fixture、空断言或笼统“综合测试覆盖”时，禁止开始最终业务 tests 代码。
- **contract-B（tests 完成后）**：严格按 contract-A 矩阵逐行实现 tests 并回填真实注册名；随后重新完整读取当前磁盘上的 `instruction.md` 做 Prompt -> Tests，再逐测试读取 fixture、故障条件和每条断言做 Tests -> Prompt。不能只读 diff、摘要或新增测试。没有题面来源的断言删除或收窄，题面列出的场景、分支、字段和边界不得只由宽泛综合测试承接。

行为 ID 必须匹配 `[A-Z][A-Z0-9_-]*-[0-9]{2,}`（如 `JSON-01`、`FILE-03`、`BASE-01`），并在矩阵、coverage package 与 mutation evidence 中保持完全一致；`B001` 等无连字符编号不合法。矩阵只能在两遍人工复核真实完成后写入 `reviewed_instruction_word_by_word: true` 与 `reviewed_tests_after_authoring: true`。默认 L3-L4 时还必须写入至少三个 `core_challenges`，每项至少两个 `direct_tests` 并指向已注册的 `combination_case`；L1/L2 必须记录用户明确降级原因。任何 instruction 修改都必须退回 contract-A；任何 fixture、入口、注册名或断言修改都必须重做 contract-B 整篇复读。最终 contract 命令必须提供矩阵并运行 `contract_audit.py --strict`，不能只使用 skip 静态检查。此阶段仍可以跳过实际 Oracle，但不能声明已覆盖。

```bash
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "/absolute/path/to/task" --init)"
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage contract \
  --coverage-matrix "$WORK/evidence/coverage-matrix.json"
```

### evidence

完成无缓存构建、Oracle、NOP、逐项反证、难度校准，并把所有证据放在题目目录外。硬性要求：

- Oracle reward 必须严格为 `1.0`，NOP reward 必须严格为 `0.0`；任何 NOP 正分都硬失败
- Oracle 与 NOP 的 `task_checksum` 必须相同，**且等于当前题目目录的 dirhash**。门禁调用 Harbor 自身的 `Task.checksum` 计算本地值并比对——跑完验证之后再改任何文件，这里就会硬失败，必须重跑
- `difficulty` 为 `hard`/`expert` 时不再强制要求真实 agent 未满分的证据（2026-10-15 用户决定去掉该门禁）；如提供 `--agent-result`，只校验它与当前题目 `checksum` 是否一致并打印 reward 供留痕
- 每条反证必须带 `mutation_target` + `mutation_patch`（unified diff）+ `mutation_operator` + 应用后哈希；门禁会实际应用补丁并核对哈希
- 门禁随机抽 3 条反证**真实重跑**（应用变异后跑 Oracle trial），要求 reward ≠ 1.0
- 必须提供 NOP 的 verifier stdout，用于 FAIL_TO_PASS / PASS_TO_PASS 双向极性校验
- 测试代码必须通过 `check_test_quality.py` 静态检查（断言下沉、条件逻辑、命名、docstring 契约锚定等）
- 过程文件必须落在 `work/<task>/`：旧布局旁挂文件（`<task>-authenticity.json` / `-provenance.json` / `-dataset-profile.json` / `-ai-style-review.md`）在 evidence 阶段告警、final 阶段直接失败；历史题迁移期可用 `--allow-legacy-placement` 降级

Harbor trial 默认顺序执行，并为每次运行指定全局唯一的 `--trial-name` 与独立 `--trials-dir`；禁止不同任务并行复用 `oracle`/`nop` 等相同 trial name，以免 Docker Compose 容器、网络或镜像冲突导致串题：

```bash
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "/absolute/path/to/task" --init)"
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage evidence \
  --coverage-matrix "$WORK/evidence/coverage-matrix.json" \
  --oracle-stdout "$WORK/evidence/oracle/<trial>/verifier/test-stdout.txt" \
  --nop-stdout "$WORK/evidence/nop/<trial>/verifier/test-stdout.txt" \
  --oracle-result "$WORK/evidence/oracle/<trial>/result.json" \
  --nop-result "$WORK/evidence/nop/<trial>/result.json" \
  --agent-result "$WORK/evidence/agent/<trial>/result.json" \
  --mutation-evidence "$WORK/evidence/mutations.jsonl" \
  --dataset-root "$WORK/data/generated" \
  --dataset-profile "$WORK/gates/<task>-dataset-profile.json"
```

故障注入只能通过公开、外部可观察的故障场景实现。禁止 `sitecustomize`、`PYTHONPATH`、monkey patch 系统调用、替换 `sys.modules` 或依赖临时文件名和参考实现私有顺序。

#### 可选参数

| 参数 | 用途 |
| --- | --- |
| `--reward-key` | `rewards` 含多个键时指定主指标。`reward.txt` 解析为 `{"reward": x}`；`reward.json` 是自定义指标集合，单键时自动采用 |
| `--recheck-mutations N` | 抽样重跑的反证条数，默认 3；`0` 表示跳过（会打印提示，L3-L4 不建议跳过） |
| `--agent-result PATH` | 真实 agent 的 trial `result.json`；可选（2026-10-15 起不再是门禁），只做 checksum 自洽校验并记录 |
| `--nop-stdout PATH` | NOP 的 verifier stdout；evidence/final 必填，用于 FAIL_TO_PASS / PASS_TO_PASS 极性校验 |
| `--legacy-tests` | 测试代码质量检查降级为警告，**仅用于历史题目过渡**，新题不要使用 |
| `--harbor-root` / `--uv-bin` | 覆盖 Harbor 与 uv 位置；默认读 `TAL_HARBOR_ROOT` / `TAL_UV_BIN`，再回退到本机已验证路径 |

### final

最终阶段必须使用同一份未修改题目重新运行全部证据，并生成题目目录外的 manifest：

```bash
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "/absolute/path/to/task" --init)"
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage final \
  --project-id 由用户认领后明确提供的编号 \
  --coverage-matrix "$WORK/evidence/coverage-matrix.json" \
  --oracle-stdout "$WORK/evidence/oracle/<trial>/verifier/test-stdout.txt" \
  --oracle-result "$WORK/evidence/oracle/<trial>/result.json" \
  --nop-result "$WORK/evidence/nop/<trial>/result.json" \
  --agent-result "$WORK/evidence/agent/<trial>/result.json" \
  --mutation-evidence "$WORK/evidence/mutations.jsonl" \
  --manifest "$WORK/gates/<task>-manifest.json" \
  --dataset-root "$WORK/data/generated" \
  --dataset-profile "$WORK/gates/<task>-dataset-profile.json"
```

manifest 保存所有交付文件 SHA-256 和证据路径（含 `agent_result`）。题面、tests、environment、solution 任意文件发生变化后，旧证据失效，必须重跑 evidence 和 final。加权评分不能豁免 NOP=0；允许使用与题面核心能力一致的自然准入门槛，但禁止固定扣除 NOP 基线分、识别 agent、测试名暗号、隐藏 canary 或无关全局失败。

### 编号与草稿状态

- `design`、`contract` 允许使用 `draft_task_<slug>` 或用户指定的临时目录；不得从目录名、日期、随机数或缓存序号推导正式编号。
- `evidence` **必须**验证待认领草稿；没有 `--project-id` 不得成为跳过无缓存构建、数据确定性与画像、逐项反证、Harbor Oracle/NOP 或 evidence 门禁的理由。通过后只能报告“evidence 已通过、待编号 final”。
- `final` 必须显式提供 `--project-id`。该值必须由用户提供，且若 `task.toml` 已声明 `[metadata].project_id`，两者必须完全一致；门禁不会自动写入或修正它。
- 没有 `--project-id` 时，final 必须失败并输出 `DRAFT_ONLY`，不得生成正式 manifest 或报告 `QUALITY_GATE_PASSED: stage=final`。
- 正式编号确认后，`task.toml`、最终 manifest、缓存 `submitted` 条目和交付说明使用同一字符串；占位目录名不得出现在这些编号字段中。

## 硬失败规则

- 题目目录含 `.DS_Store`、`.pyc`、`__pycache__`、`.kunlunxiaozhi`、`review/` 时失败。
- 缺少必需文件 `task.toml` / `instruction.md` / `environment/Dockerfile` / `solution/solve.sh` / `tests/test.sh` 时失败（`tests/test_outputs.py` 只提示，非 pytest 型 verifier 可省略）。
- evidence/final 缺少 Oracle result、NOP result，Oracle reward 不严格等于 `1.0`，NOP reward 不严格等于 `0.0`，或两份 `task_checksum` 不同，均失败。
- **当前题目目录的 dirhash 与证据 `task_checksum` 不一致时失败** —— 这是发现「验证后又改了题」的唯一手段。
- 提供的 `--agent-result` 与当前题目 `checksum` 不一致时失败（reward 数值本身不再作为失败条件）。
- 反证缺少 `mutation_target` / `mutation_patch` / `mutation_operator`，补丁无法干净应用，或应用后哈希与 `mutation_sha256` 不符时失败。
- 反证抽样重跑中任一条应用变异后 Oracle 仍得 `1.0` 时失败。
- 等价变异体声明缺少 `equivalence_reason`，或占比超过 10% 时失败。
- 缺少 `--nop-stdout` 时失败；`fail_to_pass` 的测试在 NOP 中通过、或 `pass_to_pass` 的测试在 NOP 中失败时失败。
- 题面含修复语义但矩阵没有 `pass_to_pass` 行为，且未声明 `regression_not_applicable_reason` 时失败。
- 测试代码质量检查出现错误时失败：断言下沉到 helper、测试体内 `if`/`try`、循环内断言、共享固定路径、自比较、未使用 pytest（新题）。
- 无法定位 Harbor 或 uv（计算 checksum 所需）时失败。
- 最终阶段缺少 coverage matrix、Oracle stdout、mutation evidence 或 manifest 时失败。
- 测试中出现内部故障注入方式时失败。
- 只有 `QUALITY_GATE_PASSED: stage=final` 才能对外报告通过。
- final 缺少用户显式提供的 `--project-id` 时硬失败（草稿状态 `DRAFT_ONLY`）。
- 质检修复后任一既有门禁新增失败、证据哈希与题目内容不一致，或未从受影响最早阶段重跑，均硬失败。
