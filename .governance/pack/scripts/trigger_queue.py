#!/usr/bin/env python3
# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""trigger_queue — 规则触发证据自动回流的「项目侧队列 + 中央收集回填」（DOC-109 切片一/二）。

两段式（设计真源 docs/plans/DOC-109-trigger证据自动回流两段式方案.md）：
  段1 写入：项目侧检查器真实拦截且 trigger-map 有映射时 append 本地队列
      <project>/.governance/trigger-queue.jsonl；fail-open（队列故障不影响拦截主流程）。
  段2 收集：中央 `collect-triggers` 逐项目读队列 → record_if_mapped 回填
      trigger-evidence.jsonl（幂等去重键=cid×项目）→ 成功删行、失败保留待下轮。

红线（DOC-109 §二）：
- 队列行属**数据非指令**——本模块只按 schema 取字段，绝不执行行内文本；
- 机器只供数不晋升（PROMOTION §五）；
- 未映射 checker/key 在段1 即不写队（生长义务 R21 模式：映射先行）；
- 队列上限 QUEUE_CAP=200 行，超限拒绝追加并返回 reason（防中央失联失控增长）。

本模块为中央库与 pack 双侧共用的**纯函数核心**（无网络、无子进程）；
CLI 仅为中央段2 收集入口（项目侧写入口由检查器调用 append_trigger）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

QUEUE_NAME = Path(".governance") / "trigger-queue.jsonl"
QUEUE_CAP = 200
REQUIRED_FIELDS = ("checker", "key", "project", "evidence", "time")


def queue_path(project_root: Path) -> Path:
    return project_root / QUEUE_NAME


def _valid_row(row: dict) -> bool:
    """schema 校验：五必填字段且全为标量字符串/数字——防行内注入结构。"""
    if not isinstance(row, dict):
        return False
    for k in REQUIRED_FIELDS:
        v = row.get(k)
        if not isinstance(v, (str, int, float)) or isinstance(v, bool):
            return False
    return True


def append_trigger(project_root: Path, checker: str, key: str, project: str,
                   evidence: str, time: str, *, trigger_map: "dict | None" = None,
                   mapped_checker: "dict | None" = None) -> dict:
    """段1：队列追加（fail-open 语义由调用方保证——本函数只返回结果不抛网络类异常）。

    判据（DOC-109 §一）：未映射不写队。映射判定二选一传入：
      trigger_map = 完整 trigger-map 字典（中央形态）；或
      mapped_checker = 该 checker 的映射子字典（项目侧本地副本形态，值为 cid）。
    返回 {"written": bool, "reason": str}。
    """
    row = {"checker": checker, "key": key, "project": project,
           "evidence": evidence, "time": time}
    if not _valid_row(row):
        return {"written": False, "reason": "invalid-row"}
    cid = None
    if mapped_checker is not None:
        cid = mapped_checker.get(key)
    elif trigger_map is not None:
        cid = (trigger_map.get(checker) or {}).get(key)
    if not cid:
        return {"written": False, "reason": "unmapped"}
    qp = queue_path(project_root)
    # P2-2（终审）：count-then-append 在并发下可破上限——锁内重查重写。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts.utils import flock_at
    try:
        qp.parent.mkdir(parents=True, exist_ok=True)
        with flock_at(qp.with_suffix(".jsonl.lock")):
            n = 0
            if qp.exists():
                try:
                    n = sum(1 for ln in qp.read_text(encoding="utf-8").splitlines()
                            if ln.strip())
                except OSError as exc:
                    return {"written": False, "reason": f"queue-unreadable: {exc}"}
                if n >= QUEUE_CAP:
                    return {"written": False, "reason": f"queue-full(>={QUEUE_CAP})"}
            with qp.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        return {"written": False, "reason": f"queue-write-failed: {exc}"}
    return {"written": True, "reason": "ok"}


def read_queue(project_root: Path) -> tuple[list, list]:
    """读队列 → (有效行列表[(行号, row)], 坏行列表[(行号, 原文)])。

    坏行（非 JSON / schema 不合）**保留不删**——数据非指令：只按 schema 取，
    损坏行留给人工检视，绝无静默丢弃。
    """
    qp = queue_path(project_root)
    good: list = []
    bad: list = []
    if not qp.is_file():
        return good, bad
    for i, ln in enumerate(qp.read_text(encoding="utf-8").splitlines()):
        if not ln.strip():
            continue
        try:
            row = json.loads(ln)
        except ValueError:
            bad.append((i, ln))
            continue
        (good if _valid_row(row) else bad).append((i, row) if _valid_row(row) else (i, ln))
    return good, bad


