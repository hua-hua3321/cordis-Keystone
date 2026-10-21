#!/usr/bin/env bash
# validate-frontmatter.sh — Frontmatter 契约校验钩子
#
# 仅当 staged 区含 candidates/ 或 rules/ 文件时触发，
# 调用 scripts/validate_frontmatter.py 强制执行 governance/SCHEMA.md 契约。
# DOC-096 批B：经 filter_added_diagnostics 只拦本次新增行上的诊断
# （存量问题 warn 不拦——filter-mode=added 在钩子链默认生效）。
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 列表包含此 hook

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

# 仅当 staged 区有规则文件时才触发，避免无关提交被拖慢
# TK-central-governance-0023：-c core.quotepath=false -z + NUL 循环内
# 过滤（中文文档名 quotepath 转义后 grep .md$ 不命中=SCHEMA 契约对中文
# 文档从未触发的形态消除）
HAS_RULES=false
while IFS= read -r -d '' f; do
    case "$f" in
        candidates/*.md|rules/*.md|docs/*.md) HAS_RULES=true; break ;;
    esac
done < <(git -c core.quotepath=false diff --cached --name-only -z --diff-filter=ACM 2>/dev/null || true)
if [ "$HAS_RULES" != true ]; then
    exit 0
fi

# I-047：校验器/解释器定位不到 = 本次提交**未经 frontmatter 校验** ⇒ 阻断。
# 已暂存规则文件却跳过校验，等于 SCHEMA 契约对这次提交失效（原先静默 exit 0）。
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"

# 定位校验器：优先项目级部署，其次从脚本自身反推的中央库，再是同级目录（兼容）
SCRIPT=""
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || CG_ROOT=""
if [ -f "$REPO_ROOT/scripts/validate_frontmatter.py" ]; then
    SCRIPT="$REPO_ROOT/scripts/validate_frontmatter.py"
elif [ -n "$CG_ROOT" ] && [ -f "$CG_ROOT/scripts/validate_frontmatter.py" ]; then
    SCRIPT="$CG_ROOT/scripts/validate_frontmatter.py"
else
    _cg_fail_closed validate-frontmatter "校验器 validate_frontmatter.py 未找到"
fi

PYTHON=$(command -v python3 || command -v python)
if [ -z "$PYTHON" ]; then
    _cg_fail_closed validate-frontmatter "未找到 python3/python 解释器"
fi

echo "  → Frontmatter 契约校验（新增行过滤）..."
cd "$REPO_ROOT"
# DOC-096 批B：诊断 JSON + 只拦新增行；非 JSON/不可执行 fail-closed
FILTER="$REPO_ROOT/hooks/scripts/common/filter_added_diagnostics.py"
if [ ! -f "$FILTER" ] && [ -n "$CG_ROOT" ]; then
    FILTER="$CG_ROOT/hooks/scripts/common/filter_added_diagnostics.py"
fi
if [ -f "$FILTER" ]; then
    $PYTHON "$FILTER" --repo "$REPO_ROOT" --label validate-frontmatter -- \
        $PYTHON "$SCRIPT" --diagnostics-json || {
        echo "  ❌ Frontmatter 校验失败（新增行），提交被阻断。详见 governance/SCHEMA.md。"
        exit 1
    }
else
    # 过滤器缺失：退回全量校验（fail-closed，不静默放行）
    $PYTHON "$SCRIPT" --quiet || {
        echo "  ❌ Frontmatter 校验失败，提交被阻断。详见 governance/SCHEMA.md。"
        exit 1
    }
fi
