"""family_fanout — 缺陷族扇出器：修复后「同族清零」机械化（TK-central-governance-0056）。

补齐 R37 的另一半。R37（`defect-families.md` + `family_extract`）只管
**审核前**注入「当期未清偿族清单」；它回答不了修复之后的问题：
「我把 A 处修了，同族还有没有 B 处？」——本会话实证：`###` 终止符缺口
只修了 `pointerize`，同族在 `scripts/check-sync.py`（×2）与
`scripts/session_distill.py` 被下一轮审核抓出；「修 A 漏 B」3 次。

本模块给「已修 pattern」做全仓扇出，产出**三态表**：

    待修（unfixed）  defect 仍命中且未被豁免 —— 未清零，不得进审核轮
    已修（fixed）    命中 `fixed` 形态且 defect 已不命中（同族已迁移到修正写法）
    声明豁免（waived） 有显式豁免条目（理由 + 范围 + 登记人 + 到期，四必填）

规格文件（JSON，`--spec`）：
    {"family": "markdown-section-terminator",
     "defect": "(?=\\\\n## )",          # 必填：缺陷形态（正则）
     "fixed":  "(?=\\\\n#{2,3} )",      # 可选：修正形态（同行命中即判已修）
     "scope":  ["scripts", "engines"],  # 可选：扫描根（缺省 ["."]）
     "include": ["*.py"],               # 可选：文件名 glob（缺省 ["*.py"])
     "waivers": [{"path": "scripts/x.py", "line": 12, "reason": "…",
                  "owner": "…", "expires": "2026-12-31"}]}

**豁免不是橡皮图章**（fail-closed）：
  · 四必填缺一 / expires 非 ISO 日期 → ContractError（禁静默豁免）；
  · 已过期豁免**不压制**命中（该处仍是待修），并单列 expired；
  · 空转豁免（不再压制任何命中）单列 stale —— 防豁免变成第二事实源。

依赖纪律：只依赖 `engines.lib`（+ 同域 family_extract 的 ID 口径不复用）；
禁向上依赖。一切契约违反 raise gc.ContractError，CLI 单点归 exit 2。

CLI：
    python3 -m engines.verdict_verify.family_fanout check --spec <file> [--root DIR]
    python3 -m engines.verdict_verify.family_fanout table --spec <file>  # 人读三态表
退出码：0=同族已清零；1=存在待修/过期豁免；2=契约错误。
"""
from __future__ import annotations

import argparse
import fnmatch
import functools
import json
import re
import sys
from datetime import date
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc

# 扫描排除面：依赖/构建/归档/并行工作树（与 verdict_verify.engine 口径同源）
_EXCLUDED_PARTS = {".git", "__pycache__", ".worktrees", "node_modules",
                   ".tools", ".venv", "archive", "tmp", "vendor",
                   ".governance"}

STATES = ("unfixed", "fixed", "waived")


# ── 规格加载与校验 ───────────────────────────────────────────────

_REQUIRED_WAIVER_FIELDS = ("reason", "owner", "expires", "path")


