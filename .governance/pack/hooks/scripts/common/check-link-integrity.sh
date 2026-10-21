#!/usr/bin/env bash
# check-link-integrity — 维度15（链接可达 / 目录清单完整 / 引用文件存在 / 模板对中央库的引用）常驻化
#
# 背景：scripts/check-link-integrity.py 建成后长期**零执行挂载点**——hooks.json、
# hook-runner、cron 都没有它，维度 15 只有人记得手动跑才生效（登记在 docs/ISSUES.md
# 的 I-003）。本包装把它接进 pre-commit 链。
#
# DOC-096 批B：经 filter_added_diagnostics 只拦本次新增行上的诊断
# （存量问题 warn 不拦——filter-mode=added 在钩子链默认生效）。
#
# 跳过：HOOKS_SKIP=check-link-integrity 或 SKIP_ALL_HOOKS=1（由 hook-runner 处理）
set -e
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)

# I-047：定位不到检查器 ⇒ 阻断，不再静默 exit 0（详见 _locate-central.sh 说明）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-link-integrity "中央治理库定位失败"

CHECK="$REPO_ROOT/scripts/check-link-integrity.py"
[ -f "$CHECK" ] || CHECK="$CG_ROOT/scripts/check-link-integrity.py"
[ -f "$CHECK" ] || _cg_fail_closed check-link-integrity "检查器 check-link-integrity.py 未找到"

PYTHON=$(command -v python3 || command -v python)
[ -n "$PYTHON" ] || _cg_fail_closed check-link-integrity "未找到 python3/python 解释器"

source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-link-integrity \
    '^docs/|^governance/|^rules/|^templates/|^README|^AGENTS\.md|^USAGE\.md|^config/|^scripts/check-link-integrity'
echo "  → 链接与目录清单检查（新增行过滤）..."
cd "$REPO_ROOT"
FILTER="$REPO_ROOT/hooks/scripts/common/filter_added_diagnostics.py"
if [ ! -f "$FILTER" ] && [ -n "$CG_ROOT" ]; then
    FILTER="$CG_ROOT/hooks/scripts/common/filter_added_diagnostics.py"
fi
if [ -f "$FILTER" ]; then
    $PYTHON "$FILTER" --repo "$REPO_ROOT" --label check-link-integrity -- \
        $PYTHON "$CHECK" --diagnostics-json
else
    # 过滤器缺失：退回全量检查（fail-closed）
    $PYTHON "$CHECK" --quiet
fi
