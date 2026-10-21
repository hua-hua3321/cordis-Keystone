#!/usr/bin/env python3
"""
doc_verify_html.py — 结构化 HTML 文档校验器（DOC-021）。

由 cognitive-tree-csharp tools/doc-verify.py 收编扩展：
  1. 可解析性（严格模式，不静默容错）
  2. 全部带 id 元素唯一性 + id grammar lint
  3. head meta / doc-meta 必备字段与双写一致性
  4. format 必须为 structured-html-v1
  5. 可选：expectations JSON 断言（selector + attrs）
  6. 可选：--check-refs 跨文档 fragment 断链检查

用户新增（DOC-025 rev-history v1.1 文档层约定）：
  7. --rev-gate：执行文档评审循环收敛闸（三层内嵌结构机械判定），见 REV_GATE_CONTRACT

收编（TK-0009 / I-069，hypit BW5 唯一值冲突检测，2026-10-04）：
  8. --canonical：正典键注册表冲突检测（双断言 A 正典落点集合 == 声明集合 /
     B 废弃式 body 零命中），注册表为项目侧 JSON（默认 `.governance/canonical-terms.json`，
     路径可经 doc-governance.json `html_doc.canonical_terms` 配置，或
     --canonical-registry 显式指定）。**注册表缺失 → 跳过并提示**（机制可选采纳）；
     加 --canonical-strict 则缺失升级为错误。正典键逐键输出 ✅/❌ 结果行，
     任一 ❌ 汇总 exit 1。豁免（内建，不可关闭）：id 前缀 ledger-/rev-history-
     子树、section#rev-ledger / #canonical-terms 自身、任何 data-deprecated
     标注子树；注册表 "exemption-prefixes"/"exemption-ids" 可追加豁免。
     边界诚实声明：机械层只覆盖正典落点漂移 / 废弃式残留——语义级矛盾
     （时序冲突/事实配对）依赖审核轮，不得以 --canonical 替代语义审查；
     正典式被行内标签切断（如 <code>min(…</code>, 14400）时机械层扫不到
     完整式，会误报缺位——机械层固有边界，遇到时拆断言或手工核对。
     另（P2-9 记录）：pattern 正则来自项目仓注册表，信任面 = 项目仓，
     ReDoS 理论面不设防。

用法：
  python3 doc_verify_html.py --files a.html b.html
  python3 doc_verify_html.py --files a.html --expectations exp.json --hook
  python3 doc_verify_html.py --files a.html --rev-gate
  python3 doc_verify_html.py --files a.html --canonical --rev-gate
#
# TK-0020 (--canonical 新增两条文档内断言, 2026-10-05):
#   9. data-status 分布一致性断言: 声明来源 = 文档内 #rev-ledger 台账行
#      (不取 canonical-terms 注册表——台账是 DOC-025 已定的机械真源,
#      且文档内自洽、不要求项目先建注册表)。对每个带 data-status 的
#      现态元素 (data-rev 元素; 台账行本身是声明侧, 排除——含 #rev-ledger
#      子树与 ledger- 前缀 id 的行), 比对它引用的
#      台账行状态集合: 元素现态不在其台账行声明状态集合内 -> fail-loud
#      (首战即拦「声明落档未翻转」——台账已声明 resolved 而元素仍 open)。
#      口径取「元素级映射」而非全局计数相等: 同元素可合法有多行台账
#      (如 DOC-025 示例同元素两行), 全局 status 计数相等会误报。
#  10. 句级 dup 闸: 同格内 >=N 字 (默认 15, --dup-min-length 可调) 重复
#      子句 fail (收敛前置)。「格」定义 = 同一直属父容器 (direct parent);
#      元素显式标 data-domain 时以 data-domain 值为格。子句 = 按
#      中西文标点/换行切分的文本段; 同格内同一子句 (去空白归一后) 出现
#      >=2 次 -> fail 并给去重提示。豁免沿用 --canonical 内建豁免
#      (ledger-/rev-history- 前缀、rev-ledger/canonical-terms 区、
#      data-deprecated 子树, 及注册表 exemption-* 追加), 口径一致。
#      这两条断言真源都在文档内, **注册表缺失也照常执行** (与 terms
#      检查的「缺注册表跳过」语义不同)。
#
# TK-0023 (--domain-check 域级聚合检查, DOC-021 扩展 D-2~D-4, 2026-10-05):
#  11. --domain-check: data-domain 值域校验 + 域内聚合正典断言。域清单
#      集中注册于项目侧 domain-registry（默认 `.governance/domain-registry.json`，
#      路径可经 doc-governance.json `html_doc.domain_registry` 配置，或
#      --domain-registry 显式指定）。**--domain-check 的核心目的就是值域
#      校验，注册表缺失直接报错**（fail-loud，与 --canonical 缺注册表
#      跳过的语义刻意不同）。值域规则：data-domain 值必须在注册清单内
#      （清单外取值报错，封死拼写漂移）；层级化前缀族 **≤2 层**（超层报错）。
#      --domain-check 同时隐含 --canonical 的 terms 检查（域内聚合正典落点
#      断言/废弃式净零，复用同一注册表与豁免口径）；terms 注册表缺失时该
#      部分沿用「跳过并提示」语义，值域校验照常执行。
#  12. allowed-locations 支持 `@domain:X` 形态（D-4）：落点断言从「元素
#      集合相等」泛化为「域内命中计数」。语义口径：①@domain:X 要求正典式
#      在 X 域（含前缀族子域，如 X 与 X.client）内命中数 ≥1（零命中 =
#      缺位报错）；②命中元素的最近 data-domain 不在任一 @domain 声明族内
#      时，退回 id 集合断言（必须 ∈ allowed-locations 的 id 清单，否则
#      多位于报错）——即域内命中豁免于 id 清单、域外命中仍受 id 清单约束，
#      无「逃逸到任意位置也绿灯」的口子。混用形态 ["#id", "@domain:X"]
#      合法，两条断言分别独立成立。@domain:X 出现而未启用 --domain-check
#      （无域注册表）时 canonical_check 报错（fail-loud，不静默降级为
#      字面 id 匹配）。
#  13. 同 key 多变体检测（注册表层，--domain-check 时执行）：同一
#      canonical-key 出现 ≥2 条且 (pattern, allowed-locations,
#      deprecated-patterns) 任一不一致 → 报错（注册表自相矛盾的多变体
#      必须人工裁决收敛），完全一致的重复仅告警（沿用既有口径）。
#      边界诚实声明：域内聚合断言的机械口径如上，语义级矛盾仍依赖审核轮。
#
"""

