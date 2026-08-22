# task.toml 字段规范（Harbor pydantic 校验规则）

## 完整模板

```toml
version = "1.0"

[task]
name = "local/task-name"
authors = [{ name = "yuenlai" }]
keywords = ["python", "excel", "openpyxl"]

[agent]
timeout_sec = 300

[environment]
build_timeout_sec = 600
timeout_sec = 600
cpus = 1
memory_mb = 2048
storage_mb = 10240
gpus = 0
allow_internet = true

[verifier]
timeout_sec = 120

[metadata]
difficulty = "easy"
category = "terminal"
tags = ["shell", "python"]
```

---

## 字段细节

### 顶层 `version`

- **必须放在顶层**，不在 `[task]` 里
- Harbor 通过 `handle_version_rename` validator 自动重命名为 `schema_version`
- 当前版本：`"1.0"` 或 `"1.1"`

```toml
# 对
version = "1.0"

[task]
name = "local/xxx"

# 错（不会在顶层，Harbor 会用默认值 "1.1"）
[task]
version = "1.0"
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

- 可选，字符串列表
- 用于搜索和分类

#### `description`

- 可选，人类可读描述

### `[agent]` 段

#### `timeout_sec`

- 单轮 agent 操作超时（秒）
- 推荐：300（5 分钟）

### `[environment]` 段

#### `build_timeout_sec`

- 镜像构建超时（秒）
- 推荐：600（10 分钟）

#### `timeout_sec`

- 环境整体超时（秒）
- 推荐：600

#### `cpus` / `memory_mb` / `storage_mb` / `gpus`

- 资源限制
- 推荐：1 CPU / 2048 MB 内存 / 10240 MB 存储 / 0 GPU

#### `allow_internet`

- **必须显式写 `true`**，**禁止 `false`，也不要省略**
- 平台自己会通过 no-network compose 强制隔离网络
- 如果题目是离线场景：在 Dockerfile 里用 `pip install --no-index` 离线安装，**不要在 task.toml 里写 `false`**

### `[verifier]` 段

#### `timeout_sec`

- verifier 执行超时（秒）
- 推荐：120

### `[metadata]` 段

#### `difficulty`

- 可选值：`"easy"` / `"medium"` / `"hard"` / `"expert"`
- 对应平台 L1 / L2 / L3 / L4

#### `category`

- 推荐：`"terminal"` / `"fullstack"` / `"data"` / `"devops"`

#### `tags`

- 字符串列表
- 用于分类和搜索

---

## Harbor 模型源码（参考）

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
cd ~/Desktop/hl-harbor
~/.local/bin/uv run python -c "
from harbor.models.task.config import TaskConfig
import pathlib
toml_text = pathlib.Path('/path/to/task.toml').read_text()
cfg = TaskConfig.model_validate_toml(toml_text)
print('OK')
print('authors:', cfg.task.authors)
print('name:', cfg.task.name)
print('schema_version:', cfg.schema_version)
"
```

如果报错，按错误提示修正。

---

## 常见错误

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

**修复**：确保 `[environment]` 段里**显式写出** `allow_internet = true`（不要省略，也不要写 `false`）

### 错误 3：基础镜像没锁 digest

```
pinned_dependencies: fail
"基础镜像仅为 python:3.13-slim-bookworm，未固定 Python 的具体补丁版本"
```

**修复**：`FROM python:3.13-slim-bookworm` → `FROM python:3.13.15-slim-bookworm@sha256:...`
