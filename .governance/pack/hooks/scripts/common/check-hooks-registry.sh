#!/usr/bin/env bash
# check-hooks-registry.sh — 钩子单一声明源四向对账（P0-4 / TK-0095）
# 闸体：scripts/check-hooks-registry.py；fail-closed（未受检 ≠ 通过）。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-hooks-registry "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-hooks-registry "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-hooks-registry \
    '^config/hooks-registry\.json$|^\.governance/hooks\.json$|^hooks/'
CHECK="$CG_ROOT/scripts/check-hooks-registry.py"
[ -f "$CHECK" ] || _cg_fail_closed check-hooks-registry "闸体 check-hooks-registry.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