# ═══════════════════════════════════════════════════════════
# DOC-025 评审收敛闸（--rev-gate）契约
# ═══════════════════════════════════════════════════════════
# 三层内嵌结构（详见规范 §九·执行文档评审循环 附录 / 示例 docs/plans/DOC-025-rev-history-example.html）：  # noqa: E501 —— 注释超宽
#   1. 元素级修订状态：可审核元素带 data-rev（修订次数）+ data-status（open/resolved/wontfix）；
#   2. 元素内嵌折叠历史：目标元素内部末尾 <details id="rev-history-<元素id>">（summary=rev.N·日期·回应意见号）；  # noqa: E501 —— 注释超宽
#   3. 文档尾部聚合台账：<section id="rev-ledger"><table> 行 tr 带 data-severity/data-status。
# **台账行单元格顺序约定**（机械解析依据，缺格或乱序=校验失败）：
#   第1格=意见号 · 第2格=元素id · 第3格=级别(P0/P1/P2) · 第4格=主题 · 第5格=状态。
#   元素 id 以第 2 格文本为准（勿依赖第 1 格意见号与元素 id 混写）。
# 收敛判定（可下发开发的机械口径）：
#   - 有 data-rev 元素则 #rev-ledger 必须存在；
#   - 台账行选择覆盖全部 tr（跳过含 th 的表头行）——缺 data-severity 的行
#     不会被静默跳过（P1-1 审核条目：删属性骗闸封堵）；每行 data-severity
#     与 data-status 必须存在且 ∈ {P0,P1,P2} / {open,resolved,wontfix}，
#     缺失或非法 → 记错误；
#   - 行引用的元素 id 必须在文档中存在（防台账指向已删除/拼错的元素）；
#   - P0/P1 行 data-status 必须 ∈ {resolved, wontfix}，否则 exit 1；
#   - wontfix 行必须带 data-decided-by（裁决人留痕，如 "owner"）；
#   - data-rev 元素若 data-status=open，台账必须有同元素且同 severity 的
#     open 行（防漏记）。
# 全部通过 → 打印「评审收敛：P0/P1 全部 resolved」。
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# P0-3：脚本/包两模式都可解析 engines.*（hook 直跑该文件）
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from engines.doc_gate.config_resolve import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    resolve_project_config,
)
from engines.doc_gate.html_doc_lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    check_fragments,
    check_id_grammar,
    check_meta,
    parse_structured,
)

FIX_HINT = "（修复入口：doc_edit.py --no-verify set-meta <KEY> <VALUE> 同步双写）"

REV_SEVERITIES = ("P0", "P1", "P2")
REV_STATUSES = ("open", "resolved", "wontfix")
REV_LEDGER_ID = "rev-ledger"


def rev_gate(doc) -> list[str]:
    """评审收敛闸（DOC-025）：契约见模块 docstring REV_GATE_CONTRACT 段。

    返回错误列表（空 = 收敛通过）。文档无 data-rev 元素 = 不适用，直接通过。
    """
    errs: list[str] = []
    if doc.root is None:
        return ["不可解析，无法评审收敛判定"]
    rev_els = doc.root.xpath("//*[@data-rev]")
    if not rev_els:
        return []
    ledgers = doc.root.xpath(f"//*[@id='{REV_LEDGER_ID}']")
    if not ledgers:
        errs.append(
            f"存在 {len(rev_els)} 个 data-rev 元素但缺 #"
            f"{REV_LEDGER_ID} 台账区（评审循环三层结构不齐）")
        return errs

    # 台账行解析：约定单元格顺序 = 意见号/元素id/级别/主题/状态
    # P1-1（审核条目）：行选择必须覆盖全部 tr（只选 tr[@data-severity] 会让
    # 缺属性行被整行静默跳过 = 删属性骗闸）。表头行（含 th）跳过；
    # 其余每行先强制检 data-severity / data-status 存在且在枚举内，
    # 缺失/非法 → 记错误（不是跳过）。
    open_refs: dict[str, set[str | None]] = {}  # 元素id → 其 open 行 severity 集
    for tr in ledgers[0].xpath(".//tr"):
        if tr.find("th") is not None:
            continue  # 表头行
        row_id = tr.get("id", "?")
        sev = tr.get("data-severity")
        st = tr.get("data-status")
        if sev is None:
            errs.append(f"台账行 #{row_id}: 缺 data-severity 属性"
                        f"（台账行 data-* 属性为唯一机械真源，不可省略）")
        elif sev not in REV_SEVERITIES:
            errs.append(f"台账行 #{row_id}: data-severity={sev!r} "
                        f"不在 {REV_SEVERITIES}")
        if st is None:
            errs.append(f"台账行 #{row_id}: 缺 data-status 属性"
                        f"（台账行 data-* 属性为唯一机械真源，不可省略）")
        elif st not in REV_STATUSES:
            errs.append(f"台账行 #{row_id}: data-status={st!r} "
                        f"不在 {REV_STATUSES}")
        cells = [" ".join("".join(c.itertext()).split())
                 for c in tr.iterchildren(["th", "td"])]
        if len(cells) < 5:
            errs.append(f"台账行 #{row_id}: 单元格数 {len(cells)} < 5"
                        f"（约定顺序：意见号/元素id/级别/主题/状态）")
            continue
        ref = cells[1]
        if ref and ref not in doc.ids:
            errs.append(f"台账行 #{row_id} 引用的元素 id '{ref}' 不在文档中"
                        f"（第 2 格 = 元素 id）")
        if st == "open":
            # 对账口径（规范 §九 附录 P2-2）：同元素**且同 severity** 的 open 行；
            # 元素未标 data-severity 时（severity 属于行/意见）任意 open 行即可
            open_refs.setdefault(ref, set()).add(sev)
        if st == "wontfix" and not tr.get("data-decided-by"):
            errs.append(f"台账行 #{row_id}: wontfix 必须带 "
                        f"data-decided-by（裁决人留痕）")
        if sev in ("P0", "P1") and st not in ("resolved", "wontfix"):
            errs.append(f"台账行 #{row_id}: {sev} 状态为 {st!r}——"
                        f"P0/P1 未收敛（resolved/wontfix），不可下发开发")

    # data-rev 元素与台账对账（防漏记）
    for el in rev_els:
        eid = el.get("id") or f"<{el.tag} 无id>"
        st = el.get("data-status")
        if st == "open":
            row_sevs = open_refs.get(eid, set())
            esev = el.get("data-severity")
            # 元素标了 data-severity → 要求同 severity 的 open 行；未标 → 任意 open 行
            if (esev is not None and esev not in row_sevs) or \
                    (esev is None and not row_sevs):
                errs.append(f"data-rev 元素 #{eid} 状态 open，但台账无同元素"
                            f"且同 severity 的 open 行（漏记）")
        if st not in REV_STATUSES:
            errs.append(f"data-rev 元素 #{eid}: data-status={st!r} "
                        f"不在 {REV_STATUSES}")
    return errs


