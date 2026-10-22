#!/usr/bin/env bash
# check-agents-preservation.sh — AGENTS.md 内容保全不变量（TK-central-governance-0059②）
#
# 硬规则：AGENTS.md 的自动改写只允许动 canonical 标记块与指针节；其他任何
# 行变化（含「为留余量删事实」）都是 ERROR。防 R4/R6 形态的静默内容丢失。
# 闸体：engines/check_agents_preservation.py（--staged：本仓暂存区的
# AGENTS.md 逐条对 HEAD 做 diff 级保全判定）。
#
# 闸体搜索序：本仓 `.governance/engines/`（部署态镜像）→ 中央库根 `engines/`。
# fail-closed：解释器/闸体不可得 → 阻断（未受检 ≠ 通过）。
# 跳过：HOOKS_SKIP=check-agents-preservation 或 SKIP_ALL_HOOKS=1（hook-runner 处理）
set -e
source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo "")
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed check-agents-preservation "未找到 python3/python 解释器"
# P2①（TK-0059 双审 R1）：未定位到工作树 = **未受检**，不是通过——
# 旧实现 `exit 0` 与文件头「fail-closed：未受检 ≠ 通过」声明直接矛盾
# （git 不在 PATH / 非仓目录时闸静默放行，正是事故形态）。
[ -z "$REPO_ROOT" ] && _cg_fail_closed check-agents-preservation \
    "未定位到 git 工作树（git rev-parse --show-toplevel 失败）"

GATE=""
# 闸体搜索序：本仓 `.governance/engines/`（部署态镜像）→ 中央库 `engines/`。
# P2① 同族：旧实现只有项目镜像一个候选，中央库根下（无镜像的运行态）
# 必定落空 → 走 fail-closed；现补中央库腿，与 check-template-generality.sh 同构。
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed check-agents-preservation "中央治理库定位失败"
for candidate in "$REPO_ROOT/.governance/engines/check_agents_preservation.py" \
                 "$CG_ROOT/engines/check_agents_preservation.py"; do
    if [ -f "$candidate" ]; then GATE="$candidate"; break; fi
done
[ -f "$GATE" ] || _cg_fail_closed check-agents-preservation "闸体 check_agents_preservation.py 未找到"

# 闸体以包形态 import（engines.check_agents_preservation）：PYTHONPATH 指向
# **engines 包的父目录**（部署态=`<项目>/.governance`，中央态=中央库根）。
# P2⑦（TK-0059 R2）：旧实现 `dirname $GATE/../..` 得**仓根父目录**（对中央态
# 是仓库上一级，注释却称仓根），属埋雷——现取 `dirname $GATE/..` 即 engines
# 的父目录，两态都对。
source "$(dirname "${BASH_SOURCE[0]}")/_staged_paths_gate.sh"
# P1-2（TK-sharpautocode-0030 审核轮）：`.governance/preservation-allowlist.json`
# 是本闸的**配置输入面**（引擎入口即加载并 fail-closed 校验其形态）——纯
# allowlist 提交也须进闸：无 AGENTS.md 暂存则无违规、exit 0；形态非法的
# allowlist 不得因「本提交没碰 AGENTS.md」而静默放行（坏配置迟暴露）。
# trigger 图案（.governance/hooks.json）同幅扩展，两侧逐字对齐。
_cg_require_staged_paths check-agents-preservation \
    '^AGENTS\.md$|^templates/AGENTS\.md\.tpl$|^\.governance/preservation-allowlist\.json$'
GATE_ROOT=$(cd "$(dirname "$GATE")/.." && pwd)
PYTHONPATH="$GATE_ROOT${PYTHONPATH:+:$PYTHONPATH}" \
    "$PYTHON" "$GATE" --repo "$REPO_ROOT" --staged
