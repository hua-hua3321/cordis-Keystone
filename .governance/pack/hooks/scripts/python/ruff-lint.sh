#!/usr/bin/env bash
# ruff-lint.sh — Python 代码风格门禁（P01）
#
# 触发：staged 区含 .py 文件时（含「改名 + 改内容」的 R 状态）。
# 手段：① 项目若提供自有风格锁（含**存量棘轮基线**），优先执行它；
#       ② 否则只对本次 staged 的 .py 跑 `ruff check`（零违规才过）。
# 阻断：任一非零退出即阻断提交。
# 跳过：HOOKS_SKIP=ruff-lint git commit
#       —— 临时绕过。长期关闭请从 .governance/hooks.json 移除本钩子
#       （那里才是可审计的开关，环境变量只是应急闸）。
#
# 工具定位（按优先级）：
#   ① 环境变量 RUFF_BIN
#   ② 项目文件 .governance/ruff-bin（内容＝绝对路径；适合工具装在非 PATH 处，
#      如 WorkBuddy 门禁解释器同目录 …/binaries/python/envs/default/bin/ruff）
#   ③ PATH 上的 ruff
# 缺工具即**阻断**：启用本钩子＝声明要这个能力，缺工具是配置错误，不静默跳过。
#
# 项目自有锁：把命令行写进 .governance/ruff-lint-cmd（一行）。
#   存量项目**必须**走这条（否则历史代码全红）：自有锁内做「新代码零容忍 +
#   存量基线只许减」的棘轮，见 P01.4。
#
# 直跑分支的前置条件：项目根要有 [tool.ruff] / [tool.ruff.lint]（pyproject.toml）
#   或 ruff.toml。缺配置时 ruff 退回内置默认规则，跑出的违规与项目意图无关
#   ——那是噪声门禁，不如直接报错并把人指向 ruff-lint-cmd。
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 列表包含 "ruff-lint"

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)

# 只有 staged 区含 .py 时才跑（用 if 而非 `[ … ] && exit`：后者在条件为假时
# 整条列表返回非零，一旦成为脚本末条就会触发 set -e 隐藏退出——静默退出恰好
# 是我们要防的形态）。
# diff-filter 含 R（重命名）：漏掉 R 会放过「改名 + 改内容」的提交。
STAGED=$(git diff --cached --name-only --diff-filter=ACMR -- '*.py' 2>/dev/null || true)
if [ -z "$STAGED" ]; then
    exit 0
fi

# ── 项目自有锁优先（棘轮基线在项目侧）────────────────────────────
CMD_FILE="$REPO_ROOT/.governance/ruff-lint-cmd"
if [ -f "$CMD_FILE" ]; then
    CMD=$(grep -v '^#' "$CMD_FILE" 2>/dev/null | grep -v '^$' | head -1 || true)
    if [ -n "$CMD" ]; then
        echo "  → 代码风格门禁（项目自有锁，P01）..."
        if ! (cd "$REPO_ROOT" && eval "$CMD"); then
            echo "  ❌ 代码风格门禁未通过（P01；口径 40_02 类文档 / rules/python/01-python-style.md）"
            echo "  跳过: HOOKS_SKIP=ruff-lint git commit"
            exit 1
        fi
        echo "  ✅ 代码风格门禁通过"
        exit 0
    fi
fi

# ── 只审真实文件：软链是分发件，项目门禁不裁决中央代码 ─────────────
# staged 的 .py 常是指向中央真源的软链（如 scripts/*.py）——`[ -f ]` 对
# 「指向文件的软链」为真，会把中央库代码拖进本项目门禁（实测 E/F/W 49 处），
# 且 staged 全是软链时 STAGED 非空，会先把流程推进到「项目自有锁 / ruff
# 配置」检查，零源码项目因此被拖红。
# 过滤必须提到配置检查**之前**：过滤后无可审文件 = 零源码（或纯软链分发）
# 项目 ⇒ 直接放行。自有锁分支（上）不受影响——那是项目自己的命令。
# 只检查本次 staged 的 .py：旧写法 `check "$REPO_ROOT"` 审全仓，会把历史
# 债务算到本次提交头上（存量项目第一次提交必红 ⇒ 门禁等于不可用）。
RUFF_TARGETS=""
for _f in $STAGED; do
    if [ -L "$REPO_ROOT/$_f" ]; then continue; fi   # 软链（分发件）：不审
    if [ -f "$REPO_ROOT/$_f" ]; then RUFF_TARGETS="$RUFF_TARGETS $_f"; fi