# ═══════════════════════════════════════════════════════════
# --canonical 正典键注册表检查（TK-0009 / I-069，收编自 hypit BW5）
# ═══════════════════════════════════════════════════════════
# 注册表 JSON schema（默认 .governance/canonical-terms.json；示例见同目录
# canonical-terms.example.json）：
#   {
#     "version": 1,
#     "exemption-prefixes": ["…"],          // 可选，追加豁免的 @id 前缀
#     "exemption-ids": ["…"],               // 可选，追加豁免的元素 id
#     "terms": [
#       {"canonical-key": "timeout 公式",
#        "pattern": "min\\(3600\\*max\\(1, cpu_count/4\\), 14400\\)",   // 正典正则
#        "allowed-locations": ["#mod-diarize-client", "#blk-501"],      // 正典落点
#        "deprecated-patterns": ["min\\(max\\(900[^\\n]*"],             // 废弃式（可空数组）
#        "since": "BW3-04"}                                             // 定案意见号（注释性）
#     ]
#   }
# 双断言（对每个 term）：
#   A 正典断言：pattern 命中（扫 el.text + el.tail——hypit Dogfood 实测盲区；
#     P1-1：tail 命中的最近 id 从父元素起算，tail 渲染在父元素末尾）
#     的「最近祖先 id 集合」== allowed-locations 集合（缺位=漏改，多位=残留）；
#   B 废弃断言：deprecated-patterns 全文（豁免子树外）命中 == 0。
# 豁免（内建，不可关闭）：id 前缀 ledger-/rev-history- 子树、id ∈ {rev-ledger,
#   canonical-terms} 子树、任何 data-deprecated 标注元素子树。
#   P2-8（fail-open）：豁免只覆盖豁免元素的**子树**——其 tail 渲染在豁免区
#   外，不豁免（text 命中看自身豁免，tail 命中看父链豁免）。
CANON_DEFAULT_REGISTRY = ".governance/canonical-terms.json"
CANON_BUILTIN_PREFIXES = ("ledger-", "rev-history-")
CANON_BUILTIN_IDS = ("rev-ledger", "canonical-terms")


def _canon_excluded(el, extra_prefixes=(), extra_ids=()) -> bool:
    cur = el
    while cur is not None:
        eid = cur.get("id") or ""
        if eid.startswith((*CANON_BUILTIN_PREFIXES, *extra_prefixes)):
            return True
        if eid in CANON_BUILTIN_IDS or eid in extra_ids:
            return True
        if cur.get("data-deprecated") is not None:
            return True
        cur = cur.getparent()
    return False


def _canon_nearest_id(el) -> str:
    cur = el
    while cur is not None:
        if cur.get("id"):
            return cur.get("id")
        cur = cur.getparent()
    return "(no-id)"


def _canon_scan_units(root, ex_prefixes=(), ex_ids=()):
    """产出 (id 锚点元素, 文本) 扫描单元（P1-1 / P2-8 审核条目）。

    - text 命中：渲染在元素内 → 锚点 = 元素自身，豁免看自身祖先链；
    - tail 命中：渲染在**父元素**内容末尾（前驱兄弟之后）→ 锚点 =
      el.getparent()，豁免也看父链（tail 渲染在豁免元素子树之外，
      fail-open 方向：豁免元素的 tail 不豁免）。
    """
    for el in root.iter():
        if el.text and not _canon_excluded(el, ex_prefixes, ex_ids):
            yield el, el.text
        par = el.getparent()
        if el.tail and not _canon_excluded(par, ex_prefixes, ex_ids):
            yield par, el.tail


# ═══════════════════════════════════════════════════════════
# TK-0023: --domain-check 域级聚合检查（DOC-021 扩展 D-2~D-4）
# ═══════════════════════════════════════════════════════════
# 域注册表 JSON schema（默认 .governance/domain-registry.json）：
#   {
#     "version": 1,
#     "domains": ["diarize", "diarize.client", "ffmpeg-det", "paths"],
#     "_doc": "合法域清单（值域校验唯一真源）；前缀族 ≤2 层"
#   }
# 决策记录（TK-0023）：域清单放独立 domain-registry 而非 canonical-terms
# 扩展——两者关注点正交（terms=正典表述约束，domains=取值词汇表），
# 且 --domain-check 的值域校验不依赖任何 terms 注册表即可成立。
# 路径解析与 canonical-terms 同构：--domain-registry >
# doc-governance.json html_doc.domain_registry > 默认路径。
# 项目配置本体由 engines/doc_gate/config_resolve.py 统一解析（I-147：
# `<项目>/config/doc-governance.json` 优先 → 根 `doc-governance.json`；
# 双份并存发明确警告）。
DOMAIN_DEFAULT_REGISTRY = ".governance/domain-registry.json"
DOMAIN_MAX_DEPTH = 2


def load_domain_registry(project_dir: Path, cli_path: str | None = None):
    """定位并加载域注册表。返回 (registry_dict | None, 错误 | None)。

    与 --canonical 不同：--domain-check 的核心目的就是值域校验，
    注册表缺失/解析失败/缺 domains 一律报错（fail-loud，不跳过）。
    """
    cfg_path = None
    if cli_path:
        cfg_path = Path(cli_path)
    else:
        # I-147：统一解析入口（config/ 优先；双份并存 → 明确警告）
        cand = resolve_project_config(project_dir, consumer="doc_verify_html:domain")
        if cand is not None:
            try:
                cfg = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                return None, f"domain: doc-governance.json 解析失败（{cand}）: {e}"
            configured = (cfg.get("html_doc") or {}).get("domain_registry")
            if configured:
                cfg_path = project_dir / configured
    if cfg_path is None:
        cfg_path = project_dir / DOMAIN_DEFAULT_REGISTRY
    if not cfg_path.is_file():
        return None, (f"domain: 域注册表缺失（{cfg_path}）——--domain-check "
                      f"需要合法域清单（--domain-registry 可显式指定）")
    try:
        reg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"domain: 域注册表解析失败（{cfg_path}）: {e}"
    domains = reg.get("domains")
    if not isinstance(domains, list) or not domains or \
            not all(isinstance(d, str) and d.strip() for d in domains):
        return None, (f"domain: 域注册表缺非空 domains 字符串数组（{cfg_path}）")
    return reg, None


