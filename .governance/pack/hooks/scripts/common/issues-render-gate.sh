#!/usr/bin/env bash
# issues-render-gate — 项目侧台账「渲染物漂移」闸（TK-sharpautocode-0036 / DOC-105）
#
# 语义（三态）：
#   ① 无 `config/ledger.json`        → exit 0（未迁移项目 no-op；shell 层先判，不起 python）
#   ② 有配置但结构源缺失（半迁移）   → exit 1（fail-closed，提示先 `--bootstrap`）
#   ③ 有源但渲染物 ≠ render(源)      → exit 1（漂移；改源后跑 `--write`）
#
# 判据根 = `REPO_ROOT`（hook-runner 已 export；缺省 $(pwd)）。
# ⚠️ 禁止在此新增 git 仓根定位调用点（`check-capability-wiring` 的
#    repo_root_call_sites 基线按「文件::site」计数，新增一处即判 0→1 红；
#    唯一合法实现 = engines/lib/repo_locate.py）。
#
# 跳过：HOOKS_SKIP=issues-render-gate（由 hook-runner 处理并留痕）
set -e

REPO_ROOT="${REPO_ROOT:-$(pwd)}"
[ -f "$REPO_ROOT/config/ledger.json" ] || exit 0

# 中央库定位（脚本本体住在中央库，install.sh 只在项目 .git/hooks 放软链）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed issues-render-gate "中央治理库定位失败"

RENDER="$CG_ROOT/scripts/render_issues.py"
[ -f "$REPO_ROOT/scripts/render_issues.py" ] && RENDER="$REPO_ROOT/scripts/render_issues.py"
[ -f "$RENDER" ] || _cg_fail_closed issues-render-gate "检查器 render_issues.py 未找到"

python3 "$RENDER" --check --root "$REPO_ROOT"
