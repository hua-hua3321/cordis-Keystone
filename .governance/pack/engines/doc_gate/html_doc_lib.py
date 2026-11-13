#!/usr/bin/env python3
"""
html_doc_lib.py — 结构化 HTML 文档（structured-html-v1）共享库。

格式真源：docs/drafts/proposal-html-doc-mode.md（DOC-021）。
格式先例：cognitive-tree-csharp 规则 13（v1–v5 实战验证）。

核心概念：
  - 结构化 HTML 文档 = <head> meta + <body> 首元素 <doc-meta> + 语义元素（带稳定 id）
  - 稳定 id 是唯一寻址单元；编辑必须 XPath 定位且命中数 == 1（fail-loud）
  - 本库是 doc_verify_html / doc_edit / md_to_html / doc_render 的公共底座
   - 解析层 = 严格 XMLParser（well-formed 强制，v1.1）；语法修复走 xml_lint.py --fix

纯 Python，仅依赖 lxml。跨项目通用，零项目硬编码。
"""

from __future__ import annotations

import difflib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    print("❌ 需要 lxml: pip3 install --break-system-packages lxml", file=sys.stderr)
    raise

FORMAT_ID = "structured-html-v1"

# <head> 必备 meta（title 允许只在 doc-meta 上，attr('title') 校验兜底）
REQUIRED_HEAD_META = ("doc-id", "format", "status")
# <head> 可选 meta（出现即与 doc-meta 属性双写校验）
OPTIONAL_HEAD_META = ("version", "date", "supersedes", "superseded_by",
                      "type", "derived-readonly")

# doc-meta 元素自身必备属性
REQUIRED_DOC_META_ATTRS = ("doc-id", "status", "title")

# ── ID grammar（调研缺口 1：前缀=语义类型+短名，XML-Name 可移植）──
# 两种合法形态：
#   1. 语义词链：decision-xxx / fact-xxx / sec-0 / sec-1-2 / sig-xxx / note-xxx
#      （全小写词，连字符分隔，可含数字段）
#   2. 短编码：OD-1 / F-01 / D12-2 / AC-E-GATE / NOTE-MERGE-ORDER / W2a / S1
#      （大写字母开头，段内字母数字混合，连字符分段——ct-csharp 实战家族全兼容）
# 禁止：裸数字、中文、空格、以数字/连字符开头、其他任意符号。
# DOC-024 G2（第 2 轮审核）：两族合并为单条——字母开头、段内字母数字、连字符分段、
# 不限大小写。cognitive-tree 六轮评审沉淀的 decision-D13-5-1 / budget-B13-effort
# 等真实形态全部合法（严格单调放宽，无既有合法形态被放逐）；机械保障核心仍是
# 唯一性（parse_structured 收集时查重）。禁令不变：裸数字/中文/空格/特殊符号。
ID_SEMANTIC_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*$")
ID_SHORTCODE_RE = ID_SEMANTIC_RE  # 合并后两者同形（保留名以兼容既有引用）

# 语义元素白名单（结构化文档中承载内容的元素；未知标签按普通 HTML 放行）
SEMANTIC_TAGS = {"doc-meta", "decision", "fact", "correction", "rationale",
                 "subtitle", "upstream-ref", "note"}


def valid_doc_id(value: str) -> bool:
    return bool(ID_SEMANTIC_RE.match(value) or ID_SHORTCODE_RE.match(value))


def id_grammar_errors(eid: str) -> list[str]:
    """返回该 id 违反 grammar 的问题列表（空列表 = 合法）。"""
    errs = []
    if not eid or not isinstance(eid, str):
        return ["id 为空"]
    if not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", eid):
        errs.append(f"id '{eid}' 含非法字符（须 XML-Name 可移植：字母开头，仅字母/数字/-/_）")
    if not (ID_SEMANTIC_RE.match(eid) or ID_SHORTCODE_RE.match(eid)):
        errs.append(
            f"id '{eid}' 不符合命名 grammar（字母开头、连字符分段、"
            f"段内字母数字，如 sec-0 / decision-xxx / D12-2）")
    return errs


