#!/usr/bin/env python3
"""
locate.py — 结构化 HTML 统一定位管线（TK-0021，来源 TK-0011 C 组拆条）。

定位：六路检测器聚合 → 归一化候选报告（带文档 revision 版本戳）→ 供架构师
人工裁决 → 输出可直接对接 edit_plan.py（scripts/shared/doc-governance/edit_plan.py，
TK-0022 已落地）。

**中央侧重新实现**（TK-0013 精神：hypit 版是参考形态非定稿，不移植代码）。
复用既有工具实现：
  - canonical 路：复用 doc_verify_html.py --canonical 的候选生成逻辑
    （load_canonical_registry / _canon_scan_units / _canon_nearest_id，正典
    key 命中点 + allowed-locations 比对）；
  - dup 路：复用 doc_verify_html.py dup-gate（同格 >=15 字重复子句，
    _CLAUSE_SPLIT_RE 切分口径一致）；
  - grep 路：文本子串检索（**仅辅助线索**——DOC-021 D-1 口径：文本匹配
    不可靠，唯一 id 才是定位主键）；
  - dom 路：按 XPath / #id 结构定位（select_unique 同款选择器语义）；
  - semantic 路：关键词/同义词扩展候选（内置小词表 + 原词，简单实现）。

检测器统一为五路（原提"六路"含 semantic 计数口径不同——canonical 期望
"落点集合==声明集合"是断言口径，本工具是候选提名口径，已统一为
"命中即候选"，见报告 notes 字段说明）。

退出码契约（验收标准②）：
  - 0   = 报告已产出。候选（含 --semantic 候选）**恒不计入非零退出**——
          本工具是定位/提名工具，候选只供人核，不是 fail 门闸；
  - 1   = 硬错误：文件缺失 / 严格 XML 不可解析（无报告可产出）。
  --semantic 候选额外标 advisory=true + "advisory 不作门闸" 注记。

归一化候选 schema（reports[].candidates[]）：
  {
    "detector":   "canonical|dup|grep|dom|semantic",
    "target_id":  "#fact-01",          # edit_plan.py target 直填形态
    "revision":   "r3",                # 文档 doc-meta/@revision（head meta 回退；缺=""）
    "confidence": "confirmed|advisory",# canonical/dup=confirmed（机械双断言/双命中证据），
                                       # grep/dom/semantic=advisory（仅线索）
    "context":    "…命中文本摘录…",     # 截断至 80 字
    "detail":     "检测器特有说明",
    "advisory":   true|false           # true = 恒不影响退出码（semantic 恒 true）
  }

用法：
  python3 locate.py --files a.html --grep "超时公式" --dom "#fact-01"
  python3 locate.py --files a.html --canonical --dup --semantic "重试"
  python3 locate.py --files a.html --semantic "超时" --output report.json --json
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from engines.doc_gate.doc_verify_html import (  # noqa: E402
    _CLAUSE_SPLIT_RE,
    _canon_excluded,
    _canon_nearest_id,
    _canon_scan_units,
    load_canonical_registry,
)
from engines.doc_gate.html_doc_lib import parse_structured  # noqa: E402

CONTEXT_MAX = 80

# semantic 同义词表（内置小词表；键 = 原词，值 = 扩展词；原词恒参与检索）
SEMANTIC_SYNONYMS = {
    "超时": ["timeout", "timeout公式"],
    "删除": ["delete", "remove", "退役"],
    "重试": ["retry", "重试次数"],
    "并发": ["concurrency", "锁", "竞态"],
    "配置": ["config", "配置项"],
}


def _excerpt(text: str, pos: int, width: int = CONTEXT_MAX) -> str:
    """命中点上下文摘录：向两侧扩 width/2，总长精确 ≤ width（省略号计入）。"""
    half = width // 2
    start = max(0, pos - half)
    end = min(len(text), pos + half)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    body = " ".join(text[start:end].split())
    budget = width - len(prefix) - len(suffix)
    if len(body) > budget:
        body = body[:max(0, budget)].rstrip()
    return prefix + body + suffix


def _scan_texts(doc):
    """(锚点元素, 文本) 扫描单元——与 doc_verify_html._canon_scan_units 同源。"""
    return list(_canon_scan_units(doc.root))


def detect_canonical(doc, registry: dict) -> list[dict]:
    """canonical 路：正典 key 命中点即候选（提名口径，非 doc_verify 的断言口径）。"""
    out: list[dict] = []
    ex_prefixes = tuple(registry.get("exemption-prefixes") or ())
    ex_ids = tuple(t.lstrip("#") for t in registry.get("exemption-ids") or ())
    scan = list(_canon_scan_units(doc.root, ex_prefixes, ex_ids))
    for term in registry.get("terms") or []:
        key = term.get("canonical-key") or "(未命名键)"
        try:
            canon = re.compile(term.get("pattern") or "")
        except re.error as e:
            out.append(_cand("canonical", None, "advisory",
                             f"正则编译失败 {e}", key=key, advisory=False))
            continue
        allowed = {t.lstrip("#") for t in term.get("allowed-locations") or []}
        for anchor, txt in scan:
            m = canon.search(txt)
            if not m:
                continue
            hit_id = _canon_nearest_id(anchor)
            where = "声明落点内" if hit_id in allowed else \
                f"声明落点外（allowed={sorted(allowed)}）——漂移/漏登记候选"
            out.append(_cand("canonical", hit_id, "confirmed",
                             f"[{key}] 正典命中，{where}",
                             context=_excerpt(txt, m.start())))
    return out


def detect_dup(doc, min_len: int, ex_prefixes=(), ex_ids=()) -> list[dict]:
    """dup 路：同格 >=min_len 字重复子句候选（与 doc_verify dup-gate 同口径）。"""
    out: list[dict] = []
    groups: dict[object, tuple[str, str]] = {}

    def _add(holder, txt: str) -> None:
        if not txt or holder is None:
            return
        if _canon_excluded(holder, ex_prefixes, ex_ids):
            return
        domain = holder.get("data-domain")
        key = domain if domain else holder
        label = f"data-domain={domain!r}" if domain else \
            f"格 #{holder.get('id')}" if holder.get("id") else "格 (根容器)"
        if key not in groups:
            groups[key] = (label, "")
        lab, acc = groups[key]
        groups[key] = (lab, acc + " " + " ".join(txt.split()))

    for el in doc.root.iter():
        _add(el, el.text)
        _add(el.getparent(), el.tail)
    for key, (label, text) in groups.items():
        seen: dict[str, int] = {}
        for clause in _CLAUSE_SPLIT_RE.split(text):
            clause = clause.strip()
            if len(clause) >= min_len:
                seen[clause] = seen.get(clause, 0) + 1
        holder_id = None
        if not isinstance(key, str) and getattr(key, "get", None):
            cur = key
            while cur is not None:
                if cur.get("id"):
                    holder_id = cur.get("id")
                    break
                cur = cur.getparent()
        for clause, n in seen.items():
            if n >= 2:
                out.append(_cand(
                    "dup", holder_id, "confirmed",
                    f"{label}: {len(clause)} 字重复子句出现 {n} 次: "
                    f"「{clause[:40]}…」",
                    context=clause[:CONTEXT_MAX]))
    return out


def detect_grep(doc, needle: str) -> list[dict]:
    """grep 路：文本子串检索（仅辅助线索，D-1 口径文本匹配不可靠）。"""
    out: list[dict] = []
    if not needle:
        return out
    for anchor, txt in _scan_texts(doc):
        start = 0
        while True:
            pos = txt.find(needle, start)
            if pos < 0:
                break
            out.append(_cand(
                "grep", _canon_nearest_id(anchor), "advisory",
                f"子串命中（仅辅助线索，D-1 口径文本匹配不可靠，以 id 为准）",
                context=_excerpt(txt, pos), advisory=True))
            start = pos + max(1, len(needle))
    return out


def detect_dom(doc, selector: str) -> list[dict]:
    """dom 路：#id / XPath 结构定位（选择器语义同 html_doc_lib.select_unique）。"""
    out: list[dict] = []
    if not selector:
        return out
    try:
        if selector.startswith("#"):
            hits = doc.root.xpath(f'//*[@id="{selector[1:]}"]')
        else:
            hits = doc.root.xpath(selector)
    except Exception as e:
        out.append(_cand("dom", None, "advisory", f"选择器非法: {e}",
                         detail_selector=selector, advisory=True))
        return out
    if not hits:
        out.append(_cand("dom", None, "advisory",
                         f"选择器零命中: {selector}", advisory=True))
        return out
    for el in hits:
        eid = el.get("id") or _canon_nearest_id(el)
        text = "\n".join(t for t in el.itertext() if t.strip())
        out.append(_cand("dom", eid, "advisory",
                         f"<{el.tag}> 结构定位命中（{len(hits)} 个节点）",
                         context=_excerpt(text, 0), advisory=True))
    return out


