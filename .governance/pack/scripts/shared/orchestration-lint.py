#!/usr/bin/env python3
"""
orchestration-lint.py — 编排语义声明化检查器（TK-sharpautocode-0002 / DOC-030）

三模式：
  --report                输出全部违例（对照基线，超基线部分标 NEW）
  --record --by <标识>    把当前违例集写入基线快照（recorded_at/recorded_by）
  校验（默认，无模式旗标）对照基线：entries 计数上升=ERROR；结构性异常恒拒
  --baseline-bump --reason R --evidence E   merge 合法增长的显式留痕上调例外

设计（DOC-030）：引擎零项目语义——五种通用原语（散点检测/行数棘轮/双向绑定/
单源引用图/基线吸收），全部语义由项目 config/orchestration-lint.json 数据承载：
  vocabularies[].{name, asset_path, consumer_anchor, definition_file}
  hotspots[].{glob, class_hint, max_lines}
  scatter_patterns[].{id, pattern, allowed_files[]}
  baseline.path
r2 口径补充：原语 2 class_hint 未命中=结构性异常恒拒；原语 4 违例=除
consumer_anchor 命中文件外任何源码文件引用 definition_file（隐性依赖显式化）；
原语 1 scatter_patterns[].id 必填（输出键身份）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def load_config(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"❌ config 不存在：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"❌ config 解析失败：{e}")


def _glob_files(root: Path, pattern: str) -> list[Path]:
    return sorted(p for p in root.glob(pattern) if p.is_file())


def _line_count_of_class(text: str, class_hint: str) -> int | None:
    """class_hint 命中类的物理行数；未命中返回 None（结构性异常）。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if f"class {class_hint}" in line:
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped and not stripped.startswith(("#", "//")) \
                and not lines[i][0].isspace() and not stripped.startswith("}"):
            end = i
            break
    return end - start


