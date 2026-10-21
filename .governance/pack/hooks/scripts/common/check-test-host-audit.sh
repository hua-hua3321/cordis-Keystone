#!/usr/bin/env bash
# check-test-host-audit.sh — 测试宿主副作用审计（P1-11 / TK-0099）；fail-closed。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-test-host-audit "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-test-host-audit "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-test-host-audit \
    '^tests/|^config/test-host-audit-allowlist\.json$|^scripts/test-host-audit\.py$'
CHECK="$CG_ROOT/scripts/test-host-audit.py"
[ -f "$CHECK" ] || _cg_fail_closed check-test-host-audit "闸体 test-host-audit.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