def detect_semantic(doc, term: str) -> list[dict]:
    """semantic 路：关键词 + 内置同义词表扩展候选。**advisory：退出码恒 0，
    仅人核，不作 fail 门闸。**"""
    out: list[dict] = []
    if not term:
        return out
    expanded = [term] + [w for w in SEMANTIC_SYNONYMS.get(term, []) if w != term]
    for word in dict.fromkeys(expanded):  # 去重保序
        for anchor, txt in _scan_texts(doc):
            pos = txt.lower().find(word.lower())
            if pos < 0:
                continue
            out.append(_cand(
                "semantic", _canon_nearest_id(anchor), "advisory",
                f"语义候选（扩展词 {word!r} ← {term!r}；advisory 仅人核，"
                f"不作门闸）",
                context=_excerpt(txt, pos), advisory=True))
    return out


def _cand(detector, target_id, confidence, detail, context="", *,
          key=None, advisory=False, detail_selector=None):
    tid = f"#{target_id}" if target_id and not str(target_id).startswith("#") \
        else (target_id or "")
    c = {
        "detector": detector,
        "target_id": tid or None,
        "confidence": confidence,
        "context": context or (f"[{key}]" if key else ""),
        "detail": detail,
        "advisory": advisory,
    }
    if detail_selector:
        c["selector"] = detail_selector
    return c


