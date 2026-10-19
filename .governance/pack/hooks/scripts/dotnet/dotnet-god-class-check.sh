#!/usr/bin/env bash
# dotnet-god-class-check.sh — 上帝类阈值检查（D07）
#
# 扫描 src_dir 下的 .cs 文件，检查三类违规：
#   1. 单类行数 > 1000
#   2. 同一类的 partial 文件数 > 5
#   3. 构造函数参数 > 15（regex 启发式，可能漏报）
#
# advisory 模式（不阻断提交，只警告）
#
# 配置：.governance/dotnet-paths.json 的 "src_dirs"
# 阈值可在 dotnet-paths.json 的 "god_class" 段自定义

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

STAGED_CS=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null | grep -E '\.cs$' || true)
if [ -z "$STAGED_CS" ]; then
    exit 0
fi

# 读取源码目录配置
PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"
SRC_DIRS='["src"]'
MAX_LINES=1000
MAX_PARTIAL=5
MAX_PARAMS=15
if [ -f "$PATHS_FILE" ]; then
    SRC_DIRS=$(python3 -c "import json; print(json.dumps(json.load(open('$PATHS_FILE')).get('src_dirs', ['src'])))" 2>/dev/null || echo '["src"]')
    MAX_LINES=$(python3 -c "import json; print(json.load(open('$PATHS_FILE')).get('god_class', {}).get('max_lines', 1000))" 2>/dev/null || echo 1000)
    MAX_PARTIAL=$(python3 -c "import json; print(json.load(open('$PATHS_FILE')).get('god_class', {}).get('max_partial', 5))" 2>/dev/null || echo 5)
    MAX_PARAMS=$(python3 -c "import json; print(json.load(open('$PATHS_FILE')).get('god_class', {}).get('max_params', 15))" 2>/dev/null || echo 15)
fi

VIOLATIONS=0

for src_dir in $(echo "$SRC_DIRS" | python3 -c "import json,sys; [print(d) for d in json.load(sys.stdin)]" 2>/dev/null); do
    DIR="$REPO_ROOT/$src_dir"
    [ ! -d "$DIR" ] && continue

    # 检查 1：单文件行数 > MAX_LINES（.cs 文件）
    while IFS= read -r file; do
        [ -z "$file" ] && continue
        lines=$(wc -l < "$file" 2>/dev/null | tr -d ' ')
        if [ "$lines" -gt "$MAX_LINES" ]; then
            rel=${file#$REPO_ROOT/}
            echo "  ⚠️  $rel: ${lines} 行（> ${MAX_LINES} 阈值）"
            VIOLATIONS=$((VIOLATIONS + 1))
        fi
    done < <(find "$DIR" -name "*.cs" -not -path "*/obj/*" -not -path "*/bin/*" -not -path "*/Generated/*" 2>/dev/null)

    # 检查 2：partial 文件数 > MAX_PARTIAL
    # 按类名分组统计 partial 文件
    partial_violations=$(find "$DIR" -name "*.cs" -not -path "*/obj/*" -not -path "*/bin/*" 2>/dev/null | \
        xargs grep -l "partial class" 2>/dev/null | \
        sed -E 's|.*/||; s|\.cs$||' | \
        sort | uniq -c | sort -rn | \
        awk "\$1 > $MAX_PARTIAL { print \"  ⚠️  \" \$2 \": \" \$1 \" 个 partial 文件（> ${MAX_PARTIAL}）\"; c++ } END { exit c>0 }" || true)
    if [ -n "$partial_violations" ]; then
        echo "$partial_violations"
        VIOLATIONS=$((VIOLATIONS + $(echo "$partial_violations" | wc -l | tr -d ' ')))
    fi

    # 检查 3：构造函数参数 > MAX_PARAMS（regex 启发式）
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        file=$(echo "$line" | cut -d:| -f1)
        param_count=$(echo "$line" | grep -oE '[A-Za-z<>\[\]]+ [A-Za-z_]+' | wc -l | tr -d ' ')
        if [ "$param_count" -gt "$MAX_PARAMS" ]; then
            rel=${file#$REPO_ROOT/}
            echo "  ⚠️  $rel: 构造函数 ${param_count} 参数（> ${MAX_PARAMS}）"
            VIOLATIONS=$((VIOLATIONS + 1))
        fi
    done < <(grep -rnE 'public\s+\w+\s*\([^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,[^)]*,)' "$DIR" --include="*.cs" 2>/dev/null | head -20)
done

if [ $VIOLATIONS -gt 0 ]; then
    echo "  ⚠️  发现 $VIOLATIONS 个上帝类嫌疑（advisory，不阻断提交）"
    echo "     详见 D07 上帝类禁令 — 三阶段拆分协议"
fi

exit 0
