#!/usr/bin/env python3
"""pre-commit 行级诊断过滤器（DOC-096 批B）。

消费检查器的 `--diagnostics-json` 输出 + `git diff --cached --unified=0`，
只保留落在**本次新增行**上的 annotation；空集 = 存量问题，exit 0（warn）。

用法（钩子侧）：
    python3 hooks/scripts/common/filter_added_diagnostics.py \
        -- cmd [args...] --diagnostics-json ...

复用 scripts/verify_runner.py 的纯函数（单源）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify_runner import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    filter_annotations_to_added,
    parse_added_lines,
)


def staged_added_lines(repo_root: Path) -> dict[str, set[int]]:
    """暂存区相对 HEAD 的新增行（--unified=0）。

    core.quotepath=false：中文/非 ASCII 路径不转义，否则 +++ 行是
    `"b/docs/\\344…"` 形态，parse 不出文件名。
    """
    try:
        diff = subprocess.run(
            ["git", "-C", str(repo_root), "-c", "core.quotepath=false",
             "diff", "--cached", "--unified=0", "HEAD"],
            capture_output=True, text=True, check=False,
        ).stdout
    except OSError:
        return {}
    return parse_added_lines(diff)


def main() -> int:
    ap = argparse.ArgumentParser(description="只报新增行上的诊断（存量 warn 不拦）")
    ap.add_argument("--repo", default=str(ROOT), help="仓库根")
    ap.add_argument("--label", default="", help="报错前缀（步骤名）")
    ap.add_argument("cmd", nargs=argparse.REMAINDER,
                    help="检查器命令（含 --diagnostics-json）")
    args = ap.parse_args()

    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("filter_added_diagnostics: 缺检查器命令", file=sys.stderr)
        return 2
    if "--diagnostics-json" not in cmd:
        cmd.append("--diagnostics-json")

    try:
        proc = subprocess.run(cmd, cwd=args.repo, capture_output=True, text=True)
    except OSError as exc:
        print(f"{args.label or 'filter'}: 检查器不可执行：{exc}", file=sys.stderr)
        return 2

    raw = (proc.stdout or "").strip()
    if not raw:
        # 空输出 + 任意退出码 = 检查器异常，fail-closed（禁 `or "[]"` 吞掉崩溃）
        print(f"{args.label or 'filter'}: 检查器无 JSON 输出"
              f"（rc={proc.returncode}），按失败处理", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr)
        return proc.returncode or 1
    try:
        anns = json.loads(raw)
    except ValueError:
        # 非 JSON 输出 = 检查器异常，fail-closed
        print(f"{args.label or 'filter'}: 诊断输出非 JSON，按失败处理", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr)
        return proc.returncode or 1

    if proc.returncode == 0 and not anns:
        return 0
    if proc.returncode != 0 and not anns:
        # 非零退出但零注解 = 检查器自身失败（非「仅存量诊断」），fail-closed
        print(f"{args.label or 'filter'}: 检查器 rc={proc.returncode} 且无诊断 JSON，"
              f"按失败处理", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr)
        return proc.returncode or 1

    added = staged_added_lines(Path(args.repo))
    keep = filter_annotations_to_added(anns, added)
    if not keep:
        total = len(anns)
        print(f"  ⚠ {args.label or '诊断'}：仅存量问题 {total} 条（新增行 0）——不阻断")
        return 0

    prefix = f"{args.label}: " if args.label else ""
    for a in keep:
        print(f"  ✗ {prefix}{a.get('file', '?')}:{a.get('line', 0)} "
              f"[{a.get('rule_id', '?')}] {a.get('message', '')}")
    print(f"  ❌ {args.label or '诊断'}：新增行上 {len(keep)} 个问题，提交被阻断")
    return 1


if __name__ == "__main__":
    sys.exit(main())
