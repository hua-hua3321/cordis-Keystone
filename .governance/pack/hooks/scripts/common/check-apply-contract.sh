#!/usr/bin/env bash
# check-apply-contract.sh — 跨仓写盘通道安全契约接入闸（TK-central-governance-0055）
#
# 断言所有声明 `--apply` 的脚本都接入 engines/lib/apply_contract（缺省
# dry-run / 脏检查 / 原子写 / 执行账 / auto-commit / 主检出守卫 / 写盘前置
# 断言）或显式登记 DELEGATED/READONLY 理由；未归类即 fail-closed 报红
# （防新建写盘通道绕过安全栏——TK-0049 事故形态）。
# 闸体：scripts/check-apply-contract.py。
#
# fail-closed：解释器/闸体不可得 → 阻断（未受检 ≠ 通过）。
# 跳过：HOOKS_SKIP=check-apply-contract 或 SKIP_ALL_HOOKS=1（hook-runner 处理）
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-apply-contract "未找到 python3/python 解释器"

CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-apply-contract "中央治理库定位失败"
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-apply-contract \
    '^scripts/|^engines/|^hooks/|^deep-governance/'
CHECK="$CG_ROOT/scripts/check-apply-contract.py"
[ -f "$CHECK" ] || _cg_fail_closed check-apply-contract "闸体 check-apply-contract.py 未找到"

"$PYTHON" "$CHECK" --root "$CG_ROOT"
