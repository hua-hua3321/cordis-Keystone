#!/usr/bin/env python3
"""check_agents_preservation — AGENTS.md 内容保全不变量（TK-0059②，PIPE-8）。

事故形态（owner 2026-10-08/09 两条明令 + 两次真实踩坑）：AGENTS.md 是各项目
AI 的导航真源，自动改写/瘦身曾把项目独有内容静默吃掉——
- R4：`memory-extract-scan` 段被压缩致信息丢失（审计留痕句被删）；
- R6：裸散文尾巴被 `\\Z` 兜底连吃（26.8% 静默落盘）；
- 「为留余量删事实」：为让文件变小而删掉条款正文。

不变量（**diff 级**，最窄白名单）：一份 AGENTS.md 的自动变更**只允许**改动
两类区域——

1. canonical 标记块：`<!-- central-governance:clause:<名>:start/end -->`
   之间的正文（真源 templates/AGENTS-clauses-canonical.md，同步器可改）；
2. 指针节：以标题开头、正文短且含 `.governance/clauses/` 指针的节
   （TK-hypit-0003 指针形态，指针目标可在瘦身时改写）。

**其他任何行的变化 = ERROR**：marker 外被删/被改的行（含「为留余量删事实」）
一条都不放过。**唯一判据（P2④ 订正，与实现一致）**：事实行被移出项目自治面
（离开 canonical 面）即算**丢失**——「搬进条款区/指针区」不是保全。R4 追加：
允许区（canonical 条款块 + 指针节）**内部**也不再免检——区内行做「净减 +
指针锚丢失」判定（`zone_shape_violations`），删义务触发器/删末行即红。

判据（全部机械、逐行）：
- 区域外行集合（canonical lines）做双向集合差：旧有新无且新文本任何位置都
  找不到该行 → ERROR（丢失）；新有旧无且旧文本任何位置都找不到该行 → ERROR
  （凭空新增，非 canonical 同步产物）。
- 区域内外判定的算法：把两份文本中**允许区内的非空行**各从多重集合里扣掉
  （这些行本就可改）；剩下的是 canonical lines。

接入（真实入口，P2⑤ 订正）：引擎 `engines/check_agents_preservation.py`
（CLI：git 模式/文件对模式）+ 钩子包装
`hooks/scripts/common/check-agents-preservation.sh`（pre-commit `--staged`）；
中央同步器/sync 写盘后校验共用同一 `check_preservation()`。

P2⑬ 人工批准通道：仓库 `.governance/preservation-allowlist.json` 可显式登记
`{"<相对路径>": "<理由>"}`——该文件的 AGENTS.md 改写豁免保全判定（**理由必填**，
空理由不生效）。用于本仓合规维护（如脚本/目录速查更新），不再只剩 HOOKS_SKIP
这一条无留痕旁路。

用法（库）：
    from engines.check_agents_preservation import check_preservation
    violations = check_preservation(old_text, new_text, label="AGENTS.md")
退出码（CLI）：0 = 无违规；1 = 存在违规；2 = 参数/环境错误。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# canonical 标记块（与 sync_agents_clauses.CLAUSE_RE 同源形态）
MARKER_RE = re.compile(
    r"<!--\s*central-governance:clause:([\w-]+):start\s*-->"
    r"(.*?)"
    r"<!--\s*central-governance:clause:\1:end\s*-->", re.S)

# 指针节判据（TK-hypit-0003）：正文短 + 含指向 .governance/clauses/ 的指针。
# TK-central-governance-0076③：判据单源于 `engines/lib/agents_pointer.py`，
# 阈值常量显式命名 `POINTER_SECTION_MAX_LINES`（=8，与块级形态阈值 4 **异名
# 异值**——语义不同：本处是 diff 级白名单的「指针节」识别上界，不判条款
# 可达性、不触发 SKIP）。单源化必须**行为等价**：取值与判定逻辑一字不改。
# sys.path 自举：本引擎可被 `<repo>/engines/` 外的调用方（pre-commit 钩子以
# 文件路径直跑）加载，需保证 `engines` 包可导入。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engines.lib.agents_pointer import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    POINTER_REF,
    POINTER_SECTION_MAX_LINES,
)

HEADING_RE = re.compile(r"^#{1,6}\s")
# R4 P0-2：显式指针区收边标记（可选；无标记时区止于**下一个任意级标题**）。
POINTER_END_RE = re.compile(r"^<!--\s*pointer:end\s*-->\s*$")


@dataclass
class Zone:
    """一处允许变更的区域（行号区间，1-based 闭区间）。"""

    kind: str          # clause / pointer
    name: str
    start: int
    end: int
    lines: list[str] = field(default_factory=list)


def split_lines(text: str) -> list[str]:
    """文本 → 行表（去尾换行；`\\r` 归一，避免 CRLF 假 diff）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def clause_zones(lines: list[str]) -> tuple[list[Zone], list[str]]:
    """标记块的允许区（含标记行本身——标记行随同步增删）。

    返回 (zones, errors)；未闭合标记 → error（畸形形态禁静默放过）。"""
    text = "\n".join(lines)
    zones: list[Zone] = []
    for m in MARKER_RE.finditer(text):
        start_line = text.count("\n", 0, m.start()) + 1
        end_line = text.count("\n", 0, m.end()) + 1
        zones.append(Zone("clause", m.group(1), start_line, end_line,
                          lines[start_line - 1:end_line]))
    # 未闭合标记检测（成对计数）
    starts = len(re.findall(r"central-governance:clause:[\w-]+:start", text))
    ends = len(re.findall(r"central-governance:clause:[\w-]+:end", text))
    errors: list[str] = []
    if starts != ends:
        errors.append(
            f"canonical 标记不成对（start={starts} end={ends}）——畸形块"
            "（同步器会先剥孤立标记；本闸拒绝在畸形态下判保全）")
    return zones, errors


