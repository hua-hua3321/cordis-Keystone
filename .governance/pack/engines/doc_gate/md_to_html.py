#!/usr/bin/env python3
"""
md_to_html.py — Markdown → structured-html-v1 机械转换器（DOC-021 快轨）。

纯机械无 AI：mistune AST → HTML 直映射（禁止正则糊原文）。
  - ID 确定性分配（sec-N / blk-NNN 按标题与块序号，同输入同输出，可幂等重跑）
  - frontmatter → <head> meta + <doc-meta> 双写
  - 转换结果必须过 doc_verify_html 才落盘，失败整文件回滚
  - 旧 md 置 status: superseded + superseded_by（保留为检索镜像，只读派生）

用法：
  python3 md_to_html.py --file docs/50_实施规划/x.md           # 单文件
  python3 md_to_html.py --dir docs/50_实施规划                  # 目录（白名单内）
  python3 md_to_html.py --file x.md --dry-run                  # 预览
  python3 md_to_html.py --file x.md --keep-md-active           # 不退役旧 md
"""

from __future__ import annotations

import argparse
import html as html_mod
import os
import re
import sys
from pathlib import Path

# P0-3：脚本/包两模式都可解析 engines.*（hook 直跑该文件）
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import mistune  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）

from engines.doc_gate.config_resolve import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    resolve_project_config,
)
from engines.doc_gate.html_doc_lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    FORMAT_ID,
    id_grammar_errors,
)


# 配置链与钩子同语义（DOC-023 F7）：中央 default-config.json 基线 +
# 项目 doc-governance.json 的 html_doc 节键级覆写；项目定位用 git toplevel
#（就近找 doc-governance.json），非 git 目录回退 md 所在目录。
# I-147：项目配置选择唯一走 engines/doc_gate/config_resolve.py——每级
# `config/doc-governance.json` 优先 → 根；双份并存发明确警告。
def load_html_doc_config(hint: str | None = None) -> dict:
    """配置链（DOC-023 F7）：中央 default-config.json 基线 +
    项目 doc-governance.json 的 html_doc 节键级覆写。
    hint 起**逐级向上**探索（git 风格；hint 可为不存在的目录，纯词法 parents
    仍可解析），每级按统一优先级取配置（config/ 在前），至 .git 为止。"""
    import json
    merged = {"hot_dirs": ("docs/50_实施规划", "docs/30_产品定义"),
              "ratchet_diff_lines": 10, "enabled": True}
    try:
        base_p = Path(__file__).resolve().parent / "default-config.json"
        base = json.loads(base_p.read_text(encoding="utf-8")).get("html_doc") or {}
        merged.update({k: v for k, v in base.items() if v is not None})
    except Exception as e:
        print(f"  ⚠️ md_to_html: 中央配置读取失败（{e}）", file=sys.stderr)
    start = Path(hint or Path.cwd())
    if not start.is_dir():
        start = start.parent
    for cur in [start, *start.parents]:
        cfgf = resolve_project_config(cur, consumer="md_to_html")
        if cfgf is not None:
            try:
                proj = (json.loads(cfgf.read_text(encoding="utf-8")
                                   ).get("html_doc") or {})
            except Exception:
                print(f"  ⚠️ md_to_html: {cfgf} 解析失败，键级合并跳过"
                      f"（钩子侧会 degrade 留痕）", file=sys.stderr)
            else:
                merged.update({k: v for k, v in proj.items() if v is not None})
                return merged
        if (cur / ".git").exists():
            break  # 到仓库根为止
    return merged


def load_hot_dirs() -> tuple:
    return tuple(load_html_doc_config()["hot_dirs"])


def warn_footnotes(body: str) -> None:
    """L5（DOC-022 暂缓项转落地）：脚注语法告警。mistune 未启 footnote 插件，
    `[^1]` 会按字面文本劣化输出且定义列表整段丢失——fail-loud 至少要叫出声。"""
    import re as _re
    if _re.search(r"\[\^[^\]\s]{1,64}\]", body):
        print("  ⚠️ md_to_html: 检测到脚注语法 `[^…]`——转换器未启 footnote 插件，"
              "脚注标记将按字面文本输出、定义列表丢失。请改用普通段落或手工转换。",
              file=sys.stderr)


def esc(s: str) -> str:
    return html_mod.escape(s or "", quote=True)


