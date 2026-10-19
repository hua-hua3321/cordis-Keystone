"""agents_pointer — AGENTS.md 指针形态判据单源（TK-central-governance-0076③）。

背景：该判据此前在 `scripts/sync_agents_clauses.py`、`scripts/check_agents_size.py`、
`engines/check_agents_preservation.py` 三处各持一份副本，且行数常量
`POINTER_MAX_LINES` 在 `check_agents_size`（4）与 `check_agents_preservation`
（8）**同名不同值**——判据漂移风险。本模块是唯一真源。

两个**语义不同**的行数阈值显式命名区分（禁止同名不同值）：

- `POINTER_BLOCK_MAX_LINES = 4`：**条款 marker 块体**判为指针形态的
  非空行数上界。真实落地形态 = 块体内 1 行「条款全文见 …」或 3 行义务
  触发器；canonical 全文块远长于 4 行，故 4 是「短块」与「全文块」的
  机械分界。消费方：`scripts/sync_agents_clauses.py`（块级 SKIP/
  NEEDS_MANUAL 裁决）、`scripts/check_agents_size.py`（结构面
  `canonical_ok` 裁决）。
- `POINTER_SECTION_MAX_LINES = 8`：**diff 级白名单的指针节**识别上界。
  保全引擎把「短且含指针锚的节」划为允许改写区（`pointer_zones`），阈值
  放宽到 8 以吸收历史落地形态的节体长度，避免把合法节误判为 canonical
  区而**误报内容丢失**（保全引擎不判条款可达性，也不触发 SKIP——见
  `engines/check_agents_preservation.py` 的具名豁免说明）。消费方：
  `engines/check_agents_preservation.py`。取值依据与同族归属：
  `scripts/README.md`。

载体判据（承载该条款 = 目标含 `<!-- central-governance:clause:<名>:start -->`）：

- `clause_pointer_state`（文件级逐条款）／`block_pointer_state`（块级逐
  条款）—— `ok` 的充要条件是**某个被引用目标承载该条款**；目标存在但
  不承载 ⇒ `dangling`（I-084① 假绿根因），不得静默跳过。
- `form_state`（文件级存在性，TK-0075 语义）—— `ok` 的充要条件是被引用
  目标**全部存在**；消费方只把它用作辅助信号，逐条款裁决一律走上面两个。

fail-closed 纪律：`project_root=None`（未受检）或路径 `stat`/读取抛
`OSError`/`ValueError`/`UnicodeDecodeError` 时，一律判**不可达**
（`dangling`/不承载）——未受检 ≠ 通过，异常不得让条款静默放行。

依赖纪律：纯 stdlib，不依赖 engines 内其他模块（可被 `engines/lib` 与
`scripts/` 双向复用）。
"""
from __future__ import annotations

import re
from pathlib import Path

# 唯一指针目录（相对目标仓根）
POINTER_REF = ".governance/clauses/"
POINTER_FILE_RE = re.compile(r"\.governance/clauses/([\w.\-]+\.md)")
# marker 块体「短块」上界（消费方：sync / check_agents_size）
POINTER_BLOCK_MAX_LINES = 4
# diff 级白名单「指针节」上界（消费方：check_agents_preservation；异名异值）
POINTER_SECTION_MAX_LINES = 8
CLAUSE_START_TMPL = "<!-- central-governance:clause:{}:start -->"
# marker 块名枚举（I-085①：canonical 条款名名单的唯一提取口径——消费方
# `check_agents_size` 用它把「canonical 有 / 文件缺」的 marker 块判为缺失）
CLAUSE_NAME_RE = re.compile(
    r"<!-- central-governance:clause:([\w-]+):start -->")

_READ_ERRORS = (OSError, ValueError, UnicodeDecodeError)


def pointer_refs(text: str) -> list:
    """文本引用的 `.governance/clauses/<name>.md` 目标名（去重、保序）。"""
    out: list = []
    for m in POINTER_FILE_RE.finditer(text):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


def clause_names_in(text: str) -> list:
    """文本里实际存在的 marker 块条款名（去重、按出现序）。

    I-085①：`check_agents_size.evaluate` 只对**已存在**的 marker 块做
    逐条款承载判定，对「canonical 有、文件整条缺失」的 marker 块不判——
    与 `sync --check-versions` 的 NEEDS_MANUAL 结论分歧。消费方把本函数
    用于两个方向：①枚举 canonical 的条款名（期望集）；②枚举被检文件的
    实有块名（实有集），差集 = 缺失条款。
    """
    out: list = []
    for m in CLAUSE_NAME_RE.finditer(text):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


