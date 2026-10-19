#!/usr/bin/env bash
# check-id-registry — 文档 ID 模式注册表完整性校验（DOC-GOV-001 / R25 配套）
# 仅当 config/doc-id-registry.json 被暂存时执行：校验 schema + 校验和，
# 拦截「绕过 doc-id-registry.py 直接手改注册表」的提交。
set -e
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)
REG="$REPO_ROOT/config/doc-id-registry.json"

# 只在注册表本身有暂存变更时才需要校验
if ! git diff --cached --name-only | grep -q "^config/doc-id-registry.json$"; then
  exit 0
fi

# I-047：注册表已暂存 ⇒ 本次提交必须被校验；校验脚本找不到时阻断
# （原先 exit 0：绕过 doc-id-registry.py 手改注册表即可静默通过）
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-id-registry "中央治理库定位失败"

CHECK="$REPO_ROOT/scripts/doc-id-registry.py"
[ -f "$CHECK" ] || CHECK="$CG_ROOT/scripts/doc-id-registry.py"
[ -f "$CHECK" ] || _cg_fail_closed check-id-registry "校验脚本 doc-id-registry.py 未找到"

python3 "$CHECK" validate
