#!/usr/bin/env bash
# DOC-093 第2项：依赖契约 + 冻结基线（pre-commit 快扫；全量面同 verify 步）
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PY="${PYTHON:-python3}"
# staged 路径早退：受检面 = checker 的**全部输入**，不只 engines/**：
#   ①`engines/**/*.py`（被扫源码）②`config/arch-contract.json`（禁用规则）
#   ③`config/arch-contract-baseline.json`（冻结基线）。I-152③：旧面只有
#   `^engines/` ⇒ 单改规则/基线（收缩或 --record）时钩子 no-op，红/绿都不可见。
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-arch-contract \
    '^engines/|^config/arch-contract(-baseline)?\.json$'
exec "$PY" "$ROOT/scripts/check-arch-contract.py"
