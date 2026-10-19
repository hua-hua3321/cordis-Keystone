#!/usr/bin/env bash
# ============================================================
# 来源：提取自 envoytask（2026-08-22）—— 归属：套 A 通用规则配套 hook wrapper
# 用途：ts-js 项目 pre-commit wrapper（检测 staged 任务文件 → 调 check-task-plan.py）
# 真源：本文件是 central-governance 唯一真源；项目侧 scripts/hooks/task-plan-check.sh
#       是**相对软连接**，不是副本（2026-09-18 起防漂移：副本曾需逐仓对账且会漂）
# 同步：bootstrap --copy-scripts 部署（文件一律软链）；改本文件全项目立即生效
# ============================================================
# pre-commit 钩子：任务规划单元五要素强制校验（wiring-audit，ts-js 项目通用）。
# 只校验本次 staged 的 TASK_DIR/wt-*.md；无变更则跳过。
# 常量从 .governance/wiring-constants.json 读取（单一事实源）。
set -euo pipefail

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo "")
[ -z "$REPO_ROOT" ] && exit 0

# TASK_DIR 从常量文件读（缺省 meta/tasks）
TASK_DIR="meta/tasks"
CONSTANTS="$REPO_ROOT/.governance/wiring-constants.json"
if [ -f "$CONSTANTS" ]; then
    TASK_DIR=$(python3 -c "import json; print(json.load(open('$CONSTANTS')).get('task_dir', 'meta/tasks'))" 2>/dev/null || echo "meta/tasks")
fi

STAGED=$(git diff --cached --name-only --diff-filter=ACM | grep -E "^$TASK_DIR/wt-.*\.md$" || true)
if [ -z "$STAGED" ]; then
    exit 0
fi

ARGS=""
for f in $STAGED; do
    ARGS="$ARGS $REPO_ROOT/$f"
done

python3 "$REPO_ROOT/scripts/check-task-plan.py" $ARGS
