#!/usr/bin/env bash
# dotnet-build.sh — .NET 编译检查钩子
#
# staged 区含 .cs / .razor 文件时，运行 dotnet build 确保 0 error。
# 阻断提交条件：
#   - compiler error
#   - warning-as-error 触发的 error（如 IDE0011 缺大括号）
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 列表包含此 hook

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

# 只有 staged 区含 .cs / .razor 时才跑
STAGED=$(git diff --cached --name-only -- '*.cs' '*.razor' 2>/dev/null || true)
[ -z "$STAGED" ] && exit 0

# 找 .sln / .slnx / .csproj —— 用 git ls-files（I-046）：受 git 管控、天然排除 bin/obj、
# 不受 find -maxdepth 2 的深度盲点限制（SharpAutoCode/cordis-csharp/OKX 三仓实测零命中 ⇒ 门禁静默 no-op）
# .slnx 为 XML 解决方案新格式（cognitive-tree-csharp 实测退化为单 csproj 构建 ⇒ 漏掉其余项目），与 .sln 同级识别
SOLUTION=$(git ls-files '*.sln' 2>/dev/null | head -1)
if [ -z "$SOLUTION" ]; then
    SOLUTION=$(git ls-files '*.slnx' 2>/dev/null | head -1)
fi
if [ -z "$SOLUTION" ]; then
    CSPROJ=$(git ls-files '*.csproj' 2>/dev/null | head -1)
fi
if [ -z "$SOLUTION" ] && [ -z "$CSPROJ" ]; then
    # 受管目标落空 → 全盘回退（排除 bin/obj）；命中说明构建目标未进版本管控（OKX 实例），响亮暴露
    SOLUTION=$(find "$REPO_ROOT" \( -name "*.sln" -o -name "*.slnx" \) -not -path "*/bin/*" -not -path "*/obj/*" 2>/dev/null | head -1)
    if [ -z "$SOLUTION" ]; then
        CSPROJ=$(find "$REPO_ROOT" -name "*.csproj" -not -path "*/bin/*" -not -path "*/obj/*" 2>/dev/null | head -1)
    fi
    if [ -n "$SOLUTION" ] || [ -n "$CSPROJ" ]; then
        echo "  ⚠️ dotnet-build：sln/csproj 存在但未受 git 管控（git ls-files 零命中），本次仍编译磁盘上的目标；建议 git add 构建目标" >&2
    fi
fi
if [ -z "$SOLUTION" ] && [ -z "$CSPROJ" ]; then
    # 响亮放行（I-046）：staged 有 .cs 却无任何 sln/csproj 是异常形态，
    # 静默 exit 0 会让「门禁已挂载」成为绿灯假象——必须可见
    echo "  ⚠️ dotnet-build: git ls-files 未发现 .NET 目标——门禁空转（I-046）：staged 含 .cs/.razor 却找不到任何 .sln/.slnx/.csproj，跳过编译校验（请检查项目结构）" >&2
    exit 0
fi

echo "  → .NET 编译校验（dotnet build）..."
BUILD_LOG=$(mktemp)
trap "rm -f $BUILD_LOG" EXIT

if [ -n "$SOLUTION" ]; then
    BUILD_TARGET="$SOLUTION"
else
    BUILD_TARGET="$CSPROJ"
fi

PROJECT_NAME=$(basename "$REPO_ROOT")
CACHE_DIR="$REPO_ROOT/.governance/.cache"
mkdir -p "$CACHE_DIR"

# 用 --no-restore 加速，只编译 staged 项目
# TK-sharpautocode-0049：if ! dotnet build | tee 判的是 tee 退出码（恒 0），
# 构建失败被吞、失败分支死代码恒绿（Y-253 CS8821 漏拦同根因）。
# 修法定点 PIPESTATUS[0]（不全局加 pipefail：脚本既有 | head -1 管道在
# SIGPIPE 语义下行为面会全局变化，逐一核查成本高且无必要）。
dotnet build "$BUILD_TARGET" -c Debug -v minimal --no-restore \
        2>&1 | tee "$BUILD_LOG"
BUILD_RC=${PIPESTATUS[0]}
if [ "$BUILD_RC" -ne 0 ]; then
    ERR_COUNT=$(grep -c ': error ' "$BUILD_LOG" || true)
    echo "  ❌ 编译失败（$ERR_COUNT 个 error）"
    grep ': error ' "$BUILD_LOG" | head -10 | sed 's/^/    /'
    echo "  修复后重新 git add，再 commit"
    echo "  跳过: HOOKS_SKIP=dotnet-build git commit"
    exit 1
fi

echo "  ✅ .NET 编译校验通过（0 error）"
