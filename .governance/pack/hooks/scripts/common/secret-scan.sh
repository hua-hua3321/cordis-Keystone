#!/usr/bin/env bash
# secret-scan.sh — 敏感信息扫描钩子（R02 安全基线）
#
# 扫描 staged 区的敏感信息模式（API key/Token/password/.env 等）。
# 白名单配置：项目根 .governance/secret-scan-allowlist（每行一个正则，匹配文件路径）
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 列表包含此 hook

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

# 获取 staged 文件列表（只看新增/修改）
# TK-central-governance-0023：-c core.quotepath=false -z NUL 分隔——中文/
# 引号/换行文件名被 quotepath 转义与 read 劈半的漏扫形态消除
# （对照先例：check-html-doc.sh 同款 -z/NUL 写法）
# NUL 字节无法经命令替换存活（bash 剥离）——必须用进程替换 < <(git -z)

# 加载白名单（项目级配置，每行一个 grep -E 正则，匹配的文件路径跳过扫描）
ALLOWLIST_FILE="$REPO_ROOT/.governance/secret-scan-allowlist"
ALLOWLIST=""
if [ -f "$ALLOWLIST_FILE" ]; then
    ALLOWLIST=$(grep -v '^#' "$ALLOWLIST_FILE" | grep -v '^$' || true)
fi

# 敏感信息正则模式（大小写不敏感）
# 匹配：赋值/配置中的密钥类字符串
SECRET_PATTERNS="(api[_-]?key|apikey|secret[_-]?key|access[_-]?key|password|passwd|credential|private[_-]?key|client[_-]?secret|auth[_-]?token|bearer)[[:space:]]*[=:][[:space:]]*[\"']?[A-Za-z0-9+/=_-]{8,}"

# .env 文件中的真实值（不是变量引用 $VAR）
ENV_VALUE_PATTERNS="(DB_PASSWORD|REDIS_PASSWORD|JWT_SECRET|ENCRYPTION_KEY)[[:space:]]*=[[:space:]]*[\"']?[^\$'\"[:space:]].{7,}"

VIOLATIONS=0
while IFS= read -r -d '' file; do
    [ -z "$file" ] && continue

    # 跳过不存在的文件（删除操作）
    [ ! -f "$REPO_ROOT/$file" ] && continue

    # 白名单检查
    if [ -n "$ALLOWLIST" ]; then
        SKIP=false
        while IFS= read -r pattern; do
            [ -z "$pattern" ] && continue
            echo "$file" | grep -qE "$pattern" && { SKIP=true; break; }
        done <<< "$ALLOWLIST"
        [ "$SKIP" = true ] && continue
    fi

    # 跳过二进制文件
    file "$REPO_ROOT/$file" | grep -qi binary && continue

    # 扫描文件内容
    MATCHES=$(grep -inE "$SECRET_PATTERNS" "$REPO_ROOT/$file" 2>/dev/null | head -5 || true)
    if [ -n "$MATCHES" ]; then
        echo "  ❌ $file: 疑似敏感信息"
        echo "$MATCHES" | while IFS= read -r line; do
            echo "     $line"
        done
        VIOLATIONS=$((VIOLATIONS + 1))
        continue
    fi

    # .env 文件特殊检查
    if echo "$file" | grep -qE '\.env'; then
        ENV_MATCHES=$(grep -inE "$ENV_VALUE_PATTERNS" "$REPO_ROOT/$file" 2>/dev/null | head -3 || true)
        if [ -n "$ENV_MATCHES" ]; then
            echo "  ❌ $file: .env 含明文密钥值"
            VIOLATIONS=$((VIOLATIONS + 1))
        fi
    fi
done < <(git -c core.quotepath=false diff --cached --name-only -z --diff-filter=ACM 2>/dev/null || true)

if [ $VIOLATIONS -gt 0 ]; then
    echo ""
    echo "  ❌ secret-scan 发现 $VIOLATIONS 个文件含疑似敏感信息，提交被阻断。"
    echo "     误报？在 .governance/secret-scan-allowlist 加白名单正则。"
    exit 1
fi

exit 0
