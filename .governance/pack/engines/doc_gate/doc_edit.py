#!/usr/bin/env python3
"""
doc_edit.py — 结构化 HTML 文档 fail-loud 编辑器（DOC-021/R29；I-064 断言契约）。

硬性契约：
  - 选择器：#<id> 或 XPath；命中数 != 1 → 非零退出并列出候选节点
  - **盲选拒绝（I-064）**：`#id` 与语义无关联，凭编号猜测会改错元素——
    `#id` 选择器**必须**附带 `--expect-attr` / `--expect-text` 至少一条元数据断言，
    断言不符 → 非零退出并回显命中元素实况（tag/id/title/文本头 60 字）；
    显式确认盲选用 `--allow-guess`（不推荐，输出留痕）
  - 断言不符 → 拒绝且不落盘（目标元素原样保留）
  - 禁止用 text.replace() 处理结构化文档
  - 解析 = 严格 XML（well-formed 强制）；语法错误修复入口：xml_lint.py --fix
  - **已知例外**：set-inner / insert-* 的片段实参用 lxml.html 宽容解析
    （片段需容忍 HTML 形态），与主文档的严格全链口径不完全一致；
    写回后由文档级 verify 兜底把关（实现改造超出本次范围，仅显式声明）。

语义陷阱（AC-D 事故根源——三个「替换」语义完全不同，选错即覆盖）：
   replace-text   = 整元素**直接文本**替换（写入 target.text；含子元素的块直接拒绝）
   set-inner      = 整元素**内部**重写（清除全部现有子元素与文本后写入片段）
   replace-substr = **文本节点内子串**替换（结构零改动，全部出现处替换并报告次数）

操作（OP）语义（值语义标注：【标记】=HTML 片段；【字面】=纯文本，--as-text 生效）：
  replace-text 新文本       改元素直接文本【字面】（含子元素的块 → 拒绝，用 set-inner）
  replace-substr OLD NEW    文本节点内子串替换【字面】（element.text + 各子元素 tail，
                            结构零改动；全部出现处替换并报告次数；零命中 → 拒绝；
                            --count N 校验实际替换次数必须等于 N）。
                            **匹配语义 = 单一文本节点**（TK-0016）：跨内联标签
                            （code/strong 等）边界的写法一律零命中——错误回显里的
                            \n 是元素边界的呈现形式，不可作为匹配字符；跨标签
                            整体重写走 set-inner。选择器侧对应陷阱：定位含内联
                            标签的段落用字符串值 contains(.,'…')，勿用
                            contains(text(),…)（只查元素首个文本节点，跨节点必失败）
  set-attr KEY VALUE        改元素属性（或 --attr KEY VALUE）
  set-meta KEY [VALUE]     **doc 级**：head meta ↔ doc-meta 双写同步（忽略 --select）；
                           空值=双侧删除；必备键（doc-id/format/status）拒删
  set-inner "<p>…</p>"     整体重写元素内部 HTML【标记】；--as-text → 字面文本：
                           清空全部子元素后 target.text = 值（保留元素与属性）
  insert-before/after "<tag id='…'>…</tag>"   插入【标记】（新元素必须带 id）；
                           --as-text → 插入字面文本节点：lxml 无独立文本节点 API，
                           实现为包一层 --wrap TAG（默认 <p>）的元素再插入
                           （落盘形态 <p>字面文本</p>，紧邻目标前/后）
  insert-inside / append-inside "<tag id='…'>…</tag>"   插入【标记】（新元素必须带 id）；
                           --as-text → 字面文本追加到目标内部末尾（最后子元素的
                           tail，无子元素则 target.text）；insert-inside 与
                           append-inside 在 --as-text 下语义相同（取实现简单且
                           可预期的形态：内部末尾纯文本，不新包元素）

值来源（可与上述 OP 组合；默认取位置参数 value）：
  --from-file <路径>        值改从文件读取（encoding=utf-8，全文作为值）；
                            与位置 value 互斥（同给 → 报错 exit 2）
  --stdin                   值改从标准输入读取（encoding=utf-8）；
                            与位置 value 互斥（同给 → 报错 exit 2）
  两者仅支持单值 OP（replace-text / set-inner / insert-* / append-inside），
  多值 OP（replace-substr / set-attr / set-meta）使用即报错 exit 2（fail-loud）。

转义规则（set-inner / insert-* 系列的值）：
  - 默认【标记】模式：值是 HTML 片段，字面 `<` 必须写 `&lt;`、`&` 必须写 `&amp;`；
  - --as-text：值是字面纯文本，工具负责转义（lxml 赋值/序列化自动转义），
    值中一切字符按字面处理，用户零转义（严格性不降：落盘仍经转义 + 写回复验）；
  - --as-text 与 --expect-attr/--expect-text 断言闸、--no-verify、--dry-run 正交。

用法示例：
  # 标准编辑（断言目标 = 防猜错 id，I-064）
  doc_edit.py --file a.html --select "#decision-adapter" \
      --expect-attr topic=adapter --expect-text "探测已证" replace-text "新结论"
  # 改属性
  doc_edit.py --file a.html --select "#decision-adapter" \
      --expect-attr status=draft set-attr status final
  # 改元数据：set-meta 是 doc 级双写（用 #doc + doc-id 断言）
  doc_edit.py --file a.html --select "#doc" --expect-attr doc-id=50_01 \
      set-meta status superseded
  # 子串替换（AC-D 语义陷阱的正确出口；与 I-064 断言闸叠加是推荐序列）
  doc_edit.py --file a.html --select "#decision-adapter" \
      --expect-text "探测已证" replace-substr "旧结论" "新结论"
  # 重写元素内部 / 插入 / 删除（均需断言或 --allow-guess）
  doc_edit.py --file a.html --select "#fact-01" --expect-text "事实" \
      set-inner "<p>新内容</p>"
  doc_edit.py --file a.html --select "#sec-2" --expect-attr title=结论 \
      insert-after "<note id='note-1'>x</note>"
  doc_edit.py --file a.html --select "#note-1" --allow-guess delete
  # 漂移文件修复模式（--no-verify 降级入口与写回校验；仍需断言）
  doc_edit.py --file a.html --select "#doc" --expect-attr doc-id=50_01 \
      --no-verify set-meta status active
  # 试跑（不落盘）
  doc_edit.py --file a.html --select "#x" --allow-guess set-attr status final --dry-run
   # 写字面文本（免转义）：值含 < & 引号等全部按字面落盘（工具自动转义）
   doc_edit.py --file a.html --select "#fact-01" --expect-text "事实" \
       set-inner "x < y && z > 0" --as-text
   # 值从文件/标准输入读取（治 shell 层转义/引号地狱；可与 --as-text 组合）
   doc_edit.py --file a.html --select "#fact-01" --expect-text "事实" \
       set-inner --from-file snippet.html
   echo '代码示例: a < b' | doc_edit.py --file a.html --select "#fact-01" \
       --expect-text "事实" set-inner --stdin --as-text

行为细节：
  - 写回前自动跑结构校验（--no-verify 关）；写回为原子替换（临时文件+rename）
  - 删除元素时 tail 文本并入前兄弟/父，不丢失
  - set-attr 非法参数组合 / replace-text 多余参数 → 报错不崩溃
"""