def domain_registry_errors(registry: dict) -> list[str]:
    """注册表自检：域名 grammar + 层级 ≤2 层。"""
    errs: list[str] = []
    for d in registry.get("domains") or ():
        if d.count(".") + 1 > DOMAIN_MAX_DEPTH:
            errs.append(f"domain: 注册域名 {d!r} 超过 {DOMAIN_MAX_DEPTH} 层"
                        f"（规范 D-2：层级化前缀族 ≤2 层）")
    return errs


def domain_value_check(doc, registry: dict) -> tuple[list[str], list[str]]:
    """data-domain 值域校验（D-2）：清单外取值 / 超层 → 报错。

    无豁免口径（值域校验是词汇表层约束，台账/历史区同样不得使用未注册域名）。
    返回 (结果行, 错误列表)。
    """
    lines: list[str] = []
    errs: list[str] = []
    if doc.root is None:
        return [], ["[domain] 不可解析"]
    known = set(registry["domains"])
    counts: dict[str, int] = {}
    n_err = 0
    for el in doc.root.xpath("//*[@data-domain]"):
        val = el.get("data-domain")
        counts[val] = counts.get(val, 0) + 1
        if val not in known:
            n_err += 1
            eid = el.get("id") or f"<{el.tag} 无id>"
            errs.append(f"[domain] #{eid}: data-domain={val!r} 不在合法域清单"
                        f"（清单外取值封死拼写漂移；如属新域请先在 "
                        f"domain-registry 注册）")
        elif val.count(".") + 1 > DOMAIN_MAX_DEPTH:
            n_err += 1
            eid = el.get("id") or f"<{el.tag} 无id>"
            errs.append(f"[domain] #{eid}: data-domain={val!r} 超过 "
                        f"{DOMAIN_MAX_DEPTH} 层（规范 D-2：层级化 ≤2 层）")
    lines.append(f"[domain] 值域校验：{len(counts)} 个取值 "
                 f"{dict(sorted(counts.items()))}，清单 {sorted(known)}")
    if not n_err:
        lines.append("[domain] 清单外取值 0 个")
    return lines, errs


def duplicate_variant_check(registry: dict) -> list[str]:
    """同 canonical-key 多变体检测（注册表层）：不一致重复 → 报错。"""
    by_key: dict[str, list[dict]] = {}
    for term in registry.get("terms") or ():
        by_key.setdefault(term.get("canonical-key") or "(未命名键)",
                          []).append(term)
    errs: list[str] = []
    for key, terms in by_key.items():
        if len(terms) < 2:
            continue
        sigs = {(t.get("pattern") or "",
                 tuple(sorted(t.get("allowed-locations") or [])),
                 tuple(sorted(t.get("deprecated-patterns") or [])))
                for t in terms}
        if len(sigs) > 1:
            errs.append(
                f"[domain] canonical-key {key!r} 存在 {len(terms)} 条不一致"
                f"多变体（pattern/allowed-locations/deprecated-patterns 任一"
                f"不同即视为变体）——注册表自相矛盾，请人工裁决收敛为单一定义")
    return errs


def _domain_of(el) -> str | None:
    """最近祖先（含自身）的 data-domain 值，无则 None。"""
    cur = el
    while cur is not None:
        d = cur.get("data-domain")
        if d:
            return d
        cur = cur.getparent()
    return None


def _domain_in_family(domain: str | None, family_root: str) -> bool:
    """domain ∈ family_root 族（== family_root 或以其为前缀的子域）。"""
    if domain is None:
        return False
    return domain == family_root or domain.startswith(family_root + ".")


def load_canonical_registry(project_dir: Path, cli_path: str | None = None,
                            strict: bool = False,
                            mention_strict: bool = True):
    """定位并加载正典键注册表。

    优先级：--canonical-registry > doc-governance.json html_doc.canonical_terms
    > 默认 `.governance/canonical-terms.json`（均相对 project_dir）。
    项目配置本体经 config_resolve 统一解析（I-147：config/ 优先 → 根；
    双份并存发明确警告）。
    返回 (registry_dict | None, 错误 | None, 提示 | None)：
      - 错误（exit 1）：strict 下注册表缺失；任何形态下 pattern 缺失
        （空串匹配一切文本，注册表校验报错）；
      - 提示（ℹ️，一次即可）：非 strict 下注册表缺失 / 坏 JSON / 缺或空
        terms——fail-open 跳过但可见（strict 下注册表缺失升为错误）。

    mention_strict（I-073②）：缺注册表提示是否附「（--canonical-strict 可升
    为错误）」后缀。**按调用来源区分**——只有确实消费 strict 的调用方
    （CLI `main()`，`--canonical-strict` 与 `--canonical/--domain-check` 连用）
    才为 True；domain_check 隐含 terms 路径（`engine._terms_check`，strict
    恒 False）传 False，避免提示承诺该路径不提供的升错开关（误导面）。
    """
    # I-073②：提示后缀按调用来源分化——默认 True（CLI 兼容），engine 隐含路径传 False
    strict_note = "（--canonical-strict 可升为错误）" if mention_strict else ""
    cfg_path = None
    if cli_path:
        cfg_path = Path(cli_path)
    else:
        # I-147：统一解析入口（config/ 优先；双份并存 → 明确警告）
        cand = resolve_project_config(project_dir, consumer="doc_verify_html:canonical")
        if cand is not None:
            try:
                cfg = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                msg = f"doc-governance.json 解析失败（{cand}）: {e}"
                return (None, None, msg) if not strict else (None, msg, None)
            configured = (cfg.get("html_doc") or {}).get("canonical_terms")
            if configured:
                cfg_path = project_dir / configured
    if cfg_path is None:
        cfg_path = project_dir / CANON_DEFAULT_REGISTRY
    if not cfg_path.is_file():
        if strict:
            return None, (f"--canonical-strict：注册表缺失（{cfg_path}）"
                          f"——已声明 --canonical 却无可检注册表"), None
        return (None, None,
                f"canonical: 注册表缺失（{cfg_path}），跳过{strict_note}")
    try:
        reg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        msg = f"canonical: 注册表解析失败（{cfg_path}）: {e}"
        # fail-open 保留但可见；strict 下升为错误
        return (None, msg, None) if strict else (None, None, msg)
    terms = reg.get("terms")
    if not isinstance(terms, list):
        msg = f"canonical: 注册表缺 terms 数组（{cfg_path}），跳过检查"
        return (None, msg, None) if strict else (None, None, msg)
    if not terms:
        msg = f"canonical: 注册表 terms 为空数组（{cfg_path}）——无可检键"
        return (None, msg, None) if strict else (None, None, msg)
    for i, t in enumerate(terms):
        if not (t.get("pattern") or "").strip():
            return None, (f"canonical: 注册表校验失败：terms[{i}] "
                          f"({t.get('canonical-key') or '未命名键'}) 缺 pattern"
                          f"——空 pattern 匹配一切文本，拒绝"), None
    return reg, None, None


