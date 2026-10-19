#!/usr/bin/env bash
# r25-staged-refs — 暂存区 ID 引用检查（R25 规范；只查变更行）常驻化
#
# 背景：本步骤此前**硬编码在 hooks/hook-runner.sh 末尾**，不在 `.governance/hooks.json`
# 的声明里 → 「配置 ≠ 实跑」双真源（登记在 docs/ISSUES.md 的 I-011）：
# 看配置以为 pre-commit 跑 5 步、实际跑 7 步，改配置也不会动到这两步。
# 2026-09-18 移入配置，本脚本接管原逻辑，行为不变（含跳过语义）。
#
# 与 hooks.json 里其他 common 包装的差异：本能力属**中央库自身**
# （check-staged-refs.py 按脚本位置解析 ID 注册表，cwd 是哪个仓库都无妨），
# 因此在项目侧调用时回退到同级中央库目录，而不是直接跳过。
#
# 跳过：HOOKS_SKIP=r25-staged-refs 或 SKIP_ALL_HOOKS=1（由 hook-runner 处理）
set -e
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)

# I-047：无解释器 = 门禁无法执行 ⇒ 阻断（原先 exit 0 让整个维度静默消失）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed r25-staged-refs "未找到 python3/python 解释器"

CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed r25-staged-refs "中央治理库定位失败"

CHECK=""
for candidate in \
    "$REPO_ROOT/scripts/check-staged-refs.py" \
    "$CG_ROOT/scripts/check-staged-refs.py"; do
    if [ -f "$candidate" ]; then
        CHECK="$candidate"
        break
    fi
done

if [ -z "$CHECK" ]; then
    _cg_fail_closed r25-staged-refs "检查器 check-staged-refs.py 未找到"
fi

"$PYTHON" "$CHECK"
