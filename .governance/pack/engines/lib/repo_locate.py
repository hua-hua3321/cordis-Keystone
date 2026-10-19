"""repo_locate — 仓根/主检出定位单一实现（P1-1 / DOC-090 / TK-0097）。

历史上四处各写一份：submit_task._main_checkout、worktree.main_worktree_root、
governance_paths._find_repo_root、doc_governance._main_checkout_of。本模块把
**主检出判定**收敛到 `worktree`（已是 lib 内纯 stdlib 实现），并提供仓根
自判定；消费方只调用这里。
"""
from __future__ import annotations

from pathlib import Path

from . import worktree


def main_checkout_if_linked(anchor: Path) -> Path | None:
    """仅当 anchor 是 linked worktree 时返回主检出根；主检出/非 git → None。"""
    a = Path(anchor).resolve()
    try:
        if not worktree.is_linked_worktree(a):
            return None
        return worktree.main_worktree_root(a)
    except OSError:
        return None


def find_repo_root(start: Path) -> Path:
    """从 start 向上择优：三标记(.git/.governance/AGENTS.md)最内层 → 最外层 .git
    → 保守 parent.parent（与 governance_paths._find_repo_root 旧判据一致）。"""
    from pathlib import Path as _P
    start = _P(start)
    cands = [c for c in [start] + list(start.parents) if (c / ".git").exists()]
    if not cands:
        return start.parents[1] if len(start.parents) > 1 else start
    marked = [c for c in cands
              if (c / ".git").exists() and (c / ".governance").exists()
              and (c / "AGENTS.md").exists()]
    if marked:
        return max(marked, key=lambda p: len(p.parts))
    return min(cands, key=lambda p: len(p.parts))