def canonical_check(doc, registry: dict, domains: set[str] | None = None
                    ) -> tuple[list[str], list[str]]:
    """正典键双断言检查。返回 (逐键结果行, 错误列表)；错误非空 = exit 1。

    domains：合法域清单（--domain-check 时传入）。allowed-locations 中的
    `@domain:X` 条目按「域内命中计数」口径断言（TK-0023 / D-4）：
    ①X 族（X 及 X.* 子域）内命中数 ≥1；②域外命中退回 id 集合断言。
    domains=None 时出现 @domain:X → 报错（不静默降级为字面匹配）。
    """
    lines: list[str] = []
    errs: list[str] = []
    if doc.root is None:
        return [], ["[canonical] 不可解析"]
    root = doc.root
    ex_prefixes = tuple(registry.get("exemption-prefixes") or ())
    # exemption-ids 做 # 容错（与 allowed-locations 的 lstrip 一致，P2-2）
    ex_ids = tuple(t.lstrip("#") for t in registry.get("exemption-ids") or ())
    # text/tail 扫描单元一次构建；豁免与锚点归属已在 _canon_scan_units
    # 按 P1-1 / P2-8 修正（tail 锚点 = 父元素、豁免看父链）
    scan = list(_canon_scan_units(root, ex_prefixes, ex_ids))

    seen_keys: set[str] = set()
    dup_warned: set[str] = set()
    for term in registry["terms"]:
        key = term.get("canonical-key") or "(未命名键)"
        if key in seen_keys and key not in dup_warned:
            lines.append(f"⚠️ [canonical] {key}: 键名重复"
                         f"（同名键各自独立检查，仅告警一次）")
            dup_warned.add(key)
        seen_keys.add(key)
        try:
            canon = re.compile(term.get("pattern") or "")
            deps = [re.compile(p)
                    for p in (term.get("deprecated-patterns") or [])]
        except re.error as e:
            errs.append(f"[canonical] {key}: 正则编译失败 {e}")
            continue
        # TK-0023 / D-4：allowed-locations 拆解为 id 清单 + @domain:X 族清单
        allowed_ids: set[str] = set()
        domain_locs: list[str] = []
        for loc in term.get("allowed-locations") or []:
            if loc.startswith("@domain:"):
                domain_locs.append(loc[len("@domain:"):].strip())
            else:
                allowed_ids.add(loc.lstrip("#"))
        if domain_locs and domains is None:
            errs.append(f"[canonical] {key}: allowed-locations 含 @domain: "
                        f"形态但未启用 --domain-check（域注册表缺失），"
                        f"拒绝静默降级为字面 id 匹配")
            continue
        hit_pairs = [(_canon_nearest_id(anchor), _domain_of(anchor))
                     for anchor, txt in scan if canon.search(txt)]
        hit_ids = {hid for hid, _ in hit_pairs}
        # 域外命中（最近 domain 不在任一 @domain 族内）受 id 集合约束
        extra = {hid for hid, dom in hit_pairs
                 if not any(_domain_in_family(dom, fx) for fx in domain_locs)
                 } - allowed_ids
        missing = allowed_ids - hit_ids
        if not missing and not extra:
            loc_desc = f"{len(allowed_ids)} 处 id"
            if domain_locs:
                in_dom = {hid for hid, dom in hit_pairs
                          if any(_domain_in_family(dom, fx)
                                 for fx in domain_locs)}
                loc_desc += f" + 域内命中 {len(in_dom)} 处（@domain 计数）"
            lines.append(f"✅ [canonical] {key}: 落点断言一致"
                         f"（{loc_desc}），废弃式 0 命中")
        else:
            lines.append(f"❌ [canonical] {key}: 正典表述断言失败")
            if missing:
                errs.append(f"[canonical] {key}: 正典表述缺位于 "
                            f"{sorted(missing)}（漏改？）")
            if extra:
                errs.append(f"[canonical] {key}: 正典表述多位于 "
                            f"{sorted(extra)}（残留/漏登记？）")
        for fx in domain_locs:
            n_in = sum(1 for hid, dom in hit_pairs
                       if _domain_in_family(dom, fx))
            if n_in < 1:
                errs.append(f"[canonical] {key}: @domain:{fx} 域内命中计数 "
                            f"0（缺位）——正典表述未落在 {fx} 族内"
                            f"（域内命中计数断言）")
        for dep in deps:
            for anchor, txt in scan:
                m = dep.search(txt)
                if m:
                    errs.append(f"[canonical] {key}: 废弃式命中 "
                                f"#{_canon_nearest_id(anchor)}: …{m.group(0)}…")
    return lines, errs


# ═══════════════════════════════════════════════════════════
# TK-0020: data-status 分布一致性 + 句级 dup 闸（文档内真源，
# 注册表缺失也执行；豁免与 --canonical 内建豁免口径一致）
# ═══════════════════════════════════════════════════════════

DUP_MIN_LEN_DEFAULT = 15
_CLAUSE_SPLIT_RE = re.compile(r"[。；;，,、！？!?\n\r]+")


def _status_declared_map(root) -> dict[str, set[str]]:
    """台账声明侧：元素 id -> 其台账行 data-status 集合。"""
    declared: dict[str, set[str]] = {}
    ledgers = root.xpath(f"//*[@id='{REV_LEDGER_ID}']")
    if not ledgers:
        return declared
    for tr in ledgers[0].xpath(".//tr"):
        if tr.find("th") is not None:
            continue
        st = tr.get("data-status")
        cells = [" ".join("".join(c.itertext()).split())
                 for c in tr.iterchildren(["th", "td"])]
        if st and len(cells) >= 2 and cells[1]:
            declared.setdefault(cells[1], set()).add(st)
    return declared


