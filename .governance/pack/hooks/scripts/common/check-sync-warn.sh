#!/usr/bin/env bash
# check-sync-warn.sh — 中央库变更影响检查（advisory，不阻断提交）
#
# 检查 staged 区是否含影响子项目的变更（rules/ hooks/scripts/ _manifest.yaml）。
# 如果有 → 提醒运行 check-sync.py --fix。
# 如果没有（纯文档/脚本/内部变更）→ 静默通过。
#
# 安装：由 hook-runner.sh 自动调度
# 配置：中央库自身 .governance/hooks.json 中 "pre-commit" 包含此 hook

# 影响子项目的路径模式（匹配则触发提醒）
IMPACT_PATTERNS='^rules/|^hooks/scripts/|^hooks/install\.sh$|^hooks/hook-runner\.sh$|_manifest\.yaml$'

# 获取 staged 文件列表
STAGED=$(git diff --cached --name-only 2>/dev/null || true)
if [ -z "$STAGED" ]; then
    exit 0
fi

# 检查是否有影响子项目的文件
IMPACTED=$(echo "$STAGED" | grep -E "$IMPACT_PATTERNS" || true)
if [ -z "$IMPACTED" ]; then
    # 纯内部变更（文档/脚本/测试等），不影响子项目
    exit 0
fi

# 统计影响范围
IMPACT_COUNT=$(echo "$IMPACTED" | wc -l | tr -d ' ')

# 分析影响类型
HAS_RULES=$(echo "$IMPACTED" | grep -E '^rules/' || true)
HAS_HOOKS=$(echo "$IMPACTED" | grep -E '^hooks/scripts/' || true)
HAS_MANIFEST=$(echo "$IMPACTED" | grep -E '_manifest\.yaml$' || true)

echo ""
echo "  ┌─────────────────────────────────────────────────┐"
echo "  │ ⚡ 本次提交含治理变更，可能影响子项目             │"
echo "  └─────────────────────────────────────────────────┘"
echo ""
echo "  变更文件（$IMPACT_COUNT 个）："

if [ -n "$HAS_RULES" ]; then
    RULES_COUNT=$(echo "$HAS_RULES" | wc -l | tr -d ' ')
    echo "    📏 rules/ 变更（$RULES_COUNT 个）→ 子项目 GOVERNANCE.md 规则引用可能需要同步"
fi
if [ -n "$HAS_HOOKS" ]; then
    HOOKS_COUNT=$(echo "$HAS_HOOKS" | wc -l | tr -d ' ')
    echo "    🪝 hooks/scripts/ 变更（$HOOKS_COUNT 个）→ 子项目钩子脚本可能需要更新"
fi
if [ -n "$HAS_MANIFEST" ]; then
    echo "    📋 _manifest.yaml 变更 → 子项目钩子/脚本配置可能需要同步"
fi

echo ""
echo "  提交后请运行："
echo "    python3 scripts/check-sync.py          # 检查哪些项目需要同步"
echo "    python3 scripts/check-sync.py --fix    # 自动修复差异"
echo ""

exit 0