def collect_inline_html(tokens: list) -> list[str]:
    """递归收集 mistune AST 的 inline_html token raw（行内语境原生 HTML 标签）。

    TK-sharpautocode-0021①：段落/标题/表格单元格内的原生标签会与 markdown
    强调解析交叉，产出标签失配的非法 XML（Opening and ending tag mismatch）。
    块级 html（html_block/block_html）不入列——其内容不参与行内强调解析，
    无交叉风险（原生 blockquote 等块仍可正常转换，②③通路保留）。
    """
    found: list[str] = []

    def _walk(toks) -> None:
        for t in toks or []:
            if not isinstance(t, dict):
                continue
            if t.get("type") == "inline_html":
                raw = t.get("raw", "")
                if raw:
                    found.append(raw)
            _walk(t.get("children"))

    _walk(tokens)
    return found


_MASK_RES = (
    re.compile(r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?\n\1[^\n]*$"),  # 围栏块
    re.compile(r"``.+?``", re.S),                              # 双反引号 span
    re.compile(r"`[^`\n]+`"),                                  # 单反引号 span
)


def _mask_code(body: str) -> str:
    """等行数遮蔽围栏/行内代码字面（P2-1）：块内字面标签不参与行内解析、
    不入 collect，却会被 body.find 抢注首现行号（报错指错行）。遮蔽时
    非换行字符置空、换行保留——行号偏移严格不变。"""
    def _blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    out = body
    for rx in _MASK_RES:
        out = rx.sub(_blank, out)
    return out


def inline_html_error(body: str, raws: list[str],
                      frontmatter_lines: int) -> ValueError:
    """行内原生 HTML 的 fail-loud 错误（TK-sharpautocode-0021①）：带源行号。"""
    masked = _mask_code(body)
    parts: list[str] = []
    for raw in dict.fromkeys(raws):  # 去重保序，每标签报首个命中行
        idx = masked.find(raw)
        if idx >= 0:
            line = body.count("\n", 0, idx) + 1 + frontmatter_lines
            parts.append(f"第 {line} 行: {raw}")
        else:
            parts.append(raw)
    detail = "；".join(parts)
    return ValueError(
        f"md 源含原生 HTML 行内标签（{detail}）——与 markdown 强调解析交叉会"
        f"产出标签失配的非法 XML。请改用 markdown 语法：行内代码用反引号 `…`；"
        f"强调用 *…*/**…**；不要在段落/标题内嵌原生 HTML 标签"
        f"（块级原生 html 如独立成段的 <blockquote> 不受此限）。")


FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """兼容包装：唯一实现 = engines/lib/frontmatter.py（P1-2）。"""
    from engines.lib.frontmatter import parse as _parse
    d = _parse(text, body=True, strip_body=False, skip_special=True,
               strip_quotes=True, profile="md")
    body = d.pop("_body", text)
    return d, body


class Converter:
    """mistune AST → 结构化 HTML。ID 确定性：标题→sec-N（出现序），块→blk-NNN。"""

    def __init__(self) -> None:
        self.sec_counter = 0
        self.blk_counter = 0
        self.sections: list[str] = []

    def _id(self, kind: str) -> str:
        if kind == "sec":
            self.sec_counter += 1
            eid = f"sec-{self.sec_counter - 1}"
        else:
            self.blk_counter += 1
            eid = f"blk-{self.blk_counter:03d}"
        if id_grammar_errors(eid):
            raise RuntimeError(f"内部错误：生成的 id 不合法 {eid}")
        return eid

    # ── 块级 AST 渲染 ──
    def render_blocks(self, tokens: list, in_section: bool = False) -> str:
        # in_section=True 仅由 convert() 首次调用传入表示「已有隐式顶层 section」？
        # 否——顶层就是文档根，首标题前散文属于顶层，不允许预先打开 section
        # （S1 审计修复：旧实现预开 section，首标题时输出孤儿 </section> 致严格解析必炸）
        out: list[str] = []
        for tok in tokens:
            t = tok["type"]
            if t == "heading":
                level = tok["attrs"]["level"]
                if level <= 2:  # h1/h2 开新 section（先闭合上一节）
                    if in_section:
                        out.append("</section>")
                    eid = self._id("sec")
                    title = self.render_inline(tok["children"])
                    out.append(f'<section id="{eid}" title="{esc(title)}" '
                               f'source-md="{"#" * level} {esc(title)}">')
                    in_section = True
                    self.sections.append(eid)
                    out.append(f"<h{level}>{title}</h{level}>")
                else:  # h3+ 作为 section 内小节
                    eid = self._id("sec")
                    title = self.render_inline(tok["children"])
                    out.append(f'<subtitle id="{eid}" title="{esc(title)}"/>')
                    out.append(f"<h{level}>{title}</h{level}>")
            elif t == "blank_line":
                continue
            elif t == "list_item":
                # 列表项本身不入 id 池（li 不是寻址单元），内容块照常渲染
                body = self.render_one_block_children(tok["children"])
                if body:
                    out.append(body)
            else:
                body = self.render_one(tok)
                if body:
                    eid = self._id("blk")
                    out.append(f'<block id="{eid}" md-type="{esc(t)}">\n'
                               f"{body}</block>")
        if in_section:
            out.append("</section>")
        return "\n".join(out)

    def render_one_block_children(self, tokens: list) -> str:
        """渲染列表项内的块（不开新 section、不加 block 包装壳，去 <p> 外皮）。"""
        parts = []
        for tok in tokens:
            body = self.render_one(tok)
            if body:
                body = re.sub(r"^<p>|</p>$", "", body.strip())
                parts.append(body)
        return "\n".join(parts)

    def render_one(self, tok) -> str:
        t = tok["type"]
        if t == "paragraph" or t == "block_text":
            return f"<p>{self.render_inline(tok['children'])}</p>"
        if t == "list":
            items = "".join(
                f"<li>{self.render_one_block_children(it['children'])}</li>"
                for it in tok["children"])
            tag = "ol" if tok["attrs"].get("ordered") else "ul"
            return f"<{tag}>\n{items}\n</{tag}>"
        if t == "block_quote":
            inner = self.render_blocks(tok["children"])
            return f"<blockquote>\n{inner}\n</blockquote>"
        if t in ("fenced_code", "code_block", "block_code"):
            code = html_mod.escape(tok.get("raw", "") or
                                   (tok["children"][0]["raw"]
                                    if tok.get("children") else ""))
            lang = esc(tok.get("attrs", {}).get("language") or tok.get("style") or "")
            lang_attr = f' lang="{lang}"' if lang else ""
            return f"<pre{lang_attr}><code>{code}</code></pre>"
        if t == "thematic_break":
            return "<hr/>"
        if t == "table":
            return self.render_table(tok)
        if t in ("html_block", "block_html"):
            return tok.get("raw", "")
        return esc(tok.get("raw", ""))

    def render_table(self, tok) -> str:
        """mistune v3 table 插件真实 AST（DOC-022 P0-4）：
        table → [table_head(table_cell...), table_body(table_row(table_cell...)...)]。
        旧实现把 table_body 当一行渲染 → tbody 静默丢失。列数不符打告警。"""
        head_cells: list = []
        body_rows: list = []
        for sec in tok.get("children", []):
            st = sec.get("type")
            if st == "table_head":
                head_cells = sec.get("children", [])
            elif st == "table_body":
                body_rows = sec.get("children", [])
            elif st == "table_row":
                (head_cells if not head_cells else body_rows).append(sec)
        thead = ("<thead><tr>"
                 + "".join(f"<th>{self.render_inline(c.get('children', []))}</th>"
                           for c in head_cells)
                 + "</tr></thead>")
        trs = []
        for row in body_rows:
            cells = [self.render_inline(c.get("children", []))
                     for c in row.get("children", [])]
            if head_cells and len(cells) != len(head_cells):
                import sys as _sys
                print(f"  ⚠️ md_to_html: 表格列数不一致"
                      f"（表头 {len(head_cells)} 列，数据行 {len(cells)} 列）",
                      file=_sys.stderr)
            trs.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
        tbody = ("\n<tbody>\n" + "\n".join(trs) + "\n</tbody>\n") if trs \
            else "<tbody/>\n"
        return f"<table>\n{thead}\n{tbody}</table>"

    # ── 行内 AST 渲染 ──
    def render_inline(self, tokens) -> str:
        out = []
        for tok in tokens or []:
            t = tok["type"]
            if t == "text":
                out.append(html_mod.escape(tok.get("raw", tok.get("text", ""))))
            elif t == "codespan":
                out.append(f"<code>{html_mod.escape(tok.get('raw', ''))}</code>")
            elif t == "emphasis":
                out.append(f"<em>{self.render_inline(tok['children'])}</em>")
            elif t == "strong":
                out.append(f"<strong>{self.render_inline(tok['children'])}</strong>")
            elif t == "link":
                out.append(f'<a href="{esc(tok["attrs"]["url"])}">'
                           f"{self.render_inline(tok['children'])}</a>")
            elif t == "image":
                out.append(f'<img src="{esc(tok["attrs"]["url"])}" alt="'
                           f'{esc(tok["attrs"].get("description", ""))}"/>')
            elif t == "line_break":
                out.append("<br/>")
            elif t == "softbreak":
                out.append("\n")
            elif t == "inline_html":
                out.append(tok.get("raw", ""))
            else:
                out.append(html_mod.escape(tok.get("raw", "")))
        return "".join(out)


def convert(md_path: Path, keep_md_active: bool = False) -> tuple[str, dict]:
    """返回 (html_text, frontmatter_meta)。ID 确定性：固定 mistune 配置。"""
    raw = md_path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)
    fm = FRONTMATTER_RE.match(raw)
    fm_lines = raw.count("\n", 0, fm.end()) if fm else 0
    warn_footnotes(body)
    tokens = mistune.create_markdown(renderer=None, plugins=["table"])(body)
    # TK-sharpautocode-0021①：行内原生 HTML 前置 fail-loud（L5 脚注告警同姿态，
    # 比其更进一步直接拒转——交叉产出的非法 XML 会把真实错误淹死在校验步）
    inline_raws = collect_inline_html(tokens)
    if inline_raws:
        raise inline_html_error(body, inline_raws, fm_lines)
    cvt = Converter()
    content = cvt.render_blocks(tokens, in_section=False)

    doc_id = meta.get("id") or md_path.stem
    title = meta.get("title") or md_path.stem
    status = meta.get("status", "active")
    date = meta.get("date", "")

    meta_pairs = "\n".join(
        f'  <meta name="{esc(k)}" content="{esc(v)}"/>'
        for k, v in [("doc-id", doc_id), ("format", FORMAT_ID),
                     ("status", status), ("title", title),
                     ("date", date), ("derived-readonly", "false")]
        if v)
    dm_pairs = " ".join(f'{k}="{esc(v)}"' for k, v in
                        [("id", "doc"), ("doc-id", doc_id),
                         ("format", FORMAT_ID), ("status", status),
                         ("title", title), ("date", date),
                         ("generator", "md_to_html"),
                         ("supersedes", "" if keep_md_active
                          else md_path.name)] if v)
    html_text = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
{meta_pairs}
</head>
<body>
<doc-meta {dm_pairs}/>
<!-- 机械转换自 {md_path.name}（md_to_html.py，纯机械 AST 映射；语义元素留棘轮升级） -->
{content}
</body>
</html>
"""
    return html_text, meta


def archive_md(md_path: Path, html_name: str) -> Path:
    """转换后旧 md 移入 90_归档/（DOC-GOV-001 §四：superseded 物理迁移）。

    动机（反双源收口）：原地冻结的旧 md 会被 qmd 持续索引成过期内容——html 演化、
    镜像不跟着走 = 检索层双源。移入 90_归档/（qmd collection 约定排除）后，
    唯一检索镜像 = .render.md（由 doc_render.py 从 html 重导，永不过期）。
    git mv 保留全部历史。返回归档后的路径。
    """
    import subprocess
    # docs 根 = 路径中第一个名为 docs 的祖先
    docs_root = next((a for a in md_path.parents if a.name == "docs"),
                     md_path.parent)
    archive_dir = docs_root / "90_归档"
    archive_dir.mkdir(parents=True, exist_ok=True)
    # 跨域归档防撞名：归入 原域目录_文件名
    stem = md_path.name if md_path.parent == docs_root \
        else f"{md_path.parent.name}_{md_path.name}"
    archived = archive_dir / stem
    if archived.exists():
        archived = archive_dir / f"{md_path.stem}_{html_name.replace('.html', '')}.md"
    # git 仓库内用 git mv 保历史（S3 审计修复：-C 必须是仓库根，不能是盘符根）
    top = subprocess.run(["git", "-C", str(md_path.parent),
                          "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True)
    if top.returncode == 0:
        # 双侧 resolve：macOS /var ↔ /private/var 符号链接差异会让 relpath
        # 算出 ../../ 穿越路径，ls-files/git mv 全部失配（审计 S3 回归锁暴露）
        repo_root = Path(top.stdout.strip()).resolve()
        md_resolved = md_path.resolve()
        tracked = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "--error-unmatch",
             os.path.relpath(md_resolved, repo_root)], capture_output=True)
        if tracked.returncode == 0:
            # os.path.relpath 对 /var vs /private/var 符号链接前缀差异免疫
            mv = subprocess.run(["git", "-C", str(repo_root), "mv",
                                 os.path.relpath(md_resolved, repo_root),
                                 os.path.relpath(archived.resolve(), repo_root)],
                                capture_output=True, text=True)
            if mv.returncode != 0:
                raise RuntimeError(f"git mv 失败: {mv.stderr.strip()}")
        else:
            md_path.rename(archived)
    else:
        md_path.rename(archived)
    mark_md_superseded(archived, html_name)
    return archived


def mark_md_superseded(md_path: Path, html_name: str) -> None:
    text = md_path.read_text(encoding="utf-8")
    if FRONTMATTER_RE.match(text):
        def fix(m):
            block = m.group(1)
            if re.search(r"^status:", block, flags=re.MULTILINE):
                block = re.sub(r"^status:.*$", "status: superseded", block,
                               count=1, flags=re.MULTILINE)
            else:
                block = "status: superseded\n" + block
            if "superseded_by" not in block:
                block += f"\nsuperseded_by: {html_name}"
            return f"---\n{block}\n---\n"
        text = FRONTMATTER_RE.sub(fix, text, count=1)
    else:
        text = (f"---\ntitle: {md_path.stem}\nstatus: superseded\n"
                f"superseded_by: {html_name}\n---\n\n" + text)
    md_path.write_text(text, encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description="md → structured-html-v1 机械转换")
    p.add_argument("--file"); p.add_argument("--dir")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true",
                   help="--dir 白名单外目录显式放行")
    p.add_argument("--keep-md-active", action="store_true",
                   help="不把旧 md 置 superseded（默认置，保留为检索镜像）")
    args = p.parse_args()

    targets: list[Path] = []
    if args.file:
        targets = [Path(args.file)]
    elif args.dir:
        d = Path(args.dir)
        # M4 审计修复：批量转换限定热文档白名单目录（文契 §2.4），其他目录须 --force
        cfg = load_html_doc_config(hint=str(args.dir))
        hot = cfg["hot_dirs"]
        d_resolved = str(Path(args.dir).resolve())
        # enabled=false 或热目录为空 = 白名单限制整体跳过（与钩子 exit0 同语义）；
        # 任意(...) 对空集恒 False → 会反向放行所有目录，必须显式守卫
        restricted = (cfg.get("enabled") is not False and bool(hot)
                      and not args.force
                      and not any(str(Path(h).resolve()) in d_resolved for h in hot))
        if restricted:
            p.error(f"--dir 仅限热文档白名单目录（{hot}）；其他目录请 --force 显式确认")
        targets = sorted(x for x in d.glob("*.md")
                         if x.stem not in ("INDEX", "README")
                         and not x.name.endswith(".render.md"))
    else:
        p.error("需要 --file 或 --dir")

    ok = True
    for md in targets:
        try:
            html_text, _ = convert(md, keep_md_active=args.keep_md_active)
        except Exception as e:
            print(f"  ❌ {md.name}: 转换失败 {e}")
            ok = False
            continue
        html_path = md.with_suffix(".html")
        if args.dry_run:
            print(f"  🔍 {md.name} → {html_path.name}（dry-run，未写）")
            continue
        # 落盘 → 校验 → 不过则回滚
        html_path.write_text(html_text, encoding="utf-8")
        from engines.doc_gate.doc_verify_html import verify_file
        errs = verify_file(html_path)
        if errs:
            html_path.unlink()  # 整文件回滚
            print(f"  ❌ {md.name}: 转换产物校验不过，已回滚")
            print("      （语法类错误修复入口：xml_lint.py --files <产物> --fix）")
            for e in errs:
                print(f"      - {e}")
            ok = False
            continue
        # P2-5：自动导出检索镜像（消除「提交必被保鲜闸拦」的必败尝试）；
        # 失败仅告警——镜像缺失会被钩子拦，属期望行为（提示重导即可）
        try:
            from engines.doc_gate import doc_render
            out_m = html_path.with_suffix(".render.md")
            out_m.write_text(doc_render.render(html_path), encoding="utf-8")
        except Exception as e:
            print(f"  ⚠️ 检索镜像导出失败（提交前需手动 doc_render）: {e}")
        if not args.keep_md_active:
            archived = archive_md(md, html_path.name)
            # 归档位同时落一份 .render.md 检索镜像？不——归档已退出 qmd，无需镜像。
            try:
                archived_disp = archived.relative_to(Path.cwd())
            except ValueError:
                archived_disp = archived
            print(f"  ✅ {md.name} → {html_path.name}"
                  f"（旧 md 已移入 {archived_disp}；"
                  f"检索镜像=html 同目录 .render.md，改 html 后须重导）")
        else:
            print(f"  ⚠️ {md.name} → {html_path.name}（--keep-md-active：双轨活跃态——"
                  f"此后该 md 大改仍会被棘轮阻断，仅限一次性参考场景，勿长期使用）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
