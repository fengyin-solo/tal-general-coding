# 分阶段质量门禁

出题流程必须按阶段运行。`check_submission.py --skip-behavior-coverage` 只允许设计和契约中间态，不能作为最终检查。项目编号不由 skill 生成：没有用户明确提供的编号时，题目只能作为草稿继续验证，不能正式交付。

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
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage design
```

### contract

完成最终 instruction、测试草稿和行为矩阵。必须同时做 Prompt -> Tests 与 Tests -> Prompt：没有题面来源的断言删除或收窄。contract 阶段必须提供矩阵并运行 `contract_audit.py`，不能只使用 skip 静态检查。此阶段仍可以跳过实际 Oracle，但不能声明已覆盖。

```bash
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage contract \
  --coverage-matrix /tmp/task-coverage-matrix.json
```

### evidence

完成无缓存构建、Oracle、NOP、逐项反证，并把三类证据放在题目目录外：

```bash
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage evidence \
  --coverage-matrix /tmp/task-coverage-matrix.json \
  --oracle-stdout /tmp/oracle/verifier/test-stdout.txt \
  --mutation-evidence /tmp/task-mutation-evidence.jsonl \
  --dataset-root /tmp/task-generated-data \
  --dataset-profile /tmp/task-dataset-profile.json
```

故障注入只能通过公开、外部可观察的故障场景实现。禁止 `sitecustomize`、`PYTHONPATH`、monkey patch 系统调用、替换 `sys.modules` 或依赖临时文件名和参考实现私有顺序。

### final

最终阶段必须使用同一份未修改题目重新运行全部证据，并生成题目目录外的 manifest：

```bash
python3 scripts/task_quality_gate.py /absolute/path/to/task \
  --stage final \
  --project-id 由用户认领后明确提供的编号 \
  --coverage-matrix /tmp/task-coverage-matrix.json \
  --oracle-stdout /tmp/oracle/verifier/test-stdout.txt \
  --mutation-evidence /tmp/task-mutation-evidence.jsonl \
  --manifest /tmp/task-final-manifest.json \
  --dataset-root /tmp/task-generated-data \
  --dataset-profile /tmp/task-dataset-profile.json
```

manifest 保存所有交付文件 SHA-256 和证据路径。题面、tests、environment、solution 任意文件发生变化后，旧证据失效，必须重跑 evidence 和 final。

### 编号与草稿状态

- `design`、`contract` 允许使用 `draft_task_<slug>` 或用户指定的临时目录；不得从目录名、日期、随机数或缓存序号推导正式编号。
- `evidence` 可以验证待认领草稿，但没有 `--project-id` 时只能报告中间状态。
- `final` 必须显式提供 `--project-id`。该值必须由用户提供，且若 `task.toml` 已声明 `[metadata].project_id`，两者必须完全一致；门禁不会自动写入或修正它。
- 没有 `--project-id` 时，final 必须失败并输出 `DRAFT_ONLY`，不得生成正式 manifest 或报告 `QUALITY_GATE_PASSED: stage=final`。
- 正式编号确认后，`task.toml`、最终 manifest、缓存 `submitted` 条目和交付说明使用同一字符串；占位目录名不得出现在这些编号字段中。

## 硬失败规则

- 题目目录含 `.DS_Store`、`.pyc`、`__pycache__`、`.kunlunxiaozhi`、`review/` 时失败。
- 最终阶段缺少 coverage matrix、Oracle stdout、mutation evidence 或 manifest 时失败。
- 测试中出现内部故障注入方式时失败。
- 只有 `QUALITY_GATE_PASSED: stage=final` 才能对外报告通过。
- final 缺少用户显式提供的 `--project-id` 时硬失败（草稿状态 `DRAFT_ONLY`）。
- 质检修复后任一既有门禁新增失败、证据哈希与题目内容不一致，或未从受影响最早阶段重跑，均硬失败。
