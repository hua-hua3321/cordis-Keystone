#!/usr/bin/env bash
# check-silent-catches.sh — 静默异常面普查（P1-18 / TK-0098）；fail-closed。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-silent-catches "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-silent-catches "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-silent-catches \
    '^scripts/|^engines/|^hooks/'
CHECK="$CG_ROOT/scripts/check-silent-catches.py"
[ -f "$CHECK" ] || _cg_fail_closed check-silent-catches "闸体 check-silent-catches.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
