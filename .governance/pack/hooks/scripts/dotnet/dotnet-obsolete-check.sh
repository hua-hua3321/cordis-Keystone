#!/usr/bin/env bash
# dotnet-obsolete-check.sh — [Obsolete] 特性检查（D08）
#
# 扫描 .cs 文件中的 [Obsolete] 使用：
#   1. 裸 [Obsolete]（不带消息参数）→ 警告（调用方不知为何废弃）
#   2. 统计 [Obsolete] 总数（技术债务追踪）
#
# 实现说明（2026-10-22 重写）：
#   计算逻辑由 deep-governance/scripts/check_obsolete_attrs.py 承担，本脚本只做
#   「读暂存清单 → 早退判断 → 定位检查器 → 透传退出码」。
#
#   旧版用两次 `grep -r` 全仓扫（`-rnE` 找裸标记 + `-rlE` 统计文件数）。macOS
#   BSD grep 对 1573 个 UTF-8 `.cs` 单次约 9~11 秒，两次合计 11.7 秒；
#   `LC_ALL=C` 只快约 20%（locale 不是主因）。改为单进程一次遍历后 0.12 秒。
#   输出格式与旧版逐行一致（含绝对路径、前 5 行截断、按行/按文件两套计数）。
#
# 用法：
#   bash dotnet-obsolete-check.sh          # 钩子模式：仅在暂存区有 .cs 时检查
#   bash dotnet-obsolete-check.sh --full   # 全仓体检：跳过暂存早退（CI / 手工）
#
# advisory 模式（不阻断提交）
# 配置：.governance/dotnet-paths.json 的 "src_dirs"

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
    "$SELF_DIR/../../../deep-governance/scripts/check_obsolete_attrs.py" \
    "$REPO_ROOT/deep-governance/scripts/check_obsolete_attrs.py" \
    "$REPO_ROOT/central-governance/deep-governance/scripts/check_obsolete_attrs.py"
do
    if [ -f "$_cand" ]; then
        CHECKER="$_cand"
        break
    fi
done

if [ -z "$CHECKER" ]; then
    # 不静默通过：检查器缺失等于门禁失效，必须显式暴露
    echo "  ❌ dotnet-obsolete-check: 找不到检查器 check_obsolete_attrs.py"
    echo "     已尝试：$SELF_DIR/../../../deep-governance/scripts/"
    echo "             $REPO_ROOT/deep-governance/scripts/"
    echo "             $REPO_ROOT/central-governance/deep-governance/scripts/"
    echo "     处置：确认中央库 deep-governance/scripts/ 存在，或临时 HOOKS_SKIP=dotnet-obsolete-check"
    exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "  ❌ dotnet-obsolete-check: 未找到 python3，无法执行检查"
    exit 0
fi

PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
# advisory 语义：检查器自身的非零退出码（源目录缺失=2 / strict 命中=1）不得
# 上浮为钩子失败——否则 advisory 钩子会阻断提交，与 D08 的定位相反。
set +e
if [ -f "$PATHS_FILE" ]; then
    python3 "$CHECKER" --paths-file "$PATHS_FILE"
else
    python3 "$CHECKER"
fi
_RC=$?
set -e

if [ "$_RC" -ne 0 ]; then
    echo "  ⚠️  dotnet-obsolete-check: 检查器退出码 ${_RC}（advisory，不阻断提交）"
    echo "     常见原因：.governance/dotnet-paths.json 的 src_dirs 指向不存在的目录"
fi

exit 0
