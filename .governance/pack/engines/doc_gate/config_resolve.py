#!/usr/bin/env python3
"""config_resolve — 文档治理项目配置的**单一解析入口**（I-147）。

背景（I-147 / D2 审核 P2-10）：读侧解析顺序曾分叉——
  · `doc_governance.py` / `check-html-doc.sh` / `doc-governance.sh` 以
    `<项目>/config/doc-governance.json` 优先；
  · `engines/doc_gate/doc_verify_html.py` / `md_to_html.py` / `doc-tier-check.py`
    以仓库根优先。
双份并存时同一项目「生效配置」分叉（doc-tier-check 对 config-only 布局误报
「未接入」；html 流水线内两套 exclude_dirs/canonical）。

本模块是唯一真源，所有消费方都经它取路径：

  优先级（唯一）：`<project>/config/doc-governance.json` → `<project>/doc-governance.json`

  · **双份并存**：以 `config/` 为准，并向 stderr 发**明确警告**（每项目每进程
    一次，含被忽略路径与消费者名）。选择「明确警告」而非 fail-loud，是按仓库
    既有 config 约定：`doc_governance` / `check-html-doc` / `doc-governance.sh`
    三处读侧与 bootstrap 写点早已是 config/ 优先（`doc_governance` README 已
    文档化），fail-loud 会让「历史项目留了两份配置」的既有布局从可用变不可用；
    警告保证分叉可见、可清理，不静默。
  · **写点**（`target_config_path`）：任一既有文件优先（绝不制造第二份），
    都无时 `config/` 目录存在则写 `config/`，否则写根——与读取侧同序，
    `bootstrap-project.deploy_docs_governance` 与 `doc-heavy-scaffold` 共用。

依赖纪律：纯 stdlib、**不 import engines 内其他模块**——脚本侧（doc_governance）
按路径独立载入本文件即可，不需要整包安装。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, Optional

CONFIG_NAME = "doc-governance.json"
CONFIG_SUBDIR = "config"

# 本进程已警告过的项目（每项目一次，避免 doc_verify_html 多入口刷屏）
_WARNED: set[str] = set()

# 单测可替换（capture 用；None = sys.stderr 实时取）
_WARN_STREAM = None


def candidate_paths(project_dir: Path | str) -> list[Path]:
    """按**优先级**返回候选配置路径（config/ 在前）。"""
    p = Path(project_dir)
    return [p / CONFIG_SUBDIR / CONFIG_NAME, p / CONFIG_NAME]


def existing_config_paths(project_dir: Path | str) -> list[Path]:
    """存在的配置路径（按优先级序）；长度 2 = 双份并存。"""
    return [c for c in candidate_paths(project_dir) if c.is_file()]


def dual_config_warning(existing: Iterable[Path], picked: Path,
                        consumer: str = "") -> str:
    """双份并存警告文案（纯函数，便于断言）。"""
    others = [str(p) for p in existing if p != picked]
    tail = f"（消费者：{consumer}）" if consumer else ""
    return (f"⚠️ [config] 双份 doc-governance.json 并存：生效 {picked}；"
            f"被忽略 {', '.join(others)}{tail}——I-147 统一优先级 config/ 优先，"
            f"请删除其中一份（`doc_governance.py --check` 报告头会显示实际配置）")


def _warn(message: str) -> None:
    stream = _WARN_STREAM if _WARN_STREAM is not None else sys.stderr
    print(message, file=stream)


def _maybe_warn_dual(project_dir: Path, existing: list[Path], picked: Path,
                     consumer: str) -> None:
    if len(existing) < 2:
        return
    try:
        key = str(Path(project_dir).resolve())
    except OSError:
        key = str(project_dir)
    if key in _WARNED:
        return
    _WARNED.add(key)
    _warn(dual_config_warning(existing, picked, consumer))


def resolve_project_config(project_dir: Path | str, *,
                           consumer: str = "",
                           warn: bool = True) -> Optional[Path]:
    """**项目根锚定**解析（doc_governance / doc_verify_html / doc-tier-check /
    hooks 用）。返回选中的配置路径；都无 → None（调用方回退内置默认）。

    consumer 仅用于双份警告文案（排障时知道是谁在报）。
    """
    existing = existing_config_paths(project_dir)
    if not existing:
        return None
    picked = existing[0]
    if warn:
        _maybe_warn_dual(Path(project_dir), existing, picked, consumer)
    return picked


def resolve_upward(hint: Path | str | None = None, *,
                   consumer: str = "",
                   stop_at_git: bool = True,
                   warn: bool = True) -> Optional[Path]:
    """**向上探索**解析（md_to_html 的 hint 语义）：从 hint 起逐级向上，
    每级按同一优先级（config/ 优先）找；到 `.git` 所在级为止。

    hint 可为不存在的路径（纯词法 parents 仍可解析）。
    """
    start = Path(hint or Path.cwd())
    if not start.is_dir():
        start = start.parent
    for cur in [start, *start.parents]:
        picked = resolve_project_config(cur, consumer=consumer, warn=warn)
        if picked is not None:
            return picked
        if stop_at_git and (cur / ".git").exists():
            break
    return None


def target_config_path(project_dir: Path | str) -> Path:
    """**写点**选择（与读侧同序；不制造第二份配置）。

    · 任一既有配置 → **生效那份**（与读侧同序：config/ 优先；双份时改的是
      真正被读的那份，不制造/改写暗配置）；
    · 都无 + config/ 目录存在 → config/（读侧优先点）；
    · 都无 + 无 config/ 目录 → 根。
    """
    p = Path(project_dir)
    existing = existing_config_paths(p)
    if existing:
        return existing[0]
    if (p / CONFIG_SUBDIR).is_dir():
        return p / CONFIG_SUBDIR / CONFIG_NAME
    return p / CONFIG_NAME


def reset_warning_state() -> None:
    """清空「已警告」缓存（测试用；生产不需要）。"""
    _WARNED.clear()