def pointer_targets_missing(text: str, project_root) -> list:
    """引用存在但目标文件缺失的相对路径（序同 `pointer_refs`）。

    存在性以 `<project_root>/.governance/clauses/<name>` 实际存在为准。
    `is_file()` 的 `OSError`/`ValueError`（null byte / 超长名 / 权限 /
    越界）一律视为缺失（fail-closed：异常不得让判据静默通过）。
    `project_root=None`（未受检）→ 全部引用判缺失（未受检 ≠ 通过）。
    """
    names = pointer_refs(text)
    if not names:
        return []
    if project_root is None:
        return [f".governance/clauses/{n}" for n in names]
    root = Path(project_root)
    missing = []
    for n in names:
        rel = Path(".governance") / "clauses" / n
        try:
            ok = (root / rel).is_file()
        except (OSError, ValueError):
            ok = False
        if not ok:
            missing.append(f".governance/clauses/{n}")
    return missing


def is_pointer_body(body: str,
                    max_lines: int = POINTER_BLOCK_MAX_LINES) -> bool:
    """marker 块体是否为**指针形态**（短块 + 含 `.governance/clauses/`）。

    只判形态；形态**是否合法**另由 `block_pointer_state()` 按被引用目标
    是否承载该条款裁定——只看引用字样即判合法正是 I-083/I-084 的假绿根因。
    """
    lines = [ln for ln in body.strip().splitlines() if ln.strip()]
    return len(lines) <= max_lines and any(POINTER_REF in ln for ln in lines)


def target_covers_clause(text: str, project_root, cname: str) -> bool:
    """被引用目标里是否有文件**承载**条款 `cname`（含该条款 start 标记）。

    承载判据 = 目标文件含该条款 marker（结构级可机械证伪；全文比对属
    另一契约，见 I-084②）。读文件异常 → 视为不承载（fail-closed）。
    `project_root=None`（未受检）→ False。
    """
    if project_root is None:
        return False
    marker = CLAUSE_START_TMPL.format(cname)
    root = Path(project_root)
    for n in pointer_refs(text):
        p = root / ".governance" / "clauses" / n
        try:
            if p.is_file() and marker in p.read_text(encoding="utf-8"):
                return True
        except _READ_ERRORS:
            continue
    return False


def clause_pointer_state(text: str, project_root, cname: str) -> str:
    """逐条款**文件级**指针三态。

    - 'not-pointer'：无任何 `.governance/clauses/*.md` 引用 → 走正常同步路径；
    - 'ok'：至少一个被引用目标存在且**承载该条款** → 该条款可由副本承载；
    - 'dangling'：有引用但无任一目标承载该条款（缺失或存在但不覆盖）→
      不得静默 SKIP，转 NEEDS_MANUAL。
    """
    if not pointer_refs(text):
        return "not-pointer"
    return "ok" if target_covers_clause(text, project_root, cname) \
        else "dangling"


def block_pointer_state(body: str, project_root, cname: str) -> str:
    """逐条款**块级**（marker 块体）指针三态（I-084① 修法）。

    值域同 `clause_pointer_state`：
    - 'not-pointer'：块体不是短指针块 → 调用方走版本/全文比对路径；
    - 'ok'：块体为指针形态且被引用目标**承载本条款** → 合法跳过；
    - 'dangling'：块体为指针形态但无目标承载本条款 → NEEDS_MANUAL。
    """
    if not is_pointer_body(body):
        return "not-pointer"
    return "ok" if target_covers_clause(body, project_root, cname) \
        else "dangling"


def form_state(text: str, project_root) -> str:
    """文件级指针形态**存在性**三态（TK-0075 语义，辅助信号）。

    - 'not-pointer'：无引用；
    - 'ok'：引用存在且**全部**被引用目标在目标仓实际存在；
    - 'dangling'：引用存在但至少一个目标缺失。

    逐条款条款可达性裁决**不得**用本函数（用 `clause_pointer_state`）。
    """
    if not pointer_refs(text):
        return "not-pointer"
    return "dangling" if pointer_targets_missing(text, project_root) else "ok"
