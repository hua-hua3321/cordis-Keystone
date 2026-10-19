#!/usr/bin/env bash
# ============================================================
# 真源：templates/review-gate/review-gate-check.sh（中央治理库）
# 项目侧 .governance/review-gate-check.sh 是**相对软连接**，不是副本
# （2026-09-18 起：防副本漂移——曾有项目漂出旧版生成物无人发现）。
# 修改本文件立即对所有项目生效，无须同步。
# ============================================================
# review-gate 审核检查（所有编辑器共用；VSCode tasks.json / git hooks 调用）
set -e
echo "[review-gate] 开始审核..."
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)
# 任务规划校验（wiring-audit）——fail-closed（DOC-031 §7 第 0 步，WB-06/W2-06 纸门修复）：
# 单一形态：脚本唯一真源 = 中央 scripts/shared/ts-js/check-task-plan.py，
# 经本文件软链的 realpath 定位（项目侧不再持有副本——2026-10-07 起统一为软链部署）。
# 不可达 = 配置错误 = 阻断；禁 `-f` 条件静默跳过
# （反面锚点：原 `if [ -f ]` 分支在脚本缺失的项目里无条件 PASS——门禁虚设）
SELF_REALPATH=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$0")
TASK_PLAN="$(dirname "$SELF_REALPATH")/../../scripts/shared/ts-js/check-task-plan.py"
if [ ! -f "$TASK_PLAN" ]; then
  echo "[review-gate] FAIL：check-task-plan.py 不可达（预期：中央 scripts/shared/ts-js/，经软链 realpath 解析）——配置错误，阻断（fail-closed）" >&2
  exit 2
fi
# G4（TK-0048）：verdict_verify 触发——收口判定=verify_gate + verdict_verify
# 双命令均 exit 0。引擎异常（exit 2）不得被收口吞掉（close_gate 透出原码）。
SELF_DIR="$(dirname "$SELF_REALPATH")"
CLOSE_GATE="$SELF_DIR/../../scripts/close_gate.py"
if [ ! -f "$CLOSE_GATE" ]; then
  echo "[review-gate] FAIL：close_gate.py 不可达——配置错误，阻断（fail-closed）" >&2
  exit 2
fi
python3 "$CLOSE_GATE" --root "$REPO_ROOT" \
  --verify-cmd python3 "$TASK_PLAN" || exit $?
echo "[review-gate] 审核通过【PASS】"
