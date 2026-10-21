#!/usr/bin/env bash
# check-pack-bump.sh — pack 覆盖内容变更时强制指纹/对拍义务；fail-closed。
#
# 背景（2026-10-21 I-043 会话）：每批改 pack 覆盖面后若忘记 bump，只有
# 最终 preflight/verify 才爆——本钩子把义务前移到提交时。
#
# 双模式：
#   ① 中央生产者（仓根有 scripts/governance_pack.py）：staged ∩ pack manifest
#      → 必须 check-bump 通过（内容指纹与 pack-version 一致）。
#   ② 项目消费者（有 .governance/pack 副本）：staged 命中 .governance/pack/
#      → 必须 verify --project --strict 通过（防手改副本/版本漂移）。
# 无 staged 命中受检面则 no-op 绿（与 ruff-lint 的 staged 语义一致）。
#
# 跳过：HOOKS_SKIP=check-pack-bump git commit
set -e

# REPO_ROOT 由 hook-runner.sh 导出；本地直调时退回当前工作树（禁再写 rev-parse——
# 仓根定位只减不增，唯一合法实现 = engines/lib/repo_locate.py）。
REPO_ROOT="${REPO_ROOT:-$(pwd)}"

STAGED=$(git -C "$REPO_ROOT" diff --cached --name-only --diff-filter=ACMR 2>/dev/null || true)
if [ -z "$STAGED" ]; then
    exit 0
fi

source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-pack-bump "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-pack-bump "中央治理库定位失败"
PACK="$CG_ROOT/scripts/governance_pack.py"
[ -f "$PACK" ] || _cg_fail_closed check-pack-bump "闸体 governance_pack.py 未找到"

# ── ② 项目消费者：pack 副本被 staged 改动时 verify --strict ─────────
if [ ! -f "$REPO_ROOT/scripts/governance_pack.py" ] && [ -d "$REPO_ROOT/.governance/pack" ]; then
    if ! printf '%s\n' "$STAGED" | grep -qE '^\.governance/pack/'; then
        exit 0
    fi
    echo "  → 项目 pack 副本变更——verify --project --strict 机检…"
    if ! "$PYTHON" "$PACK" verify --project "$REPO_ROOT" --strict; then
        echo "  ❌ pack 副本与中央源不一致（手改/半截升级）"
        echo "     修法：python3 scripts/governance_pack.py install --project <名> --apply"
        echo "     跳过: HOOKS_SKIP=check-pack-bump git commit"
        exit 1
    fi
    echo "  ✅ 项目 pack 对拍通过"
    exit 0
fi

# ── ① 中央生产者：staged ∩ pack manifest → check-bump ──────────────
# staged ∩ pack → 命中数走 stdout；命中清单走 stderr（$( ) 只捕获 stdout）
N=$("$PYTHON" - "$CG_ROOT" "$REPO_ROOT" <<'PY'
import subprocess
import sys
from pathlib import Path
import importlib.util

cg = Path(sys.argv[1])
repo = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("gp", cg / "scripts/governance_pack.py")
mod = importlib.util.module_from_spec(spec)
sys.modules["gp"] = mod
spec.loader.exec_module(mod)
pack = {f["path"] for f in mod.build_manifest()["files"]}
raw = subprocess.check_output(
    ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
    cwd=str(repo), text=True,
)
staged = {ln.strip() for ln in raw.splitlines() if ln.strip()}
hits = sorted(staged & pack)
for h in hits[:20]:
    print(f"       {h}", file=sys.stderr)
print(len(hits))
PY
)

if [ -z "$N" ] || [ "$N" = "0" ]; then
    exit 0
fi

echo "  → pack 覆盖面变更（$N 个文件）——check-bump 义务机检…"
if ! (cd "$CG_ROOT" && "$PYTHON" "$PACK" check-bump); then
    echo "  ❌ pack 内容已变但未 bump / 指纹未固化"
    echo "     修法：python3 scripts/governance_pack.py bump --reason '…' --changed '…'"
    echo "           --changed 必须逐文件（可重复/逗号分隔）；空列表或目录级（engines、engines/）会被拒（I-151③）"
    echo "     再：python3 scripts/governance_pack.py check-bump --record"
    echo "     跳过: HOOKS_SKIP=check-pack-bump git commit"
    exit 1
fi
echo "  ✅ pack 指纹义务通过"
