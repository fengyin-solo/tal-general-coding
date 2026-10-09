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

## 交互式调试环境（写 solution/tests 之前先用）

官方脚手架提供的环境调试入口，能直接进容器确认 Dockerfile 是否装齐依赖、路径是否正确：

```bash
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run harbor task start-env \
  -p "/absolute/path/to/draft_task_<slug>" -e docker -a -i
```

这一步通常就是发现「Dockerfile 少装了一个包」「WORKDIR 不对」的地方。先跑它再写验收脚本，可以避免反复跑完整 trial 才发现环境问题。

## 计算题目 checksum

`task_quality_gate.py` 在 evidence/final 阶段会把当前题目目录的 checksum 与 Oracle/NOP 证据里的 `task_checksum` 比对。算法与 Harbor 一致：

```bash
cd "$TAL_HARBOR_ROOT"
"$TAL_UV_BIN" run python -c \
  "import sys; from harbor.models.task.task import Task; print(Task(sys.argv[1]).checksum)" \
  "/absolute/path/to/draft_task_<slug>"
```

该值是 `dirhash(dir, "sha256")`，**覆盖目录下所有文件**。跑完 Oracle/NOP 之后再动任何一个文件，checksum 就会变，门禁会要求重跑。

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
