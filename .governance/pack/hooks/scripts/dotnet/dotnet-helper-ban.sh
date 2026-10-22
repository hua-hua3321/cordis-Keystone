#!/usr/bin/env bash
# dotnet-helper-ban.sh — 检查 *Helper.cs/*Support.cs 静态类（D01 补强）
#
# 扫描 src_dir 下的 .cs 文件，检查是否有 *Helper.cs/*Support.cs 文件。
# 这些通常是"上帝类"的前兆——职责不清的工具类堆积。
#
# 实现说明（2026-10-22 重写）：
#   计算逻辑统一由 deep-governance/scripts/check_helper_ban.py 承担，
#   本脚本只做「读暂存清单 → 早退判断 → 定位检查器 → 透传退出码」。
#
#   旧版用 `find | while read` 逐文件 fork `basename` + 两次 `grep`，在
#   SharpAutoCode 1573 个 .cs 上实测 102 秒；改为单进程后同一份输入为 0.13 秒。
#   例外口径：旧版用子串 `grep -q "Builder"`（`FooBuilderHelper.cs` 会被豁免），
#   Python 版用 `endswith("Builder")`（只豁免真正的 *Builder.cs），口径更严。
#
# 用法：
#   bash dotnet-helper-ban.sh          # 钩子模式：仅在暂存区有 .cs 时检查
#   bash dotnet-helper-ban.sh --full   # 全仓体检：跳过暂存早退（CI / 手工）
#
# advisory 模式（不阻断提交，只警告）
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 包含此 hook
# 路径配置：.governance/dotnet-paths.json 的 "src_dirs"

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)
cd "$REPO_ROOT" 2>/dev/null || exit 0

FULL=0
for _arg in "$@"; do
    case "$_arg" in
        --full) FULL=1 ;;
    esac
done

# 仅当暂存区有 .cs 文件时才触发（--full 跳过此早退）
if [ "$FULL" = "0" ]; then
    STAGED_CS=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null | grep -E '\.cs$' || true)
    if [ -z "$STAGED_CS" ]; then
        exit 0
    fi
fi

# 定位检查器：本脚本位于 <中央库>/hooks/scripts/dotnet/，向上三级即中央库根
SELF_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CHECKER=""
for _cand in \
    "$SELF_DIR/../../../deep-governance/scripts/check_helper_ban.py" \
    "$REPO_ROOT/deep-governance/scripts/check_helper_ban.py" \
    "$REPO_ROOT/central-governance/deep-governance/scripts/check_helper_ban.py"
do
    if [ -f "$_cand" ]; then
        CHECKER="$_cand"
        break
    fi
done

if [ -z "$CHECKER" ]; then
    # 不静默通过：检查器缺失等于门禁失效，必须显式暴露
    echo "  ❌ dotnet-helper-ban: 找不到检查器 check_helper_ban.py"
    echo "     已尝试：$SELF_DIR/../../../deep-governance/scripts/"
    echo "             $REPO_ROOT/deep-governance/scripts/"
    echo "             $REPO_ROOT/central-governance/deep-governance/scripts/"
    echo "     处置：确认中央库 deep-governance/scripts/ 存在，或临时 HOOKS_SKIP=dotnet-helper-ban"
    exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "  ❌ dotnet-helper-ban: 未找到 python3，无法执行检查"
    exit 0
fi

PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
# advisory 语义：检查器自身的非零退出码（源目录缺失=2 / strict 命中=1）不得
# 上浮为钩子失败——否则 advisory 钩子会阻断提交，与 D01 补强的定位相反。
set +e
if [ -f "$PATHS_FILE" ]; then
    python3 "$CHECKER" --paths-file "$PATHS_FILE" --format hook
else
    python3 "$CHECKER" --format hook
fi
_RC=$?
set -e

if [ "$_RC" -ne 0 ]; then
    echo "  ⚠️  dotnet-helper-ban: 检查器退出码 ${_RC}（advisory，不阻断提交）"
    echo "     常见原因：.governance/dotnet-paths.json 的 src_dirs 指向不存在的目录"
fi

exit 0
