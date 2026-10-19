#!/usr/bin/env bash
# dotnet-obsolete-check.sh — [Obsolete] 特性检查（D08）
#
# 扫描 .cs 文件中的 [Obsolete] 使用：
#   1. 裸 [Obsolete]（不带消息参数）→ 警告（调用方不知为何废弃）
#   2. 统计 [Obsolete] 总数（技术债务追踪）
#
# advisory 模式（不阻断提交）
# 配置：.governance/dotnet-paths.json 的 "src_dirs"

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

STAGED_CS=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null | grep -E '\.cs$' || true)
if [ -z "$STAGED_CS" ]; then
    exit 0
fi

# 读取源码目录配置
PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
SRC_DIRS='["src"]'
if [ -f "$PATHS_FILE" ]; then
    SRC_DIRS=$(python3 -c "import json; print(json.dumps(json.load(open('$PATHS_FILE')).get('src_dirs', ['src'])))" 2>/dev/null || echo '["src"]')
fi

WARNINGS=0

for src_dir in $(echo "$SRC_DIRS" | python3 -c "import json,sys; [print(d) for d in json.load(sys.stdin)]" 2>/dev/null); do
    DIR="$REPO_ROOT/$src_dir"
    [ ! -d "$DIR" ] && continue

    # 检查 1：裸 [Obsolete]（不带参数）
    # 匹配 [Obsolete] 或 [ObsoleteAttribute] 后面紧跟换行或非括号字符（没有 ( 说明没参数）
    BARE_OBSOLETE=$(grep -rnE '\[Obsolete\]|\[ObsoleteAttribute\]' "$DIR" \
        --include="*.cs" --exclude-dir=obj --exclude-dir=bin 2>/dev/null || true)

    if [ -n "$BARE_OBSOLETE" ]; then
        echo "  ⚠️  裸 [Obsolete]（缺少原因和替代说明）："
        echo "$BARE_OBSOLETE" | head -5 | while IFS= read -r line; do
            echo "     $line"
        done
        BARE_COUNT=$(echo "$BARE_OBSOLETE" | wc -l | tr -d ' ')
        echo "     共 $BARE_COUNT 处 → 加消息参数：[Obsolete(\"原因，使用 X 替代\")]"
        WARNINGS=$((WARNINGS + BARE_COUNT))
    fi

    # 检查 2：统计 [Obsolete] 总数（技术债务）
    TOTAL=$(grep -rlE '\[Obsolete' "$DIR" \
        --include="*.cs" --exclude-dir=obj --exclude-dir=bin 2>/dev/null | wc -l | tr -d ' ')

    if [ "$TOTAL" -gt 0 ]; then
        # 只在 staged 区有 .cs 变更时才报（避免每次都输出）
        echo "  ℹ️  [Obsolete] 总计：$TOTAL 个文件含废弃标记（技术债务追踪）"
    fi
done

if [ $WARNINGS -gt 0 ]; then
    echo "  ⚠️  $WARNINGS 处裸 [Obsolete]（advisory，不阻断提交）"
    echo "     详见 D08 过时标记规范 — 必须带原因和替代方案"
fi

exit 0