def pointer_zones(lines: list[str]) -> list[Zone]:
    """指针节允许区：标题行起，到**下一个任意级标题**或显式
    `<!-- pointer:end -->` 止；**禁止 EOF 兜底**（R4 P0-2）。

    R4 P0-2 事故形态（功能性失效，最严重）：旧实现两处叠加成「免检自由
    删除区」——① `j = len(lines)` 的 EOF 兜底把「文件末尾到 EOF 的所有内容」
    都划进允许区；② `canonical_lines` 把允许区内行**整体排除**出保全集合。
    于是末节指针区内的任意行删除都不进判定面：真实 `hypit/AGENTS.md` 删末行
    /删整节「义务触发器」4 行 → GREEN；对全部 16 注册项目删同 4 行 → 16/16
    全绿（violations=0）。本版：

    - 收边：区只到**下一个任意级标题**，或显式 `<!-- pointer:end -->`，或
      **文件末尾的紧邻收尾**（tail）——但 tail 不是通用 EOF 兜底：仅当该节
      **短**（非空行 ≤ POINTER_SECTION_MAX_LINES）**且确实含 `.governance/clauses/`
      指针锚**时才算允许区。旧实现是无条件 `j = len(lines)`，把文件末尾到 EOF
      的全部内容都吞进允许区（未锚定的长尾巴也免检）。未锚定的尾巴一律回到
      canonical（删除即红）；
    - zone 内行不再无条件豁免：`zone_shape_violations` 对每个区内做
      「净减 + 指针锚丢失」判定（允许改写为等价指针行，禁止行数净减）。

    P2⑥：围栏代码块（``` / ~~~）内的 `#` 行不算标题（旧 HEADING_RE 逐行匹配，
    会把代码块里的 `# 注释` 当标题切段）。
    """
    headings = _heading_positions(lines)
    heading_idx = {i for i, _ in headings}
    zones: list[Zone] = []
    n = len(lines)
    for i, _level in headings:
        j = n
        bounded = False
        for k in range(i + 1, n):
            if POINTER_END_RE.match(lines[k]):
                j = k + 1          # 显式结束标记行本身也归本区
                bounded = True
                break
            if k in heading_idx:
                j = k              # 任意级标题 = 硬边界
                bounded = True
                break
        body = [ln for ln in lines[i:j] if ln.strip()]
        if not bounded:
            # tail（无后续标题/结束标记）：**仅**短 + 含指针锚才算区；
            # 否则不成立（未锚定尾巴回归 canonical，删除即红）。
            if not (len(body) <= POINTER_SECTION_MAX_LINES
                    and any(POINTER_REF in ln for ln in body)):
                continue
        if len(body) <= POINTER_SECTION_MAX_LINES and any(
                POINTER_REF in ln for ln in body):
            zones.append(Zone("pointer", lines[i].strip("# ").strip(),
                              i + 1, j))
    return zones