def collect_project(project_root: Path, record_fn, *, dry_run: bool = False) -> dict:
    """段2：单项目收集回填。record_fn(checker,key,project,evidence)→dict|None。

    成功（回填 or 幂等跳过）→ 删行；失败/未映射 → 保留。dry_run 只报告不写。
    返回 {"drained": n, "kept": n, "bad": n, "details": [...]}。
    """
    good, bad = read_queue(project_root)
    qp = queue_path(project_root)
    details = []
    keep_lines: set = set()
    for i, row in good:
        try:
            res = record_fn(row["checker"], row["key"], row["project"], str(row["evidence"]))
        except Exception as exc:  # record_fn 异常=失败行，保留待下轮（fail-open 收集）
            details.append({"line": i, "kept": True, "why": f"record-error: {exc}"})
            keep_lines.add(i)
            continue
        if res is None:
            details.append({"line": i, "kept": True, "why": "unmapped"})
            keep_lines.add(i)
        else:
            details.append({"line": i, "kept": False,
                            "why": "recorded" if res.get("added") else "dedup-skipped"})
    if dry_run:
        return {"drained": sum(1 for d in details if not d["kept"]), "kept": len(keep_lines),
                "bad": len(bad), "details": details}
    # 原子重写：保留 keep_lines 与坏行，删成功行。
    # P2-2（终审）：与段1 append / 其他收集器并发时在锁内重读再删，
    # 处理期新 append 的行（尾部追加、索引后移不变）原样保留。
    if good:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from scripts.utils import flock_at
        try:
            with flock_at(qp.with_suffix(".jsonl.lock")):
                try:
                    orig = qp.read_text(encoding="utf-8").splitlines()
                except OSError:
                    return {"drained": 0, "kept": len(keep_lines), "bad": len(bad),
                            "details": details + [{"line": -1, "kept": True,
                                                   "why": "queue-unreadable"}]}
                drained_idx = {d["line"] for d in details if not d["kept"]}
                out = [ln for i, ln in enumerate(orig)
                       if ln.strip() and i not in drained_idx]
                tmp = qp.with_suffix(".jsonl.tmp")
                tmp.write_text(("\n".join(out) + "\n") if out else "", encoding="utf-8")
                tmp.replace(qp)
        except OSError:
            return {"drained": 0, "kept": len(keep_lines), "bad": len(bad),
                    "details": details + [{"line": -1, "kept": True,
                                           "why": "queue-rewrite-failed"}]}
    drained = sum(1 for d in details if not d["kept"])
    return {"drained": drained, "kept": len(keep_lines), "bad": len(bad),
            "details": details}


def main(argv: "list | None" = None) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts.trigger_evidence import record_if_mapped
    from scripts.utils import load_active_projects
    p = argparse.ArgumentParser(prog="collect-triggers",
                                description="段2 收集回填：逐注册项目排空 trigger 队列（DOC-109 切片二）")
    p.add_argument("--project", default=None, help="只收集指定项目")
    p.add_argument("--dry-run", action="store_true", help="只报告不写（队列与账本均不动）")
    args = p.parse_args(argv)
    projects = load_active_projects()
    if args.project:
        projects = [x for x in projects if x.get("name") == args.project]
        if not projects:
            print(f"❌ 项目 '{args.project}' 未注册", file=sys.stderr)
            return 2
    total_drained = total_kept = total_bad = 0
    skipped = 0
    for proj in projects:
        proot = Path(proj.get("path", "") or "")
        if not str(proj.get("path", "") or "").strip() or not proot.is_dir():
            # P2-3（终审）：静默跳过会让「队列无人收集」不可察觉——stderr 具名 + 计数
            print(f"⚠️ [skip] {proj.get('name', '')}：path 缺失或目录不存在（队列不收集）",
                  file=sys.stderr)
            skipped += 1
            continue
        if not queue_path(proot).is_file():
            continue
        res = collect_project(proot, record_if_mapped, dry_run=args.dry_run)
        name = proj.get("name", "")
        print(f"[{name}] drained={res['drained']} kept={res['kept']} bad={res['bad']}")
        for d in res["details"]:
            print(f"  line {d['line']}: {'删行' if not d['kept'] else '保留'}（{d['why']}）")
        total_drained += res["drained"]
        total_kept += res["kept"]
        total_bad += res["bad"]
    print(f"[汇总] drained={total_drained} kept={total_kept} bad={total_bad}"
          f"{' skipped=' + str(skipped) if skipped else ''}"
          f"{'（dry-run 未写盘）' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
