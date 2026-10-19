#!/usr/bin/env bash
# commit-msg-claims.sh — commit-msg 链门禁（DOC-031 §7 第 3b 步 + 增补 B3）
#
# 职责（逻辑单源在 engines/commit_msg_gate.py，本脚本只做定位与透传）：
#   ①回归声称闸：message 含 fix/修复/修正 且暂存 diff 无 tests/ 或 *test*
#     改动 → 拒绝（"回归声称必须附测试"）。
#   ②孤儿豁免对账：skip-log 有跳过记录而 review-ledger 无对应 gate 事件
#     → 拒绝（跳过了门必须在台账留裁定）。
#
# 跳过：HOOKS_SKIP=commit-msg-claims 或 SKIP_ALL_HOOKS=1（由 hook-runner
# 处理；跳过必写 skip-log——豁免留痕在时序上游，本脚本不重复写）。
#
# 参数：$1 = git 传入的 commit 消息文件路径（hook-runner 透传）

MSG_FILE="$1"

[ -z "$MSG_FILE" ] && { echo "commit-msg-claims: 缺消息文件参数" >&2; exit 2; }
[ -f "$MSG_FILE" ] || { echo "commit-msg-claims: 消息文件不存在：$MSG_FILE" >&2; exit 2; }
# 仓库根：hook-runner 已导出则直用；独立调用时自行定位（回退）
REPO_ROOT="${REPO_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || true)}"
[ -z "$REPO_ROOT" ] && { echo "commit-msg-claims: 无法确定仓库根" >&2; exit 2; }

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
. "$SELF_DIR/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || {
    echo "❌ commit-msg-claims: 无法定位中央治理库根（指纹校验失败）" >&2
    exit 2
}

exec python3 "$CG_ROOT/engines/commit_msg_gate.py" \
    --repo "$REPO_ROOT" --msg-file "$MSG_FILE"
