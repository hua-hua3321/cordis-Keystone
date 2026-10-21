#!/bin/bash
# =============================================================================
# 文档治理 — 每周 LLM 分析
# 功能：全量扫描 + 自动修复 + LLM 分析待判断项。
# 建议 cron: 0 10 * * 1 (每周一早10点)
#
# 安装 (Hermes cron):
#   hermes cron create --schedule "0 10 * * 1" \
#     --prompt "项目: {REPO_ROOT}
#     请阅读 .governance-reports/weekly-{date}.json 中的文档治理报告。
#     对于以下类型的问题，逐一分析并给出处理建议：
#     1. OLD-TERM: 旧术语是否需要替换？上下文是否适合自动替换？
#     2. REF-UNDEFINED: 断裂的引用应该补什么？
#     3. STALE: 应归档还是更新？
#     4. SUPERSEDES: 是否需要补双向引用？
#     输出可执行的行动计划（哪些可以自动修，哪些需要人工确认）。" \
#     --script /path/to/doc-governance/cron-weekly.sh \
#     --name doc-governance-weekly
# =============================================================================

set -e

REPO_ROOT="${1:-$PWD}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GOV_SCRIPT="$SCRIPT_DIR/doc_governance.py"
CONFIG="$REPO_ROOT/doc-governance.json"
REPORT_DIR="$REPO_ROOT/.governance-reports"

mkdir -p "$REPORT_DIR"
WEEK_TAG=$(date +%Y-W%V)
REPORT_FILE="$REPORT_DIR/weekly-${WEEK_TAG}.json"
AUDIT_LOG="$REPO_ROOT/.governance-audit.log"

if [ ! -f "$GOV_SCRIPT" ]; then
    echo "❌ 未找到治理脚本"
    exit 1
fi

PYTHON=$(command -v python3 || command -v python)
CONFIG_ARG=""
[ -f "$CONFIG" ] && CONFIG_ARG="--config $CONFIG"

echo "📋 文档治理周扫描 — $WEEK_TAG"
echo "   项目: $REPO_ROOT"

# 第1步：全量扫描 + 自动修复
echo ""
echo "▸ 第1步: 全量扫描 + 自动修复"
$PYTHON "$GOV_SCRIPT" \
    --project-dir "$REPO_ROOT" \
    $CONFIG_ARG \
    --fix \
    --json \
    --output "$REPORT_FILE" 2>/dev/null

# 第2步：提取需要 LLM 分析的条目
echo ""
echo "▸ 第2步: 提取待分析条目"

LLM_INPUT="$REPORT_DIR/llm-input-${WEEK_TAG}.json"
python3 -c "
import json

with open('$REPORT_FILE') as f:
    data = json.load(f)

s = data['summary']

# 需要 LLM 判断的问题类型
judgment_codes = {'OLD-TERM', 'REF-UNDEFINED', 'STALE', 'SUPERSEDED-BY-NOT-FOUND',
                  'SUPERSEDES-NOT-BIDIRECTIONAL', 'ANCHOR-NOT-FOUND',
                  'ANCHOR-TARGET-UNINDEXED'}

judgment_items = [f for f in data['findings'] if f['code'] in judgment_codes]
mechanical_items = [f for f in data['findings'] if f['code'] not in judgment_codes]

output = {
    'project': data.get('project', '$REPO_ROOT'),
    'week': '$WEEK_TAG',
    'scanned_at': data.get('scanned_at', ''),
    'summary': s,
    'mechanical_issues': mechanical_items,
    'needs_judgment': judgment_items,
}

with open('$LLM_INPUT', 'w') as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f'   机械可处理: {len(mechanical_items)} 项')
print(f'   需 LLM 判断: {len(judgment_items)} 项')
print(f'   已自动修复: {s.get(\"fixed\", 0)} 项')
"

# 第3步：统计审计日志（过去7天的修复记录）
echo ""
echo "▸ 第3步: 审计统计"
if [ -f "$AUDIT_LOG" ]; then
    python3 -c "
import json
from datetime import datetime, timedelta

cutoff = datetime.now() - timedelta(days=7)
count = 0
with open('$AUDIT_LOG') as f:
    for line in f:
        try:
            entry = json.loads(line)
            ts = datetime.fromisoformat(entry['ts'])
            if ts >= cutoff:
                count += 1
        except:
            pass
print(f'   过去7天修复记录: {count} 条')
"
fi

echo ""
echo "✅ 周扫描完成"
echo "   报告: $REPORT_FILE"
echo "   LLM 分析输入: $LLM_INPUT"
echo ""
echo "后续: Agent 读取 $LLM_INPUT 中的 needs_judgment 项并处理"
exit 0
