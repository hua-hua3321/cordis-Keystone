"""family_extract — 从 ISSUES/收敛记录提取缺陷族清单（DOC-031 §7 第 3a 步）。

产出形态（供审核第 1 轮注入 + 同族清零引擎消费）：
    [{"id": "R-G01"|None, "families": ["ReDoS", ...],
      "closed": bool, "line": N, "source": "<文件名>"}]

提取口径：逐行扫描——行内 ID（engine.ID_RE）+ 缺陷类关键词
（engine.FAMILY_KEYWORDS）+ 关闭状态（期式状态词或行内"已修/已关闭/
已解决"声明词）。无编号行同样产出（id=None，与引擎的无编号降级同口径）。

依赖纪律：只依赖同域 engine（其再向下依赖 engines.lib）；禁向上依赖。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:  # 包模式
    from engines.verdict_verify.engine import (CLOSED_STATUSES, FAMILY_KEYWORDS,
                                               ID_RE, PERIOD_RE)
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.verdict_verify.engine import (CLOSED_STATUSES,
                                               FAMILY_KEYWORDS, ID_RE,
                                               PERIOD_RE)

# 期式之外的行内关闭声明词（ISSUES 台账口语形态）
_INLINE_CLOSED = ("已修", "已修复", "已关闭", "已解决", "已落地", "已执行")

CLOSED_DECL_RE = re.compile("|".join(re.escape(w) for w in _INLINE_CLOSED))


def extract_families(text: str, source: str = "<text>") -> list[dict]:
    """逐行提取缺陷族条目。一行含多个 ID 时逐 ID 产出（共享行级标签）。"""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        ids = re.findall(ID_RE, line)
        fams = sorted({fam for fam, kws in FAMILY_KEYWORDS.items()
                       if any(kw in line for kw in kws)})
        m = PERIOD_RE.search(line)
        if m and m.group("status"):
            closed = m.group("status").strip() in CLOSED_STATUSES
        else:
            closed = bool(CLOSED_DECL_RE.search(line))
        if not ids and not fams:
            continue  # 既无编号也无缺陷类标签的行不入清单
        if not ids:
            out.append({"id": None, "families": fams, "closed": closed,
                        "line": no, "source": source})
            continue
        for fid in ids:
            out.append({"id": fid, "families": fams, "closed": closed,
                        "line": no, "source": source})
    return out


def extract_from_file(path: Path) -> list[dict]:
    """文件级入口；文件不存在归契约异常（error 语义，禁静默空单）。"""
    path = Path(path)
    if not path.is_file():
        raise _contract_error(f"收敛记录文件不存在：{path}")
    return extract_families(path.read_text(encoding="utf-8"),
                            source=path.name)


def _contract_error(msg: str):
    from engines.lib import gate_contract as gc  # 局部导入防环
    return gc.ContractError(msg)


def to_manifest(entries: list[dict]) -> dict:
    """清单 → 注入形态：{families: {类: [id…]}}（None 归键 "?"）+
    open_ids / closed_ids 汇总。"""
    fam_map: dict[str, list[str]] = {}
    for e in entries:
        key = e["id"] or "?"
        for fam in e["families"]:
            fam_map.setdefault(fam, [])
            if key not in fam_map[fam]:
                fam_map[fam].append(key)
    return {
        "families": fam_map,
        "open_ids": sorted({e["id"] for e in entries
                            if not e["closed"] and e["id"]}),
        "closed_ids": sorted({e["id"] for e in entries
                              if e["closed"] and e["id"]}),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI：python3 -m engines.verdict_verify.family_extract <文件…>"""
    import argparse
    import json
    ap = argparse.ArgumentParser(description="缺陷族清单提取（3a）")
    ap.add_argument("files", nargs="+", help="ISSUES/收敛记录文件")
    ap.add_argument("--manifest", action="store_true",
                    help="输出注入形态（manifest）而非逐条清单")
    args = ap.parse_args(argv)
    entries: list[dict] = []
    for p in args.files:
        entries += extract_from_file(Path(p))
    print(json.dumps(to_manifest(entries) if args.manifest else entries,
                     ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