# ═══════════════════════════════════════════════════════════
# 解析与元数据
# ═══════════════════════════════════════════════════════════


@dataclass
class StructuredDoc:
    """一个 structured-html-v1 文档的解析结果。"""
    path: Path
    tree: object = None
    root: object = None
    head_meta: dict = field(default_factory=dict)   # name -> content
    doc_meta: object = None                          # <doc-meta> 元素或 None
    ids: dict = field(default_factory=dict)          # id -> (tag, element)
    errors: list = field(default_factory=list)

    def attr(self, key: str, default: str = "") -> str:
        """读元数据：doc-meta 属性优先，回退 head meta。"""
        if self.doc_meta is not None and self.doc_meta.get(key):
            return self.doc_meta.get(key)
        return self.head_meta.get(key, default)


def parse_structured(path: Path) -> StructuredDoc:
    """解析结构化 HTML 文档；语法/结构问题记入 errors，尽量不抛异常。"""
    doc = StructuredDoc(path=Path(path))
    try:
        doc.tree = etree.parse(str(path), etree.XMLParser())
    except etree.XMLSyntaxError as e:
        doc.errors.append(
            f"不可解析（严格 XML，well-formed 强制）: {e}；"
            f"修复：python3 <doc-governance>/xml_lint.py --files <该文件> --fix")
        return doc
    doc.root = doc.tree.getroot()
    if doc.root is None:
        doc.errors.append("空文档")
        return doc

    # 物理重复同名 meta 检测（DOC-023 复审 P2-A：head_meta 字典后值覆盖对
    # 物理重复失明——set-meta 修复不彻底也会静默通过，必须显式 fail-loud）
    seen_names = set()
    for m in doc.root.iterfind(".//head/meta"):
        name = m.get("name")
        if name:
            if name in seen_names:
                doc.errors.append(
                    f'重复 <head><meta name="{name}">（物理重复；修复：'
                    f'doc_edit.py --no-verify set-meta {name} <VALUE>）')
            seen_names.add(name)
        content = m.get("content")
        if name and content is not None:
            doc.head_meta[name] = content

    # doc-meta 元素（body 首个）
    for el in doc.root.iter(SEMANTIC_TAGS & {"doc-meta"}):
        doc.doc_meta = el
        break

    # 收集全部 id
    for el in doc.root.xpath("//*[@id]"):
        eid = el.get("id")
        if eid in doc.ids:
            first_tag = doc.ids[eid][0]
            doc.errors.append(f"重复 ID: {eid}（首个 <{first_tag}>，冲突 <{el.tag}>）")
        else:
            doc.ids[eid] = (el.tag, el)
    return doc


def check_meta(doc: StructuredDoc) -> list[str]:
    """head meta 与 doc-meta 的必备字段/双写一致性检查。"""
    errs = list(doc.errors)
    if doc.doc_meta is None:
        errs.append("缺少 <doc-meta> 元素（body 首元素，structured-html-v1 必备）")
    for key in REQUIRED_HEAD_META:
        if not doc.head_meta.get(key):
            errs.append(f"缺少 <head><meta name=\"{key}\">")
    if doc.doc_meta is not None:
        for key in REQUIRED_DOC_META_ATTRS:
            if not doc.doc_meta.get(key):
                errs.append(f"<doc-meta> 缺少必备属性 '{key}'")
        # 双写一致性（两边都有的 key 必须相等）
        for key in set(doc.head_meta) & {k for k in doc.doc_meta.keys()}:
            if key in ("content", "name", "id"):
                continue
            if doc.head_meta.get(key) != doc.doc_meta.get(key):
                errs.append(
                    f"元数据漂移: head meta[{key}]={doc.head_meta.get(key)!r} "
                    f"vs doc-meta[{key}]={doc.doc_meta.get(key)!r}")
    fmt = doc.attr("format")
    if fmt and fmt != FORMAT_ID:
        errs.append(f"format='{fmt}' 不受支持（仅 '{FORMAT_ID}'）")
    return errs


