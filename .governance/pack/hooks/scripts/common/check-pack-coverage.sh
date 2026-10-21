#!/usr/bin/env bash
# check-pack-coverage.sh — pack 覆盖面闭合（P1-9 / TK-0098）；fail-closed。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-pack-coverage "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-pack-coverage "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-pack-coverage \
    '^scripts/utils\.py$|^scripts/check-pack-coverage\.py$|^governance/pack-version\.json$|^engines/|^hooks/|^templates/'
CHECK="$CG_ROOT/scripts/check-pack-coverage.py"
[ -f "$CHECK" ] || _cg_fail_closed check-pack-coverage "闸体 check-pack-coverage.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