def load_spec(path: Path) -> dict:
    """读规格 JSON 并做完整性校验（缺字段/正则非法/日期非法 = ContractError）。"""
    path = Path(path)
    if not path.is_file():
        raise gc.ContractError(f"族规格文件不存在：{path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise gc.ContractError(f"族规格不可读/非合法 JSON：{path}（{exc}）") from exc
    if not isinstance(doc, dict):
        raise gc.ContractError(f"族规格顶层须为对象：{path}")
    family = doc.get("family")
    if not isinstance(family, str) or not family.strip():
        raise gc.ContractError(f"族规格缺 family 名：{path}")
    defect = doc.get("defect")
    if not isinstance(defect, str) or not defect:
        raise gc.ContractError(
            f"族规格缺 defect 正则（必填；空 pattern 会全仓命中=无意义）：{path}")
    for key in ("defect", "fixed"):
        pat = doc.get(key)
        if pat is None:
            continue
        try:
            re.compile(pat)
        except re.error as exc:
            raise gc.ContractError(
                f"族规格 {key} 正则非法：{pat!r}（{exc}）") from exc
    scope = doc.get("scope", ["."])
    if not isinstance(scope, list) or not all(isinstance(s, str) for s in scope):
        raise gc.ContractError(f"族规格 scope 须为字符串数组：{doc.get('scope')!r}")
    include = doc.get("include", ["*.py"])
    if not isinstance(include, list) or not all(isinstance(i, str) for i in include):
        raise gc.ContractError(
            f"族规格 include 须为字符串数组：{doc.get('include')!r}")
    waivers = doc.get("waivers", [])
    if not isinstance(waivers, list):
        raise gc.ContractError(f"族规格 waivers 须为数组：{doc.get('waivers')!r}")
    for i, w in enumerate(waivers):
        if not isinstance(w, dict):
            raise gc.ContractError(f"waivers[{i}] 须为对象：{w!r}")
        missing = [f for f in _REQUIRED_WAIVER_FIELDS if not w.get(f)]
        if missing:
            raise gc.ContractError(
                f"waivers[{i}] 缺必填字段 {missing}——豁免四必填（理由/范围/"
                f"登记人/到期）缺一不可：{w!r}")
        try:
            date.fromisoformat(str(w["expires"]))
        except ValueError as exc:
            raise gc.ContractError(
                f"waivers[{i}] expires 非 ISO 日期（YYYY-MM-DD）："
                f"{w['expires']!r}（{exc}）") from exc
        if w.get("line") is not None and not isinstance(w["line"], int):
            raise gc.ContractError(f"waivers[{i}] line 须为整数或缺省：{w['line']!r}")
    return doc


# ── 扇出 ─────────────────────────────────────────────────────────

def _iter_files(root: Path, spec: dict) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for s in spec.get("scope", ["."]):
        base = root / s
        if not base.exists():
            raise gc.ContractError(f"scope 路径不存在：{s}")
        base_real = base.resolve()
        if not base_real.is_relative_to(root):
            raise gc.ContractError(
                f"scope 路径落在扫描根之外：{s}（{base_real}）——"
                f"禁越界扫仓外文件（TK-0069⑤）")
        cands = [base] if base.is_file() else sorted(base.rglob("*"))
        for p in cands:
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if any(part in _EXCLUDED_PARTS for part in rel.parts):
                continue
            if not any(fnmatch.fnmatch(p.name, inc)
                       for inc in spec.get("include", ["*.py"])):
                continue
            if p in seen:
                continue
            seen.add(p)
            files.append(p)
    return files


@functools.lru_cache(maxsize=256)
def _path_glob_regex(pattern: str) -> str:
    """仓根相对路径 glob → 正则：`*`/`?` 不跨 `/`，`**` 跨（TK-0069④）。

    原判据用 `fnmatch.fnmatch`，其 `*` 跨 `/`：`scripts/*.py` 会命中
    `scripts/sub/b.py`，使一条看似单文件的豁免吃掉任意子目录同族残留。

    I-094：连续 `**` 归一（与 `scripts/check_ledger_triggers.py` 同判据
    口径，两处一并收口）——重复 `**/` 段折叠为单段、≥3 星连排折为 `**`。
    畸形 `"**/"*n` 直接展开会生成 n 个相邻 `(?:.*/)?`，尾部字面量不匹配
    时回溯指数爆；归一后与单段 `**/` 同正则输出、求值线性。
    """
    pattern = re.sub(r"(?:\*{2,}/)+", "**/", pattern)
    pattern = re.sub(r"\*{3,}", "**", pattern)
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")   # `**/` 允许零层
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _path_glob_match(rel: str, pattern: str) -> bool:
    """`rel`（仓根相对）是否整体匹配 `pattern`（`*` 不跨 `/`）。"""
    return re.fullmatch(_path_glob_regex(pattern), rel) is not None


def _waiver_matches(w: dict, rel: str, line: int) -> bool:
    # 豁免 path 是仓根相对路径：`*` 不得跨 `/`，且必须整体匹配（绝对路径不匹配）
    if not _path_glob_match(rel, str(w["path"])):
        return False
    return w.get("line") is None or w.get("line") == line


def fanout(root: Path, spec: dict, today: "date | None" = None) -> dict:
    """全仓扇出 → 三态表结果 dict（见模块 docstring）。"""
    root = Path(root).resolve()
    if not root.is_dir():
        raise gc.ContractError(f"扫描根不存在或非目录：{root}")
    today = today or date.today()
    defect_rx = re.compile(spec["defect"])
    fixed_rx = re.compile(spec["fixed"]) if spec.get("fixed") else None
    waivers = list(spec.get("waivers") or [])
    files = _iter_files(root, spec)
    rows: list[dict] = []
    used: set[int] = set()
    for p in files:
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise gc.ContractError(f"扫描目标非 UTF-8：{rel}") from None
        for no, line in enumerate(text.splitlines(), 1):
            if defect_rx.search(line):
                state = "unfixed"
                for idx, w in enumerate(waivers):
                    if not _waiver_matches(w, rel, no):
                        continue
                    used.add(idx)
                    if date.fromisoformat(str(w["expires"])) < today:
                        state = "expired"  # 过期豁免不压制：仍算待修面
                    else:
                        state = "waived"
                    break
                rows.append({"path": rel, "line": no,
                             "text": line.strip()[:200], "state": state})
            elif fixed_rx is not None and fixed_rx.search(line):
                # 已迁移到修正写法（defect 已不命中）= 同族「已修」证据
                rows.append({"path": rel, "line": no,
                             "text": line.strip()[:200], "state": "fixed"})
    expired = [w for i, w in enumerate(waivers)
               if i in used
               and date.fromisoformat(str(w["expires"])) < today]
    stale = [w for i, w in enumerate(waivers) if i not in used]
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
    counts["expired"] = sum(1 for r in rows if r["state"] == "expired")
    return {"family": spec["family"], "defect": spec["defect"],
            "fixed": spec.get("fixed"), "scope": spec.get("scope", ["."]),
            "include": spec.get("include", ["*.py"]),
            "files_scanned": len(files),
            "rows": rows, "counts": counts,
            "waivers_expired": expired, "waivers_stale": stale}


def issues_from(res: dict) -> list[str]:
    """由已算出的扇出结果 → 问题清单（供 engine 单次扇出复用）。"""
    issues: list[str] = []
    for r in res["rows"]:
        if r["state"] in ("unfixed", "expired"):
            tag = "豁免已过期" if r["state"] == "expired" else "同族未清零"
            issues.append(f"{tag}（族 {res['family']}）：{r['path']}:{r['line']}: "
                          f"{r['text']}")
    for w in res["waivers_expired"]:
        issues.append(f"豁免过期：{w['path']}:{w.get('line', '*')} "
                      f"owner={w['owner']} expires={w['expires']}"
                      f"——过期豁免不压制命中，续期或修复")
    for w in res["waivers_stale"]:
        issues.append(f"豁免空转：{w['path']}:{w.get('line', '*')} "
                      f"不再压制任何命中（该处已清或 pattern 已变）"
                      f"——请删除该豁免条目（防第二事实源）")
    return issues


def check(root: Path, spec: dict, today: "date | None" = None) -> list[str]:
    """同族清零判定 → 问题清单（空 = 可进审核轮）。"""
    return issues_from(fanout(root, spec, today=today))


def record_family_hit(root: Path, spec: dict, project: str,
                      today: "date | None" = None) -> dict | None:
    """DOC-064 W3 打样：同族未清零且映射命中时记 trigger 证据。

    **不在 check() 内自动调用**（测试/清零判定禁污染真账本）；仅 CLI
    `--record-triggers` 显式启用。未映射返回 None 不写账。
    """
    res = fanout(root, spec, today=today)
    if not res.get("counts", {}).get("unfixed"):
        return None
    try:
        import sys
        sys.path.insert(0, str(root / "scripts"))
        from trigger_evidence import record_if_mapped
        return record_if_mapped(
            "family_fanout",
            res.get("family", ""),
            project,
            f"family_fanout {res.get('family')}: unfixed={res['counts']['unfixed']} root={root}",
            root=root,
        )
    except Exception as exc:  # noqa: BLE001 — 采集失败不得阻断清零判定
        print(f"⚠️ record_family_hit 失败（不阻断）：{exc}", file=sys.stderr)
        return None


def render_table(res: dict) -> str:
    """人读三态表（审核轮入口贴用）。"""
    lines = [f"缺陷族扇出：{res['family']}",
             f"  defect={res['defect']!r} fixed={res['fixed']!r}",
             f"  扫描 {res['files_scanned']} 文件；"
             f"待修 {res['counts']['unfixed']} / 已修 {res['counts']['fixed']} "
             f"/ 豁免 {res['counts']['waived']} / 过期 {res['counts']['expired']}",
             "", "| 状态 | 位置 | 行文本 |", "|---|---|---|"]
    for r in res["rows"]:
        lines.append(f"| {r['state']} | {r['path']}:{r['line']} | "
                     f"{r['text'][:80]} |")
    return "\n".join(lines)


# ── CLI ──────────────────────────────────────────────────────────

def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description="缺陷族扇出器（0056）")
    ap.add_argument("action", choices=["check", "table"],
                    help="check=清零判定（0/1）；table=人读三态表")
    ap.add_argument("--spec", required=True, help="族规格 JSON")
    ap.add_argument("--root", default=".", help="扫描根（缺省当前目录）")
    ap.add_argument("--today", default=None, help="覆盖当天日期（测试用）")
    ap.add_argument("--record-triggers", action="store_true",
                    help="同族未清零且映射命中时写 trigger 证据（DOC-064 W3；显式才写）")
    ap.add_argument("--project", default="", help="--record-triggers 的项目名（注册名）")
    args = ap.parse_args(argv)
    try:
        spec = load_spec(Path(args.spec))
        root = Path(args.root).resolve()
        today = None
        if args.today is not None:
            try:
                today = date.fromisoformat(args.today)
            except ValueError as exc:
                raise gc.ContractError(
                    f"--today 非 ISO 日期（YYYY-MM-DD）：{args.today!r}"
                    f"（{exc}）") from exc
        res = fanout(root, spec, today=today)
        if args.record_triggers and args.project:
            record_family_hit(root, spec, args.project, today=today)
        if args.action == "table":
            print(render_table(res))
        issues = issues_from(res)
    except gc.ContractError as exc:
        print(f"❌ family_fanout 契约错误：{exc}", file=sys.stderr)
        return gc.EXIT_ERROR
    if issues:
        print(f"❌ 缺陷族未清零（{res['family']}）：{len(issues)} 处")
        for i in issues:
            print(f"  - {i}")
        return gc.EXIT_FAIL
    print(f"✅ 缺陷族已清零（{res['family']}）：待修 0 / 已修 "
          f"{res['counts']['fixed']} / 豁免 {res['counts']['waived']}")
    return gc.EXIT_PASS

if __name__ == "__main__":
    sys.exit(main())