def check_id_grammar(doc: StructuredDoc) -> list[str]:
    """全部 id 过 grammar；doc-meta 的 id 固定为 'doc' 豁免。"""
    errs = []
    for eid, (tag, _el) in doc.ids.items():
        if eid == "doc":
            continue
        errs.extend(id_grammar_errors(eid))
    return errs


# ═══════════════════════════════════════════════════════════
# 跨文档 fragment 引用契约（调研缺口 2）
# ═══════════════════════════════════════════════════════════

FRAGMENT_REF_RE = re.compile(
    r"""[\w./\-\\]+\.html#([A-Za-z][A-Za-z0-9_-]*)""")


def collect_ids(path: Path) -> Optional[set]:
    """读一个 html 文档的 id 集合；非结构化/不可解析返回 None。"""
    try:
        doc = parse_structured(path)
    except Exception:
        return None
    if doc.root is None:
        return None
    return set(doc.ids)


def check_fragments(files: list[Path], base_dir: Path) -> list[str]:
    """扫描 files（md/html/py 等）里的 xxx.html#id 引用，校验目标存在。"""
    errs = []
    cache: dict[Path, Optional[set]] = {}
    for f in files:
        try:
            text = Path(f).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        import urllib.parse
        for m in FRAGMENT_REF_RE.finditer(text):
            frag = m.group(1)
            # 还原目标路径（剥掉 #fragment 后按 引用方相对/项目根 依次尝试）
            ref_path = m.group(0).split("#")[0]
            target: Optional[Path] = None
            for cand in (Path(ref_path), base_dir / ref_path,
                         Path(f).parent / ref_path):
                if cand.is_file():
                    target = cand
                    break
            if target is None:
                errs.append(f"{Path(f).name}: 引用目标不存在: {ref_path}")
                continue
            if target not in cache:
                cache[target] = collect_ids(target)
            ids = cache[target]
            if ids is None:
                errs.append(f"{Path(f).name}: 引用目标不是可解析的结构化文档: {ref_path}")
            elif frag not in ids and urllib.parse.unquote(frag) not in ids:
                errs.append(f"{Path(f).name}: fragment 断链: {ref_path}（目标无 id '{frag}'）")
    return errs


# ═══════════════════════════════════════════════════════════
# fail-loud 编辑原语（doc_edit.py 的底座）
# ═══════════════════════════════════════════════════════════


def select_unique(root, selector: str):
    """选择器解析：#id 或 XPath。命中数 != 1 抛 ValueError（fail-loud，禁静默）。"""
    if selector.startswith("#"):
        targets = root.xpath(f'//*[@id="{selector[1:]}"]')
    else:
        targets = root.xpath(selector)
    if len(targets) == 0:
        raise ValueError(f"选择器零命中: {selector}")
    if len(targets) > 1:
        listing = "\n".join(f"  - <{t.tag} id={t.get('id')!r}>" for t in targets[:10])
        raise ValueError(f"选择器命中 {len(targets)} 个节点（要求恰好 1 个）:\n{listing}")
    return targets[0]


# ── 写回实体形态协调（TK-sharpautocode-0019）────────────────────────
# lxml 序列化把解析期解码的实体（&quot;/&apos;/&#39;/&nbsp;/&#160; 等）
# 以裸字符写回 ⇒ 未编辑行被改写，git diff 噪声淹没真实改动。协调层按
# 「解码归一化键」做新旧行比对：匹配块 emit 原文件字节（实体/属性引号/
# 行尾风格全保留），仅新增/真实变更行取序列化新形态。
_ENTITY_DECODE_RE = re.compile(r"&(quot|apos|lt|gt|amp|nbsp|#x[0-9a-fA-F]+|#\d+);")
_ENTITY_MAP = {"quot": '"', "apos": "'", "lt": "<", "gt": ">",
               "amp": "&", "nbsp": "\xa0"}
_ATTR_QUOTE_RE = re.compile(r"""([\w:-]+)\s*=\s*("([^"]*)"|'([^']*)')""")