def status_consistency_check(doc) -> tuple[list[str], list[str]]:
    """data-status 分布一致性（TK-0020 断言①）。

    现态侧 = 带 data-status 的 data-rev 元素（台账行是声明侧，排除）；
    声明侧 = #rev-ledger 行 data-status（按第 2 格元素 id 映射）。
    元素现态 ∉ 其声明状态集合 -> fail-loud（拦「声明落档未翻转」）。
    返回 (结果行, 错误列表)。
    """
    lines: list[str] = []
    errs: list[str] = []
    if doc.root is None:
        return [], ["[status-consistency] 不可解析"]
    root = doc.root
    ledgers = root.xpath(f"//*[@id='{REV_LEDGER_ID}']")
    if not ledgers:
        return [], []  # 无台账 = 无声明来源，交由 --rev-gate 报结构缺失
    ledger = ledgers[0]
    declared = _status_declared_map(root)
    # TK-central-governance-0009①：排除面对齐 _canon_excluded 内建豁免链
    # （canonical-terms/rev-history- 子树与 data-deprecated 标注内偶发的
    # data-status 不再误报）。
    rev_els = [el for el in root.xpath("//*[@data-status]")
               if el is not ledger and not _inside(ledger, el)
               and not (el.get("id") or "").startswith("ledger-")
               and not _canon_excluded(el)]
    n_ok = 0
    for el in rev_els:
        eid = el.get("id") or f"<{el.tag} 无id>"
        st = el.get("data-status")
        if st not in REV_STATUSES:
            continue  # 非法枚举由 --rev-gate 报，避免双报
        rows = declared.get(eid, set())
        if not rows:
            errs.append(f"[status-consistency] 现态元素 #{eid} "
                        f"data-status={st!r}，但台账无该元素任何声明行"
                        f"（分布计数不符：现态有、声明无）")
        elif st not in rows:
            errs.append(f"[status-consistency] #{eid}: 现态 data-status="
                        f"{st!r}，台账声明 {sorted(rows)}——声明落档未翻转"
                        f"/计数不符（请把台账行与元素状态一并翻转为一致）")
        else:
            n_ok += 1
    dist_el: dict[str, int] = {}
    dist_row: dict[str, int] = {}
    for el in rev_els:
        st = el.get("data-status")
        if st in REV_STATUSES:
            dist_el[st] = dist_el.get(st, 0) + 1
    # TK-central-governance-0009①：dist_row 按台账**行**计数（非元素 set——
    # 同元素多行台账时 set 去重会少计）
    for tr in ledgers[0].xpath(".//tr"):
        if tr.find("th") is not None:
            continue
        st = tr.get("data-status")
        if st in REV_STATUSES:
            dist_row[st] = dist_row.get(st, 0) + 1
    lines.append(f"[status-consistency] 现态分布 {dist_el} vs "
                 f"台账声明分布 {dist_row}；元素级映射一致 {n_ok} 个")
    return lines, errs


def _inside(container, el) -> bool:
    cur = el.getparent()
    while cur is not None:
        if cur is container:
            return True
        cur = cur.getparent()
    return False


def _dup_cell_label(el, domain: str | None) -> str:
    if domain:
        return f"data-domain={domain!r}"
    cur = el
    while cur is not None:
        if cur.get("id"):
            return f"格 #{cur.get('id')}"
        cur = cur.getparent()
    return "格 (根容器)"


def dup_clause_check(doc, min_len: int = DUP_MIN_LEN_DEFAULT,
                     ex_prefixes=(), ex_ids=()) -> tuple[list[str], list[str]]:
    """句级 dup 闸（TK-0020 断言②）：同格内 >=min_len 字重复子句 fail。

    「格」= 同一直属父容器（data-domain 标注时以 data-domain 为格）；
    子句 = 按中西文标点/换行切分的文本段（去空白归一）。
    返回 (结果行, 错误列表)。
    """
    lines: list[str] = []
    errs: list[str] = []
    if doc.root is None:
        return [], ["[dup-gate] 不可解析"]
    groups: dict[object, tuple[str, str]] = {}  # 格对象 -> (标签, 归一全文)

    def _add(holder, txt: str) -> None:
        if not txt or _canon_excluded(holder, ex_prefixes, ex_ids):
            return
        domain = holder.get("data-domain")
        key = domain if domain else holder
        if key not in groups:
            groups[key] = (_dup_cell_label(holder, domain), "")
        label, acc = groups[key]
        groups[key] = (label, acc + " " + " ".join(txt.split()))

    # 与 _canon_scan_units 同构：text 归宿主元素自身，tail 归父元素
    # （tail 渲染在父元素内容末尾）。data-domain 标注的元素跨父合为一格。
    for el in doc.root.iter():
        _add(el, el.text)
        _add(el.getparent(), el.tail)
    dup_found = False
    for key, (label, text) in groups.items():
        seen: dict[str, int] = {}
        for clause in _CLAUSE_SPLIT_RE.split(text):
            clause = clause.strip()
            if len(clause) < min_len:
                continue
            seen[clause] = seen.get(clause, 0) + 1
        for clause, n in seen.items():
            if n >= 2:
                dup_found = True
                errs.append(
                    f"[dup-gate] {label}: {len(clause)} 字重复子句（出现 {n} 次）: "
                    f"「{clause[:40]}…」——同格重复子句是复制残留/未收敛"
                    f"征兆，请去重或拆格后重审")
    if not dup_found:
        lines.append(f"[dup-gate] 同格重复子句（>={min_len} 字）0 命中")
    return lines, errs