# ── 原语 1：散点检测 ──
def primitive_scatter(root: Path, cfg: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for sp in cfg.get("scatter_patterns") or ():
        sid = sp.get("id")
        if not sid:
            # r2-a：id 必填（输出键身份；缺失=结构性配置错误）
            raise SystemExit("❌ scatter_patterns[].id 必填（输出键身份）")
        pattern = sp.get("pattern")
        if not pattern:
            raise SystemExit(f"❌ scatter_patterns[{sid}] 缺 pattern")
        allowed = set(sp.get("allowed_files") or ())
        import re
        rx = re.compile(pattern)
        scanned = set()
        for f in _all_source_files(root, allowed):
            if f in scanned:
                continue
            scanned.add(f)
            for lineno, line in enumerate(
                    f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    key = f"{sid}:{f.relative_to(root)}:{lineno}"
                    out[key] = out.get(key, 0) + 1
    return out


def _all_source_files(root: Path, allowed: set[str]) -> list[Path]:
    """allowed_files 反集语料：项目内文本文件，排除 allowed 与 VCS/依赖目录。"""
    # .governance 排除：基线快照含词表路径字符串，否则原语 4 会自指违例
    skip_parts = {".git", "node_modules", "__pycache__", ".venv", "vendor",
                  ".governance"}
    skip_rels = {"config/orchestration-lint.json"}  # config 自身不入语料（自指）
    out = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix not in (
                ".py", ".cs", ".ts", ".js", ".go", ".md", ".sh", ".json"):
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in skip_parts for part in p.parts):
            continue
        if rel in skip_rels or rel in allowed:
            continue
        out.append(p)
    return out


# ── 原语 2：行数棘轮 ──
def primitive_ratchet(root: Path, cfg: dict) -> tuple[dict[str, int], list[str]]:
    """返回 (当前行数键集, 结构性异常列表)。class_hint 未命中=结构性异常恒拒。"""
    out: dict[str, int] = {}
    structural: list[str] = []
    for hs in cfg.get("hotspots") or ():
        glob = hs.get("glob")
        hint = hs.get("class_hint")
        max_lines = hs.get("max_lines")
        if not (glob and hint and max_lines):
            raise SystemExit(f"❌ hotspots 条目缺 glob/class_hint/max_lines：{hs}")
        files = _glob_files(root, glob)
        if not files:
            structural.append(f"hotspot glob {glob!r} 无命中文件")
            continue
        for f in files:
            text = f.read_text(encoding="utf-8", errors="replace")
            n = _line_count_of_class(text, hint)
            if n is None:
                # r2-b：class_hint 未命中=结构性异常恒拒（不进基线）
                structural.append(
                    f"{f.relative_to(root)}: class_hint {hint!r} 未命中"
                    f"（结构性异常，恒拒不入基线）")
                continue
            key = f"{glob}#{hint}"
            out[key] = max(out.get(key, 0), n)
    return out, structural


# ── 原语 3：双向绑定 ──
def primitive_binding(root: Path, cfg: dict) -> list[str]:
    """双向缺失列表（结构性异常恒拒，不入基线）。"""
    out: list[str] = []
    for v in cfg.get("vocabularies") or ():
        asset = v.get("asset_path")
        anchor = v.get("consumer_anchor") or ""
        if not asset:
            raise SystemExit(f"❌ vocabularies 条目缺 asset_path：{v}")
        if not (root / asset).exists():
            out.append(f"注册指向不存在资产：{asset}（vocabularies 条目）")
        if anchor:
            anchor_file, _, needle = anchor.partition("::")
            af = root / anchor_file
            if not af.exists():
                out.append(f"consumer_anchor 文件不存在：{anchor_file}")
            elif needle and needle not in af.read_text(
                    encoding="utf-8", errors="replace"):
                out.append(f"加了资产不生效：{asset} 未在消费注册面 "
                           f"{anchor_file} 出现锚点 {needle!r}")
    return out


# ── 原语 4：单源引用图 ──
def primitive_single_source(root: Path, cfg: dict) -> dict[str, int]:
    """隐性依赖：除 consumer_anchor 命中文件外，任何源码文件引用
    definition_file（import 模块名或路径字符串）→ 违例键。"""
    out: dict[str, int] = {}
    for v in cfg.get("vocabularies") or ():
        def_file = v.get("definition_file")
        anchor = v.get("consumer_anchor") or ""
        if not def_file:
            continue
        anchor_file = anchor.partition("::")[0]
        df = Path(def_file)
        module_stem = df.stem
        path_str = def_file.replace("\\", "/")
        for f in _all_source_files(root, {anchor_file, def_file}):
            text = f.read_text(encoding="utf-8", errors="replace")
            if f"import {module_stem}" in text or path_str in text \
                    or module_stem in text and f"{module_stem}." in text:
                key = f"{f.relative_to(root)}:{def_file}"
                out[key] = out.get(key, 0) + 1
    return out


def collect_violations(root: Path, cfg: dict) -> tuple[dict[str, int], list[str]]:
    """聚合原语 1-4 输出键 + 结构性异常列表（结构性异常恒拒不入基线）。"""
    violations: dict[str, int] = {}
    violations.update(primitive_scatter(root, cfg))
    ratchet, structural = primitive_ratchet(root, cfg)
    # 棘轮只对超 max_lines 的部分计违例键（未超=合规）
    for hs in cfg.get("hotspots") or ():
        key = f"{hs.get('glob')}#{hs.get('class_hint')}"
        n = ratchet.get(key, 0)
        if n > hs.get("max_lines", 10 ** 9):
            violations[f"{key}:over"] = n
    for msg in primitive_binding(root, cfg):
        structural.append(msg)
    violations.update(primitive_single_source(root, cfg))
    return violations, structural


def _load_baseline(cfg: dict, root: Path) -> dict:
    bp = (cfg.get("baseline") or {}).get("path")
    if not bp:
        return {}
    p = root / bp
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _baseline_path(cfg: dict, root: Path) -> Path | None:
    bp = (cfg.get("baseline") or {}).get("path")
    return root / bp if bp else None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="编排语义声明化检查器（DOC-030）")
    ap.add_argument("--config", default="config/orchestration-lint.json")
    ap.add_argument("--root", default=".", help="项目根（默认 cwd）")
    ap.add_argument("--report", action="store_true", help="输出违例对照基线")
    ap.add_argument("--record", action="store_true", help="记录当前违例为基线快照")
    ap.add_argument("--by", default="unknown", help="--record 的 recorded_by")
    ap.add_argument("--baseline-bump", action="store_true",
                    help="merge 合法增长显式留痕上调（必须附 --reason/--evidence）")
    ap.add_argument("--reason", default="")
    ap.add_argument("--evidence", default="",
                    help="merge-log/台账行引用（上调留痕必须）")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    cfg = load_config(root / args.config if not Path(args.config).is_absolute()
                      else Path(args.config))
    violations, structural = collect_violations(root, cfg)

    # 结构性异常：恒拒，不入基线（r2-b/§d）
    for msg in structural:
        print(f"❌ 结构性异常（恒拒，不入基线）：{msg}")
    if structural:
        return 1

    baseline = _load_baseline(cfg, root)
    entries = baseline.get("entries") or {}

    if args.record:
        bp = _baseline_path(cfg, root)
        if bp is None:
            print("❌ config 缺 baseline.path，无法落基线")
            return 2
        snap = {"recorded_at": __import__("datetime").datetime.now().isoformat(
            timespec="seconds"),
            "recorded_by": args.by,
            "entries": violations,
            "bumps": baseline.get("bumps") or []}
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps(snap, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"✅ 基线快照已写：{bp}（{len(violations)} 键）")
        return 0

    # 对照基线：上升=ERROR（默认拒；--baseline-bump 显式留痕例外）
    new_keys = {k: v for k, v in violations.items()
                if v > entries.get(k, 0) and k not in entries}
    risen = {k: v for k, v in violations.items()
             if k in entries and v > entries[k]}
    exceeded = {**new_keys, **risen}

    if args.report:
        for k in sorted(violations):
            tag = "NEW" if k in exceeded else "baseline"
            print(f"  [{tag}] {k}: {violations[k]}")
        if not violations:
            print("  ✅ 零违例")
        return 0

    if exceeded:
        print(f"❌ 违例超出基线 {len(exceeded)} 键（默认拒）：")
        for k in sorted(exceeded):
            print(f"  - {k}: {violations[k]}（基线 {entries.get(k, 0)}）")
        print("→ merge 合法增长：--baseline-bump --reason R --evidence E 显式留痕上调")
        if not args.baseline_bump:
            return 1
        if not (args.reason and args.evidence):
            print("❌ --baseline-bump 必须附 --reason 与 --evidence（merge-log/"
                  "台账行引用）——无痕上调被拒绝")
            return 2
        bp = _baseline_path(cfg, root)
        bp.parent.mkdir(parents=True, exist_ok=True)
        snap = _load_baseline(cfg, root)
        snap.setdefault("bumps", []).append({
            "at": __import__("datetime").datetime.now().isoformat(
                timespec="seconds"),
            "reason": args.reason, "evidence": args.evidence,
            "by": "merge", "keys": exceeded})
        for k, v in exceeded.items():
            snap.setdefault("entries", {})[k] = v
        bp.write_text(json.dumps(snap, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"✅ 基线已显式上调并留痕（bumps 追加 {len(exceeded)} 键）")
        return 0

    print("✅ 编排语义声明化检查通过（未超基线；结构性异常 0）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
