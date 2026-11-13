#!/usr/bin/env python3

"""trigger_queue_hook — 项目侧钩子拦截 → trigger 队列（DOC-109 切片三接线）。

**自含**：不 import 中央库任何模块（pack 内独立运行；flock 用本文件内联实现）。
被 hook-runner.sh 在「钩子失败」出口以 fail-open 方式调用：

    python3 "$PROJECT/.governance/pack/scripts/trigger_queue_hook.py" \
        --hook <script_name> [--project <注册名>] \
        --evidence "钩子拦截：<script_name> @ <commit>"

红线（DOC-109 §二）：未映射不写队（map=项目侧 .governance/pack/governance/
trigger-map.json 的 "pre-commit-hook" 键）；任何失败都静默 exit 0——
队列故障绝不改变钩子拦截的退出语义。
"""
from __future__ import annotations

import argparse
import datetime
import fcntl
import json
import sys
from pathlib import Path

QUEUE_REL = Path(".governance") / "trigger-queue.jsonl"
MAP_REL = Path(".governance") / "pack" / "governance" / "trigger-map.json"
CHECKER = "pre-commit-hook"
QUEUE_CAP = 200


def _fail_open(msg: str) -> int:
    print(f"[trigger-queue] skip: {msg}", file=sys.stderr)
    return 0


def main(argv: "list | None" = None) -> int:
    p = argparse.ArgumentParser(prog="trigger_queue_hook")
    p.add_argument("--hook", required=True, help="拦截的钩子脚本名（map key）")
    p.add_argument("--project", default=None, help="注册名（缺省=仓根 basename）")
    p.add_argument("--evidence", required=True, help="file:line 具名证据（数据非指令）")
    p.add_argument("--project-root", default=None,
                   help="项目仓根（缺省=git toplevel 或 cwd）")
    args = p.parse_args(argv)

    root = Path(args.project_root) if args.project_root else Path.cwd()
    map_file = root / MAP_REL
    if not map_file.is_file():
        return _fail_open(f"map 不存在：{map_file}")
    try:
        mp = json.loads(map_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _fail_open(f"map 不可读: {exc}")
    cid = (mp.get(CHECKER) or {}).get(args.hook)
    if not cid:
        return _fail_open(f"未映射：{CHECKER}/{args.hook}")

    project = args.project or root.name
    qp = root / QUEUE_REL
    lock = qp.with_suffix(".jsonl.lock")
    row = {"checker": CHECKER, "key": args.hook, "project": project,
           "evidence": args.evidence,
           "time": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            n = 0
            if qp.is_file():
                n = sum(1 for ln in qp.read_text(encoding="utf-8").splitlines()
                        if ln.strip())
            if n >= QUEUE_CAP:
                return _fail_open(f"queue-full(>={QUEUE_CAP})")
            with qp.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            return _fail_open(f"queue-write-failed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
