#!/usr/bin/env bash
# dotnet-helper-ban.sh — 检查 *Helper.cs/*Support.cs 静态类（D01 补强）
#
# 扫描 src_dir 下的 .cs 文件，检查是否有 *Helper.cs/*Support.cs 文件。
# 这些通常是"上帝类"的前兆——职责不清的工具类堆积。
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 包含此 hook
# 路径配置：.governance/dotnet-paths.json 的 "src_dirs"

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

# 仅当 staged 区有 .cs 文件时才触发
STAGED_CS=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null | grep -E '\.cs$' || true)
if [ -z "$STAGED_CS" ]; then
    exit 0
fi

# 读取源码目录配置（默认 src/）
PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
SRC_DIRS='["src"]'
if [ -f "$PATHS_FILE" ]; then
    SRC_DIRS=$(python3 -c "import json; print(json.dumps(json.load(open('$PATHS_FILE')).get('src_dirs', ['src'])))" 2>/dev/null || echo '["src"]')
fi

# 允许的后缀例外（如 *SupportBuilder.cs 不算违规）
ALLOW_SUFFIX="Builder"

VIOLATIONS=0
for src_dir in $(echo "$SRC_DIRS" | python3 -c "import json,sys; [print(d) for d in json.load(sys.stdin)]" 2>/dev/null); do
    DIR="$REPO_ROOT/$src_dir"
    [ ! -d "$DIR" ] && continue

    # 扫描 *Helper.cs 和 *Support.cs（排除 ALLOW_SUFFIX）
    while IFS= read -r file; do
        [ -z "$file" ] && continue
        basename=$(basename "$file" .cs)
        # 检查是否以 Helper 或 Support 结尾（排除 Builder 等允许后缀）
        if echo "$basename" | grep -qE '(Helper|Support)$'; then
            if ! echo "$basename" | grep -q "$ALLOW_SUFFIX"; then
                rel=${file#$REPO_ROOT/}
                echo "  ⚠️  $rel: *Helper/*Support 类建议拆分到对应 owner service"
                VIOLATIONS=$((VIOLATIONS + 1))
            fi
        fi
    done < <(find "$DIR" -name "*.cs" -not -path "*/obj/*" -not -path "*/bin/*" -not -path "*/Generated/*" 2>/dev/null)
done

if [ $VIOLATIONS -gt 0 ]; then
    echo "  ⚠️  发现 $VIOLATIONS 个 Helper/Support 类（advisory，不阻断提交）"
    echo "     如确有必要，在 .governance/dotnet-paths.json 加 allow_patterns 白名单"
fi

exit 0