def _decode_entities(s: str) -> str:
    """常见命名/数字实体解码（仅用于匹配键，不用于输出）。"""
    def _sub(m):
        name = m.group(1)
        if name in _ENTITY_MAP:
            return _ENTITY_MAP[name]
        try:
            return chr(int(name[2:], 16) if name[1] in "xX" else int(name[1:]))
        except ValueError:
            return m.group(0)
    return _ENTITY_DECODE_RE.sub(_sub, s)


def _norm_line_key(line: str) -> str:
    """行级归一化匹配键：实体解码 + 属性引号 canonical。仅用于比对。"""
    return _ATTR_QUOTE_RE.sub(
        lambda m: f"{m.group(1)}="
                  f"{m.group(3) if m.group(3) is not None else m.group(4)}",
        _decode_entities(line))


def reconcile_entity_forms(old_text: str, new_text: str) -> str:
    """旧文件文本 vs 序列化新文本 → 协调后写回文本。

    未变更行（实体/引号/行尾归一化后相等）保留旧字节；新增与真实变更行
    取新文本。任何异常保守回退 new_text——协调是降噪优化，不得阻断写回、
    更不得吞掉真实编辑。

    前提（I-114）：假定文本**不含** `splitlines` 扩展分行符
    （\\v \\f \\x1c-\\x1e \\x85 \\u2028 \\u2029）。HTML 文本节点结构不按这些
    字符分行；old/new 同函数同集对称切分下 equal 块 join 必还原原文本，
    触发错位需「双条件巧合」——记录防患，不为此改切分集。
    """
    if not old_text or old_text == new_text:
        return old_text or new_text
    try:
        # 对称切分（见 docstring 前提）
        old_lines = old_text.splitlines(keepends=True)
        new_lines = new_text.splitlines(keepends=True)
        old_keys = [_norm_line_key(ln.rstrip("\r\n")) for ln in old_lines]
        new_keys = [_norm_line_key(ln.rstrip("\r\n")) for ln in new_lines]
        sm = difflib.SequenceMatcher(None, old_keys, new_keys, autojunk=False)
        out: list[str] = []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            out.extend(old_lines[i1:i2] if tag == "equal" else new_lines[j1:j2])
        return "".join(out)
    except Exception:
        return new_text


# ── 中央台账源逐行序列化（P1-5 / DOC-091 批 3）────────────────────────
# 唯一启用面 = **解析后的绝对路径** == 中央库 `governance/issues.source.html`
# （非 basename、非前缀）：项目侧同名文件/任何其它 structured-html 文档保持
# 单行原有形态。写腿（doc_edit / backlog_to_issues / edit_plan）全部经 write_doc，
# 故换行只需在此单点实现；调用方零开关（防"某条腿忘开"的分叉）。
CENTRAL_ROOT = Path(__file__).resolve().parent.parent.parent
CENTRAL_ISSUES_SOURCE = CENTRAL_ROOT / "governance" / "issues.source.html"

# `<tr>` 起点前插行界：每个条目独占一行。字面 `<tr` 只可能是标签（文本槽位
# 已 XML 转义），故不会误切正文（现台账 md-line 中的 `<tr` 均为 `&lt;tr`）。
_TR_ROW_BOUNDARY = re.compile(r"(?=<tr[ >])")


def _is_line_per_row(path: Path) -> bool:
    """写回目标是否按 `<tr>` 逐行序列化。

    两个**并列**分支（TK-sharpautocode-0036 / DOC-105）：
    1. 中央常量分支：目标 == `CENTRAL_ISSUES_SOURCE`（绝对路径；测试可 patch 注入）——
       **无条件成立**，不依赖配置文件存在；
    2. 配置分支：`<repo>/config/ledger.json` 的 `line_per_row` 为真 **且** 目标路径
       == 该配置的 `source`。只作用这一条路径，不影响同仓其它 structured-html。
    配置不可用（坏 JSON / 越界 / 部署态缺 `engines.lib`）⇒ 配置分支恒假并告警，
    **绝不 raise**：否则一处坏配置会让全仓 `doc_edit` 写盘失败。
    """
    try:
        target = Path(path).resolve()
    except OSError:
        return False
    try:
        if target == CENTRAL_ISSUES_SOURCE.resolve():
            return True
    except OSError:
        pass
    try:
        _root = str(Path(__file__).resolve().parents[2])
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from engines.lib import ledger_config
        cfg = ledger_config.try_resolve_for_path(target)
        if cfg is None or not cfg.line_per_row:
            return False
        return target == cfg.source.resolve()
    except Exception:  # 部署态缺 engines.lib / 任何异常：保持旧行为
        return False


