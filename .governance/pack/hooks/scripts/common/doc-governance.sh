#!/usr/bin/env bash
# doc-governance.sh — 文档治理检查钩子（中央单源，全项目共用，路径配置驱动）
#
# 路径解析（50_27 W-3 批：项目可在 doc-governance 配置的 "engine" 节覆盖，
# 缺省回退通用布局——中央脚本零项目硬编码）：
#   engine.script = 文档治理引擎（相对项目根；缺省 scripts/doc-governance/doc_governance.py
#                   → 中央共享件 → 项目根，逐级回退）
#   engine.config = 治理配置（相对项目根；缺省 config/doc-governance.json
#                   → 仓库根 doc-governance.json，逐级回退）
#
# 安装：.governance/hooks.json "pre-commit" 包含 "doc-governance"；
#       hook-runner.sh 按「项目本地 → 语言 → common」优先级解析到本脚本。

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)
[ -z "$REPO_ROOT" ] && exit 0

source "$(dirname "${BASH_SOURCE[0]}")/_locate-central.sh"
PYTHON=$(command -v python3 || command -v python)
[ -z "$PYTHON" ] && _cg_fail_closed doc-governance "未找到 python3/python 解释器"
CG_ROOT="$(_cg_root "${BASH_SOURCE[0]}")" || _cg_fail_closed doc-governance "中央治理库定位失败"

# 运行时读项目配置取 engine 路径（缺省回退通用布局）
read -r ENGINE_SCRIPT ENGINE_CONFIG <<< "$(
  for cfg in "$REPO_ROOT/config/doc-governance.json" "$REPO_ROOT/doc-governance.json"; do
    [ -f "$cfg" ] || continue
    "$PYTHON" - "$cfg" <<'PY'
import json, sys
try:
    c = json.load(open(sys.argv[1], encoding="utf-8")).get("engine") or {}
    print(c.get("script", ""), c.get("config", ""))
except Exception:
    pass
PY
    break
  done
)"

# 引擎脚本：配置覆盖 → 项目软连接 → 中央共享件 → 项目根
SCRIPT=""
[ -n "$ENGINE_SCRIPT" ] && SCRIPT="$REPO_ROOT/$ENGINE_SCRIPT"
if [ -z "$SCRIPT" ] || [ ! -f "$SCRIPT" ]; then
    if [ -f "$REPO_ROOT/scripts/doc-governance/doc_governance.py" ]; then
        SCRIPT="$REPO_ROOT/scripts/doc-governance/doc_governance.py"
    elif [ -f "$CG_ROOT/scripts/shared/doc-governance/doc_governance.py" ]; then
        SCRIPT="$CG_ROOT/scripts/shared/doc-governance/doc_governance.py"
    elif [ -f "$REPO_ROOT/doc_governance.py" ]; then
        SCRIPT="$REPO_ROOT/doc_governance.py"
    fi
fi
[ -z "$SCRIPT" ] && { echo "  ⏭️  doc_governance.py 未找到，跳过"; exit 0; }

# 治理配置：配置覆盖 → config/ 完整级真源 → 仓库根（旧布局）
CONFIG=""
[ -n "$ENGINE_CONFIG" ] && [ -f "$REPO_ROOT/$ENGINE_CONFIG" ] && CONFIG="$REPO_ROOT/$ENGINE_CONFIG"
if [ -z "$CONFIG" ]; then
    for c in "$REPO_ROOT/config/doc-governance.json" "$REPO_ROOT/doc-governance.json"; do
        [ -f "$c" ] && CONFIG="$c" && break
    done
fi

echo "  → 文档治理检查（doc_governance --hook）..."
cd "$REPO_ROOT"
if [ -n "$CONFIG" ]; then
    # DOC-108 P1（TK-central-governance-0116）：--staged = pre-commit 形态——
    # inbox_integrity 暂存腿与 creation_gate_naming（M2 层1 命名阻断只看
    # staged 新增）的判据来源；本钩子只服务 pre-commit，恒传。
    $PYTHON "$SCRIPT" --project-dir "$REPO_ROOT" --hook --staged --config "$CONFIG" || {
        echo "  ❌ 文档治理检查失败，提交被阻断。"
        exit 1
    }
else
    # 响亮提示（I-041①）：挂载了钩子但无配置 = 未启用，不得静默假成功——
    # 必须让「列表上看着有文档治理、实际零检查」的状态可见
    # TK-central-governance-0007②：响亮降级（stderr + 一次性补配置提示），
    # 不静默假成功（I-041① 方向；硬阻断后置到配置铺满后另案）
    echo "  ⏭️  未启用文档治理：缺 config/doc-governance.json，本次跳过" >&2
    echo "      补配置：从中央库 templates 引入 doc-governance.json（或跑 central-governance-bootstrap）；规范见 docs/文档治理统一规范.md §五" >&2
    exit 0
fi
exit 0
