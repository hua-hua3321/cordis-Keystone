#!/usr/bin/env python3
"""
edit_plan.py — 编辑意图 JSON 化 + 无 LLM 确定性执行器（TK-0022）。

规范依据：DOC-021 扩展 D-1（唯一 id 全链定位主键）+ DOC-025 扩展 A-2
（target_id 五步链：定位 → 内容确认断言 → 亲验 → 处置 → 写盘回读）。

核心契约（本工具存在的意义——根除「applied ≠ 写盘」事故类）：
  1. 纯机械执行：plan.json 描述 op 序列，无任何 LLM 参与；
  2. **applied 凭证仅在「写盘 + 整体回读断言全过」之后写入**——凭证是回读
     通过的下游产物，不是执行的先验声明；
  3. 任一断言失败 → 回滚到执行前状态（原文件字节级备份还原）+ 非零退出
     + 不出凭证；
  4. 删除类 op 升级（DOC-025 A-2）：执行前要求 `confirm_subtree_text` 字段
     等于目标子树全文 dump（用 `--dump #id` 获取），缺字段/不符 → 拒执行；
     回读时做整子树净零断言（目标 id 全文档 0 命中 + 确认文本全文档 0 命中）；
  5. 定位一律以唯一 id 为主键（选择器复用 html_doc_lib.select_unique，
     命中数 != 1 即拒）；#id 目标必须带 expect 断言（沿袭 doc_edit.py
     I-064 盲选拒绝契约），plan 里显式 `"allow_guess": true` 除外（不推荐）。

回读断言语义（写盘后重新 parse 磁盘文件，不信内存态）：
  - 非 delete op：target id 必须仍存在；plan 提供的 post_expect_text /
    post_expect_attr（可省）逐一断言；
  - delete op：target id 全文档 0 命中 + confirm_subtree_text 全文档 0 命中
    （整子树净零）；
  - 文档级：check_meta + check_id_grammar 全量重跑。
  另外，非破坏性 op 的执行前置断言（expect_text/expect_attr）在内存文档上
  执行前先验一次（五步链第②步），失败即拒、根本不落盘。

plan.json schema（顶层 {"ops": [...]}）：
  {"op": "replace-text",   "target": "#fact-01", "expect_text": ["…"],
   "value": "新文本"}
  {"op": "replace-substr", "target": "#x", "expect_attr": {"k":"v"},
   "value": ["旧", "新"], "count": 2}          # count 可省
  {"op": "set-attr",       "target": "#x", "expect_text": ["…"],
   "attr": "status", "value": "final"}
  {"op": "set-meta",       "key": "status", "value": "superseded"}
                                               # doc 级，value 空串=删除
  {"op": "set-inner",      "target": "#x", "expect_text": ["…"],
   "value": "<p>…</p>", "as_text": false}
  {"op": "insert-after",   "target": "#x", "expect_text": ["…"],
   "value": "<note id='note-1'>…</note>", "as_text": false}
                                               # before/after/inside/append-inside 同构
  {"op": "delete",         "target": "#x", "expect_text": ["…"],
   "confirm_subtree_text": "子树全文 dump（--dump #x 原样粘贴）"}
  通用可选：target 必须 #id 或 XPath；expect_text[]/expect_attr{} 断言；
  allow_guess（仅 #id，逃生口）；post_expect_text[]/post_expect_attr{} 回读断言。

用法：
  # 查看删除目标的子树全文（构造 confirm_subtree_text 用）
  edit_plan.py --file x.html --dump "#note-1"
  # 执行（applied 凭证写到 --credential 路径，仅回读全过后落盘）
  edit_plan.py --file x.html --plan plan.json --credential x.applied.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from engines.doc_gate.html_doc_lib import (
    check_id_grammar,
    check_meta,
    parse_structured,
    select_unique,
    write_doc,
)

DELETE_OPS = ("delete",)
MARKUP_OPS = ("set-inner", "insert-before", "insert-after", "insert-inside",
              "append-inside")
ALL_OPS = ("replace-text", "replace-substr", "set-attr", "set-meta",
           "set-inner", "insert-before", "insert-after", "insert-inside",
           "append-inside", "delete")


class PlanError(Exception):
    """plan 非法 / 断言失败 / 回读失败。message 已含逐层细节。"""


# ═══════════════════════════════════════════════════════════
# 断言原语（沿袭 doc_edit.py fail-loud 口径）
# ═══════════════════════════════════════════════════════════


def _text_of(el) -> str:
    """段落化拼接（元素边界插 \\n）——防跨元素越界误匹配（doc_edit P2-2 口径）。"""
    return "\n".join(t for t in el.itertext() if t.strip())


def _check_expect(el, expect_text, expect_attr) -> list[str]:
    errs = []
    for substr in (expect_text or []):
        if substr not in _text_of(el):
            errs.append(f"expect_text {substr!r} 不在目标文本中")
    for k, v in (expect_attr or {}).items():
        if el.get(k) != v:
            errs.append(f"expect_attr {k}={v!r}，实际 {el.get(k)!r}")
    return errs


def _dump_subtree(root, selector: str) -> str:
    return _text_of(select_unique(root, selector))


# ═══════════════════════════════════════════════════════════
# plan 校验（执行前静态校验，fail-loud exit 2）
# ═══════════════════════════════════════════════════════════


def validate_plan(plan: dict) -> list[str]:
    errs = []
    ops = plan.get("ops")
    if not isinstance(ops, list) or not ops:
        return ["plan.ops 必须是非空数组"]
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            errs.append(f"ops[{i}] 不是对象")
            continue
        kind = op.get("op")
        if kind not in ALL_OPS:
            errs.append(f"ops[{i}].op 非法: {kind!r}（支持 {ALL_OPS}）")
            continue
        if kind != "set-meta" and not op.get("target"):
            errs.append(f"ops[{i}]（{kind}）缺 target")
        if kind == "delete" and not (op.get("confirm_subtree_text") or "").strip():
            errs.append(
                f"ops[{i}]（delete）缺 confirm_subtree_text——删除类 op 必须"
                f"先 --dump \"{op.get('target', '')}\" 获取子树全文并人工确认后"
                f"原样填入（DOC-025 A-2 删除升级，缺字段拒执行）")
        if kind == "replace-text" and not isinstance(op.get("value"), str):
            errs.append(f"ops[{i}]（replace-text）value 必须是字符串")
        if kind == "replace-substr":
            v = op.get("value")
            if not (isinstance(v, list) and len(v) == 2 and v[0]):
                errs.append(f"ops[{i}]（replace-substr）value 必须是 [OLD, NEW]，OLD 非空")
        if kind == "set-attr" and not op.get("attr"):
            errs.append(f"ops[{i}]（set-attr）缺 attr（属性名）")
        if kind == "set-meta" and not op.get("key"):
            errs.append(f"ops[{i}]（set-meta）缺 key")
        if kind in MARKUP_OPS and not isinstance(op.get("value"), str):
            errs.append(f"ops[{i}]（{kind}）value 必须是字符串（HTML 片段或 as_text 文本）")
        # I-064 盲选拒绝：#id 目标必须带 expect 断言或显式 allow_guess
        tgt = op.get("target", "")
        if tgt.startswith("#") and not (op.get("expect_text")
                                        or op.get("expect_attr")
                                        or op.get("allow_guess")):
            errs.append(
                f"ops[{i}] target {tgt} 是 #id 盲选（I-064）：必须带 "
                f"expect_text/expect_attr 断言，或显式 allow_guess=true（不推荐）")
    return errs


# ═══════════════════════════════════════════════════════════
# op 执行（内存态；语义与 doc_edit.py 一致）
# ═══════════════════════════════════════════════════════════


def _apply_op(doc, op: dict, idx: int) -> str:
    """在内存文档上执行单个 op，返回结果描述。失败抛 PlanError。"""
    kind = op["op"]
    if kind == "set-meta":
        from engines.doc_gate.html_doc_lib import REQUIRED_HEAD_META
        key, val = op["key"], op.get("value", "")
        if not val and key in REQUIRED_HEAD_META:
            raise PlanError(f"ops[{idx}] 拒绝删除必备 meta '{key}'（如需退役改 status=superseded）")
        head = doc.root.find("head")
        if head is None:
            raise PlanError(f"ops[{idx}] 找不到 <head>")
        for m in list(head.iterfind("meta")):
            if m.get("name") == key:
                head.remove(m)
        if val:
            head.append(head.makeelement("meta", {"name": key, "content": val}))
            doc.head_meta[key] = val
        else:
            doc.head_meta.pop(key, None)
        if doc.doc_meta is not None:
            if val:
                doc.doc_meta.set(key, val)
            elif doc.doc_meta.get(key) is not None:
                del doc.doc_meta.attrib[key]
        return f"meta[{key}] = {val!r}（head+doc-meta 双写）"

    target = select_unique(doc.root, op["target"])
    if kind == "replace-text":
        if len(target):
            raise PlanError(
                f"ops[{idx}] replace-text 目标含 {len(target)} 个子元素"
                f"（整元素文本替换语义；子串替换用 replace-substr，重写用 set-inner）")
        target.text = op["value"]
        return f"text ← {op['value'][:50]!r}"
    if kind == "replace-substr":
        old, new = op["value"]
        total = 0
        for node in target.iter():
            if not isinstance(getattr(node, "tag", None), str):
                continue  # comment / PI
            for attr in ("text", "tail"):
                txt = getattr(node, attr)
                if txt and old in txt:
                    total += txt.count(old)
                    setattr(node, attr, txt.replace(old, new))
        if total == 0:
            raise PlanError(f"ops[{idx}] replace-substr 零命中: {old!r}")
        if op.get("count") is not None and total != op["count"]:
            raise PlanError(f"ops[{idx}] 替换次数 {total} != count {op['count']}")
        return f"子串 {old[:30]!r}→{new[:30]!r}（{total} 处）"
    if kind == "set-attr":
        target.set(op["attr"], str(op["value"]))
        return f"@{op['attr']} = {op['value']!r}"
    if kind == "set-inner":
        for child in list(target):
            target.remove(child)
        if op.get("as_text"):
            target.text = op["value"]
        else:
            import lxml.html as _lh
            wrapper = _lh.fragment_fromstring(f"<div>{op['value']}</div>")
            target.text = wrapper.text
            for child in wrapper:
                target.append(child)
        return f"inner ← {op['value'][:50]!r}"
    if kind in ("insert-before", "insert-after", "insert-inside",
                "append-inside"):
        if op.get("as_text"):
            text = op["value"]
            if kind in ("insert-before", "insert-after"):
                node = target.makeelement(op.get("wrap") or "p", {})
                node.text = text
                (target.addprevious if kind == "insert-before"
                 else target.addnext)(node)
            else:
                if len(target):
                    last = target[-1]
                    last.tail = (last.tail or "") + text
                else:
                    target.text = (target.text or "") + text
            return f"{kind} ← 字面文本 {text[:40]!r}"
        import lxml.html as _lh
        nodes = _lh.fragment_fromstring(
            f"<div>{op['value']}</div>").getchildren()
        if not nodes:
            raise PlanError(f"ops[{idx}] 片段未产生可插入节点")
        if kind == "insert-before":
            for n in nodes:
                target.addprevious(n)
        elif kind == "insert-after":
            for n in reversed(nodes):
                target.addnext(n)
        else:
            for n in nodes:
                target.append(n)
        return f"{kind} ← {op['value'][:50]!r}"
    if kind == "delete":
        # tail 并入前兄弟/父（doc_edit P2-e 口径），不丢尾随文本
        tail = target.tail
        parent = target.getparent()
        prev = target.getprevious()
        if tail:
            if prev is not None:
                prev.tail = (prev.tail or "") + tail
            else:
                parent.text = (parent.text or "") + tail
        parent.remove(target)
        return f"删除 <{target.tag} id={target.get('id')!r}>（待回读净零断言）"
    raise PlanError(f"ops[{idx}] 未知 op: {kind}")  # pragma: no cover


# ═══════════════════════════════════════════════════════════
# 主流程：执行 → 写盘 → 回读强断言 → （全过才）写凭证
# ═══════════════════════════════════════════════════════════


def run_plan(doc_path: Path, plan_path: Path, credential_path: Path | None,
             verbose: bool = False, allow_noop: bool = False) -> list[dict]:
    """执行 plan。全部通过 → 写 applied 凭证并返回逐 op 结果；
    任一失败 → 回滚 + 抛 PlanError（不写凭证）。"""
    plan_bytes = plan_path.read_bytes()
    try:
        plan = json.loads(plan_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise PlanError(f"plan.json 解析失败: {e}")
    errs = validate_plan(plan)
    if errs:
        raise PlanError("plan 静态校验失败（未执行、未落盘）：\n" +
                        "\n".join(f"  - {e}" for e in errs))

    original_bytes = doc_path.read_bytes()
    doc = parse_structured(doc_path)
    entry_errs = check_meta(doc) + check_id_grammar(doc)
    if entry_errs or doc.root is None:
        raise PlanError("文档入口结构校验不过，拒绝编辑：\n" +
                        "\n".join(f"  - {e}" for e in entry_errs))

    # ① 逐 op：先验断言（五步链②）→ 内存执行
    results = []
    for i, op in enumerate(plan["ops"]):
        if op["op"] != "set-meta":
            try:
                target = select_unique(doc.root, op["target"])
            except ValueError as e:
                raise PlanError(f"ops[{i}] 定位失败: {e}")
            pre_errs = _check_expect(target, op.get("expect_text"),
                                     op.get("expect_attr"))
            if pre_errs:
                raise PlanError(f"ops[{i}] 执行前断言不符（未落盘）：" +
                                "；".join(pre_errs))
        if op["op"] == "delete":
            dump = _dump_subtree(doc.root, op["target"])
            if op["confirm_subtree_text"] != dump:
                raise PlanError(
                    f"ops[{i}] confirm_subtree_text 与子树全文 dump 不符"
                    f"（删除拒绝执行）。期望全文见 --dump \"{op['target']}\" 输出")
        detail = _apply_op(doc, op, i)
        results.append({"index": i, "op": op["op"],
                        "target": op.get("target", "(doc)"),
                        "status": "ok", "detail": detail})
        if verbose:
            print(f"  ops[{i}] {op['op']} {op.get('target', '')} — {detail}")

    # ② 写盘前文档级校验
    post_errs = check_meta(doc) + check_id_grammar(doc)
    if post_errs:
        raise PlanError("修改后结构校验失败（未落盘）：\n" +
                        "\n".join(f"  - {e}" for e in post_errs))

    noop = False
    # ③ 写盘（失败/回读失败均回滚到执行前字节）
    write_doc(doc.tree, doc_path)
    if doc_path.read_bytes() == original_bytes:
        # applied≠写盘 事故类的机械反例闸：声称写盘但字节零变化 = 写盘腿失效。
        # TK-central-governance-0009③（白板 R1-P0 修复）：合法 no-op plan 可用
        # --allow-noop 显式豁免本闸——放行时凭证加 "status": "noop" 标记，
        # 与 applied 凭证可区分；未豁免仍拒绝 + 回滚 + 不出凭证。
        if not allow_noop:
            doc_path.write_bytes(original_bytes)
            raise PlanError(
                "applied≠写盘 反例命中：写盘后文件与执行前逐字节一致"
                "（写盘腿失效，拒绝出凭证；已回滚）。若为合法 no-op plan，"
                "加 --allow-noop 显式豁免")
        noop = True
    else:
        noop = False
    try:
        _verify_on_disk(doc_path, plan["ops"])
    except PlanError:
        doc_path.write_bytes(original_bytes)  # 回滚
        raise

    # ④ 回读全过 → 现在才写 applied 凭证
    if credential_path is not None:
        credential = {
            "status": "noop" if noop else "applied",
            "noop": noop,
            "doc_file": str(doc_path),
            "plan_file": str(plan_path),
            "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "ops": results,
        }
        credential_path.write_text(
            json.dumps(credential, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    return results


def _verify_on_disk(doc_path: Path, ops: list[dict]) -> None:
    """整体回读强断言：重新 parse 磁盘文件（不信内存态），逐 op 断言。"""
    reread = parse_structured(doc_path)
    if reread.root is None:
        raise PlanError("回读失败：写盘后文件不可解析（已回滚）")
    errs = check_meta(reread) + check_id_grammar(reread)
    if errs:
        raise PlanError("回读文档级校验失败（已回滚）：\n" +
                        "\n".join(f"  - {e}" for e in errs))
    full_text = "\n".join(t for t in reread.root.itertext() if t.strip())
    for i, op in enumerate(ops):
        tgt = op.get("target")
        if op["op"] == "set-meta":
            expected = op.get("value") or ""
            actual = reread.head_meta.get(op["key"])
            if op.get("value"):
                if actual != expected:
                    raise PlanError(
                        f"ops[{i}] 回读断言失败: meta[{op['key']}]={actual!r} "
                        f"!= {expected!r}（已回滚）")
            elif op["key"] in reread.head_meta:
                raise PlanError(
                    f"ops[{i}] 回读净零断言失败: meta[{op['key']}] 仍存在（已回滚）")
            continue
        if op["op"] == "delete":
            # 整子树净零断言：目标全文档 0 命中 + 确认文本全文档 0 命中
            # TK-central-governance-0009③：非 #id delete（XPath target）用
            # 原 selector 断言 0 命中（此前只断言 #id 形态，XPath 形态漏检）
            if tgt.startswith("#"):
                if reread.root.xpath(f'//*[@id="{tgt[1:]}"]'):
                    raise PlanError(f"ops[{i}] 回读净零断言失败: id {tgt} 仍存在（已回滚）")
            else:
                if reread.root.xpath(tgt):
                    raise PlanError(
                        f"ops[{i}] 回读净零断言失败: XPath {tgt} 仍命中"
                        f"（已回滚）")
            if op["confirm_subtree_text"] in full_text:
                raise PlanError(
                    f"ops[{i}] 回读净零断言失败: 确认文本仍全文档命中（已回滚）")
            continue
        # 非 delete：目标必须仍在位 + post_expect 断言
        try:
            el = select_unique(reread.root, tgt)
        except ValueError as e:
            raise PlanError(f"ops[{i}] 回读 id 断言失败: {e}（已回滚）")
        post_errs = _check_expect(el, op.get("post_expect_text"),
                                  op.get("post_expect_attr"))
        if post_errs:
            raise PlanError(f"ops[{i}] 回读 post 断言失败（已回滚）：" +
                            "；".join(post_errs))


def main() -> int:
    p = argparse.ArgumentParser(
        description="edit-plan 确定性执行器（JSON 意图 + 回读凭证，TK-0022）")
    p.add_argument("--file", required=True, help="目标结构化 HTML 文档")
    p.add_argument("--plan", help="plan.json（op 序列）")
    p.add_argument("--credential", help="applied 凭证输出路径（仅回读全过后写入）")
    p.add_argument("--dump", metavar="SELECTOR",
                   help="只打印目标子树全文（构造 delete 的 confirm_subtree_text 用，不执行）")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--allow-noop", action="store_true",
                   help="合法 no-op plan（写盘后字节零变化）显式豁免反例闸"
                        "（TK-central-governance-0009③；凭证标 noop）")
    args = p.parse_args()

    fp = Path(args.file)
    if not fp.is_file():
        print(f"❌ 文件不存在: {fp}")
        return 2
    if args.dump:
        # TK-central-governance-0009③：--dump 前补文档级入口校验（只读路径
        # 也要 fail-loud——破损文档的 dump 会误导 confirm_subtree_text）
        _doc0 = parse_structured(fp)
        if _doc0.root is None:
            print(f"❌ {fp.name} 不可解析（严格 XML）；修复入口 xml_lint.py --fix")
            return 2
        _errs = check_meta(_doc0) + check_id_grammar(_doc0)
        if _errs:
            print(f"❌ {fp.name} 文档级校验不过（--dump 拒绝输出，防误导）：")
            for e in _errs:
                print(f"  - {e}")
            return 2

        doc = parse_structured(fp)
        if doc.root is None:
            print(f"❌ {fp.name} 不可解析")
            return 2
        try:
            print(_dump_subtree(doc.root, args.dump))
        except ValueError as e:
            print(f"❌ {e}")
            return 1
        return 0

    if not args.plan:
        print("❌ 需要 --plan（或 --dump 查看子树全文）")
        return 2
    if not args.credential:
        print("❌ 需要 --credential：applied 凭证路径（凭证仅回读全过后写入；"
              "拒绝无凭证执行，否则 applied 状态无法对账）")
        return 2
    plan_fp = Path(args.plan)
    if not plan_fp.is_file():
        print(f"❌ plan 文件不存在: {plan_fp}")
        return 2

    try:
        results = run_plan(fp, plan_fp, Path(args.credential),
                           verbose=args.verbose,
                           allow_noop=args.allow_noop)
    except PlanError as e:
        print(f"❌ 执行失败（已回滚到执行前状态，未写 applied 凭证）：\n{e}")
        return 1
    print(f"✅ {fp.name}: {len(results)} 个 op 全部执行 + 回读断言通过，"
          f"applied 凭证 → {args.credential}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
