#!/usr/bin/env bash
# DOC-093 第2项：依赖契约 + 冻结基线（pre-commit 快扫；全量面同 verify 步）
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PY="${PYTHON:-python3}"
# staged 路径早退：受检面 = engines/** 的 import 契约
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-arch-contract '^engines/'
exec "$PY" "$ROOT/scripts/check-arch-contract.py"