# ═══════════════════════════════════════════════════════════
# TK-sharpautocode-0021③：行内 #sec-N 标签一致性维度
# ═══════════════════════════════════════════════════════════
# 行内 sec 标签与生成器块序编号此前无一致性校验（TK-0021 投递口径
# 某批 12 处不被拦；2026-10-16 全注册语料复测：所在错位 778 处/61
# 文件、悬空 0——17 仓 603 html，排 .git/node_modules/venv/dist/bin/obj，
# 悬空 0 为 P1-1 跨文档左边界修复后口径）。两腿机械判定，ERROR 级，
# 挂 verify_file 默认路径
# （非旗标/非新闸——CLI main / md_to_html 落盘校验 / check-html-doc.sh
#  钩子全继承；未受检≠通过）。
# 左边界（P1-1）：# 紧邻 ASCII 文档名字符（50_93_w2_execution#sec-10 /
# target.html#sec-7）= 跨文档引用，不入腿一（目标 id 在另一篇文档，
# 本 doc.ids 天然不可见——语料实证存量悬空命中 100% 是该形态）；
# 右断言（P2-3）：只排除层级式 #sec-1-2（-+数字续段），旧 [\w-] 因
# Python3 \w 含 CJK 会吞掉「详见#sec-3本节」紧邻汉字形态漏检。
SEC_REF_RE = re.compile(r"(?<![A-Za-z0-9_./-])#sec-(\d+)(?!\-\d)")
SEC_FLAT_ID_RE = re.compile(r"sec-(\d+)\Z")
_HEAD_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def sec_ref_check(doc) -> tuple[list[str], list[str]]:
    """行内 #sec-N 标签两腿校验（0021③）。返回 (结果行, 错误列表)。

    腿一（所指存在性）：text/tail 中 #sec-N 引用必须 ∈ doc.ids；
    腿二（所在一致性）：section/subtitle @title 与 h1-h6 标题文本内的
    #sec-M 必须 == 所在元素实际 sec-N（h3-h6 owner 取紧邻前驱 subtitle
    id——兼容 md_to_html 双 id 结构防误伤）。豁免链复用 _canon_excluded
    内建（ledger-/rev-history-/rev-ledger/canonical-terms/data-deprecated）。
    语义假定（0021 报告标注）：标题标记 = 自编号——标题内合法交叉引用
    他节 #sec-M 会误报所在错位。
    """
    if doc.root is None:
        return ["[sec-ref] 不可解析"], []
    errs: list[str] = []
    # —— 腿一：所指存在性 ——
    seen: set[str] = set()
    for el in doc.root.iter():
        if not isinstance(el.tag, str):
            continue
        # 与 _canon_scan_units 同构：text 归自身，tail 归父元素
        for holder, txt in ((el, el.text), (el.getparent(), el.tail)):
            if not txt or holder is None or _canon_excluded(holder):
                continue
            for m in SEC_REF_RE.finditer(txt):
                if m.group(1) in seen:
                    continue
                seen.add(m.group(1))
                if f"sec-{m.group(1)}" not in doc.ids:
                    errs.append(
                        f"[sec-ref] 悬空引用 #sec-{m.group(1)}"
                        f"（元素 #{holder.get('id') or holder.tag}）："
                        f"所指节 id 不在文档中")
    n_dangling = len(errs)
    # —— 腿二：所在一致性（标题标记 = 自编号语义）——
    def _marker(txt):
        m = SEC_REF_RE.search(txt) if txt else None
        return int(m.group(1)) if m else None

    for el in doc.root.iter():
        if not isinstance(el.tag, str) or _canon_excluded(el):
            continue
        tag = el.tag
        if tag in ("section", "subtitle"):
            marker = _marker(el.get("title"))
            am = SEC_FLAT_ID_RE.match(el.get("id") or "")
            if marker is not None and am and int(am.group(1)) != marker:
                errs.append(
                    f"[sec-ref] 所在不一致：<{tag} id=\"{el.get('id')}\"> "
                    f"@title 标记 #sec-{marker} ≠ 实际编号 "
                    f"sec-{am.group(1)}（生成器块序编号 vs 行内标签错位）")
            continue
        if tag not in _HEAD_TAGS:
            continue
        marker = _marker("".join(el.itertext()))
        if marker is None:
            continue
        owner_id = ""
        if tag in ("h3", "h4", "h5", "h6"):
            # 转换器双 id 结构：h3-h6 的 owner = 紧邻前驱 subtitle id；
            # 撞到前一个标题/section 即截断（不跨块找）
            prev = el.getprevious()
            while prev is not None:
                ptag = prev.tag if isinstance(prev.tag, str) else ""
                if ptag == "subtitle" and prev.get("id"):
                    owner_id = prev.get("id")
                    break
                if ptag in _HEAD_TAGS or ptag == "section":
                    break
                prev = prev.getprevious()
        if not owner_id:
            anc = el.getparent()
            while anc is not None and not (
                    isinstance(anc.tag, str) and anc.tag == "section"):
                anc = anc.getparent()
            if anc is not None:
                owner_id = anc.get("id") or ""
        am = SEC_FLAT_ID_RE.match(owner_id)
        if am and int(am.group(1)) != marker:
            errs.append(
                f"[sec-ref] 所在不一致：<{tag}> 标题标记 #sec-{marker} "
                f"≠ 所在节 {owner_id}（生成器块序编号 vs 行内标签错位）")
    n_misplaced = len(errs) - n_dangling
    return ([f"[sec-ref] 悬空引用 {n_dangling} 处 / "
             f"所在错位 {n_misplaced} 处（ERROR 级）"], errs)


def verify_file(fp: Path, expectations: list | None = None) -> list[str]:
    if not fp.is_file():
        return [f"文件不存在: {fp}"]
    doc = parse_structured(fp)
    errs = [e + FIX_HINT if ("漂移" in e or "缺少" in e or "doc-meta" in e) else e
            for e in check_meta(doc)]
    errs.extend(check_id_grammar(doc))
    # TK-sharpautocode-0021③：sec 一致性维度挂默认路径（未受检≠通过）。
    # P2-4：sec 错先算后置——若先 extend 会顶掉下方 `if not errs` 的
    # expectations 断言维（诊断遮蔽：只剩 sec 错、断言维沉默）。
    sec_errs: list[str] = []
    if doc.root is not None:
        _, sec_errs = sec_ref_check(doc)

    if not errs and expectations:
        for exp in expectations:
            selector = exp.get("selector", "")
            try:
                results = doc.root.xpath(selector)
            except Exception as e:
                errs.append(f"非法选择器 {selector!r}: {e}")
                continue
            # M3 审计修复：默认 require_exists=True（零命中静默跳过断言 = 假绿）；
            # attrs 对全部命中节点断言（只查 results[0] = 其余节点免检）
            require = exp.get("require_exists", True)
            if require and len(results) == 0:
                errs.append(f"元素不存在: {selector}")
                continue
            for attr, expected in exp.get("attrs", {}).items():
                for i, node in enumerate(results):
                    actual = node.get(attr)
                    if actual != expected:
                        loc = selector if len(results) == 1 else f"{selector}[{i}]"
                        errs.append(
                            f"{loc}@{attr}: 预期 {expected!r}, 实际 {actual!r}")
    errs.extend(sec_errs)
    return errs