def _serialize_line_per_row(text: str) -> str:
    """序列化文本 → 每条 `<tr>` 独占一行（其余字节不动）。"""
    return _TR_ROW_BOUNDARY.sub("\n", text)


def serialize_line_per_row(text: str) -> str:
    """公开入口：bootstrap 写源时也须逐行（`write_source` 不经 `write_doc`）。

    TK-sharpautocode-0036：迁移若只在 `write_doc` 单点逐行，bootstrap 产物仍是
    单行源，首个 `write_doc` 会因「旧单行 vs 新多行无 equal 段」产出全文件替换 diff。
    """
    return _serialize_line_per_row(text)


def _normalize_row_whitespace(tree) -> None:
    """清掉上一次逐行序列化留下的**纯空白行界**（写回幂等的前提）。

    换行插在 `<tr>` 前，解析后落在 `<table>.text`（首行前）、`<tr>.tail`
    与 `<blank/>.tail`（行间）——不归一会每次写回多叠空行（行数漂移），
    故写前把它们归一成 None；非行界位置的 whitespace 文本/尾串不动。
    """
    for el in tree.iter():
        tag = el.tag if isinstance(el.tag, str) else ""
        tag = tag.rsplit("}", 1)[-1]
        if tag == "table" and el.text and not el.text.strip():
            el.text = None
        parent = el.getparent()
        if parent is None or not isinstance(parent.tag, str):
            continue
        if parent.tag.rsplit("}", 1)[-1] == "table":
            if el.tail and not el.tail.strip():
                el.tail = None


def write_doc(tree, path: Path) -> None:
    """序列化写回（UTF-8，保留 doctype）。原子替换（M5 审计修复：
    写一半崩溃/磁盘满不会损坏唯一真源——临时文件 + os.replace）。

    TK-sharpautocode-0019：写回前做**实体形态协调**——编辑区外未变更行
    保留原文件字节（`&quot;`/`&apos;`/属性引号/行尾风格不归一化），仅
    新增与真实变更行取序列化新形态。旧文件不存在/读失败 = 纯 payload。

    P1-5（DOC-091 批 3）：中央台账结构源（绝对路径判定，见
    `_is_line_per_row`）按 `<tr>` 逐行序列化——单条编辑只产生一行 diff。
    """
    import os
    line_per_row = _is_line_per_row(Path(path))
    if line_per_row:
        _normalize_row_whitespace(tree)
    payload = etree.tostring(tree, encoding="utf-8", xml_declaration=False,
                             doctype="<!DOCTYPE html>")
    if not payload.endswith(b"\n"):
        payload += b"\n"
    if line_per_row:
        payload = _serialize_line_per_row(
            payload.decode("utf-8")).encode("utf-8")
    path = Path(path)
    try:
        old_text = path.read_text(encoding="utf-8") if path.exists() else ""
    except (OSError, UnicodeDecodeError):
        old_text = ""
    if old_text:
        try:
            payload = reconcile_entity_forms(
                old_text, payload.decode("utf-8")).encode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError) as _exc:
            print(f"⚠️ 实体协调失败（按纯 payload 写回）: {_exc}",
                  file=sys.stderr)  # 编码意外 = 保守纯 payload
    tmp = path.with_suffix(path.suffix + ".writetmp")
    tmp.write_bytes(payload)
    os.replace(tmp, path)
