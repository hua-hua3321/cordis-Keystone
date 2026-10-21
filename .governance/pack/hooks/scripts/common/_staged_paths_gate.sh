#!/usr/bin/env bash
# _staged_paths_gate.sh — staged 路径条件早退（共用；I-043 后续钩子膨胀性能护栏）
#
# 为什么：钩子越来越多时，若每个都无条件全仓扫，pre-commit 墙钟会线性变差。
# 多数闸的受检面其实有明确路径边界（templates/、AGENTS.md、tests/、engines/…）。
# 本 helper 统一「staged 未命中受检面 → no-op 绿」，避免各钩子各抄一份。
#
# 用法（source 后，放在定位闸体**之后**、真正执行**之前**）：
#   source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
#   _cg_require_staged_paths check-template-generality \
#       '^templates/|^governance/active-projects\.json$'
#   … 真正执行 …
#
# 语义（_cg_require_staged_paths）：
#   - staged 为空 → exit 0
#   - staged 与 pattern 有交集 → return 0（继续执行）
#   - 有 staged 但全不匹配 → exit 0（本闸受检面未触及，no-op）
# 语义（_cg_staged_paths_hit）：
#   - 命中 → return 0；未命中/空 staged → return 1（调用方自行 exit 0）
#
# fail-closed 边界：解释器/闸体缺失仍由各钩子的 _cg_fail_closed 负责；
# 本 helper 只判断「受检面是否被触碰」，不吞执行失败。
#
# REPO_ROOT 优先取 hook-runner 导出值；本地直调退回 pwd。
# 禁止在本文件写 rev-parse（仓根定位只减不增，真源=engines/lib/repo_locate.py）。

_cg_require_staged_paths() {
    local hook_name="$1"
    local path_regex="$2"
    if [ -z "$hook_name" ] || [ -z "$path_regex" ]; then
        echo "[_staged_paths_gate] ❌ 用法: _cg_require_staged_paths <hook> <regex>" >&2
        exit 1
    fi
    local repo="${REPO_ROOT:-$(pwd)}"
    local staged
    staged=$(git -C "$repo" diff --cached --name-only --diff-filter=ACMR 2>/dev/null || true)
    if [ -z "$staged" ]; then
        exit 0
    fi
    if printf '%s\n' "$staged" | grep -qE "$path_regex"; then
        return 0
    fi
    exit 0
}

_cg_staged_paths_hit() {
    local path_regex="$1"
    local repo="${REPO_ROOT:-$(pwd)}"
    local staged
    staged=$(git -C "$repo" diff --cached --name-only --diff-filter=ACMR 2>/dev/null || true)
    if [ -z "$staged" ]; then
        return 1
    fi
    printf '%s\n' "$staged" | grep -qE "$path_regex"
}