from __future__ import annotations

import argparse
import sys
from pathlib import Path

# P0-3：脚本/包两模式都可解析 engines.*（hook 直跑该文件）
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from engines.doc_gate.html_doc_lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    check_id_grammar,
    check_meta,
    parse_structured,
    select_unique,
    write_doc,
)

OPS = ("replace-text", "replace-substr", "set-attr", "set-meta", "set-inner",
       "insert-before", "insert-after", "insert-inside", "append-inside",
       "delete")

# --as-text 作用域：值按字面纯文本处理（工具负责转义），见模块 docstring
AS_TEXT_OPS = ("set-inner", "insert-before", "insert-after", "insert-inside",
               "append-inside")
# --from-file/--stdin 作用域：单值 OP（多值 OP 的参数结构不适合整块替换）
SINGLE_VALUE_OPS = ("replace-text",) + AS_TEXT_OPS


def main() -> int:
    p = argparse.ArgumentParser(description="结构化 HTML fail-loud 编辑器")
    p.add_argument("--file", required=True)
    p.add_argument("--select", required=True, help="#id 或 XPath；必须恰好命中 1 个")
    p.add_argument("op", choices=OPS)
    p.add_argument("value", nargs="*", default=[], help="op 参数")
    p.add_argument("--attr", help="set-attr 的属性名（也可用 value[0]=名 value[1]=值）")
    p.add_argument("--no-verify", action="store_true", help="写回前跳过结构校验")
    p.add_argument("--dry-run", action="store_true")
    # I-064（owner 指令）：凭编号猜 id 是真实事故根源——#id 选择器必须附带
    # 元数据断言（--expect-attr k=v 可多次 / --expect-text 子串），任一不符即拒。
    p.add_argument("--expect-attr", metavar="K=V", action="append", default=[],
                   help="目标元素元数据断言（可多次）：属性必须等于值")
    p.add_argument("--expect-text", metavar="子串", action="append", default=[],
                   help="目标元素文本特征断言（可多次）：文本必须含该子串")
    p.add_argument("--allow-guess", action="store_true",
                   help="逃生口：显式确认本轮是盲选（不推荐，留痕在输出）")
    p.add_argument("--count", type=int, metavar="N",
                   help="replace-substr 专用：实际替换次数必须等于 N，否则拒绝不落盘")
    # 转义便利化：--as-text 值=字面纯文本（工具转义，用户零转义）；
    # --from-file/--stdin 值来源改道（治 shell 层转义/引号地狱）
    p.add_argument("--as-text", action="store_true",
                   help="值是字面纯文本而非标记：工具负责转义（lxml 自动），"
                        f"零转义；仅 {'/'.join(AS_TEXT_OPS)} 支持")
    p.add_argument("--wrap", metavar="TAG", default=None,
                   help="--as-text 下 insert-before/after 专用：字面文本节点的"
                        "包裹元素标签（默认 p；lxml 无独立文本节点 API）")
    p.add_argument("--from-file", metavar="路径", default=None,
                   help="值改从文件读取（utf-8 全文）；与位置 value 互斥")
    p.add_argument("--stdin", action="store_true",
                   help="值改从标准输入读取（utf-8）；与位置 value 互斥")
    args = p.parse_args()

    if getattr(args, "count", None) is not None and args.op != "replace-substr":
        print("❌ --count 仅 replace-substr 支持（P2-3 审计：静默忽略违背 fail-loud）")
        return 2

    # ── 转义便利化参数的 fail-loud 校验（非法组合一律 exit 2，不静默忽略）──
    if args.as_text and args.op not in AS_TEXT_OPS:
        if args.op == "replace-text":
            print("❌ --as-text 对 replace-text 无意义：replace-text 本身就是字面"
                  "文本语义（写入文本节点，自动转义）")
        else:
            print(f"❌ --as-text 仅 {'/'.join(AS_TEXT_OPS)} 支持，"
                  f"不支持 {args.op}")
        return 2
    # P2-1 审计修复：default 改 None——显式 --wrap p 与缺省可区分（不静默忽略）
    if args.wrap is not None and not (args.as_text and args.op in
                                      ("insert-before", "insert-after")):
        print("❌ --wrap 仅 --as-text + insert-before/insert-after 支持"
              "（字面文本节点的包裹元素）")
        return 2
    # P2-2 审计修复：拒绝命名空间标签（{urn:x}y / ns:y）——lxml 会静默按 URI 解析
    if args.wrap is not None and ("{" in args.wrap or ":" in args.wrap):
        print(f"❌ --wrap 不接受命名空间标签: {args.wrap}")
        return 2
    wrap = args.wrap or "p"
    if args.from_file and args.stdin:
        print("❌ --from-file 与 --stdin 互斥：值来源只能有一个")
        return 2
    if (args.from_file or args.stdin) and args.op not in SINGLE_VALUE_OPS:
        print(f"❌ --from-file/--stdin 仅单值 OP（{'/'.join(SINGLE_VALUE_OPS)}）"
              f"支持，不支持 {args.op}")
        return 2
    if args.stdin and args.value:
        print("❌ --stdin 与位置参数 value 互斥：值来源只能有一个")
        return 2
    if args.from_file and args.value:
        print("❌ --from-file 与位置参数 value 互斥：值来源只能有一个")
        return 2
    if args.from_file:
        ffp = Path(args.from_file)
        if not ffp.is_file():
            print(f"❌ --from-file 文件不存在: {ffp}")
            return 2
        try:  # P1-1 审计修复：裸 read_text 的 UnicodeDecodeError/OSError → fail-loud exit 2
            args.value = [ffp.read_text(encoding="utf-8")]
        except (UnicodeDecodeError, OSError) as e:
            print(f"❌ --from-file 读取失败: {ffp}（{e}）")
            return 2
    elif args.stdin:
        args.value = [sys.stdin.read()]
    if (args.from_file or args.stdin) and args.value == [""]:
        print("❌ 值来源（--from-file/--stdin）读入为空，拒绝执行（fail-loud）")
        return 2

    fp = Path(args.file)
    if not fp.is_file():
        print(f"❌ 文件不存在: {fp}")
        return 2

    doc = parse_structured(fp)
    entry_errs = check_meta(doc) + check_id_grammar(doc)
    if entry_errs:
        # P1-1 审计修复：双写漂移的中间态文件原先是「编辑入口即拒」→ 永远无法用
        # 工具修复。--no-verify 时降级为警告放行（用于修复）；doc.root 缺失仍拒绝。
        if doc.root is None:
            print(f"❌ {fp.name} 不可解析，无法编辑")
            return 2
        if args.no_verify:
            print(f"⚠️ {fp.name} 结构校验不过（--no-verify 放行，用于修复）：")
            for e in entry_errs:
                print(f"  - {e}")
        else:
            print(f"❌ {fp.name} 当前结构校验不过，先修复再编辑（或 --no-verify 进入修复模式）：")
            for e in entry_errs:
                print(f"  - {e}")
            return 2

    # P1-2 审计修复：//*[@id='x'] 与 #x 同义——归一化后走同一断言闸，堵 XPath 绕过；
    # 带真实谓词的语义 XPath（如 //decision[@topic='x']）不受此限（本身即语义定位）。
    import re as _re
    m = _re.fullmatch(r"\*\*\[@id=['\"]([^'\"]+)['\"]\]", args.select.strip())
    selector = f"#{m.group(1)}" if m else args.select

    def _text_of(el) -> str:
        # P2-2 审计修复：段落化拼接（元素边界插 \n）——防跨元素越界误匹配
        return "\n".join(t for t in el.itertext() if t.strip())

    def _text_head(el) -> str:
        return _text_of(el).strip()[:60]

    def _desc(el) -> str:
        return (f"<{el.tag} id={el.get('id')!r} title={el.get('title')!r}> "
                f"文本头：{_text_head(el)!r}")

    def _fail(msg: str) -> int:
        print(f"❌ {msg}")
        print(f"   命中元素实况：{_desc(target)}")
        return 1

    try:
        target = select_unique(doc.root, selector)
    except ValueError as e:
        print(f"❌ {e}")
        return 1

    # ── I-064 目标断言（fail-loud：猜错 id 必须在这里死，而不是落盘后抽查发现）──
    if selector.startswith("#"):
        if args.allow_guess:
            # P2-1 审计修复：逃生口留痕落盘（管道 capture 也能事后审计）
            try:
                log_dir = Path(args.file).resolve().parent.parent / ".governance"
                log_dir.mkdir(parents=True, exist_ok=True)
                with (log_dir / "allow-guess.log").open("a", encoding="utf-8") as lg:
                    import datetime
                    lg.write(f"{datetime.datetime.now():%F %T} "
                             f"{args.file} {selector} {args.op}\n")
            except Exception as _exc:
                print(f"⚠️ allow-guess 留痕失败: {_exc}", file=sys.stderr)
        if not args.expect_attr and not args.expect_text and not args.allow_guess:
            return _fail("盲选拒绝: #id 与语义无关联，凭编号猜测正是 I-064 事故根源。"
                         "请附带 --expect-attr/--expect-text，或 --allow-guess 显式确认")
        for kv in args.expect_attr:
            k, _, v = kv.partition("=")
            if target.get(k) != v:
                return _fail(f"断言不符: --expect-attr {k}={v!r}，"
                             f"实际 {target.get(k)!r}")
        for substr in args.expect_text:
            if substr not in _text_of(target):
                return _fail(f"断言不符: --expect-text {substr!r} 不在目标文本中")

    desc = ""
    if args.op == "replace-text":
        if not args.value:
            print("❌ replace-text 需要新文本参数")
            return 2
        # S4 审计修复 + AC-D 三分诊断：replace-text 只写 target.text，若节点有
        # 子元素，旧子树原样保留 + 新文本混入 = 静默部分替换。拒绝并给出三分
        # 诊断（真实事故：操作者要子串替换却误用 replace-text 造成覆盖）。
        if len(target):
            print("❌ replace-text 是整元素文本替换语义（将清除全部现有文本）。"
                  f"目标节点含 {len(target)} 个子元素，你的意图可能是：")
            print("   → 子串替换：replace-substr \"旧\" \"新\"")
            print(f"   → 整体重写内部：set-inner \"…\"（当前将清除 {len(target)} 个子元素）")
            print("   → 写字面文本（免转义）：加 --as-text")
            return 1
        desc = f"text: {args.value[0][:50]}..."
        target.text = args.value[0]
    elif args.op == "replace-substr":
        # AC-D 根治：子串替换只作用于文本节点（目标**子树**内所有文本节点，注释/PI 跳过），
        # 结构零改动。零命中 fail-loud；命中则全部出现处替换并报告次数。
        if len(args.value) < 2:
            print("❌ replace-substr 需要 OLD NEW 两个参数")
            return 2
        old, new = args.value[0], args.value[1]
        if not old:
            print("❌ replace-substr 的 OLD 不能为空串")
            return 2
        total = 0
        # P2-1/P2-2 审计修复：全深度（target.iter() 含全部后代）——嵌套同词不再
        # 部分替换；跳过注释/PI（注释不是「文本」，篡改批注超出子串替换语义）。
        # 语义口径：目标**子树**内所有元素的 text/tail 文本节点。
        for node in target.iter():
            if not isinstance(getattr(node, "tag", None), str):
                continue  # comment / PI
            for attr in ("text", "tail"):
                txt = getattr(node, attr)
                if txt and old in txt:
                    total += txt.count(old)
                    setattr(node, attr, txt.replace(old, new))
        if total == 0:
            # TK-0016：零命中错误增强——回显的 \n 是元素边界的**呈现形式**而非
            # 可匹配字符，照回显构造带 \n 的匹配串必然再失败（实际会话误试 ≥4 次）
            print(f"❌ replace-substr 零命中：{old!r} 不在目标子树任何**单一"
                  f"文本节点**中，未落盘。")
            print(f"   目标子树全文（\\n = 元素边界呈现符，**不可**作为匹配字符）："
                  f"{_text_of(target)!r}")
            # 跨边界诊断：OLD 是否在「字符串值」（跨节点拼接归一）中出现
            joined = " ".join("".join(target.itertext()).split())
            if old in joined or old in "".join(joined.split()):
                print("   诊断：OLD 在元素的序列化文本（字符串值）中**存在**——"
                      "即匹配跨了内联标签边界（code/strong 等），而 replace-substr"
                      " 只在单一文本节点内匹配（结构零改动语义）")
            print("   出路：① 把 OLD 缩到单一文本节点内（按标签切开的各段分别替换）；"
                  "② 跨标签整体重写用 set-inner（标记模式需转义 < &，字面文本加"
                  " --as-text）；③ XPath 定位含内联标签的段落用字符串值 "
                  "contains(.,'…')，勿用 contains(text(),…)（后者只查元素首个"
                  "文本节点，跨节点必失败）")
            return 1
        if args.count is not None and total != args.count:
            print(f"❌ replace-substr 拒绝执行：实际替换次数 {total} != --count "
                  f"{args.count}，未落盘。")
            print(f"   命中元素实况：{_desc(target)}")
            return 1
        desc = f"子串替换 {old[:30]!r} → {new[:30]!r}（共 {total} 处）"
    elif args.op == "set-attr":
        # M6 审计修复：两种形态（--attr NAME 值 / value: NAME 值），不合法组合报错不崩溃
        if args.attr:
            name = args.attr
            val = args.value[0] if args.value else None
        else:
            name = args.value[0] if len(args.value) >= 2 else None
            val = args.value[1] if len(args.value) >= 2 else None
        if not name or val is None:
            print("❌ set-attr 需要 --attr NAME 和值（或 value: NAME VALUE）")
            return 2
        desc = f"@{name}: {target.get(name)!r} → {val!r}"
        target.set(name, val)
    elif args.op == "set-meta":
        # P1-1 审计修复：head meta ↔ doc-meta 双写字段无法用 set-attr 单侧修改
        #（单侧必被一致性校验拒绝，另一侧又进不了编辑入口 = 自死锁）。
        # set-meta 是 doc 级操作：忽略 --select，同时改两侧；空值=双侧删除。
        if not args.value:
            print("❌ set-meta 需要 KEY VALUE（或仅 KEY 表示删除）")
            return 2
        from engines.doc_gate.html_doc_lib import REQUIRED_HEAD_META
        key = args.value[0]
        val = args.value[1] if len(args.value) > 1 else ""
        if not val and key in REQUIRED_HEAD_META:
            print(f"❌ set-meta 拒绝删除必备字段 '{key}'（{REQUIRED_HEAD_META}）；"
                  f"如需退役请改 status=superseded")
            return 2
        head = doc.root.find("head")
        if head is None:
            print("❌ 找不到 <head>，无法写 meta")
            return 2
        # head 侧（DOC-023 复审 P2-A：删全部同名再插唯一——lxml find() 只改第一个，
        # 物理重复残留会让 check_meta 字典后值覆盖失明，漂移永不收敛）
        removed = 0
        for m in list(head.iterfind("meta")):
            if m.get("name") == key:
                head.remove(m)
                removed += 1
        if val:
            meta = head.makeelement("meta", {"name": key, "content": val})
            head.append(meta)
        # 同步 parse_structured 的 head_meta 缓存字典——check_meta 比对的是它，
        # 只改元素不改缓存 = 写回校验永远误报漂移（DOC-022 执行期发现）
        if val:
            doc.head_meta[key] = val
        else:
            doc.head_meta.pop(key, None)
        # doc-meta 侧
        if doc.doc_meta is not None:
            if val:
                doc.doc_meta.set(key, val)
            elif doc.doc_meta.get(key) is not None:
                del doc.doc_meta.attrib[key]
        desc = f"meta[{key}] = {val!r}（head+doc-meta 双写，清除重复 {removed} 条）"
    elif args.op == "set-inner":
        if not args.value:
            print("❌ set-inner 需要 HTML 片段参数（或 --from-file/--stdin/--as-text）")
            return 2
        if args.as_text:
            # 字面纯文本语义：清空全部子元素后写 target.text，lxml 序列化时自动
            # 转义（< → &lt; 等）——严格性不降，写回复验照跑。保留元素与属性。
            desc = f"inner ← 字面文本 {args.value[0][:50]!r}（--as-text）"
            for child in list(target):
                target.remove(child)
            target.text = args.value[0]
        else:
            desc = f"inner ← {args.value[0][:50]}..."
            import lxml.html as _lh
            wrapper = _lh.fragment_fromstring(f"<div>{args.value[0]}</div>")
            for child in list(target):
                target.remove(child)
            target.text = wrapper.text
            for child in wrapper:
                target.append(child)
    elif args.op in ("insert-before", "insert-after", "insert-inside",
                     "append-inside"):
        if not args.value:
            print(f"❌ {args.op} 需要 HTML 片段参数（或 --from-file/--stdin/--as-text）")
            return 2
        if args.as_text:
            text = args.value[0]
            if args.op in ("insert-before", "insert-after"):
                # lxml 无独立文本节点 API：字面文本实现为包一层 --wrap 元素再插入
                # （落盘形态 <p>字面文本</p>，紧邻目标前/后；文本经序列化自动转义）
                try:
                    node = target.makeelement(wrap, {})
                except ValueError as e:
                    print(f"❌ --wrap 标签名非法: {wrap!r}（{e}）")
                    return 2
                node.text = text
                desc = (f"{args.op} ← 字面文本包 <{wrap}>："
                        f"{text[:40]!r}（--as-text）")
                if args.op == "insert-before":
                    target.addprevious(node)
                else:
                    target.addnext(node)
            else:
                # insert-inside / append-inside 在 --as-text 下语义相同（实现简单
                # 且可预期）：字面文本追加到目标内部末尾（最后子元素 tail 或
                # target.text），不新包元素
                desc = (f"{args.op} ← 字面文本追加到内部末尾："
                        f"{text[:40]!r}（--as-text）")
                if len(target):
                    last = target[-1]
                    last.tail = (last.tail or "") + text
                else:
                    target.text = (target.text or "") + text
        else:
            import lxml.html as _lh
            nodes = _lh.fragment_fromstring(
                f"<div>{args.value[0]}</div>").getchildren()
            if not nodes:
                print("❌ 片段未产生可插入节点")
                return 2
            desc = f"{args.op} ← {args.value[0][:50]}..."
            if args.op == "insert-before":
                for n in nodes:
                    target.addprevious(n)
            elif args.op == "insert-after":
                for n in reversed(nodes):
                    target.addnext(n)
            else:  # inside / append
                for n in nodes:
                    target.append(n)
    elif args.op == "delete":
        desc = f"删除 <{target.tag} id={target.get('id')!r}>"
        # P2-e：tail 并入前兄弟/父文本，避免连带丢失尾随文本
        tail = target.tail
        parent = target.getparent()
        prev = target.getprevious()
        if tail:
            if prev is not None:
                prev.tail = (prev.tail or "") + tail
            else:
                parent.text = (parent.text or "") + tail
        parent.remove(target)

    # 写回前校验（结构 + 新增 id 的 grammar）
    errs = [] if args.no_verify else (
        check_meta(doc) + check_id_grammar(doc))
    if errs:
        print("❌ 修改后结构校验失败，未写回：")
        for e in errs:
            print(f"  - {e}")
        return 1

    if args.dry_run:
        print(f"🔍 dry-run（未写回）: {args.select} {args.op} — {desc}")
        return 0

    write_doc(doc.tree, fp)
    print(f"✅ {fp.name}: {args.select} {args.op} — {desc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
