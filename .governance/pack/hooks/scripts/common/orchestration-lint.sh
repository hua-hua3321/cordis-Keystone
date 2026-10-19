#!/usr/bin/env bash
# orchestration-lint.sh — 编排语义声明化检查器薄包装（TK-sharpautocode-0002）
#
# 仅当项目配置了 .governance/orchestration-lint.json（或 config/ 下同名）才执行；
# 未配置项目零感知。引擎定位用 _cg_root()（BASH_SOURCE 反推中央根）——不复刻
# I-047 的固定相对路径回退缺陷。
#
# 安装：hooks.json "pre-commit" 含此 hook（声明制，未声明不挂）

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
PYTHON=$(command -v python3 || command -v python) || exit 0

_cg_root() {
    # 中央根定位：脚本自身反推（hooks/scripts/common/ 上三级 = 中央库根）
    (cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
}
CG_ROOT="$(_cg_root)" || { echo "❌ 中央库定位失败"; exit 1; }

ENGINE=""
for c in "$REPO_ROOT/scripts/shared/orchestration-lint.py" \
         "$CG_ROOT/scripts/shared/orchestration-lint.py"; do
    [ -f "$c" ] && ENGINE="$c" && break
done
[ -z "$ENGINE" ] && { echo "❌ orchestration-lint.py 未找到（fail-closed）"; exit 1; }

CONFIG=""
for c in "$REPO_ROOT/.governance/orchestration-lint.json" \
         "$REPO_ROOT/config/orchestration-lint.json"; do
    [ -f "$c" ] && CONFIG="$c" && break
done
if [ -z "$CONFIG" ]; then
    echo "  ⏭️  未启用编排语义检查（无 orchestration-lint.json），跳过"
    exit 0
fi

exec "$PYTHON" "$ENGINE" --config "$CONFIG" --root "$REPO_ROOT" "$@"
