#!/usr/bin/env bash
# dotnet-god-class-check.sh — 上帝类阈值检查（D07）
#
# 三类违规（阈值可由 .governance/dotnet-paths.json 的 "god_class" 段覆盖）：
#   1. 单类行数 > 1000
#   2. 同一类的 partial 文件数 > 5
#   3. 构造函数参数 > 15
#
# 实现说明（2026-10-22 重写）：
#   计算逻辑统一由 deep-governance/scripts/check_god_class_threshold.py 承担，
#   本脚本只做「读暂存清单 → 早退判断 → 定位检查器 → 透传退出码」。
#
#   旧版用 `find | while read` 逐文件 fork `wc -l` / `grep`，在 SharpAutoCode
#   1573 个 .cs 上实测 112 秒；改为单进程后同一份输入为 0.24 秒。
#   旧版检查 3 的单行正则要求 15 个逗号出现在同一行内，跨行构造函数全部漏判
#   （SharpAutoCode 实测漏 14 条）；Python 版用 DOTALL 跨行匹配，口径更严。
#
# 用法：
#   bash dotnet-god-class-check.sh          # 钩子模式：仅在暂存区有 .cs 时检查
#   bash dotnet-god-class-check.sh --full   # 全仓体检：跳过暂存早退（CI / 手工）
#
# advisory 模式（不阻断提交，只警告）
# 配置：.governance/dotnet-paths.json 的 "src_dirs" 与 "god_class" 段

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
    "$SELF_DIR/../../../deep-governance/scripts/check_god_class_threshold.py" \
    "$REPO_ROOT/deep-governance/scripts/check_god_class_threshold.py" \
    "$REPO_ROOT/central-governance/deep-governance/scripts/check_god_class_threshold.py"
do
    if [ -f "$_cand" ]; then
        CHECKER="$_cand"
        break
    fi
done

if [ -z "$CHECKER" ]; then
    # 不静默通过：检查器缺失等于门禁失效，必须显式暴露
    echo "  ❌ dotnet-god-class-check: 找不到检查器 check_god_class_threshold.py"
    echo "     已尝试：$SELF_DIR/../../../deep-governance/scripts/"
    echo "             $REPO_ROOT/deep-governance/scripts/"
    echo "             $REPO_ROOT/central-governance/deep-governance/scripts/"
    echo "     处置：确认中央库 deep-governance/scripts/ 存在，或临时 HOOKS_SKIP=dotnet-god-class-check"
    exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "  ❌ dotnet-god-class-check: 未找到 python3，无法执行检查"
    exit 0
fi

PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
# advisory 语义：检查器自身的非零退出码（源目录缺失=2 / strict 命中=1）不得
# 上浮为钩子失败——否则 advisory 钩子会阻断提交，与 D07 的定位相反。
set +e
if [ -f "$PATHS_FILE" ]; then
    python3 "$CHECKER" --paths-file "$PATHS_FILE" --format hook
else
    python3 "$CHECKER" --format hook
fi
_RC=$?
set -e

if [ "$_RC" -ne 0 ]; then
    echo "  ⚠️  dotnet-god-class-check: 检查器退出码 ${_RC}（advisory，不阻断提交）"
    echo "     常见原因：.governance/dotnet-paths.json 的 src_dirs 指向不存在的目录"
fi

exit 0
