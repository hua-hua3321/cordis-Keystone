#!/usr/bin/env bash
# check-extension-surfaces.sh — 扩展面影子生成校验（P1-7 / TK-0098）；fail-closed。
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-extension-surfaces "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-extension-surfaces "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-extension-surfaces \
    '^config/extension-registry\.json$|^governance/extension-surfaces\.|^scripts/|^hooks/|^templates/'
CHECK="$CG_ROOT/scripts/gen_extension_surfaces.py"
[ -f "$CHECK" ] || _cg_fail_closed check-extension-surfaces "生成器 gen_extension_surfaces.py 未找到"
"$PYTHON" "$CHECK" --root "$CG_ROOT"
