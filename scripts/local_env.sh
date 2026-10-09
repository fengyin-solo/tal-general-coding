#!/bin/sh
# Verified local defaults for tal-general-coding.
#
# 这个 skill 在本机可能存在于多个安装位置（例如 ~/.codex/skills 与
# ~/.kunlunxiaozhi/skills）。脚本会自动解析自身所在目录并导出 TAL_SKILL_ROOT，
# 因此文档与命令可以统一写成 "$TAL_SKILL_ROOT/scripts/..."，不必写死绝对路径。
#
# Override any TAL_* variable before sourcing.

# --- 解析 skill 根目录（兼容 bash / zsh / POSIX sh）---
if [ -n "${BASH_SOURCE:-}" ]; then
  _tal_self="${BASH_SOURCE[0]}"
elif [ -n "${ZSH_VERSION:-}" ]; then
  eval '_tal_self="${(%):-%x}"'
else
  _tal_self="$0"
fi
if [ -n "${_tal_self:-}" ] && [ -f "$_tal_self" ]; then
  TAL_SKILL_ROOT="$(cd "$(dirname "$_tal_self")/.." && pwd)"
fi
unset _tal_self

: "${TAL_SKILL_ROOT:=$HOME/.codex/skills/tal-general-coding}"
: "${TAL_HARBOR_ROOT:=$HOME/Desktop/hl-harbor}"
: "${TAL_UV_BIN:=$HOME/.local/bin/uv}"
: "${TAL_AGENTIC_TASK_ROOT:=/Users/fengyin/项目/TalentsAI/Agentic Coding/agenticCoding 任务数据}"
# 历史题缓存由 tal-general-coding / tal-agentic-coding 共用，保持同一路径
: "${TAL_GENERAL_CODING_CACHE:=${CODEX_HOME:-$HOME/.codex}/state/tal-general-coding/task-cache.json}"
: "${TAL_AGENTIC_CODING_CACHE:=$TAL_GENERAL_CODING_CACHE}"
export TAL_SKILL_ROOT TAL_HARBOR_ROOT TAL_UV_BIN TAL_AGENTIC_TASK_ROOT
export TAL_GENERAL_CODING_CACHE TAL_AGENTIC_CODING_CACHE

if [ ! -d "$TAL_SKILL_ROOT/scripts" ]; then
  printf 'tal-general-coding: skill root not found: %s\n' "$TAL_SKILL_ROOT" >&2
  return 1 2>/dev/null || exit 1
fi
if [ ! -d "$TAL_HARBOR_ROOT" ]; then
  printf 'tal-general-coding: Harbor directory not found: %s\n' "$TAL_HARBOR_ROOT" >&2
  return 1 2>/dev/null || exit 1
fi
if [ ! -x "$TAL_UV_BIN" ]; then
  printf 'tal-general-coding: uv executable not found: %s\n' "$TAL_UV_BIN" >&2
  return 1 2>/dev/null || exit 1
fi
if [ ! -d "$TAL_AGENTIC_TASK_ROOT" ]; then
  printf 'tal-general-coding: task root not found: %s\n' "$TAL_AGENTIC_TASK_ROOT" >&2
  return 1 2>/dev/null || exit 1
fi
