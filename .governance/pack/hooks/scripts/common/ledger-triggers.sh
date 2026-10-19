#!/usr/bin/env bash
# ledger-triggers — 待办台账「触发」列求值（R26 触发延伸）：触发条件到了当场提示，防"到期没人查"
#
# 背景：台账条目的触发时机此前只写自由文本，依赖人工记得回来查（SharpAutoCode
# 缺口分流实践暴露的痛点）。本钩子把「触发」列（file:/done:/manual: DSL）机器求值：
# - file:<glob>  暂存文件命中 → 条目到期提示
# - done:<ID>    依赖条目已解决 → 点亮
# - manual:      计数提醒开工时人工判断（语义归人，R26 分工）
#
# advisory：命中只打印、不阻断（触发≠阻断）；项目想要硬门禁用 --strict。
# 跳过：HOOKS_SKIP=ledger-triggers 或 SKIP_ALL_HOOKS=1（由 hook-runner 处理）
set -e

# 台账不存在 / 无「触发」列 → 脚本自身 no-op（老项目不迁移也能装）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed ledger-triggers "中央治理库定位失败"

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)
CHECK="$REPO_ROOT/scripts/check_ledger_triggers.py"
[ -f "$CHECK" ] || CHECK="$CG_ROOT/scripts/check_ledger_triggers.py"
[ -f "$CHECK" ] || _cg_fail_closed ledger-triggers "检查器 check_ledger_triggers.py 未找到"

python3 "$CHECK" --staged --quiet
