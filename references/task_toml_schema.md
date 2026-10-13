# task.toml 字段规范（Harbor pydantic 校验规则）

## 完整模板

```toml
schema_version = "1.3"

[task]
name = "local/task-name"
description = "一句话描述"
authors = [{ name = "yuenlai" }]
keywords = ["excel-etl", "openpyxl", "data-reconciliation"]

[agent]
timeout_sec = 3600

[environment]
build_timeout_sec = 600
cpus = 1
memory_mb = 2048
storage_mb = 10240
gpus = 0
allow_internet = true

[verifier]
timeout_sec = 120

[metadata]
difficulty = "easy"
category = "data-engineering"
tags = ["shell", "python"]
expert_time_estimate = "1h"
```

> `[environment]` **没有** `timeout_sec` 字段。环境侧超时只有 `build_timeout_sec`（构建）以及 `[agent].timeout_sec` / `[verifier].timeout_sec`（阶段执行）。写错会被 pydantic 静默忽略，不报错也不生效。

---

## 字段细节

### 顶层 `schema_version`

- **必须放在顶层**，不在 `[task]` 里
- **平台最低要求为 `"1.3"`**，新题直接写 `schema_version = "1.3"`；`1.0 / 1.1 / 1.2` 会被平台报 `unsupported_schema_version`
- 上游 Harbor 自 2026-05-30 起把新题默认版本提升到 `1.3`，当前上游已到 `1.4`；本机旧 Harbor 的默认值可能仍是 `1.1`，不能据此回写旧版本
- `version` 是 `handle_version_rename` 兼容的**遗留别名**：旧题可能仍能加载，但新题一律禁止使用；平台质检要求顶层 `schema_version`
- 提交前检查会对版本做数值比较，低于 `1.3`、格式非法或仅写 `version` 都会直接失败

```toml
# 对（推荐）
schema_version = "1.3"

[task]
name = "local/xxx"

# 错（新题禁止使用遗留别名）
version = "1.3"

# 错（不在顶层；顶层缺失 schema_version，平台无法读取）
[task]
version = "1.3"
name = "local/xxx"
```

### `[task]` 段

#### `name`

- **必填**
- 格式：`org/name`，只能含字母数字 + `-` + `_` + `.`
- 不能 `..` 开头或包含 `..`
- 推荐：`local/xxx-yyy`（本地任务）

#### `authors`

- **必填**（如果是空列表 `[]` 也行，但推荐填出题人 ID）
- 必须是**字典列表**，每个作者是 `Author` 对象
- `Author` 模型：`name: str`（必填）+ `email: str | None`（可选）

```toml
# 对
authors = [{ name = "yuenlai" }]
authors = [{ name = "yuenlai", email = "yuenlai@example.com" }]

# 多作者（用表数组）
[[task.authors]]
name = "yuenlai"
email = "yuenlai@example.com"

[[task.authors]]
name = "another-author"

# 错（字符串列表）
authors = ["yuenlai"]
```

#### `keywords`

- 建议必填，字符串列表，3-8 个小写词
- 覆盖领域（语言/框架/基准族）、验收风格（`pytest` / `rewardkit`）和特殊硬件（`gpu`）
- 影响检索与筛选；留空会让题目在检索中不可见

#### `description`

- 可选，人类可读的一句话描述

### `[agent]` 段

#### `timeout_sec`

- 单轮 agent 操作超时（秒）
- 默认：所有新生成题目统一使用 `3600`，不要按难度下调到 300/600/900/1800
- T1 把 `AgentTimeoutError` 记为“作答未正常完成”；如果 3600 秒仍超时，应缩小任务或改善契约，而不是继续加长 timeout

### `[environment]` 段

#### `build_timeout_sec`

- 镜像构建超时（秒）
- 推荐：600（10 分钟）

#### `timeout_sec`

- **不存在此字段。** `EnvironmentConfig` 没有 `timeout_sec`，写了会被静默忽略
- 环境侧超时只有 `build_timeout_sec`（构建阶段）；agent 与 verifier 的执行超时分别由 `[agent].timeout_sec`、`[verifier].timeout_sec` 控制
- 若需要整体放大超时，用 job 配置的 `timeout_multiplier`，不要在 task.toml 里找不存在的字段

#### `cpus` / `memory_mb` / `storage_mb` / `gpus`

- 资源限制
- 推荐：1 CPU / 2048 MB 内存 / 10240 MB 存储 / 0 GPU

#### `allow_internet`

- **必须显式写 `true`**，**禁止 `false`，也不要省略**（平台的 `internet_access_required` 检查项要求）
- 注意：Harbor 的 `EnvironmentConfig.allow_internet` 默认值本来就是 `True`，所以「显式写」是平台约定而非 Harbor 要求
- 平台会通过 no-network compose 强制隔离网络，但这是**平台侧兜底**，本地验证不覆盖
- 离线题的处理：在 Dockerfile 里用 `pip install --no-index --find-links` 离线安装，**不要在 task.toml 里写 `false`**
- 因为本地 `allow_internet = true` 意味着容器**默认能上网**，声明为离线场景的题目应额外验证一次断网 Oracle：断网仍能拿 `1.0`，才说明这题真的不依赖网络（否则 `allow_internet = true` 就是一条 reward-hack 通道）

### `[verifier]` 段

#### `timeout_sec`

- verifier 执行超时（秒）
- 推荐：120

### `[metadata]` 段

#### `difficulty`

- 可选值：`"easy"` / `"medium"` / `"hard"` / `"expert"`
- 对应平台 L1 / L2 / L3 / L4

#### `category`

