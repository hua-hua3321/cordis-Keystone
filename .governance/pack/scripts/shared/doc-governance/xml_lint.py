#!/usr/bin/env python3
"""
xml_lint.py — 结构化 HTML 文档严格 XML 检测与修复（structured-html-v1.1）。

背景：解析层已切换为严格 XMLParser（well-formed 强制，见 html_doc_lib.py），
HTML 语法宽容（未闭合 void 元素、裸 `&`、属性缺引号等）不再被静默规范化。
本工具是唯一的语法修复入口：

  检测（默认）：严格 XMLParser 试解析，逐文件报告行列 + 消息。
  修复（--fix）：lxml.html 宽容解析 → XML 重序列化 → 注释内 `--` 清洗
              → 文本节点序列等价比对（修复前后的可见文本必须等价，结构可
              规范化、文本不可丢）→ 严格 XMLParser 复验 → 通过才原子写回
              （tmp + os.replace），任一关不过则不写并报错。保留 <!DOCTYPE html>。

保真口径（准确描述）：**文本节点保真 + HTML 结构规范化**。
即：全部可见文本节点内容不增不减（实体形态可规范化、注释体内 `--` 可折叠），
但标签结构会被 HTML 宽容解析规范化——不承诺字节级逐字保真。
存在无法安全修复的形态（典型：根外游离内容，lxml.html 会静默丢弃）时判
failed、不写回。

退出码：0 = 全部干净；1 = 存在问题（检测失败或修复后仍不过）。

用法：
  python3 xml_lint.py --files a.html b.html
  python3 xml_lint.py --dir docs/ [--fix]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lxml import etree, html as lxml_html  # noqa: E402

import html as html_mod  # noqa: E402

DOCTYPE = "<!DOCTYPE html>"
COMMENT_DASH_RE = re.compile(r"--+")
ANY_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
ANY_TAG_RE = re.compile(r"<[^>]*>")


def _strict_parser() -> etree.XMLParser:
    """严格解析器；resolve_entities=False 关闭实体展开（防实体膨胀面）。"""
    return etree.XMLParser(resolve_entities=False)


def find_html_files(directory: Path) -> list[Path]:
    """目录下全部 .html（跳过 90_归档 与隐藏目录）。"""
    out = []
    for p in sorted(directory.rglob("*.html")):
        if any(part.startswith(".") or part == "90_归档" for part in p.parts):
            continue
        out.append(p)
    return out


def strict_errors(path: Path) -> list[str]:
    """严格 XMLParser 试解析；返回错误列表（空 = 通过）。"""
    try:
        etree.parse(str(path), _strict_parser())
        return []
    except etree.XMLSyntaxError as e:
        return [str(e)]


def sanitize_comment_dashes(xml_bytes: bytes) -> bytes:
    """注释体内 `--` 是 XML 非法序列；宽容解析后重序列化可能保留。
    多个连字符折叠为单个（保语义损耗最小）。"""
    text = xml_bytes.decode("utf-8")

    def _fix(m: re.Match) -> str:
        return f"<!--{COMMENT_DASH_RE.sub('-', m.group(1))}-->"

    return re.sub(r"<!--(.*?)-->", _fix, text, flags=re.S).encode("utf-8")


def _normalize_text(s: str) -> str:
    """空白折叠归一化（跨节点粒度差异对齐，字符不丢）。"""
    return " ".join(s.split())


def source_text_profile(raw: bytes) -> str:
    """从原始字节独立提取可见文本画像（不经 lxml.html——它会静默丢根外内容）。

    去注释 → 剥标签 → 实体反转义（一次，与 XML 解析器行为对齐）→ 空白折叠。"""
    text = raw.decode("utf-8", "replace")
    text = ANY_COMMENT_RE.sub("", text)
    text = ANY_TAG_RE.sub("\n", text)
    return _normalize_text(html_mod.unescape(text))


def payload_text_profile(payload: bytes) -> str:
    """修复产物画像：itertext 全文本节点拼接（解析器已反转义）→ 空白折叠。"""
    root = etree.fromstring(payload, _strict_parser())
    return _normalize_text("\n".join(root.itertext()))


def repair_bytes(raw: bytes) -> tuple[bytes, list[str]]:
    """宽容解析 → XML 重序列化 → 注释清洗 → 文本等价比对。
    返回 (结果字节, 阶段性错误)。文本不等价 ⇒ failed 不写回。"""
    try:
        tree = lxml_html.fromstring(raw)
    except Exception as e:
        return b"", [f"宽容解析也失败（不可自动修复）: {e}"]
    before_profile = source_text_profile(raw)
    # lxml.html.fromstring 返回元素；包一层 tree 以便带 doctype 序列化
    tree = tree.getroottree()
    payload = etree.tostring(tree, method="xml", encoding="utf-8",
                             xml_declaration=False, doctype=DOCTYPE)
    payload = sanitize_comment_dashes(payload)
    if not payload.endswith(b"\n"):
        payload += b"\n"
    # 文本节点序列等价比对：结构可规范化，文本不可丢
    try:
        after_profile = payload_text_profile(payload)
    except etree.XMLSyntaxError as e:
        return b"", [f"修复产物无法严格解析（未写回）: {e}"]
    if before_profile != after_profile:
        return b"", [
            "存在无法安全修复的形态（如根外游离内容）——修复会丢失文本节点，"
            "未写回；请人工编辑。"
            f"（修复前文本画像 != 修复后：{before_profile!r} != {after_profile!r}）",
        ]
    return payload, []


def fix_one(path: Path) -> tuple[str, list[str]]:
    """修复单文件。返回 (状态, 错误列表)。状态: ok(本就干净)/fixed/failed。"""
    errs = strict_errors(path)
    if not errs:
        return "ok", []
    raw = path.read_bytes()
    payload, stage_errs = repair_bytes(raw)
    if stage_errs:
        return "failed", stage_errs
    # 严格复验（用字节而非写回后再验——复验不过绝不落盘）
    try:
        etree.fromstring(payload, _strict_parser())
    except etree.XMLSyntaxError as e:
        return "failed", [f"修复后严格复验不过（未写回）: {e}"]
    tmp = path.with_suffix(path.suffix + ".linttmp")
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)  # 失败路径清理 .linttmp 残留
        raise
    return "fixed", []


def main() -> int:
    ap = argparse.ArgumentParser(description="严格 XML 检测/修复结构化 HTML 文档")
    ap.add_argument("--files", nargs="*", help="待检测/修复的 html 文件")
    ap.add_argument("--dir", help="递归扫描目录（互斥补充 --files）")
    ap.add_argument("--fix", action="store_true", help="自动修复并原子写回")
    args = ap.parse_args()

    files: list[Path] = []
    if args.files:
        files += [Path(f) for f in args.files]
    if args.dir:
        files += find_html_files(Path(args.dir))
    if not files:
        ap.error("必须提供 --files 或 --dir")
    for f in files:
        if not f.is_file():
            print(f"❌ 文件不存在: {f}")
            return 1

    bad = 0
    for f in files:
        if not args.fix:
            errs = strict_errors(f)
            if errs:
                bad += 1
                print(f"❌ {f}")
                for e in errs:
                    print(f"   {e}")
            else:
                print(f"✅ {f}")
            continue
        status, errs = fix_one(f)
        if status == "ok":
            print(f"✅ {f}（本就 well-formed）")
        elif status == "fixed":
            print(f"🔧 {f}（已修复并原子写回，严格复验通过）")
        else:
            bad += 1
            print(f"❌ {f}（修复失败，未写回）")
            for e in errs:
                print(f"   {e}")
    if bad:
        print(f"\n{bad} 个文件有问题；不可自动修复的需人工编辑后重试。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
