#!/usr/bin/env bash
# check-capability-wiring — 能力接线（入册率 / 挂载点 / 声明的入口存在）常驻化
#
# 补的盲区：任何检查器都不管"能力有没有被接上"——脚本没入册、检查器没有挂载点、
# docs/config 声明了不存在的入口（promote-check.py 被三处引用即此类），
# 全部无人报。存量债由 config/capability-wiring-baseline.json 兜住，
# 这里只拦「基线外的新增」。
#
# 跳过：HOOKS_SKIP=check-capability-wiring 或 SKIP_ALL_HOOKS=1（由 hook-runner 处理）
set -e
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)

# I-047：检查器定位不到 = 门禁未执行 ⇒ 阻断（原先 exit 0 是 fail-open：
# 检查器改名/误删后提交照过，且只有一行 ⚠️，无任何判据能发现）。
# 首选从脚本自身位置反推中央库（对嵌套项目也成立），项目内副本优先。
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-capability-wiring "中央治理库定位失败"

source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
_cg_require_staged_paths check-capability-wiring \
    '^scripts/|^engines/|^config/|^\.governance/|^hooks/|^docs/|^README|^AGENTS\.md'
CHECK="$REPO_ROOT/scripts/check-capability-wiring.py"
[ -f "$CHECK" ] || CHECK="$CG_ROOT/scripts/check-capability-wiring.py"
[ -f "$CHECK" ] || _cg_fail_closed check-capability-wiring "检查器 check-capability-wiring.py 未找到"

# TK-sharpautocode-0004：--root 钉项目根——五维度只看项目自身结构，
# 中央侧未入册脚本不再阻断项目提交（空面=无债）。
python3 "$CHECK" --quiet --root "$REPO_ROOT"
