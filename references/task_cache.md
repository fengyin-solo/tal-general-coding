# 题目概念缓存与查重

这个缓存用于在选题阶段发现历史重复或高相似方案。它是阻断式辅助证据，不是语义模型：自动通过仍须人工比较，自动命中则必须重设计或取得用户明确接受并记录原因。

## 缓存位置与边界

- 默认文件：`~/.codex/state/tal-general-coding/task-cache.json`
- 优先使用环境变量 `TAL_AGENTIC_CODING_CACHE`；为兼容已有 29 条历史记录，也接受旧变量 `TAL_GENERAL_CODING_CACHE`。脚本全局参数 `--cache` 的优先级最高。
- 本机继续共用 `tal-general-coding` 历史缓存，避免新旧 skill 之间漏掉相似题。
- 缓存只保存题目路径、内容哈希、状态和概念 profile，不修改题目目录。
- 不因原题移动或删除而自动删除历史条目；历史题仍然参与查重。
- 写入使用排他锁和同目录原子替换。不要手工并发编辑 JSON。

## 首次建立与日常同步

开始推荐新题前，先把用户指定的题库根目录同步进缓存：

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
python3 scripts/task_cache.py sync \
  --root "$TAL_AGENTIC_TASK_ROOT"
```

`sync` 递归查找 `instruction.md`，按绝对题目路径增量更新。旧题没有概念 profile 时以 `instruction.md`、`submission_notes.md` 和 `task.toml` 的可见文本建立回退指纹。它能发现词面和结构高度相似的旧题，但精度弱于后续的结构化 profile。

## 候选概念 profile

每个候选方案单独建立临时 JSON，不放入题目交付目录。以下字段中 `scenario`、`objective`、`failure_modes`、`operations` 必填，其余字段应按已知信息填写。`category` 必须使用 `task_categories.md` 中的完整类型之一（A–H 共 51 项），逐字填写，不自行改名、缩写或组合多个类型：

```json
{
  "name": "候选名称",
  "category": "B.7 自动化运维 (Automation)",
  "scenario": "业务对象和实际使用场景",
  "objective": "最终要恢复、生成或保证的业务结果",
  "environment": ["运行时、服务、依赖和约束"],
  "data_shapes": ["输入载体、关键结构、规模特征"],
  "failure_modes": ["初始故障机制，不只写表面症状"],
  "operations": ["解题所需的关键探索、修复和恢复动作"],
  "outputs": ["产物和可见状态"],
  "constraints": ["原子性、幂等、离线、权限、性能等关键约束"]
}
```

不要用同义改写隐藏相似性。profile 要写真实机制，例如“损坏的增量索引导致重放边界错位”，不能只写“修复数据问题”。

运行：

```bash
python3 scripts/task_cache.py check --profile /tmp/candidate.json
```

退出码和处理规则：

- `0 / PASS`：未达到自动阈值；人工检查最接近的 5 道题后才可推荐。
- `10 / REVIEW`：进入人工复核。逐项比较业务对象、初始故障机制、主要解题路径、核心输出；其中三项有两项实质相同就重设计。
- `11 / BLOCK`：不得作为新题推荐，必须更换核心机制或场景。
- `2 / ERROR`：缓存、profile 或参数错误；修复错误前不得继续出题。

批量出题时，一次传入所有 profile，脚本会同时横向检查本批候选，不能只查历史缓存：

```bash
python3 scripts/task_cache.py check \
  --profile /tmp/candidate-a.json /tmp/candidate-b.json /tmp/candidate-c.json
```

## 冻结后注册

题面、环境和主要验收行为冻结后，用当初检查过且已随设计更新的 profile 注册：

```bash
python3 scripts/task_cache.py register \
  --task-dir /absolute/path/to/draft_task_<slug> \
  --profile /tmp/draft_task-concept.json \
  --status frozen
```

注册会再次查重。`REVIEW` 或 `BLOCK` 默认拒绝写入。只有用户看过相似项并明确接受时，才可使用 `--override-reason "用户确认的具体理由"`；理由会保存在缓存中。不能用“应该没问题”“名称不同”等笼统文字绕过。

最终交付前，只有在用户认领并明确提供正式项目编号后，才执行相同命令并增加 `--status submitted --project-id <用户提供的编号>`。没有该参数时脚本拒绝写入 `submitted`；不会从目录名或缓存序号推断编号。同一路径会更新，不产生重复条目。题面或 profile 的核心机制发生变化时，必须重新检查和注册。

## 人工判定重点

自动分数只用于召回。人工复核时忽略名称、行业名词和数据规模的表面差异，重点判断：

1. 初始状态为何失败，根因是否相同。
2. 解题者需要探索和修改的关键状态是否相同。
3. 决定成败的算法、恢复顺序或边界组合是否相同。
4. 最终产物是否只是换字段、换文件格式或换业务皮肤。

仅替换行业、实体名、日期、文件扩展名、服务名称或数据规模，仍视为相似题。相同技术栈但故障机制、解题路径和业务不变量均不同，可以判为不同题，并在工作记录中写明差异。
