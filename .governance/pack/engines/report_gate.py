"""report_gate — 声称-证据绑定闸（报告面；TK-central-governance-0057）。

与 `commit_msg_gate.py` 互补：那是 **commit 面**（message 含修复声称而
staged diff 无测试 → 拒），本模块是 **报告面**——完成报告里每一条
「已修 / 已落文 / 零误伤 / 已清零」类声称必须带**可机验证据**，否则显式
标为「意见」。本会话实证「声称≠实况」7 次（含 lead 自身 3 次），全部由
独立审核方抓出——本闸把它前移到**报告入口**。

行内语法（同一 BULLET 块内）：

    声称行 … [证据:cmd=<命令>]            # 实跑，rc 必须为 0
    声称行 … [证据:file=<路径>[:<行号>]]   # 文件/行存在
    声称行 … [证据:grep=<正则>@<路径>]     # 命中 ≥1
    声称行 … [意见]                        # 显式降级为意见，不要求证据

· 默认（结构模式）：每条声称行必须带 ≥1 条证据标注或 `[意见]`；否则报红。
· `--execute`：进一步**实跑/实查**证据（抽验证据真实性）；失败即红。
· `--sample N`：只抽验 N 条证据（`--seed` 固定抽样，供审核方复现）；**N 必须 ≥1**
  （`0`=空抽验空转，按契约错误 exit 2，TK-0069②）。
· `--json`：stdout 只出单行 JSON 信封；人读问题清单/成功语走 stderr（TK-0069①）。

块边界（TK-0068③）：空行 / `#` 标题行 / `|` 表行均断块；标题行自身不作声称；
每条表行自成一（声称）块；`[意见]` 只认**块首逻辑行**——表内硬声称不得借
相邻行或尾部「（意见）」整表洗白。证据标注仍可写续行。

**边界（如实声明）**：`cmd` 证据不支持 shell 语法（管道/重定向/`&&`）——
按 `shlex` 切分直接 exec，`shell=False`（既避免注入面，也避开本仓
`注入` 缺陷族的 `shell=True` 模式）。需要管道请落成脚本再引用。

claim 词表与证据语法是本模块的**语言契约**，改动即契约变更（随批提交，
并同步 `templates/review-gate/fix-discipline.md`）。

退出码：0=通过；1=实红（无证据声称 / 证据抽验失败）；2=契约错误
（报告不可读、证据语法坏、命令不可执行——单点归 2）。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shlex
import subprocess
import sys
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import EXIT_CODE_FOR_VERDICT, now_ts
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[1])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import EXIT_CODE_FOR_VERDICT, now_ts

_FENCED_RE = re.compile(r"```.*?```", re.S)


def _mask_fenced(text: str) -> str:
    """围栏代码块内容替换为**等长空白**（保留换行）——示例不参与声称判定。

    与 `scripts/utils.mask_fenced_blocks` 同口径；engines 域不得向上依赖
    scripts（本仓依赖纪律），故此处内联同构实现（两处都只做这一件事）。
    """
    return _FENCED_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)

# ── 语言契约：声称词与证据语法 ───────────────────────────────────
CLAIM_MARKERS = (
    "已修", "已修复", "已落文", "零误伤", "已清零", "同族清零",
    "已通过", "全绿", "已完成", "已交付", "已收口", "无回归",
)

EVIDENCE_RE = re.compile(
    r"\[\s*(?:证据|evidence)\s*:\s*(?P<kind>cmd|file|grep)\s*=\s*"
    r"(?P<value>[^\]]+?)\s*\]")
OPINION_RE = re.compile(r"\[\s*意见\s*\]|（\s*意见\s*）|\(\s*意见\s*\)")

_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.、)])\s+")
_HEADING_RE = re.compile(r"^\s*#")
_TABLE_ROW_RE = re.compile(r"^\s*\|")


def _blocks(text: str):
    """报告切块：一行起、吃后续非空且非新 bullet 的续行（证据可写续行）。

    围栏代码块内的内容被掩码为空（示例不参与判定）。

    块边界（TK-0068③）：
      · 空行、`#` 标题行：结构边界，**自身不作声称块**（标题链不得把多条声称
        坍成一块）；
      · `|` 表行：每行自成一（声称）块——表内硬声称不得借相邻行/尾部「（意见）」
        豁免；仅当该行自身带证据标注才算绑定。
    """
    masked = _mask_fenced(text)
    lines = masked.splitlines()
    raw_lines = text.splitlines()
    i = 0
    while i < len(lines):
        if not lines[i].strip() or _HEADING_RE.match(lines[i]):
            i += 1
            continue
        start = i
        buf = [lines[i]]
        i += 1
        if not _TABLE_ROW_RE.match(lines[start]):
            while i < len(lines) and lines[i].strip() \
                    and not _BULLET_RE.match(lines[i]) \
                    and not _HEADING_RE.match(lines[i]) \
                    and not _TABLE_ROW_RE.match(lines[i]):
                buf.append(lines[i])
                i += 1
        yield start + 1, "\n".join(buf), raw_lines[start:i]


def parse_report(text: str) -> list[dict]:
    """切块 → 声称条清单 [{line, text, evidence, opinion, unbound}]。

    `opinion` 只认**块首逻辑行**的 `[意见]`/`（意见）`（TK-0068③）：续行里的
    意见标记不得为块内他行（如表行）背书；证据标注仍可写续行。
    """
    out = []
    for line_no, block, _raw in _blocks(text):
        if not any(m in block for m in CLAIM_MARKERS):
            continue
        evidence = [{"kind": m.group("kind"), "value": m.group("value"),
                     "raw": m.group(0)} for m in EVIDENCE_RE.finditer(block)]
        opinion = bool(OPINION_RE.search(block.splitlines()[0]))
        out.append({
            "line": line_no,
            "text": block.splitlines()[0].strip()[:200],
            "evidence": evidence,
            "opinion": opinion,
            "unbound": (not evidence) and (not opinion),
        })
    return out


# ── 证据抽验 ─────────────────────────────────────────────────────

def _split_path_line(value: str) -> "tuple[str, int | None]":
    m = re.match(r"^(?P<path>.+?):(?P<line>\d+)$", value.strip())
    if m:
        return m.group("path"), int(m.group("line"))
    return value.strip(), None


def verify_evidence(item: dict, repo_root: Path, timeout: float = 300.0
                    ) -> dict:
    """实查一条证据 → {ok, detail}。契约违反抛 ContractError。"""
    kind, value = item["kind"], item["value"]
    if kind == "cmd":
        try:
            argv = shlex.split(value)
        except ValueError as exc:
            raise gc.ContractError(f"证据 cmd 无法切分：{value!r}（{exc}）") from exc
        if not argv:
            raise gc.ContractError(f"证据 cmd 为空：{value!r}")
        if any(ch in value for ch in "|><&;`" ):
            raise gc.ContractError(
                f"证据 cmd 不支持 shell 语法（管道/重定向/后台/分隔符）：{value!r}"
                f"——请落成脚本再引用（shell=False 是本闸的注入面边界）")
        try:
            proc = subprocess.run(argv, cwd=str(repo_root), capture_output=True,
                                  text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "detail": f"超时（{timeout}s）"}
        except (OSError, ValueError) as exc:
            raise gc.ContractError(f"证据 cmd 不可执行：{value!r}（{exc}）") from exc
        if proc.returncode != 0:
            tail = "\n".join((proc.stderr or proc.stdout or "")
                             .splitlines()[-5:])
            return {"ok": False,
                    "detail": f"rc={proc.returncode}；尾部：{tail}"}
        return {"ok": True, "detail": "rc=0"}
    if kind == "file":
        rel, line = _split_path_line(value)
        p = Path(rel)
        p = p if p.is_absolute() else repo_root / rel
        if not p.is_file():
            return {"ok": False, "detail": f"文件不存在：{rel}"}
        if line is not None:
            n = len(p.read_text(encoding="utf-8", errors="replace")
                    .splitlines())
            if n < line:
                return {"ok": False,
                        "detail": f"{rel} 仅 {n} 行，声称指向第 {line} 行"}
        return {"ok": True, "detail": f"存在{f'（≥{line} 行）' if line else ''}"}
    if kind == "grep":
        if "@" not in value:
            raise gc.ContractError(f"证据 grep 须为 <正则>@<路径>：{value!r}")
        pattern, rel = value.rsplit("@", 1)
        p = Path(rel.strip())
        p = p if p.is_absolute() else repo_root / rel.strip()
        if not p.is_file():
            return {"ok": False, "detail": f"grep 目标不存在：{rel.strip()}"}
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            raise gc.ContractError(f"证据 grep 正则非法：{pattern!r}（{exc}）") from exc
        n = sum(1 for ln in p.read_text(encoding="utf-8", errors="replace")
                .splitlines() if rx.search(ln))
        if n < 1:
            return {"ok": False, "detail": f"0 命中（{pattern!r}@{rel.strip()}）"}
        return {"ok": True, "detail": f"{n} 命中"}
    raise gc.ContractError(f"未知证据类型：{kind!r}")


def check_report(text: str, source: str, repo_root: Path,
                 execute: bool = False, sample: int | None = None,
                 seed: int = 0) -> dict:
    """报告校验 → {claims, evidence_results, unevidenced, failures}。"""
    if sample is not None and sample < 1:
        raise gc.ContractError(
            f"--sample 须 ≥1（抽验 0 条=空转，禁报 ✅；TK-0069②）：{sample}")
    claims = parse_report(text)
    unevidenced = [c for c in claims if c["unbound"]]
    items: list[tuple[dict, dict]] = []
    for c in claims:
        for e in c["evidence"]:
            items.append((c, e))
    to_run = items
    if execute and sample is not None and 0 <= sample < len(items):
        to_run = random.Random(seed).sample(items, sample)
    results = []
    if execute:
        for c, e in to_run:
            r = verify_evidence(e, repo_root)
            results.append({"line": c["line"], "kind": e["kind"],
                            "value": e["value"], **r})
    failures = [r for r in results if not r["ok"]]
    return {"source": source, "claims": claims,
            "claims_total": len(claims),
            "unevidenced": unevidenced,
            "evidence_total": len(items),
            "evidence_checked": len(results),
            "evidence_results": results,
            "failures": failures}


def _issues(result: dict, execute: bool) -> list[str]:
    src = result["source"]
    issues = []
    for c in result["unevidenced"]:
        issues.append(f"{src}:{c['line']}: 无证据声称「{c['text']}」——补 "
                      f"[证据:cmd=…|file=…|grep=…]，或显式标 [意见]")
    for f in result["failures"]:
        issues.append(f"{src}:{f['line']}: 证据抽验失败 "
                      f"[{f['kind']}={f['value']}]：{f['detail']}")
    return issues


# ── CLI ──────────────────────────────────────────────────────────

def _envelope(results: list[dict], repo_root: Path, execute: bool) -> dict:
    unevidenced = sum(len(r["unevidenced"]) for r in results)
    failures = sum(len(r["failures"]) for r in results)
    dims = [{"name": "unevidenced_claims", "current": unevidenced,
             "baseline": 0,
             "verdict": gc.VERDICT_PASS if unevidenced == 0
             else gc.VERDICT_FAIL}]
    if execute:
        dims.append({"name": "evidence_failures", "current": failures,
                     "baseline": 0,
                     "verdict": gc.VERDICT_PASS if failures == 0
                     else gc.VERDICT_FAIL})
    report = gc.make_report(
        gate="report_gate", probe="claims",
        dims=dims,
        verdict=gc.aggregate_verdict([d["verdict"] for d in dims]),
        baseline_ref=gc.content_hash("".join(r["source"] for r in results)),
        ts=now_ts())
    return {"report": report, "reports": results, "repo_root": str(repo_root)}


def _read_report(p: Path) -> str:
    if not p.is_file():
        raise gc.ContractError(f"报告文件不存在：{p}")
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise gc.ContractError(f"报告不可读：{p}（{exc}）") from exc


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description="声称-证据绑定闸（报告面，0057）")
    ap.add_argument("action", choices=["check", "scan"],
                    help="check=单报告；scan=报告入口批量（--dir）")
    ap.add_argument("--report", default=None, help="check：报告文件")
    ap.add_argument("--dir", default=None, help="scan：目录（递归）")
    ap.add_argument("--pattern", default="*report*.md",
                    help="scan 文件名 glob（缺省 *report*.md）")
    ap.add_argument("--repo", default=".", help="仓库根（证据相对路径基准）")
    ap.add_argument("--execute", action="store_true",
                    help="实跑/实查证据（抽验真实性）")
    ap.add_argument("--sample", type=int, default=None,
                    help="与 --execute 连用：只抽验 N 条证据")
    ap.add_argument("--seed", type=int, default=0, help="抽样种子（可复现）")
    ap.add_argument("--json", action="store_true", help="输出完整 JSON 信封")
    args = ap.parse_args(argv)
    repo_root = Path(args.repo).resolve()
    try:
        if args.action == "check":
            if not args.report:
                raise gc.ContractError("check 需要 --report")
            files = [Path(args.report)]
        else:
            if not args.dir:
                raise gc.ContractError("scan 需要 --dir")
            base = Path(args.dir)
            base = base if base.is_absolute() else repo_root / args.dir
            if not base.is_dir():
                raise gc.ContractError(f"--dir 不是目录：{base}")
            files = sorted(p for p in base.rglob(args.pattern) if p.is_file())
        results = [check_report(_read_report(p), str(p), repo_root,
                                execute=args.execute, sample=args.sample,
                                seed=args.seed) for p in files]
        envelope = _envelope(results, repo_root, args.execute)
    except gc.ContractError as exc:
        print(f"❌ report_gate 契约错误：{exc}", file=sys.stderr)
        return gc.EXIT_ERROR
    all_issues = [i for r in results for i in _issues(r, args.execute)]
    # TK-0069①：`--json` 时 stdout 只出单行 JSON；人读问题清单/成功语一律走 stderr。
    stream = sys.stderr if args.json else sys.stdout
    if args.json:
        print(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
    if all_issues:
        print(f"❌ 声称-证据绑定失败：{len(all_issues)} 处", file=stream)
        for i in all_issues:
            print(f"  - {i}", file=stream)
        return gc.EXIT_FAIL
    n_claims = sum(r["claims_total"] for r in results)
    print(f"✅ 声称-证据绑定通过：{len(files)} 份报告 / {n_claims} 条声称"
          + (f" / 抽验 {sum(r['evidence_checked'] for r in results)} 条证据"
             if args.execute else ""), file=stream)
    return gc.EXIT_PASS


if __name__ == "__main__":
    sys.exit(main())