def main() -> int:
    parser = argparse.ArgumentParser(description="结构化 HTML 文档校验")
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("--files", nargs="+", required=True, action="append")
    parser.add_argument("--expectations", type=str,
                        help="JSON 预期文件: [{selector, attrs, require_exists}]")
    parser.add_argument("--check-refs", action="store_true",
                        help="对给定文件内的 xxx.html#id 引用做断链检查")
    parser.add_argument("--rev-gate", action="store_true",
                        help="评审收敛闸（DOC-025）：P0/P1 未收敛即 exit 1")
    parser.add_argument("--canonical", action="store_true",
                        help="正典键注册表检查（TK-0009）：正典落点集合断言 + "
                             "废弃式零命中；无注册表 → 跳过并提示")
    parser.add_argument("--canonical-strict", action="store_true",
                        help="与 --canonical 连用：注册表缺失升为错误（exit 1）")
    parser.add_argument("--canonical-registry", type=str, default=None,
                        help="显式指定注册表路径（默认 .governance/"
                             "canonical-terms.json，或 doc-governance.json "
                             "html_doc.canonical_terms）")
    parser.add_argument("--dup-min-length", type=int,
                        default=DUP_MIN_LEN_DEFAULT,
                        help="dup 闸最小重复子句长度（默认 15 字）")
    parser.add_argument("--domain-check", action="store_true",
                        help="域级聚合检查（TK-0023，D-2~D-4）：data-domain "
                             "值域校验 + 域内聚合正典断言/同 key 多变体检测；"
                             "隐含 --canonical 的 terms 检查")
    parser.add_argument("--domain-registry", type=str, default=None,
                        help="显式指定域注册表路径（默认 .governance/"
                             "domain-registry.json，或 doc-governance.json "
                             "html_doc.domain_registry）")
    parser.add_argument("--hook", action="store_true", help="钩子模式：只输出错误")
    args = parser.parse_args()

    if args.canonical_strict and not (args.canonical or args.domain_check):
        # P2-6：单独使用是参数错误，argparse 级报错（exit 2）
        parser.error("--canonical-strict 需与 --canonical/--domain-check 连用")

    # TK-0023：--domain-check 隐含 terms 检查（域内聚合正典断言）
    canon_enabled = args.canonical or args.domain_check

    all_ok = True
    domain_reg, domain_err = (None, None)
    if args.domain_check:
        domain_reg, domain_err = load_domain_registry(
            Path(args.project_dir), args.domain_registry)
        if domain_err:
            all_ok = False
            print(f"  ❌ {domain_err}")
        else:
            for e in domain_registry_errors(domain_reg):
                all_ok = False
                print(f"  ❌ {e}")
    domain_names = (set(domain_reg["domains"]) if domain_reg else None)

    canon_reg, canon_err, canon_hint = (None, None, None)
    if canon_enabled:
        canon_reg, canon_err, canon_hint = load_canonical_registry(
            Path(args.project_dir), args.canonical_registry,
            strict=args.canonical_strict)
        # 注册表加载异常只报/提一次（不逐文件重复，P2-3 / P2-4）：
        # 错误（strict 缺注册表 / pattern 缺失）→ ❌ 一次；其余 fail-open
        # 跳过但可见 → ℹ️ 提示一次；--hook 下两者都只留错误、抑制提示
        if canon_err:
            all_ok = False
            print(f"  ❌ {canon_err}")
        elif canon_hint and not args.hook:
            print(f"  ℹ️ {canon_hint}")
        if canon_reg is not None and args.domain_check:
            # TK-0023：同 key 多变体检测（注册表层，一次；对 terms 注册表）
            for e in duplicate_variant_check(canon_reg):
                all_ok = False
                print(f"  ❌ {e}")

    # TK-0020：status-consistency / dup-gate 的豁免面沿用注册表
    # exemption-*（有注册表时），无注册表则仅内建豁免——两条断言
    # 真源在文档内，注册表缺失也执行。
    dup_ex_prefixes: tuple = ()
    dup_ex_ids: tuple = ()
    if canon_reg is not None:
        dup_ex_prefixes = tuple(canon_reg.get("exemption-prefixes") or ())
        dup_ex_ids = tuple(t.lstrip("#") for t in
                           canon_reg.get("exemption-ids") or ())

    expectations = None
    if args.expectations and Path(args.expectations).is_file():
        expectations = json.loads(
            Path(args.expectations).read_text(encoding="utf-8"))

    parsed_files: list[Path] = []
    # 多次 --files（钩子 NUL 收集形态）+ 单次多参（人工形态）兼容：摊平
    files_flat = [f for group in args.files for f in group]
    for raw in files_flat:
        fp = Path(raw)
        if not fp.is_absolute():
            fp = Path(args.project_dir) / fp
        parsed_files.append(fp)
        errs = verify_file(fp, expectations)
        if args.rev_gate:
            d = parse_structured(fp)
            gate_errs = rev_gate(d) if d.root is not None else [
                "[rev-gate] 不可解析，无法评审收敛判定"]
            if gate_errs:
                for e in gate_errs:
                    errs.append(f"[rev-gate] {e}")
        if args.canonical:
            d = parse_structured(fp)
            if d.root is not None:
                sc_lines, sc_errs = status_consistency_check(d)
                dup_lines, dup_errs = dup_clause_check(
                    d, min_len=args.dup_min_length,
                    ex_prefixes=dup_ex_prefixes, ex_ids=dup_ex_ids)
            else:
                sc_lines, sc_errs = [], ["[status-consistency] 不可解析"]
                dup_lines, dup_errs = [], ["[dup-gate] 不可解析"]
            if not args.hook:
                for ln in (*sc_lines, *dup_lines):
                    print(f"  {fp.name}: {ln}")
            errs.extend(sc_errs)
            errs.extend(dup_errs)
        if canon_enabled and canon_reg is not None:
            d = parse_structured(fp)
            canon_lines, canon_errs = (canonical_check(d, canon_reg,
                                                       domains=domain_names)
                                       if d.root is not None
                                       else ([], ["[canonical] 不可解析"]))
            # P2-1：--hook 模式逐键 ✅ 行抑制（只输出错误），与缺失注册表
            # ℹ️ 提示的抑制行为对齐
            for ln in canon_lines:
                if not args.hook:
                    print(f"  {fp.name}: {ln}")
            errs.extend(canon_errs)
        # 审核第 1 轮 P1：域注册表缺失时 domain_reg=None——守卫必须带
        # `domain_reg is not None`，否则 domain_value_check(d, None) 抛裸
        # TypeError traceback（违背缺失即清晰 fail-loud 报错契约；错误已在
        # 注册表加载点报过一次，这里不再重复）
        if args.domain_check and domain_reg is not None:
            d = parse_structured(fp)
            if d.root is not None:
                dom_lines, dom_errs = domain_value_check(d, domain_reg)
            else:
                dom_lines, dom_errs = [], ["[domain] 不可解析"]
            if not args.hook:
                for ln in dom_lines:
                    print(f"  {fp.name}: {ln}")
            errs.extend(dom_errs)
        if errs:
            all_ok = False
            for e in errs:
                print(f"  ❌ {fp.name}: {e}")
        elif not args.hook:
            print(f"  ✅ {fp.name}: 通过")

    if args.check_refs:
        ref_errs = check_fragments(parsed_files, Path(args.project_dir).resolve())
        if ref_errs:
            all_ok = False
            for e in ref_errs:
                print(f"  ❌ [fragment] {e}")
        elif not args.hook:
            print("  ✅ fragment 引用: 全部可达")

    if args.hook:
        return 0 if all_ok else 1
    print(f"\n{'✅ 全部通过' if all_ok else '❌ 存在错误'}")
    if all_ok and args.rev_gate:
        print("✅ 评审收敛：P0/P1 全部 resolved")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())

