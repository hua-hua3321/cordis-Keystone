#!/usr/bin/env python3
"""
doc_render.py — structured-html-v1 → Markdown 只读导出（检索镜像 + 人类 review）。

用途（DOC-021 §2.7 / §四.4）：
  1. qmd 检索镜像：qmd 实测只索引 Markdown（pattern 被强制 **/*.md），
     HTML 文档必须导出 .md 镜像才能进第二大脑；镜像派生只读，
     head meta 标 derived-readonly: true。
  2. 人类 review：git diff 里看 md 比看 html 标签轻松。

解析 = 严格 XML（well-formed 强制）；语法错误修复入口：xml_lint.py --fix。

用法：
  python3 doc_render.py --file a.html                 # 输出到 a.render.md
  python3 doc_render.py --file a.html --stdout        # 打印不落盘
  python3 doc_render.py --file a.html --output p.md   # 显式落盘路径

TK-0015（双模式产物一致性，2026-10-05）：
  - 状态行走 **stderr**，stdout 恒纯净：--file 模式的 stdout 不再携带
    状态行——此前 `--file X > X.render.md`（shell 先截断目标 → 工具写镜像
    → 状态行 print 追加进 stdout 重定向目标）产物 = 首行状态行 + frontmatter
    起始缺失/截断于多字节字符内部（孤立 UTF-8 续字节，如 0x87）= 损坏镜像，
    validate-frontmatter / qmd 摄取 / check-html-doc 镜像闸全部静默失败。
  - 重定向自覆盖防线：检测 stdout 被重定向到**与自写镜像同一文件**
    （(st_dev, st_ino) 比对，路径别名/软链也拦得住）→ 拒绝 exit 2；
    此时镜像本体已完好写盘（写盘先于检测），拒绝的只是对 stdout 的污染。
  - --output 显式落盘路径（与默认 with_suffix(".render.md") 二选一）。
  - 两模式产物字节一致不变式：--stdout 输出 == --file 落盘文件
    （cmp 逐字节相等，含多字节内容），测试锁定。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# P0-3：脚本/包两模式都可解析 engines.*（hook 直跑该文件）
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from engines.doc_gate.html_doc_lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    parse_structured,
)


def text_of(el) -> str:
    return "".join(el.itertext())


def inline_to_md(el) -> str:
    """行内级渲染（S5 审计修复：保留链接 URL 与行内代码界限）。"""
    parts = []
    if el.text:
        parts.append(el.text)
    for c in el:
        if not isinstance(c.tag, str):
            parts.append(c.tail or "")
            continue
        tag = c.tag
        inner = inline_to_md(c)
        if tag == "a" and c.get("href"):
            parts.append(f"[{inner.strip() or c.get('href')}]({c.get('href')})")
        elif tag == "code":
            parts.append(f"`{inner}`")
        else:
            parts.append(inner)
        if c.tail:
            parts.append(c.tail)
    return "".join(parts)


def text_excluding(el, skip_tag: str = "details") -> str:
    """元素文本，但跳过 skip_tag 子树（DOC-025：details 由独立块渲染，
    不得被语义元素的整段 itertext 扁平化吞掉）。尾部 tail 保留。"""
    parts = []
    if el.text:
        parts.append(el.text)
    for c in el:
        if not isinstance(c.tag, str):
            parts.append(c.tail or "")
            continue
        if c.tag == skip_tag:
            if c.tail:
                parts.append(c.tail)
            continue
        parts.append("".join(c.itertext()))
        if c.tail:
            parts.append(c.tail)
    return "".join(parts)


def el_to_md(el) -> str:
    tag = el.tag if isinstance(el.tag, str) else ""
    if tag == "details":
        # DOC-025 评审循环：折叠历史块 → 引用行 + 引用体（镜像不丢演进史）
        children = [c for c in el if isinstance(c.tag, str)]
        head = ""
        if children and children[0].tag == "summary":
            head = " ".join(text_of(children[0]).split())
            children = children[1:]
        if not head:
            head = el.get("id") or "rev"
        lines = [f"> **[{head}]**"]
        body = "\n\n".join(x for x in (el_to_md(c) for c in children)
                           if x.strip())
        if body:
            lines.append("\n".join("> " + ln for ln in body.splitlines()))
        return "\n".join(lines)
    if tag == "summary":
        # 裸 summary（不在 details 语境）按普通文本行导出
        return " ".join(text_of(el).split())
    if tag == "p" or tag == "rationale":
        return inline_to_md(el).strip()
    if tag in ("pre",):
        lang = el.get("lang") or el.get("class") or ""
        code = text_of(el)
        return f"```{lang}\n{code.rstrip()}\n```"
    if tag in ("ul", "ol"):
        lines = []
        for i, li in enumerate(el.iterchildren("li"), 1):
            marker = f"{i}." if tag == "ol" else "-"
            lines.append(f"{marker} {(text_of(li)).strip()}")
        return "\n".join(lines)
    if tag == "table":
        rows = list(el.iter("tr"))
        out = []
        for i, tr in enumerate(rows):
            cells = [" ".join(text_of(c).split())
                     for c in tr.iterchildren(["th", "td"])]
            out.append("| " + " | ".join(cells) + " |")
            if i == 0:
                out.append("|" + "---|" * len(cells))
        return "\n".join(out)
    if tag == "blockquote":
        # TK-sharpautocode-0021②：text-only blockquote（原生 HTML 走 block_html
        # 落进来的形态）无子元素时旧 join 恒空 → 整段从 .render.md 消失
        kids = [c for c in el if isinstance(c.tag, str)]
        inner = ("\n".join(el_to_md(c) for c in kids)
                 if kids else (el.text or "").rstrip())
        if not inner.strip():
            return ""
        return "\n".join("> " + ln for ln in inner.splitlines())
    if tag == "block":
        # S5 审计修复：块内直接 text（如降级的代码块）+ 子元素 + tail 全保留
        parts = []
        if el.text and el.text.strip():
            parts.append(el.text.strip())
        for c in el:
            if isinstance(c.tag, str):
                parts.append(el_to_md(c))
        out_md = "\n\n".join(x for x in parts if x.strip())
        if not out_md.strip() and "".join(el.itertext()).strip():
            # 子渲染全空但块内仍有文本（如混排 blockquote+空子元素）→ 按文本兜底
            return " ".join("".join(el.itertext()).split())
        return out_md
    if tag == "subtitle":
        # title 与其后 <h3> 会重复——优先吃掉后继 h 标签（由 section 循环配合跳过）
        return f"### {el.get('title', '')}"
    # 语义元素（decision/fact/correction/note/upstream-ref）：id 带上，内容摘出；
    # 内嵌 details 历史块由独立块渲染（DOC-025，镜像不丢演进史）
    if tag in ("decision", "fact", "correction", "note", "upstream-ref"):
        attrs = " ".join(f"`{k}={v}`" for k, v in el.attrib.items()
                         if k not in ("id",) and v)
        eid = el.get("id", "")
        text = " ".join(text_excluding(el).split())
        head = f"**[{eid}]**" if eid else ""
        attr_s = f"（{attrs}）" if attrs else ""
        out = f"{head}{attr_s} {text}".strip()
        dets = [el_to_md(c) for c in el
                if isinstance(c.tag, str) and c.tag == "details"]
        if dets:
            out += "\n\n" + "\n\n".join(dets)
        return out
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(tag[1])
        return f"{'#' * level} {text_of(el).strip()}"
    if tag == "section":
        title = el.get("title", "")
        eid = el.get("id", "")
        children = [c for c in el if isinstance(c.tag, str)]
        # 去重：跳过与 title 同文的首个 h1/h2/h3（转换器同时写 title 属性和 h 标签）
        if (title and children and children[0].tag in ("h1", "h2", "h3")
                and text_of(children[0]).strip() == title.strip()):
            children = children[1:]
        # 去重：subtitle 的 title 与紧随其后的 h3 同文时跳过 h3
        parts = []
        if title:
            parts.append(f"## {title} `#{eid}`" if eid else f"## {title}")
        pending_subtitle = None
        for c in children:
            if c.tag == "subtitle":
                pending_subtitle = c.get("title", "")
                parts.append(el_to_md(c))
                continue
            if (pending_subtitle is not None and c.tag in ("h3", "h4")
                    and text_of(c).strip() == (pending_subtitle or "").strip()):
                pending_subtitle = None
                continue
            pending_subtitle = None
            parts.append(el_to_md(c))
        return "\n\n".join(x for x in parts if x.strip())
    text = text_of(el)
    return text


def _strip_yaml_scalar(raw: str) -> str:
    """剥 YAML 单层包裹引号（`"90-17"` / `'90-17'` → `90-17`）。

    TK-hypit-0004②：真源 frontmatter 的 `id: "90-17"` 若整段含引号被原样返回，
    下游 `safe_id` 会二次加引号写成 `id: "\\"90-17\\""`，连锁触发 INDEX-MISSING。
    """
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        inner = raw[1:-1]
        if raw[0] == '"':
            inner = inner.replace('\\"', '"')
        else:
            inner = inner.replace("\\'", "'")
        return inner
    return raw


def resolve_mirror_id(doc, html_path: Path) -> tuple[str, str]:
    """解析镜像 frontmatter 的 id 值（DOC-024 复审后 owner 指令：兼容中央 ID
    规范、不定死单一形态）。

    优先级（继承而不发明——id 的合规性由真源链上游入库时已校验，镜像不重复裁决）：
      1. 真源 md 的 frontmatter id：html `<doc-meta supersedes>` 指回的原 md
         （同目录或 90_归档/）——其 id 在该 md 入库时已过对应模式的校验；
      2. html 自身的 doc-id（head/doc-meta 双写值）；
      3. 兜底：文件名词干。1/2 均不可得时 stderr 告警（不致命——镜像是
         derived-readonly 派生物，且各项目/中央对 id 格式的校验口径不同，
         镜像侧不做硬裁决，交由消费方按自身规范判定）。
    返回 (id 值, 来源标记)。
    """
    import re as _re
    # ① 真源 md：supersedes 指向的文件名，在同级与 90_归档/ 找
    supersedes = ""
    if doc.doc_meta is not None:
        supersedes = doc.doc_meta.get("supersedes", "")
    candidates = []
    if supersedes:
        arch = html_path.parent.parent / "90_归档"
        candidates = [html_path.parent / supersedes, arch / supersedes,
                      arch / f"{html_path.parent.name}_{supersedes}"]
    for cand in candidates:
        if cand.is_file():
            try:
                text = cand.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue  # P1-1 审计修复：读失败跳过候选，不让镜像导出崩溃
            m = _re.match(r"\A---\s*\n(.*?)\n---", text, _re.DOTALL)
            if m:
                for line in m.group(1).splitlines():
                    if line.startswith("id:"):
                        # TK-hypit-0004②：剥 YAML 包裹引号，防下游 safe_id 二次加引号
                        return (_strip_yaml_scalar(line.partition(":")[2]),
                                f"真源 md {cand.name}")
    # ② html 自身 doc-id
    v = doc.attr("doc-id")
    if v:
        return v, "html doc-meta"
    # ③ 兜底：文件名词干
    return html_path.stem, "文件名词干（未找到真源 id，已告警）"


def render(path: Path) -> str:
    doc = parse_structured(path)
    mirror_id, id_source = resolve_mirror_id(doc, Path(path))
    if id_source.startswith("文件名词干"):
        import sys as _sys
        print(f"  ⚠️ doc_render: {Path(path).name} 镜像 id 回退文件名词干"
              f"（真源 id 未找到），请确认项目 ID 口径", file=_sys.stderr)
    lines: list[str] = ["---"]
    # P0-1 复审修复：id 行必须写 resolve_mirror_id 的继承值（此前写 html 自身
    # doc-id，继承链形同虚设且注释与实际不一致）。其余键照常取双写值。
    # P2-3：值含 YAML 特殊字符（: # 引号/首尾空格）时加引号防护
    safe_id = mirror_id
    if any(ch in safe_id for ch in (":", "#", '"', "'")) or safe_id != safe_id.strip():
        safe_id = '"' + safe_id.replace('"', '\\"') + '"'
    lines.append(f"id: {safe_id}")
    # TK-hypit-0004②：version/supersedes 须随镜像导出——旧镜像有这两键，
    # 新渲染器丢键后归档原件 superseded_by 指向镜像会触发 SUPERSEDES-NOT-BIDIRECTIONAL。
    # P1-3：branch① 命中真源时，supersedes 导出真源 frontmatter id（=归档件
    # doc_id，check_supersedes 的 acceptable 集合成员），而非 html 原始属性值——
    # 命名式候选 `arch/{父目录名}_{suffix}` 下属性值 ≠ path.name，互锁仍会触发。
    true_source_id = mirror_id if id_source.startswith("真源 md") else None
    for attr_key, fm_key in (("title", "title"), ("status", "status"),
                             ("date", "date"), ("version", "version"),
                             ("supersedes", "supersedes")):
        v = doc.attr(attr_key)
        if not v:
            continue
        if fm_key == "supersedes" and true_source_id is not None:
            lines.append(f"supersedes: {true_source_id}")
        else:
            lines.append(f"{fm_key}: {v}")
    lines += ["derived-readonly: true",
              "derived_from: " + path.name,
              f"# id 来源: {id_source}",
              "---", ""]
    if doc.root is None:
        raise SystemExit(
            f"❌ {Path(path).name} 不可解析（严格 XML）；"
            f"修复：xml_lint.py --files <该文件> --fix")
    body = doc.root.find("body")
    for child in body:
        if not isinstance(child.tag, str):
            continue
        md = el_to_md(child)
        if md.strip():
            lines += [md]
    return "\n".join(lines) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description="structured-html → md 只读导出")
    p.add_argument("--file", required=True)
    p.add_argument("--stdout", action="store_true")
    p.add_argument("--output", metavar="路径", default=None,
                   help="显式镜像落盘路径（默认与源同目录 .render.md 后缀）")
    args = p.parse_args()
    src = Path(args.file)
    md = render(src)
    if args.stdout:
        if args.output:
            print("❌ --stdout 与 --output 互斥：stdout 模式不落盘",
                  file=sys.stderr)
            return 2
        # 严重-1 审计修复：print 会补 \n，与落盘文件差一字节 → 钩子 cmp 永远误报。
        # 必须与 write_text 完全同字节。
        sys.stdout.write(md)
        return 0
    out = Path(args.output) if args.output else src.with_suffix(".render.md")
    out.write_text(md, encoding="utf-8")
    # TK-0015 重定向自覆盖防线：stdout 被重定向为普通文件且目标就是刚写的
    # 镜像（inode 比对，路径别名/软链同拦）→ 此刻再往 stdout 打状态行会把
    # 镜像污染成损坏 frontmatter。拒绝 exit 2；镜像本体已完好（写盘先于检测）。
    # TK-central-governance-0009④（确认保持现状）：isatty 短路是**防御边界**
    # 而非行为分支——非 tty 场景（管道/重定向/CI）一律走重定向自覆盖检测，
    # tty 交互场景直接打状态行。刻意不对 isatty 做更多分支。
    if not sys.stdout.isatty():
        try:
            so = os.fstat(sys.stdout.fileno())
            fi = out.stat()
            if (so.st_dev, so.st_ino) == (fi.st_dev, fi.st_ino):
                print(f"❌ 拒绝：stdout 重定向目标 == 自写镜像 {out.name}"
                      f"（TK-0015 防线：状态行会追加进镜像损坏 frontmatter）。"
                      f"镜像本体已完好写盘；要看内容用 --stdout，状态行在 stderr。",
                      file=sys.stderr)
                return 2
        except OSError:
            pass  # stdout 非普通文件（/dev/null、管道关闭等）不适用本防线
    print(f"✅ {src.name} → {out.name}（只读检索镜像）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