def zone_shape_violations(label: str, old_lines: list[str],
                          new_lines: list[str],
                          old_zones: list[Zone],
                          new_zones: list[Zone]) -> list[str]:
    """R4 P0-2：允许区**形态守恒**判定——区内行不得净减。

    允许区（canonical 条款块 + 指针节）里的行不再是无条件豁免。判据刻意
    只取**可机械证伪且有唯一解释**的那些，避免把「合法改写」误伤成违规：

    - **净减**：同一区（kind+name 配对）非空行数 `new < old` → ERROR
      （净减少即「为留余量删事实」的区内变体；纯行数增加=新增说明，放行）；
    - **锚点丢失**：指针区原含 `.governance/clauses/` 指针行，新区内该
      指针形态整体消失（`POINTER_REF` 不再出现）→ ERROR（指针目标被删，
      该节失去存在意义）。
    - 区整体消失（指针区）→ ERROR。

    允许（**不**报红）：把区内某行**改写成等价指针行**（行数不减、指针锚
    仍在）；纯正文/格式更新（行数不减）。**如实边界**：「行数持平的一换一
    改写」在本判据下放行——那是「改写」不是「删除」，真正的删除会把行数
    压下去；确实需要「改写即逐字留痕」的场景由 canonical 区外判定兜底。
    """
    viols: list[str] = []
    old_by_key = {(z.kind, z.name): z for z in old_zones}
    new_by_key = {(z.kind, z.name): z for z in new_zones}
    for key, oz in old_by_key.items():
        nz = new_by_key.get(key)
        label_zone = f"{key[0]}:{key[1]}"
        if nz is None:
            if key[0] == "pointer":
                viols.append(f"{label}: 指针区「{key[1]}」整体消失——"
                             "允许区只许改写，不许删除（R4 P0-2）")
            continue
        old_body = [ln for i, ln in enumerate(old_lines)
                    if oz.start - 1 <= i < oz.end and ln.strip()]
        new_body = [ln for i, ln in enumerate(new_lines)
                    if nz.start - 1 <= i < nz.end and ln.strip()]
        if key[0] == "pointer" and any(POINTER_REF in ln for ln in old_body) \
                and not any(POINTER_REF in ln for ln in new_body):
            viols.append(
                f"{label}: 指针区「{label_zone}」的指针锚丢失——"
                f"`{POINTER_REF}` 形态在新区内不再出现（R4 P0-2）")
        if len(new_body) < len(old_body):
            viols.append(
                f"{label}: 允许区「{label_zone}」行数净减"
                f"（{len(old_body)} → {len(new_body)}）——允许改写为等价指针行，"
                "禁止净减（R4 P0-2：区内行不再免检）")
    return viols


def _heading_positions(lines: list[str]) -> list[tuple[int, int]]:
    """返回 [(0-based 行号, 级别)]——跳过围栏代码块内的 `#` 行（P2⑥）。"""
    out: list[tuple[int, int]] = []
    fence: str | None = None
    for i, ln in enumerate(lines):
        stripped = ln.lstrip()
        if fence is None:
            m = re.match(r"^(```+|~~~+)", stripped)
            if m:
                fence = m.group(1)[0]
                continue
            hm = re.match(r"^(#{1,6})\s", ln)
            if hm:
                out.append((i, len(hm.group(1))))
        else:
            if re.match(r"^" + re.escape(fence) + r"{3,}\s*$", stripped):
                fence = None
    return out


def allowed_lines(lines: list[str], zones: list[Zone]) -> Counter:
    """允许区内**非空**行的多重集合（这些行本就可改，不参与保全判定）。"""
    c: Counter = Counter()
    for z in zones:
        for i in range(z.start - 1, min(z.end, len(lines))):
            if lines[i].strip():
                c[lines[i]] += 1
    return c


def canonical_lines(lines: list[str], zones: list[Zone]) -> Counter:
    """区域外非空行（canonical lines）——保全判定的对象。"""
    out: Counter = Counter()
    for i, ln in enumerate(lines):
        if not ln.strip():
            continue
        if any(z.start - 1 <= i < z.end for z in zones):
            continue
        out[ln] += 1
    return out