- 技术领域词，表示**技术栈方向**，与 `submission_notes.md` 里的题目类型是两件事
- 推荐：`data-engineering` / `devops` / `sre` / `backend`
- 避免 `terminal` / `fullstack` / `data` / `misc` 这类过泛的值（校验器会警告）

#### `tags`

- 字符串列表，写具体技术栈（避免 `python` 这种过泛的词）
- 用于分类和搜索

#### `expert_time_estimate`

- **必须放在 `[metadata]`**。放到 `[agent]` 等其它段会被 pydantic 静默忽略，且校验器只做字符串存在性检查时无法发现
- 形式：`"1h"` / `"30m"` / `1800`

---

## reward 文件规范

verifier 通过两个位置之一交付分数，**二选一，不要同时写**：

| 文件 | 格式 | 用途 |
| --- | --- | --- |
| `/logs/verifier/reward.txt` | 单个数字（`0` / `1`，或 `0.0~1.0` 的浮点） | 单一指标 |
| `/logs/verifier/reward.json` | 带标签的数值指标对象，如 `{"accuracy": 0.95, "runtime_sec": 1.2}` | 多指标 |

**本地 Harbor 0.5.0 的优先级是 `reward.txt` 优先于 `reward.json`**（源码 `verifier.py`：`if reward_text_path.exists(): ... elif reward_json_path.exists()`）。这与官方在线文档表述的 "prefers reward.json" 相反 —— 本地以源码为准。所以：

- 一个任务只写一种 reward 文件，从源头消除歧义
- 若用 `reward.json` 且含多个键，跑门禁时必须用 `--reward-key` 指定主指标，否则无法判定 Oracle=1.0 / NOP=0.0
- 文件为空、非数字、或解析失败都会被判为失败（`RewardFileEmptyError` 等），建议 `test.sh` 先把 reward 覆盖为 `0`
- 判定依据是 reward 文件本身，**不是脚本退出码**；脚本 `exit 0` 但没写 reward 一样算失败

---

## Harbor 模型源码（本机旧版参考，不作为平台版本下限）

```python
# harbor/models/task/config.py

class Author(BaseModel):
    name: str
    email: str | None = None

class PackageInfo(BaseModel):
    name: str                    # org/name
    description: str = ""
    authors: list[Author] = []
    keywords: list[str] = []

class TaskConfig(BaseModel):
    # 本机 Harbor 0.5.0 的旧默认值；平台下限由 check_submission.py 独立校验。
    schema_version: str = "1.1"
    task: PackageInfo | None = None
    metadata: dict[str, Any] = {}
    verifier: VerifierConfig = ...
    agent: AgentConfig = ...
    environment: EnvironmentConfig = ...
```

---

## 校验 task.toml 是否合规

写完 task.toml 后用 Harbor 自己的模型校验：

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run python -c "
from harbor.models.task.config import TaskConfig
import pathlib
toml_text = pathlib.Path('/path/to/task.toml').read_text()
cfg = TaskConfig.model_validate_toml(toml_text)
assert tuple(map(int, cfg.schema_version.split('.')[:2])) >= (1, 3), cfg.schema_version
print('OK')
print('authors:', cfg.task.authors)
print('name:', cfg.task.name)
print('schema_version:', cfg.schema_version)
"
```

如果报错，按错误提示修正。`TaskConfig` 在本机旧版 Harbor 中不会拒绝 `1.1/1.2`，所以还必须运行 `check_submission.py` 做平台版本下限检查。

---

## 常见错误

### 错误 0：`schema_version` 低于 1.3

```
unsupported_schema_version
```

**修复**：把顶层 `schema_version = "1.1"`（或 `1.0/1.2`）改为 `schema_version = "1.3"`；若写的是 `version = "1.x"`，改回顶层 `schema_version`。不要因为本机 Harbor 能加载旧版本就跳过修复。

### 错误 1：`authors` 是字符串列表

```
ValidationError: task.authors.0
  Input should be a valid dictionary or instance of Author [type=model_type, input_value='yuenlai', input_type=str]
```

**修复**：`authors = ["yuenlai"]` → `authors = [{ name = "yuenlai" }]`

### 错误 2：`allow_internet` 是 false 或缺失

```
internet_access_required: fail
"task.toml 必须配置 environment.allow_internet=true，禁止设置为 false 或省略"
```

**修复**：确保 `[environment]` 段里**显式写出** `allow_internet = true`（不要省略，也不要写 `false`）。

补充：Harbor 模型层默认值本来就是 `True`，这条是**平台侧**的检查项，不是 Harbor 的硬性要求。

### 错误 3：基础镜像没锁 digest

```
pinned_dependencies: fail
"基础镜像仅为 python:3.13-slim-bookworm，未固定 Python 的具体补丁版本"
```

**修复**：`FROM python:3.13-slim-bookworm` → `FROM python:3.13.15-slim-bookworm@sha256:...`

### 错误 4：缺少 `[task].name`（必填但常被漏掉）

```
ValidationError: task.name
  Field required [type=missing, input_value={...}, input_type=dict]
```

**修复**：补上 `[task]` 段并写 `name = "local/<task-name>"`（必须是 `org/name` 格式，不能含 `..`）。

### 错误 5：把 `expert_time_estimate` 放到 `[agent]`

**现象**：不报错，但字段被静默丢弃，平台读不到专家耗时。

**修复**：移到 `[metadata]`。`metadata` 是自由字典 `dict[str, Any]`，任意键都会保留；其它段落的多余键会被 pydantic 忽略。

### 错误 6：给 `[environment]` 写 `timeout_sec`

**现象**：不报错也不生效。

**修复**：删掉。环境侧只有 `build_timeout_sec`；执行超时用 `[agent].timeout_sec` / `[verifier].timeout_sec`。
