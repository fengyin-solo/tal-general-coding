#!/usr/bin/env bash
# 交付区 / 过程区布局解析与门禁接线的回归测试。
#
# 断言：
#   tasks/<task> 布局、平铺旧布局、--work-dir、TAL_WORK_ROOT 四种解析结果确定；
#   --init 建出 evidence/data/gates/notes；
#   旧布局旁挂文件能被识别，且门禁在 final 阶段据此阻断、--allow-legacy-placement 降级；
#   --purge-ds-store 不碰题目目录内的 .DS_Store（删题内文件会改 dirhash）。
#
# 用法：bash tests/test_task_workdir.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RESOLVER="$ROOT/scripts/task_workdir.py"
GATE="$ROOT/scripts/task_quality_gate.py"
SANDBOX="$(cd "$(mktemp -d /tmp/tal-workdir-test.XXXXXX)" && pwd -P)"
failures=0

check() {
  local label="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then
    printf '  ✅ %s（%s）\n' "$label" "$actual"
  else
    printf '  ❌ %s：期望 %s，实际 %s\n' "$label" "$expected" "$actual"
    failures=$((failures + 1))
  fi
}

json_field() {  # json_field <json> <key>
  python3 -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$1" "$2"
}

echo "== 布局解析"
mkdir -p "$SANDBOX/tasks/draft_task_alpha" "$SANDBOX/draft_task_beta"
out="$(python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --json)"
check "tasks/ 布局 work 目录" "$SANDBOX/work/draft_task_alpha" "$(json_field "$out" work_dir)"
check "tasks/ 布局 project_root" "$SANDBOX" "$(json_field "$out" project_root)"
check "tasks/ 布局 layout" "tasks-dir" "$(json_field "$out" layout)"
out="$(python3 "$RESOLVER" "$SANDBOX/draft_task_beta" --json)"
check "平铺旧布局 work 目录" "$SANDBOX/work/draft_task_beta" "$(json_field "$out" work_dir)"
check "平铺旧布局 layout" "flat" "$(json_field "$out" layout)"
out="$(python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --work-dir "$SANDBOX/custom" --json)"
check "--work-dir 覆盖" "$SANDBOX/custom" "$(json_field "$out" work_dir)"
check "--work-dir layout" "explicit" "$(json_field "$out" layout)"
out="$(TAL_WORK_ROOT="$SANDBOX/wroot" python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --json)"
check "TAL_WORK_ROOT 覆盖" "$SANDBOX/wroot/draft_task_alpha" "$(json_field "$out" work_dir)"
check "TAL_WORK_ROOT layout" "env" "$(json_field "$out" layout)"

echo "== --init 建目录"
python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --init >/dev/null
for sub in evidence data gates notes; do
  if [ -d "$SANDBOX/work/draft_task_alpha/$sub" ]; then
    printf '  ✅ 建出 %s/\n' "$sub"
  else
    printf '  ❌ 缺少 %s/\n' "$sub"; failures=$((failures + 1))
  fi
done

echo "== 旧布局残留识别"
touch "$SANDBOX/tasks/draft_task_alpha-authenticity.json" \
      "$SANDBOX/tasks/draft_task_alpha-ai-style-review.md"
out="$(python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --json)"
count="$(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1])["legacy_siblings"]))' "$out")"
check "识别到 2 个旁挂文件" "2" "$count"

echo "== 门禁接线（不跑 Docker，只看参数与阻断行为）"
if python3 "$GATE" --help 2>&1 | grep -q -- "--allow-legacy-placement"; then
  printf '  ✅ 门禁注册了 --allow-legacy-placement\n'
else
  printf '  ❌ 门禁未注册 --allow-legacy-placement\n'; failures=$((failures + 1))
fi
if python3 "$GATE" --help 2>&1 | grep -q -- "--work-dir"; then
  printf '  ✅ 门禁注册了 --work-dir\n'
else
  printf '  ❌ 门禁未注册 --work-dir\n'; failures=$((failures + 1))
fi
python3 "$GATE" "$SANDBOX/tasks/draft_task_alpha" --stage final --project-id 999999 \
  >"$SANDBOX/final.log" 2>&1
if grep -q "final 阶段要求过程文件位于 work 目录" "$SANDBOX/final.log"; then
  printf '  ✅ final 阶段因旧布局旁挂文件阻断\n'
else
  printf '  ❌ final 阶段未阻断旧布局旁挂文件\n'; failures=$((failures + 1))
fi
python3 "$GATE" "$SANDBOX/tasks/draft_task_alpha" --stage final --project-id 999999 \
  --allow-legacy-placement >"$SANDBOX/final-allow.log" 2>&1
if grep -q "final 阶段要求过程文件位于 work 目录" "$SANDBOX/final-allow.log"; then
  printf '  ❌ --allow-legacy-placement 未降级\n'; failures=$((failures + 1))
else
  printf '  ✅ --allow-legacy-placement 降级为警告\n'
fi

echo "== .DS_Store 清理边界"
touch "$SANDBOX/.DS_Store" "$SANDBOX/tasks/draft_task_alpha/.DS_Store"
python3 "$RESOLVER" "$SANDBOX/tasks/draft_task_alpha" --purge-ds-store >/dev/null
[ -f "$SANDBOX/.DS_Store" ] && { printf '  ❌ 项目根 .DS_Store 未清理\n'; failures=$((failures + 1)); } \
  || printf '  ✅ 项目根 .DS_Store 已清理\n'
[ -f "$SANDBOX/tasks/draft_task_alpha/.DS_Store" ] \
  && printf '  ✅ 题目目录内 .DS_Store 默认保留（不影响 dirhash）\n' \
  || { printf '  ❌ 题目目录内 .DS_Store 被误删\n'; failures=$((failures + 1)); }

echo
if [ "$failures" -eq 0 ]; then
  echo "TASK_WORKDIR_REGRESSION_PASSED"
  exit 0
fi
echo "TASK_WORKDIR_REGRESSION_FAILED: $failures 项"
exit 1
