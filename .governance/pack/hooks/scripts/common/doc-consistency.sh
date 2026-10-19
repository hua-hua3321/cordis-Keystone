#!/usr/bin/env bash
# doc-consistency — 文档-实际一致性检查（`--staged`）常驻化
#
# 背景：本步骤此前**硬编码在 hooks/hook-runner.sh 末尾**，不在 `.governance/hooks.json`
# 的声明里 → 「配置 ≠ 实跑」双真源（登记在 docs/ISSUES.md 的 I-011）。
# 2026-09-18 移入配置，本脚本接管原逻辑，行为不变。
#
# `--staged`：只因本次暂存改动引入的问题而失败，避免一处全库遗留债阻断所有提交
# （2026-09-18 补齐检查器后踩到：一条无关的 docs 引用缺失让仓库无法提交）。
# 全库债由 `governance.py audit`（维度14）全量兜底。
#
# 判据范围（docs/ISSUES.md I-023，**已结项**）：`check-doc-consistency.py` 的判据根
# 由脚本自身位置推出 ⇒ **一律检中央库**——这是**设计**，不是错位（同族检查器无一
# 接受 `--project-dir`，且已加回归锁钉死，见 tests/test_checker_identity_inputs.py）。
# 从项目根调用时本步骤检的因此是中央库；**跨仓不阻断**由检查器的 `--staged` 作用域
# 保证（暂存集取调用方仓，调用方仓 ≠ 中央库时全部发现降级为提示、不阻断项目提交
# ——TK-sharpautocode-0018：中央自身的债不得拦下注册项目的提交）。
#
# 跳过：HOOKS_SKIP=doc-consistency 或 SKIP_ALL_HOOKS=1（由 hook-runner 处理）
set -e
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)

# I-047：无解释器 = 门禁无法执行 ⇒ 阻断（原先 exit 0 让整个维度静默消失）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed doc-consistency "未找到 python3/python 解释器"

CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed doc-consistency "中央治理库定位失败"

CHECK=""
for candidate in \
    "$REPO_ROOT/scripts/check-doc-consistency.py" \
    "$CG_ROOT/scripts/check-doc-consistency.py"; do
    if [ -f "$candidate" ]; then
        CHECK="$candidate"
        break
    fi
done

if [ -z "$CHECK" ]; then
    _cg_fail_closed doc-consistency "检查器 check-doc-consistency.py 未找到"
fi

"$PYTHON" "$CHECK" --staged