# ═══════════════════════════════════════════════════════════
# CLI 与报告
# ═══════════════════════════════════════════════════════════


def build_report(files: list[Path], opts: dict) -> tuple[dict, list[str]]:
    """跑五路检测器，返回 (报告 dict, 硬错误列表)。硬错误非空 = exit 1。"""
    report = {
        "tool": "locate.py",
        "task": "TK-0021",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "detectors": {k: v for k, v in opts.items()
                      if k in ("canonical", "dup", "dup_min_length", "grep",
                               "dom", "semantic")},
        "notes": [
            "五路口径：原提六路中 canonical 的『落点集合==声明集合』是断言口径，"
            "locate 统一为『命中即候选』提名口径，供人核非门闸。",
            "grep 路仅辅助线索（DOC-021 D-1：文本匹配不可靠，唯一 id 是定位主键）。",
            "semantic 路 advisory：候选退出码恒 0，仅人核，不作 fail 门闸。",
            "候选 target_id 形态与 edit_plan.py plan target 直通（#id / XPath）。",
        ],
        "files": [],
        "candidates": [],
    }
    hard_errors: list[str] = []
    for fp in files:
        entry: dict = {"path": str(fp)}
        if not fp.is_file():
            hard_errors.append(f"文件不存在: {fp}")
            entry["parse_ok"] = False
            entry["errors"] = ["文件不存在"]
            report["files"].append(entry)
            continue
        doc = parse_structured(fp)
        entry["revision"] = doc.attr("revision", "")
        entry["doc_id"] = doc.attr("doc-id", "")
        if doc.root is None:
            hard_errors.append(
                f"{fp}: 不可解析（严格 XML）: {'; '.join(doc.errors)}")
            entry["parse_ok"] = False
            entry["errors"] = doc.errors
            report["files"].append(entry)
            continue
        entry["parse_ok"] = True
        entry["errors"] = doc.errors
        report["files"].append(entry)
        cands: list[dict] = []
        if opts.get("canonical"):
            # I-073② 同族：locate 无 `--canonical-strict` 旗标——缺注册表提示
            # 不得承诺 strict（与 engine 隐含 terms 路径同口径，mention_strict=False）。
            registry, err, note = load_canonical_registry(
                opts["project_dir"], opts.get("canonical_registry"),
                mention_strict=False)
            if note:
                report["notes"].append(f"{fp.name}: {note}")
            if err:
                hard_errors.append(f"{fp.name}: {err}")
            elif registry:
                cands += detect_canonical(doc, registry)
        if opts.get("dup"):
            cands += detect_dup(doc, opts["dup_min_length"])
        for needle in opts["grep"]:
            cands += detect_grep(doc, needle)
        for sel in opts["dom"]:
            cands += detect_dom(doc, sel)
        for term in opts["semantic"]:
            cands += detect_semantic(doc, term)
        for c in cands:
            c["revision"] = entry["revision"]
            c["file"] = str(fp)
        report["candidates"] += cands
    report["candidate_count"] = len(report["candidates"])
    return report, hard_errors


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(
        description="结构化 HTML 统一定位管线（TK-0021）：五路检测器聚合 → "
                    "归一化候选报告（带 revision 戳）→ 人工裁决 → edit_plan.py")
    p.add_argument("--files", nargs="+", required=True)
    p.add_argument("--grep", action="append", default=[],
                   help="文本子串（可重复；仅辅助线索）")
    p.add_argument("--dom", action="append", default=[],
                   help="#id 或 XPath 结构定位（可重复）")
    p.add_argument("--canonical", action="store_true",
                   help="正典键命中点候选（复用 doc_verify_html 注册表加载）")
    p.add_argument("--canonical-registry", default=None)
    p.add_argument("--dup", action="store_true", help="同格重复子句候选（dup-gate 口径）")
    p.add_argument("--dup-min-length", type=int, default=15)
    p.add_argument("--semantic", action="append", default=[],
                   help="语义关键词（同义词扩展；advisory 恒 0 退出）")
    p.add_argument("--project-dir", default=".",
                   help="canonical 注册表解析基准目录")
    p.add_argument("--output", default=None, help="报告写盘路径（JSON）")
    p.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    args = p.parse_args(argv)

    opts = {"canonical": args.canonical, "canonical_registry": args.canonical_registry,
            "dup": args.dup, "dup_min_length": args.dup_min_length,
            "grep": args.grep, "dom": args.dom, "semantic": args.semantic,
            "project_dir": Path(args.project_dir)}
    if not any([args.grep, args.dom, args.canonical, args.dup, args.semantic]):
        p.error("至少启用一路检测器：--grep/--dom/--canonical/--dup/--semantic")

    report, hard_errors = build_report([Path(f) for f in args.files], opts)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    if args.json or not args.output:
        print(payload)
    if hard_errors:
        for e in hard_errors:
            print(f"❌ {e}", file=sys.stderr)
        return 1
    # 候选（含 --semantic）恒不计入非零退出——定位/提名工具，人核非门闸
    return 0


if __name__ == "__main__":
    sys.exit(main())
