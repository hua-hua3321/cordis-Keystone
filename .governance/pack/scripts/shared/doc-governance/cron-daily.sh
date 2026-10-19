#!/bin/bash
# =============================================================================
# 文档治理 — 每日快速扫描
# 功能：全量检查，发现 ERROR 自动报告。
# 建议 cron: 0 9 * * * (每天早9点)
#
# 安装:
#   在 Hermes 中配置 cron:
#     hermes cron create --schedule "0 9 * * *" \
#       --script /path/to/central-governance/scripts/shared/doc-governance/cron-daily.sh \
#       --name doc-governance-daily
# =============================================================================

set -e

REPO_ROOT="${1:-$PWD}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GOV_SCRIPT="$SCRIPT_DIR/doc_governance.py"
CONFIG="$REPO_ROOT/doc-governance.json"
REPORT_DIR="$REPO_ROOT/.governance-reports"

mkdir -p "$REPORT_DIR"
REPORT_FILE="$REPORT_DIR/daily-$(date +%Y%m%d).json"

if [ ! -f "$GOV_SCRIPT" ]; then
    echo "❌ 未找到治理脚本: $GOV_SCRIPT"
    exit 1
fi

PYTHON=$(command -v python3 || command -v python)

CONFIG_ARG=""
[ -f "$CONFIG" ] && CONFIG_ARG="--config $CONFIG"

echo "📋 文档治理每日扫描 — $(date)"
echo "   项目: $REPO_ROOT"
echo "   报告: $REPORT_FILE"

$PYTHON "$GOV_SCRIPT" \
    --project-dir "$REPO_ROOT" \
    $CONFIG_ARG \
    --json \
    --output "$REPORT_FILE" 2>/dev/null

# 解析结果
HAS_ERRORS=$(python3 -c "
import json
with open('$REPORT_FILE') as f:
    data = json.load(f)
s = data['summary']
print(f\"ERRORS={s['errors']} WARNINGS={s['warnings']} DOCS={s['total_docs']}\")
print(f\"HAS_ERRORS={str(s['has_errors']).lower()}\")
if s.get('fixed', 0) > 0:
    print(f\"FIXED={s['fixed']}\")
" 2>/dev/null)

echo "   结果: $HAS_ERRORS"

# 有 ERROR 时静默退出（cron 会发邮件），
# 或配置 Hermes 投递到 channel
if echo "$HAS_ERRORS" | grep -q "HAS_ERRORS=true"; then
    echo "⚠️ 发现 ERROR，请查看报告"
    exit 1
fi

echo "✅ 全部通过"
exit 0
