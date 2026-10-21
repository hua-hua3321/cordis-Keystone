#!/usr/bin/env bash
# check-template-generality.sh — `templates/` 项目通用性闸（TK-central-governance-0059①）
#
# 硬规则：模板必须通用——`templates/` 不得出现注册项目名/专有路径（判据
# 真源 governance/active-projects.json）。经 bootstrap/软链部署扩散的模板
# 一旦含项目专有内容，会污染全部项目（一次污染、处处漂移）。
# 闸体：engines/check_template_generality.py（--root 中央库根）。
#
# fail-closed：解释器/闸体/注册表不可得 → 阻断（未受检 ≠ 通过）。
# 跳过：HOOKS_SKIP=check-template-generality 或 SKIP_ALL_HOOKS=1（hook-runner 处理）
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-template-generality "未找到 python3/python 解释器"

CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-template-generality "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-template-generality \
    '^templates/|^governance/active-projects\.json$'
GATE="$CG_ROOT/engines/check_template_generality.py"
[ -f "$GATE" ] || _cg_fail_closed check-template-generality "闸体 check_template_generality.py 未找到"

"$PYTHON" "$GATE" --root "$CG_ROOT"