def check_preservation(old_text: str, new_text: str,
                       label: str = "AGENTS.md") -> list[str]:
    """diff 级不变量检查；返回违规清单（空 = 通过）。

    白名单即「两者归一后必须**逐行相等**」——归一 = 把允许区（canonical
    标记块 + 指针节）内的非空行整体抠掉：

    - 旧 canonical 行在新 canonical 面消失 → ERROR（内容丢失，含「为留余量
      删事实」形态；事实被搬进条款区同样算丢失——它离开了项目自治面）；
    - 新 canonical 行凭空出现（旧 canonical 面没有）→ ERROR；
    - 旧的条款标记块在新区消失（块名集合变小）→ ERROR（整块静默删除）；
    - 标记不成对 / 解析错误 → ERROR。
    """
    old_lines, new_lines = split_lines(old_text), split_lines(new_text)
    old_zones, old_err = clause_zones(old_lines)
    new_zones, new_err = clause_zones(new_lines)
    old_zones += pointer_zones(old_lines)
    new_zones += pointer_zones(new_lines)
    violations = [f"{label}: {e}" for e in (old_err + new_err)]
    # 基线块集合收缩 = 静默删块（条款块只允许改内容，不允许整块消失）
    old_blocks = {z.name for z in old_zones if z.kind == "clause"}
    new_blocks = {z.name for z in new_zones if z.kind == "clause"}
    for gone in sorted(old_blocks - new_blocks):
        violations.append(f"{label}: canonical 条款块被删除（clause:{gone}）"
                          "——条款只允许改内容，不允许整块消失")
    # R4 P0-2：允许区内行**形态守恒**（缺省不再免检——末节指针区删行即红）
    violations.extend(zone_shape_violations(
        label, old_lines, new_lines, old_zones, new_zones))
    old_canon = canonical_lines(old_lines, old_zones)
    new_canon = canonical_lines(new_lines, new_zones)
    for line, cnt in old_canon.items():
        if new_canon[line] < cnt:
            violations.append(
                f"{label}: 非条款区内容丢失（{cnt - new_canon[line]} 行）——"
                f"「{_clip(line)}」（含「为留余量删事实」形态）")
    for line, cnt in new_canon.items():
        if old_canon[line] < cnt:
            violations.append(
                f"{label}: 非条款区凭空新增（{cnt - old_canon[line]} 行）——"
                f"「{_clip(line)}」")
    return violations


def _clip(line: str, n: int = 100) -> str:
    return line if len(line) <= n else line[:n] + "…"


# ── git/CLI 侧 ───────────────────────────────────────────────────
def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=30)


def diff_against_rev(repo: Path, path: str, rev: str = "HEAD",
                     staged: bool = False) -> list[str]:
    """`rev:path` vs **待提交内容**的保全检查（文件不存在于 rev → 跳过）。

    `staged=True` 时对比对象是**暂存区 blob**（`git show :path`）——pre-commit
    的执法对象是「将要入库的内容」，不是工作区快照：`git add` 后改回工作区
    会让「HEAD↔工作区」恒等而漏检已暂存的删除（实测假绿面）。

    整文件删除（P1-3 修复）：路径存在于 rev、但索引里已无该 blob（`git rm`
    或 `git add` 掉删除）时**显式报红**——旧实现只按 `--diff-filter=ACMR`
    取路径，整个 AGENTS.md 暂存删除被静默 pass，文件内「禁止静默删除」分支
    不可达。

    `staged=False`（非 staged 腿）有**已知边界**（P1-4，如实文档化）：
    只比 rev↔工作树，因此 `git add` 后再把工作区 restore 会假绿——入库
    执法请一律走 `staged=True`（pre-commit 钩子即如此）。
    """
    show = _git(repo, "show", f"{rev}:{path}")
    if show.returncode != 0:
        return []  # 新文件（rev 里还没有）——无「旧内容」可丢
    if staged:
        cur = _git(repo, "show", f":{path}")
        if cur.returncode != 0:
            # P1-3：索引里无 blob——区分「整文件删除」（rev 里存在 ⇒ 报红）
            # 与「从未加入索引」（不属本闸判定面）。
            ls = _git(repo, "ls-files", "--", path)
            if ls.returncode == 0 and not ls.stdout.strip():
                return [f"{path}: 文件被暂存删除（{rev} 里存在）——内容保全"
                        "不变量要求显式人工确认，禁止静默删除"]
            return [f"{path}: 暂存区内容不可读（git show :{path} 失败）"]
        new_text = cur.stdout
    else:
        cur_file = Path(repo) / path
        if not cur_file.is_file():
            return [f"{path}: 文件被删除（{rev} 里存在）——内容保全不变量要求"
                    "显式人工确认，禁止静默删除"]
        try:
            new_text = cur_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return [f"{path}: 不可读（{exc}）"]
    return check_preservation(show.stdout, new_text, label=path)


