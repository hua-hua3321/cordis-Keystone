#!/usr/bin/env bash
# record-trigger-queue.sh — DOC-109 切片三：钩子失败出口 → 项目侧 trigger 队列。
# 通用包装（调度器纯度 I-011）：实现 = trigger_queue_hook.py，两腿解析——
#   ① 项目侧 pack 副本 $REPO_ROOT/.governance/pack/scripts/trigger_queue_hook.py
#   ② 回退腿 $TQ_HELPER_FALLBACK（hook-runner 导出 = runner 自在检出的中央副本）
# 队列恒写项目侧 $REPO_ROOT/.governance/trigger-queue.jsonl。
# fail-open：本脚本任何失败都不影响调用方（hook-runner）的拦截退出语义。
# 入参：$1 = 失败的钩子脚本名；REPO_ROOT / TQ_HELPER_FALLBACK 由 hook-runner 导出。
set -u
_hook="${1:-}"
_root="${REPO_ROOT:-}"
[ -n "$_hook" ] && [ -n "$_root" ] || exit 0
_py=""
for _cand in \
    "$_root/.governance/pack/scripts/trigger_queue_hook.py" \
    "${TQ_HELPER_FALLBACK:+${TQ_HELPER_FALLBACK}/scripts/trigger_queue_hook.py}"; do
    [ -n "$_cand" ] && [ -f "$_cand" ] && _py="$_cand" && break
done
[ -n "$_py" ] || exit 0
_ev="钩子拦截: ${_hook} @ $(git -C "$_root" rev-parse --short HEAD 2>/dev/null || echo 'worktree')"
python3 "$_py" --hook "$_hook" --evidence "$_ev" --project-root "$_root" \
    >/dev/null 2>&1 || true
exit 0
