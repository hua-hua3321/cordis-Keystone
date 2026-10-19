#!/usr/bin/env bash
# _locate-central.sh — 定位中央治理库根（供 hooks/scripts/common/ 下各包装脚本复用）
#
# 为什么需要它（I-047）：包装脚本原先只用 `$REPO_ROOT/scripts/<检查器>` 与
# `$REPO_ROOT/../central-governance/scripts/<检查器>` 两个候选定位检查器。
# 后者对**嵌套项目**失效——例如 digital-employee-platform 位于
# `Projects/activeCode/digital-employee-platform`，其 `../central-governance`
# 指向不存在的 `Projects/activeCode/central-governance`。于是检查器"应该在却
# 找不到"，包装脚本只能 exit 0 跳过（fail-open）。
#
# 正确做法：包装脚本**本身就住在中央库里**（install.sh 只在项目 .git/hooks/
# 放软链，脚本本体不复制），所以从 `${BASH_SOURCE[0]}` 反推是最可靠的定位——
# 与项目位置完全无关。
#
# 用法（在包装脚本里 source 本文件后）：
#   CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || exit 1
#   CHECK="$CG_ROOT/scripts/check-doc-consistency.py"
#
# 单一真源：定位逻辑只此一份，禁止在各包装脚本里各抄一遍（R24）。

_cg_root() {
    local self="${1:-}"
    [ -n "$self" ] || return 1
    local self_dir root
    self_dir="$(cd "$(dirname "$self")" 2>/dev/null && pwd)" || return 1
    # common/ → scripts/(..) → hooks/(../..) → 中央库根(../../..)
    root="$(cd "$self_dir/../../.." 2>/dev/null && pwd)" || return 1
    # 指纹校验：确认确实是中央库（utils.py 是最稳定文件）；pack 形态无
    # scripts/utils.py，用 pack 元数据指纹兜底（P1-1）。
    if [ -f "$root/scripts/utils.py" ]; then
        echo "$root"; return 0
    fi
    # 指纹非空/形态校验：空 {} 或占位文件不得冒充中央库（P1-9 P2）
    for _meta in "$root/pack-manifest.json" "$root/pack-meta.json" \
                 "$root/governance/pack-version.json" \
                 "$root/.governance/pack/pack-meta.json"; do
        [ -s "$_meta" ] || continue
        if grep -qE '"(pack_version|content_fingerprint|files)"' "$_meta"; then
            echo "$root"; return 0
        fi
    done
    return 1
}

# _cg_fail_closed —— 检查器/解释器定位不到时的一致收口。
# 语义：**未受检 ≠ 通过**（与 hook-runner.sh 顶部的失败姿态一致）。
# 打印可操作的修复指引后 exit 1；逃生门是 HOOKS_SKIP（由 hook-runner 处理）。
_cg_fail_closed() {
    local hook_name="$1" what="$2"
    echo "[${hook_name}] ❌ ${what}——门禁无法执行，提交被阻断（未受检 ≠ 通过）" >&2
    echo "  修复：① 确认中央治理库已克隆且 scripts/ 完整；" >&2
    echo "        ② 确需临时绕过：HOOKS_SKIP=${hook_name} git commit" >&2
    exit 1
}
