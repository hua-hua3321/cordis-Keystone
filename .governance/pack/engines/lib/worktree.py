"""worktree — git worktree 拓扑解析（只读，TK-central-governance-0052）。

背景：`git worktree` 的 linked worktree **不随 checkout 携带 gitignored 的
运行时产物**（`.governance/review-ledger.jsonl`、`.governance/decisions.jsonl`
等）。门禁读侧若只认当前 checkout，就会把「worktree 内不存在」误读成
「空账」——历史 skip-log 条目因此全判孤儿豁免，任何提交都被拒。

本模块只提供**只读**拓扑原语：给定任意 checkout 根，解析「主 worktree 根」
与「是否 linked worktree」。写侧一律不跨 checkout（worktree 的写入留在
worktree，主检出的写入留在主检出）——回退只发生在读取侧。

依赖纪律：纯 stdlib，不依赖 engines 内其他模块（可被 engines/lib 与
scripts/ 双向复用，避免第二份 `git worktree list` 真源）。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

# 解析超时（秒）：git 拓扑查询是本地元数据操作，超时只可能是环境异常；
# 超时按「解析失败」处理（返回 None），由调用方退回"不跨 checkout"的安全侧。
_GIT_TIMEOUT = 10


def _git(repo_root: Path, *args: str) -> str | None:
    """跑一条 git 子命令；非 0 / 超时 / 无 git 一律返回 None（不抛）。

    门禁读侧对「无法取证」的姿态是**退回安全侧**（不跨 checkout 读取），
    不是 fail-open 放行——调用方据此保持既有行为。
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def main_worktree_root(repo_root: Path) -> Path | None:
    """主 worktree 根（主检出）；非 git 仓 / git 不可用 → None。

    首选 `git worktree list --porcelain` 的**首项**（git 文档：主 worktree
    恒列首位）；该形态不可用时（旧 git）回退
    `git rev-parse --git-common-dir` 的父目录（`.git` 目录所在即主检出根）。
    """
    out = _git(repo_root, "worktree", "list", "--porcelain")
    if out:
        for line in out.splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree "):].strip()
                if path:
                    return Path(path)
    common = _git(repo_root, "rev-parse", "--git-common-dir")
    if common:
        p = Path(common.strip())
        if not p.is_absolute():
            p = Path(repo_root) / p
        return p.resolve().parent
    return None


def is_linked_worktree(repo_root: Path) -> bool:
    """当前 checkout 是否为 linked worktree（非主检出）。

    判据：`rev-parse --show-toplevel`（当前 checkout 根）≠ 主 worktree 根。
    非 git 仓 / 解析失败 → False（退回"不跨 checkout"的安全侧）。
    """
    top = _git(repo_root, "rev-parse", "--show-toplevel")
    main = main_worktree_root(repo_root)
    if not top or main is None:
        return False
    return Path(top.strip()).resolve() != Path(main).resolve()
