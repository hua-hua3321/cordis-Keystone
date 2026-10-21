#!/usr/bin/env bash
# check-gate-coverage.sh — 门禁覆盖矩阵（P1-19 / TK-0098）；fail-closed。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-gate-coverage "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-gate-coverage "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-gate-coverage \
    '^config/gate-coverage\.json$|^config/hooks-registry\.json$|^config/verify-steps\.json$|^config/verify-changed\.json$|^\.governance/hooks\.json$|^hooks/'
CHECK="$CG_ROOT/scripts/check-gate-coverage.py"
[ -f "$CHECK" ] || _cg_fail_closed check-gate-coverage "闸体 check-gate-coverage.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
