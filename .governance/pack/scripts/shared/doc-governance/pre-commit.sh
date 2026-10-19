#!/bin/sh
# pre-commit hook — 提交前自动执行文档治理检查
#
# 安装:
#   cp scripts/doc-governance/pre-commit.sh .git/hooks/pre-commit
#   chmod +x .git/hooks/pre-commit
#
# 行为:
#   1. 运行 doc_governance.py --hook（静默模式）
#   2. 有 ERROR → 阻断提交，输出简短错误列表
#   3. 全部通过 → 静默继续
#
# 跳过（临时绕过）:
#   git commit --no-verify
#   或设置 SKIP_DOC_GOVERNANCE=1

if [ -n "$SKIP_DOC_GOVERNANCE" ]; then
    exit 0
fi

# 项目根目录（git 仓库根）
PROJECT_DIR=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -z "$PROJECT_DIR" ]; then
    exit 0
fi

# 找 doc-governance 脚本
SCRIPT="$PROJECT_DIR/scripts/doc-governance/doc_governance.py"
if [ ! -f "$SCRIPT" ]; then
    # 在根目录？
    SCRIPT2="$PROJECT_DIR/doc_governance.py"
    if [ ! -f "$SCRIPT2" ]; then
        exit 0  # 没有治理脚本，不阻断
    fi
    SCRIPT="$SCRIPT2"
fi

CONFIG="$PROJECT_DIR/doc-governance.json"
if [ ! -f "$CONFIG" ]; then
    CONFIG=""  # 没有项目配置，用默认
fi

PYTHON=$(command -v python3 || command -v python)
if [ -z "$PYTHON" ]; then
    exit 0
fi

$PYTHON "$SCRIPT" --project-dir "$PROJECT_DIR" ${CONFIG:+--config "$CONFIG"} --hook
exit $?