def staged_paths(repo: Path, pattern: str = "AGENTS.md") -> list[str]:
    """暂存区里匹配 pattern（basename）的路径（含新增/修改/重命名/**删除**）。

    P1-3：`--diff-filter` 必须含 `D`——旧实现 `ACMR` 排除删除，整个
    AGENTS.md 暂存删除不进判定面（静默 pass 假绿）。
    """
    r = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMRD")
    if r.returncode != 0:
        return []
    return [ln.strip() for ln in r.stdout.splitlines()
            if ln.strip() and Path(ln.strip()).name == pattern]


# ── P2⑬：显式人工批准通道（allowlist，理由必填）────────────────────
PRESERVATION_ALLOWLIST = ".governance/preservation-allowlist.json"


def load_allowlist(repo: Path) -> dict[str, str]:
    """读 `.governance/preservation-allowlist.json` → {相对路径: 理由}。

    缺省不存在 = 空 allowlist（不豁免任何文件）；理由为空串的条目不生效。
    形态非法（非 dict/不可读）→ 抛 ValueError，调用方归 exit 2（fail-closed：
    坏 allowlist 不得静默变成全豁免）。
    """
    import json
    p = Path(repo) / PRESERVATION_ALLOWLIST
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"allowlist 形态非法（非 dict）：{p}")
    return {str(k): str(v) for k, v in data.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="AGENTS.md 内容保全不变量（diff 级白名单）")
    ap.add_argument("--repo", default=".", help="仓库路径（缺省 .）")
    ap.add_argument("--path", help="单个文件（相对仓根）；配 --old 时走文件对模式")
    ap.add_argument("--old", help="旧文本文件（配 --path 走文件对模式）")
    ap.add_argument("--rev", default="HEAD", help="git 模式对比基线（缺省 HEAD）")
    ap.add_argument("--staged", action="store_true",
                    help="检查暂存区新增/修改的 AGENTS.md")
    args = ap.parse_args(argv)
    repo = Path(args.repo).resolve()
    violations: list[str] = []
    try:
        allow = load_allowlist(repo)
    except (OSError, ValueError) as exc:
        print(f"allowlist 读取失败：{exc}", file=sys.stderr)
        return 2

    def _filter(rel: str, viols: list[str]) -> list[str]:
        """P2⑬：allowlist 命中（理由非空）→ 该文件豁免（打印留痕，不计违规）。"""
        if rel in allow and allow[rel].strip():
            if viols:
                print(f"  [exempt] {rel}: {len(viols)} 处经人工批准豁免"
                      f"（{allow[rel]}）")
            return []
        return viols

    if args.path and args.old:
        old_p, new_p = Path(args.old), Path(args.path)
        try:
            violations = _filter(
                str(args.path),
                check_preservation(old_p.read_text(encoding="utf-8"),
                                   new_p.read_text(encoding="utf-8"),
                                   label=str(args.path)))
        except OSError as exc:
            print(f"读取失败：{exc}", file=sys.stderr)
            return 2
    elif args.path:
        violations = _filter(
            args.path, diff_against_rev(repo, args.path, args.rev))
    elif args.staged:
        # 执法对象是暂存区内容（将是入库内容），不是工作区快照
        for rel in staged_paths(repo):
            violations += _filter(
                rel, diff_against_rev(repo, rel, args.rev, staged=True))
    else:
        print("需指定 --path（可配 --old）或 --staged", file=sys.stderr)
        return 2
    for v in violations:
        print(f"  ❌ {v}")
    print(f"[check-agents-preservation] verdict="
          f"{'fail' if violations else 'pass'} violations={len(violations)}")
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
