#!/usr/bin/env bash
# check-style-danger.sh — 危险 ruff 单码 --fix 形态扫描；fail-closed。
#
# 背景（2026-10-21 I-043 会话实锤）：
#   对 RUF100 单码执行 `ruff check --fix`（带 --select）会把**其他码**的 noqa
#   当 unused 剥掉（曾误删 E402 171 + F401 + E501 大部）。修 noqa 必须在全 select 下做。
#   （本注释刻意避开完整危险命令行形态，避免钩子扫到自己。）
# 本钩子扫 staged 文本里的危险形态，提交时拦，不等人事后发现。
#
# 触发：staged 含 .py/.sh/.md/.toml/.yml/.yaml/.json（正则扫描，毫秒级）。
# 跳过：HOOKS_SKIP=check-style-danger git commit
set -e

# REPO_ROOT 由 hook-runner.sh 导出；本地直调时退回当前工作树（禁再写 rev-parse——
# 仓根定位只减不增，唯一合法实现 = engines/lib/repo_locate.py）。
REPO_ROOT="${REPO_ROOT:-$(pwd)}"

STAGED=$(git -C "$REPO_ROOT" diff --cached --name-only --diff-filter=ACMR \
    -- '*.py' '*.sh' '*.md' '*.toml' '*.yml' '*.yaml' '*.json' 2>/dev/null || true)
if [ -z "$STAGED" ]; then
    exit 0
fi

# 危险形态：--fix 与 --select RUF100 同行（两个方向都扫）。
# 正则用变量拼接，避免本文件自身源码被同口径扫中。
# 与 scripts/python-style-tools.py::scan_dangerous_ruff_select 同口径
_RUF='RUF'; _100='100'
_DANGER_RE_A="ruff[^\n]*--fix[^\n]*--select[[:space:]]+${_RUF}${_100}\\b"
_DANGER_RE_B="ruff[^\n]*--select[[:space:]]+${_RUF}${_100}\\b[^\n]*--fix"
_DANGER_RE="${_DANGER_RE_A}|${_DANGER_RE_B}"
FOUND=0
for f in $STAGED; do
    [ -f "$REPO_ROOT/$f" ] || continue
    # 只看暂存区内容（工作区可能已改）
    if git -C "$REPO_ROOT" show ":$f" 2>/dev/null | grep -nE "$_DANGER_RE" \
        >/dev/null 2>&1; then
        echo "  ❌ $f 含危险形态：ruff --fix 单码 RUF100（--select 配 --fix）"
        git -C "$REPO_ROOT" show ":$f" | grep -nE "$_DANGER_RE" \
            | head -5 | sed 's/^/       /'
        FOUND=1
    fi
done

if [ "$FOUND" != "0" ]; then
    echo "  ❌ 危险 ruff 单码 --fix：会把其他码的 noqa 当 unused 剥掉"
    echo "     修法：去掉 --select 单码；noqa 类规则只在全 select 下 --fix"
    echo "     跳过: HOOKS_SKIP=check-style-danger git commit"
    exit 1
fi
echo "  ✅ 无危险 ruff 单码 --fix 形态"
