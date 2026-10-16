# 本地环境适配

以下路径已在本机于 2026-09-06 实际检查。不要根据用户名或目录名猜测其它位置；路径变化时通过环境变量覆盖，不要修改业务题目。

- Harbor 根目录：`/Users/fengyin/Desktop/hl-harbor`
- Harbor 版本：`0.5.0`
- uv：`/Users/fengyin/.local/bin/uv`
- 题库根目录：`/Users/fengyin/项目/TalentsAI/Agentic Coding/agenticCoding 任务数据`
- 共享历史缓存：`/Users/fengyin/.codex/state/tal-general-coding/task-cache.json`
- Python：本机 `python3`，已验证 skill 脚本可编译；`openpyxl 3.1.5` 可用
- Docker CLI：已安装 Apple Silicon 版本

## 加载路径

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
```

脚本会导出：

- `TAL_HARBOR_ROOT`
- `TAL_UV_BIN`
- `TAL_AGENTIC_TASK_ROOT`
- `TAL_AGENTIC_CODING_CACHE`

`task_quality_gate.py` 也会读取 `TAL_HARBOR_ROOT` 与 `TAL_UV_BIN`（用于按 Harbor 自身算法计算题目 checksum）。未导出时回退到上面的已验证路径，也可用 `--harbor-root` / `--uv-bin` 显式指定。

调用路径时始终使用双引号，因为题库根目录包含空格和中文。例如：

```bash
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run harbor trial start \
  -p "$TAL_AGENTIC_TASK_ROOT/180577" \
  -a oracle
```

本机 Harbor 0.5.0 的正确子命令是单数 `harbor trial start`，不是旧写法 `harbor trials start`（`trials` 仍作为隐藏别名存在）。`harbor run` 是 `harbor job start` 的别名。

## 目录布局与过程文件（交付区 / 过程区）

```text
<project>/
├── tasks/<task>/        交付物：题目包（Harbor dirhash 只覆盖这一层）
├── work/<task>/         过程文件：evidence / data / gates / notes，可整目录删除
├── review/<task>/       审核 skill 产物
└── inbox/               外部下载件
```

解析过程区目录不用手写：

```bash
WORK="$(python3 "$TAL_SKILL_ROOT/scripts/task_workdir.py" "$TASK" --init)"
# --json 输出全部子目录；--work-dir 显式覆盖；TAL_WORK_ROOT 给批处理统一根目录
```

两条实测结论（决定迁移策略）：

- **整体移动或改名题目目录，`Task.checksum` 不变**（同一目录搬到 `tasks/` 下仍是 `2dadc684…`）。所以把题目收进 `tasks/` 是安全的。
- **删题目目录内任意文件（哪怕只是一个 `.DS_Store`），checksum 立刻改变**（`2dadc684…` → `ae87d408…`）。所以清理只能在跑证据之前做，跑完证据不要再动目录内文件。

门禁产物落点：`<task>-authenticity.json`、`<task>-dataset-profile.json`、`<task>-manifest.json`、`<task>-provenance.json` 全部写进 `work/<task>/gates/`；`ai-style-review.md` 放 `work/<task>/notes/`。

## 交互式调试环境（写 solution/tests 之前先用）

官方脚手架提供的环境调试入口，能直接进容器确认 Dockerfile 是否装齐依赖、路径是否正确：

```bash
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run harbor task start-env \
  -p "/absolute/path/to/draft_task_<slug>" -e docker -a -i
```

这一步通常就是发现「Dockerfile 少装了一个包」「WORKDIR 不对」的地方。先跑它再写验收脚本，可以避免反复跑完整 trial 才发现环境问题。

## 多架构构建自检（含原生 deb 时必做）

本机是 Apple Silicon（`arm64`），平台 Oracle 更常在 `linux/amd64` 构建。Harbor 的本地 Oracle 默认只构建宿主架构，因此本机 `reward=1.0` 不能覆盖平台架构问题。环境里含 `.deb`、预编译二进制或架构相关依赖时，必须分别构建：

```bash
TASK="/absolute/path/to/draft_task_<slug>"
docker buildx build --platform linux/amd64 --load \
  -f "$TASK/environment/Dockerfile" -t "$(basename "$TASK"):amd64" "$TASK/environment"
docker buildx build --platform linux/arm64 --load \
  -f "$TASK/environment/Dockerfile" -t "$(basename "$TASK"):arm64" "$TASK/environment"
```

`dpkg -i` 的包名必须匹配 `dpkg --print-architecture`。出现 `package architecture (...) does not match system (...)` 时，修复资产或安装选择逻辑，不要使用 `--force-architecture` 绕过。

## T1 完成性 trial（不能只跑 Oracle）

平台 T1 会真实运行 agent。`Agent execution timed out after N seconds` 即使伴随 verifier 满分也仍然是 T1 fail；Oracle/NOP 只验证参考解和验收链路。新生成题目默认使用 `[agent].timeout_sec = 3600`；发生超时后可用 CLI override 复核 3600 秒是否正常结束：

```bash
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
EVID="$WORK/evidence/t1-3600"
"$TAL_UV_BIN" run harbor trial start \
  -p "/absolute/path/to/task" -a terminus-2 -m "<platform-agent-model>" \
  --agent-timeout 3600 \
  --trial-name "<slug>-t1-3600" --trials-dir "$EVID"
python3 - <<'PY'
import json
from pathlib import Path
result = json.loads(next(Path("$WORK/evidence/t1-3600").rglob("result.json")).read_text())
print("exception_type =", (result.get("exception_info") or {}).get("exception_type"))
print("reward =", (result.get("verifier_result") or {}).get("rewards", {}).get("reward"))
assert (result.get("exception_info") or {}).get("exception_type") != "AgentTimeoutError"
PY
```

只有该完成性 trial 正常结束后，才把 `task.toml [agent].timeout_sec` 同步到实际采用的预算，并从 evidence 阶段重跑全部受影响证据。

## 计算题目 checksum

`task_quality_gate.py` 在 evidence/final 阶段会把当前题目目录的 checksum 与 Oracle/NOP 证据里的 `task_checksum` 比对。算法与 Harbor 一致：

```bash
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run python -c \
  "import sys; from harbor.models.task.task import Task; print(Task(sys.argv[1]).checksum)" \
  "/absolute/path/to/draft_task_<slug>"
```

该值是 `dirhash(dir, "sha256")`，**覆盖目录下所有文件**。跑完 Oracle/NOP 之后再动任何一个文件，checksum 就会变，门禁会要求重跑。

macOS Finder 可能在浏览目录时重新生成 `.DS_Store`，而 Harbor 的 dirhash 会把这个文件也纳入计算。进入 Oracle/NOP/agent 证据阶段前先删除题目目录内全部 `.DS_Store`，并在最终门禁前确认没有重新出现；不要在跑完证据后再删除它，否则同样会造成 checksum 失配。

## 自检

```bash
test -d "$TAL_HARBOR_ROOT"
test -x "$TAL_UV_BIN"
test -d "$TAL_AGENTIC_TASK_ROOT"
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run harbor --version
"$TAL_UV_BIN" run harbor trial start --help
python3 -c 'import openpyxl; print(openpyxl.__version__)'
```

如果本地目录迁移，先在 shell 中设置新值再加载：

```bash
export TAL_AGENTIC_TASK_ROOT="/new/absolute/task/root"
source "$TAL_SKILL_ROOT/scripts/local_env.sh"
```