done
if [ -z "$RUFF_TARGETS" ]; then
    exit 0  # 无真实文件可查（纯软链分发 / 全是删除）
fi

# ── 定位 ruff ───────────────────────────────────────────────────
RUFF_BIN="${RUFF_BIN:-}"
if [ -z "$RUFF_BIN" ] && [ -f "$REPO_ROOT/.governance/ruff-bin" ]; then
    # 只剥首尾空白：旧写法 `tr -d '[:space:]'` 会连路径**内部**空格一起删，
    # "/opt/my tools/ruff" → "/opt/mytools/ruff"（实测）。
    RUFF_BIN=$(head -1 "$REPO_ROOT/.governance/ruff-bin" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
fi
if [ -z "$RUFF_BIN" ]; then
    RUFF_BIN=$(command -v ruff 2>/dev/null || true)
fi

if [ -z "$RUFF_BIN" ] || [ ! -x "$RUFF_BIN" ]; then
    echo "  ❌ 未找到 ruff（P01 需要它）"
    echo "     三选一：export RUFF_BIN=<路径> / 写 .governance/ruff-bin / 装到 PATH"
    echo "     跳过: HOOKS_SKIP=ruff-lint git commit"
    exit 1
fi

# ── 直跑 ruff（无存量基线的项目走这条）──────────────────────────
RUFF_CONFIG=""
for _cand in "$REPO_ROOT/pyproject.toml" "$REPO_ROOT/ruff.toml" "$REPO_ROOT/.ruff.toml"; do
    if [ -f "$_cand" ]; then RUFF_CONFIG="$_cand"; break; fi
done
if [ -z "$RUFF_CONFIG" ]; then
    echo "  ❌ 未找到 ruff 配置（pyproject.toml 的 [tool.ruff] / ruff.toml）"
    echo "     无配置时 ruff 退回内置默认规则，报出的违规与项目意图无关。"
    echo "     二选一：① 写 [tool.ruff.lint] select=...（见 P01.1）"
    echo "             ② 用 .governance/ruff-lint-cmd 指向带存量基线的自有锁（P01.4）"
    echo "     跳过: HOOKS_SKIP=ruff-lint git commit"
    exit 1
fi
if [ "$RUFF_CONFIG" = "$REPO_ROOT/pyproject.toml" ] && \
   ! grep -qE '^\[tool\.ruff(\.[a-z]+)?\]' "$RUFF_CONFIG"; then
    echo "  ❌ $RUFF_CONFIG 里没有 [tool.ruff] / [tool.ruff.lint] 段"
    echo "     同目录存在 pyproject.toml 但无 ruff 配置时，ruff 仍会退回内置默认规则。"
    echo "     见 P01.1：配置唯一真源＝pyproject.toml 的 [tool.ruff.lint]。"
    echo "     跳过: HOOKS_SKIP=ruff-lint git commit"
    exit 1
fi

# 只检查本次 staged 的 .py（RUFF_TARGETS 已在上方按「真实文件」过滤）
echo "  → 代码风格门禁（ruff，P01，仅 staged 的 .py）..."
if ! (cd "$REPO_ROOT" && "$RUFF_BIN" check $RUFF_TARGETS); then
    echo "  ❌ ruff 报违规：配置唯一真源＝$RUFF_CONFIG 的 [tool.ruff.lint]；口径见 P01"
    echo "     存量大的项目请改用 .governance/ruff-lint-cmd 指向带基线的锁（P01.4）"
    echo "  跳过: HOOKS_SKIP=ruff-lint git commit"
    exit 1
fi
echo "  ✅ 代码风格门禁通过（staged 的 .py：0 违规）"
