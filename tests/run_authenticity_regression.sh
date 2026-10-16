#!/usr/bin/env bash
# 真实性 / AI 文风 / 数据合成痕迹检查器的回归测试。
#
# 断言：
#   干净样本（人工口吻题面 + 有头部与长尾的数据）必须全绿，不允许误报；
#   模板样本（流水线骨架题面 + 单模板生成器 + 等频/连续/等步长数据）必须被拦住。
#
# 用法：bash tests/run_authenticity_regression.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIXTURES="$ROOT/tests/fixtures"
AUTH="$ROOT/scripts/check_authenticity.py"
PROFILE="$ROOT/scripts/dataset_profile.py"
failures=0

check() {
  local label="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then
    printf '  ✅ %s（exit=%s）\n' "$label" "$actual"
  else
    printf '  ❌ %s：期望 exit=%s，实际 exit=%s\n' "$label" "$expected" "$actual"
    failures=$((failures + 1))
  fi
}

echo "== 真实性与文风检查器"
python3 "$AUTH" "$FIXTURES/clean_alpha" >/dev/null 2>&1
check "干净样本单题" 0 $?
python3 "$AUTH" "$FIXTURES/clean_alpha" "$FIXTURES/clean_gamma" >/dev/null 2>&1
check "两个干净样本批量（无误报）" 0 $?
python3 "$AUTH" "$FIXTURES/templated_beta" >/dev/null 2>&1
check "模板样本单题被拦" 1 $?
python3 "$AUTH" "$FIXTURES/clean_alpha" "$FIXTURES/templated_beta" >/dev/null 2>&1
check "干净+模板混合批量被拦" 1 $?

python3 "$AUTH" "$FIXTURES/implhint_epsilon" >/dev/null 2>&1
check "实现步骤剧透=文风提示（不阻断）" 0 $?
python3 "$AUTH" "$FIXTURES/implhint_epsilon" --strict-style >/dev/null 2>&1
check "实现步骤剧透在 --strict-style 下阻断" 1 $?

echo "== 数据画像"
python3 "$PROFILE" "$FIXTURES/clean_alpha/data" --strict >/dev/null 2>&1
check "干净数据" 0 $?
python3 "$PROFILE" "$FIXTURES/templated_beta/data" --strict >/dev/null 2>&1
check "单模板数据被拦" 1 $?
python3 "$PROFILE" "$FIXTURES/clean_alpha/data" --strict --peer "$FIXTURES/templated_beta/data" >/dev/null 2>&1
check "跨题来源说明比较" 0 $?

echo "== harbor-package-review 第 0 层（L6 风控红线）"
REVIEW_ROOT="${TAL_REVIEW_SKILL_ROOT:-$HOME/.codex/skills/harbor-package-review}"
L6_WORK_ROOT="$(cd "$(mktemp -d /tmp/tal-l6-work.XXXXXX)" && pwd -P)"
# 第 0 层检查器把 authenticity JSON 写进过程区；回归时重定向到临时目录，避免污染 fixtures。
export TAL_WORK_ROOT="$L6_WORK_ROOT"
CHECK_PACKAGE="$REVIEW_ROOT/scripts/check_package.py"

l6_verdict() {
  python3 -c "
import json,sys
data=json.load(open(sys.argv[1]))
print(next(i['verdict'] for i in data['items'] if i['id']==sys.argv[2]))
" "$1" "$2"
}

if [ -f "$CHECK_PACKAGE" ]; then
  python3 "$CHECK_PACKAGE" --task-dir "$FIXTURES/clean_alpha" --peer-task-dir "$FIXTURES/clean_gamma" \
      --dataset-root "$FIXTURES/clean_alpha/data" --out /tmp/l6-clean.json >/dev/null 2>&1
  for item in AUTH-01 AUTH-02 DATA-01 DATA-02 CANARY-01; do
    check "干净样本 $item 不得 FAIL" "PASS" "$(l6_verdict /tmp/l6-clean.json $item)"
  done
  python3 "$CHECK_PACKAGE" --task-dir "$FIXTURES/templated_beta" --peer-task-dir "$FIXTURES/clean_alpha" \
      --dataset-root "$FIXTURES/templated_beta/data" --out /tmp/l6-beta.json >/dev/null 2>&1
  check "模板样本 AUTH-01 被拦" "FAIL" "$(l6_verdict /tmp/l6-beta.json AUTH-01)"
  check "模板样本 DATA-01 被拦" "FAIL" "$(l6_verdict /tmp/l6-beta.json DATA-01)"
  check "模板+干净混批 AUTH-02 不误报" "PASS" "$(l6_verdict /tmp/l6-beta.json AUTH-02)"
  python3 "$CHECK_PACKAGE" --task-dir "$FIXTURES/templated_beta" --peer-task-dir "$FIXTURES/templated_delta" \
      --out /tmp/l6-beta-delta.json >/dev/null 2>&1
  check "同骨架两题 AUTH-02 被拦" "FAIL" "$(l6_verdict /tmp/l6-beta-delta.json AUTH-02)"
  python3 "$CHECK_PACKAGE" --task-dir "$FIXTURES/templated_gamma" \
      --dataset-root "$FIXTURES/templated_gamma/data" --out /tmp/l6-gamma.json >/dev/null 2>&1
  check "流水线残留 CANARY-01 被拦" "FAIL" "$(l6_verdict /tmp/l6-gamma.json CANARY-01)"
  check "来源说明键值清单 DATA-02 被拦" "FAIL" "$(l6_verdict /tmp/l6-gamma.json DATA-02)"
else
  printf '  ⚠️ 未找到 %s，跳过第 0 层检查\n' "$CHECK_PACKAGE"
fi

echo
if [ "$failures" -eq 0 ]; then
  echo "AUTHENTICITY_REGRESSION_PASSED"
  exit 0
fi
echo "AUTHENTICITY_REGRESSION_FAILED: $failures 项"
exit 1
