#!/usr/bin/env bash
# commit-msg-check.sh — 提交消息格式校验钩子（R03 提交规范）
#
# 校验提交消息第一行是否符合 conventional commit 格式：
#   <type>(<scope>): <描述>
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "commit-msg" 列表包含此 hook
# 参数：$1 = git 传入的 commit 消息文件路径（由 hook-runner 透传）

MSG_FILE="$1"

# 没有消息文件则跳过（非 commit-msg 钩子场景）
if [ -z "$MSG_FILE" ] || [ ! -f "$MSG_FILE" ]; then
    exit 0
fi

# 读取第一行（跳过空行和注释行）
FIRST_LINE=$(grep -v '^#' "$MSG_FILE" | grep -v '^$' | head -1)

# 空消息跳过（让 git 自己报错）
[ -z "$FIRST_LINE" ] && exit 0

# Merge/Revert 提交跳过（自动生成，不强制格式）
echo "$FIRST_LINE" | grep -qE '^(Merge|Revert)' && exit 0

# 允许的提交类型（项目可在 .governance/commit-types 配置自定义类型）
# BL021：`merge` 显式入表——`git merge -m "merge: …"` 曾因该类型不在表内被
# 拒，merge 未由 `git merge` 完成 ⇒ post-merge 钩子不触发（auto_sync 静默
# 不跑）。merge 提交消息必须仍走 conventional 形态（或 git 自动生成的
# `Merge …`，见上一条豁免），不再要求退化成 `chore(merge)`。
ALLOWED_TYPES="feat|fix|refactor|docs|test|chore|style|perf|ci|build|merge"

# Conventional commit 格式：<type>(<scope>): <描述>
# scope 可选，描述至少 1 个字符
PATTERN="^(${ALLOWED_TYPES})(\([^)]+\))?: .+"

if ! echo "$FIRST_LINE" | grep -qE "$PATTERN"; then
    echo "  ❌ 提交消息格式不符合 conventional commit 规范"
    echo "     当前: $FIRST_LINE"
    echo "     要求: <type>(<scope>): <描述>"
    echo "     类型: feat / fix / refactor / docs / test / chore / style / perf / ci / build / merge"
    echo "     示例: feat(auth): 添加用户登录"
    echo "           fix: 修复图表渲染延迟"
    echo "           merge: 合并 wt-D3（merge 必须由 git merge 完成，post-merge 才触发）"
    echo ""
    echo "     修改消息后重新提交，或 HOOKS_SKIP=commit-msg-check 跳过"
    exit 1
fi

exit 0
