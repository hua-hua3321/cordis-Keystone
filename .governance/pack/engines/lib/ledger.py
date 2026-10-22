# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""ledger — 三节台账读写（DOC-031 §2.1 lib/ledger.py，E5/E11/E15/E6）。

三节（JSONL append-only，按文件分节；schema 唯一定义在本模块 +
gate_contract.skiplog）：

| 节 | 文件（项目 .governance/ 下） | 条目 schema | 唯一写入方 |
|---|---|---|---|
| issues | issues 节（项目 docs/ISSUES.md 机器面为 issues_registry；此处 JSONL 镜像节） | issues 节条目 | 唯一写入方：doc-governance 流程（R26/R27 收口器）。其他模块只读。 |
| review-ledger | review-ledger.jsonl | 审核事件（含 mutation 事件类型，E5） | 唯一写入方：review-gate 审核执行器（review-gate-executor 流程）。门禁引擎只读比对。 |
| skip-log | skip-log.jsonl | gate_contract.make_skiplog_entry | 唯一写入方：hook-runner.sh 跳过分支（§2.2 要件⑤ skip→台账联动时序）。commit-msg 检查器只读。 |

报告→台账字段映射（A2-06）：归接线步（§7 第 3b/3c 步）——本模块只提供
按 gate 名精确匹配的读侧原语，不定义报告字段如何落台账。

读侧回退（TK-central-governance-0052）：linked worktree 不携带 gitignored 的
运行时账本；`read_runtime_section` 按 `runtime_read_paths` 并读当前 checkout
与主检出（写侧仍各自留在原 checkout，绝不跨 checkout 写）。

依赖纪律：只依赖 engines/lib（gate_contract，禁向上依赖域模块）+ 标准库。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

try:  # 包模式（engines.lib.ledger）
    from .gate_contract import (
        SKIPLOG_FIELDS,
        ContractError,
        make_skiplog_entry,
        to_jsonable,
    )
    from .worktree import is_linked_worktree, main_worktree_root
except ImportError:  # discover 平铺模式
    from gate_contract import (
        SKIPLOG_FIELDS,
        ContractError,
        make_skiplog_entry,
        to_jsonable,
    )
    from worktree import is_linked_worktree, main_worktree_root

# ── 节常量 ───────────────────────────────────────────────────────
SECTION_ISSUES = "issues"
SECTION_REVIEW_LEDGER = "review-ledger"
SECTION_SKIP_LOG = "skip-log"

SECTIONS = frozenset({SECTION_ISSUES, SECTION_REVIEW_LEDGER,
                      SECTION_SKIP_LOG})

# 节 → 默认文件名（相对项目 .governance/；issues 节文件名由调用方显式传——
# issues 的机器面真源在项目 docs/ISSUES.md，中央镜像节不预设文件名）
SECTION_FILENAMES = {
    SECTION_REVIEW_LEDGER: "review-ledger.jsonl",
    SECTION_SKIP_LOG: "skip-log.jsonl",
}

# 每节必填字段（append 时强校验——缺字段即 ContractError，禁残缺行入账）
SECTION_REQUIRED_FIELDS = {
    SECTION_ISSUES: ("id", "status", "ts"),
    SECTION_REVIEW_LEDGER: ("event", "ts", "source"),
    SECTION_SKIP_LOG: SKIPLOG_FIELDS,  # gate/ts/pre_commit_sha/reason
}


class LedgerError(ContractError):
    """台账违规（未知节/缺字段/文件损坏）。"""


# 台账节读入上限（增补 B6④；防无界读 DoS）
MAX_SECTION_BYTES = 32 * 1024 * 1024


def ledger_path(governance_dir: Path, section: str,
                filename: str | None = None) -> Path:
    """节 → JSONL 文件路径；issues 节必须显式传 filename。"""
    if section not in SECTIONS:
        raise LedgerError(f"未知台账节: {section!r}（{sorted(SECTIONS)}）")
    name = filename or SECTION_FILENAMES.get(section)
    if not name:
        raise LedgerError(f"节 {section} 须显式指定文件名")
    return Path(governance_dir) / name


def append_entry(governance_dir: Path, section: str, entry: dict,
                 filename: str | None = None) -> dict:
    """append-only 追加一条；缺必填字段即 LedgerError（禁残缺行入账）。
    返回写入的条目。写入方唯一性靠 MODULES.md 登记 + 上层接线约束，
    本模块不识别调用方身份（POSIX 权限面不做角色仲裁）。

    A2-08：写入用 O_APPEND 单次 os.write + flock 独占锁 + fsync——
    并发 append 不撕裂（O_APPEND 原子偏移 + 锁保行完整性），掉电前落盘。
    """
    import fcntl
    if section not in SECTIONS:
        raise LedgerError(f"未知台账节: {section!r}")
    entry = to_jsonable(entry)
    missing = [k for k in SECTION_REQUIRED_FIELDS[section] if k not in entry]
    if missing:
        raise LedgerError(f"{section} 节条目缺必填字段 {missing}: "
                          f"{sorted(entry)}")
    # WB3-05：str 型必填字段非空校验——空串绕过 make_skiplog_entry 口径
    # 直写台账的通道封死
    for k in SECTION_REQUIRED_FIELDS[section]:
        if isinstance(entry[k], str) and not entry[k]:
            raise LedgerError(f"{section} 节必填字段 {k} 为空串（禁空名入账）")
    if section == SECTION_SKIP_LOG:
        # WB3-05：skip-log 节强制走 gate_contract.make_skiplog_entry 契约
        # 构造（四字段口径单源）；entry 携带的扩展键保留在原条目上
        canonical = make_skiplog_entry(entry["gate"], entry["ts"],
                                       entry["pre_commit_sha"],
                                       entry["reason"])
        entry = {**entry, **canonical}
    path = ledger_path(governance_dir, section, filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    data = (json.dumps(entry, ensure_ascii=False, sort_keys=True)
            + "\n").encode("utf-8")
    fd = None
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    except OSError as exc:
        # I-105：台账写腿 I/O 失败归 LedgerError（要件①：一切异常归退出码 2），
        # 不裸 OSError 穿透下游 `except gc.ContractError` 被读成 rc=1。
        raise LedgerError(f"台账不可写（{path}）：{exc}") from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            # WB2-05：单次 os.write 可能短写（>4KB/缓冲边界），锁内循环
            # 累计写满——一行不撕裂的前提是"写满"，不是"写了一次"。
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError as exc:  # I-105：write/fsync 失败同归台账错误
        raise LedgerError(f"台账不可写（{path}）：{exc}") from exc
    finally:
        try:
            os.close(fd)
        except OSError:
            # I-109③：close 失败不得裸逃逸（主错误优先；close 双关极罕见）
            pass
    if not existed:
        # WB4-09：O_CREAT 新建分支补目录 fsync（对齐 gate_contract 口径
        # ——落盘"台账文件已创建"这一事实）
        try:
            dfd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError as exc:  # I-105：目录 fsync 失败同归台账错误
            raise LedgerError(
                f"台账目录 fsync 失败（{path.parent}）：{exc}") from exc
    return entry


def _read_section_text(governance_dir: Path, section: str,
                       filename: str | None = None
                       ) -> tuple[Path, str | None]:
    """读整节原始文本（持共享 flock；文件不存在 → (path, None)）。

    WB4-08：读侧持共享 flock（LOCK_SH）整段读取——与 append 的独占锁互斥，
    瞬态并发写不再被误读为"末行不完整=损坏"。
    """
    import fcntl
    path = ledger_path(governance_dir, section, filename)
    if not path.exists():
        return path, None
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        # I-105（TOCTOU）：`exists()` 通过后文件被删——与上方早退同语义
        # （空账），不误报错。
        return path, None
    except OSError as exc:
        # I-105：目录/权限等 I/O 失败归 LedgerError（要件①），不裸逃逸。
        raise LedgerError(f"台账不可读（{path}）：{exc}") from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        try:
            # 增补 B6④：读入尺寸上限（无界读 DoS 收口——超限按损坏同级
            # 的 error 语义拒，不静默截断）
            size = os.fstat(fd).st_size
            if size > MAX_SECTION_BYTES:
                raise LedgerError(
                    f"台账节超尺寸上限（{size} > {MAX_SECTION_BYTES} 字节）："
                    f"{path}——error 语义，禁止无界读")
            try:
                text = os.read(fd, size).decode("utf-8")
            except UnicodeDecodeError as exc:  # 增补 B6②：解码失败归 LedgerError
                raise LedgerError(f"台账非 UTF-8 文本：{path}: {exc}") from exc
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError as exc:  # I-105：fstat/read 的 I/O 失败同归台账错误
        raise LedgerError(f"台账不可读（{path}）：{exc}") from exc
    finally:
        try:
            os.close(fd)
        except OSError:
            # I-109③：close 失败不得裸逃逸
            pass
    return path, text


def read_section(governance_dir: Path, section: str,
                 filename: str | None = None) -> list[dict]:
    """读整节；文件不存在 = 空账（合法）；行损坏 = LedgerError（error
    语义——台账损坏不是空账，禁静默吞行）。

    行损坏含两类：JSON 语法坏行；**合法 JSON 但非对象**（`[]`/`null`/`"x"`/
    标量）——后者 I-158 复核 N-06 起同样归 error（旧实现会把它塞进返回值、
    直到消费方 `.get()` 才裸崩 AttributeError）。
    """
    path, text = _read_section_text(governance_dir, section, filename)
    if text is None:
        return []
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LedgerError(f"台账行损坏：{path}:{i}: {exc}") from exc
        if not isinstance(row, dict):
            raise LedgerError(
                f"台账行损坏：{path}:{i}: 行必须是 JSON 对象，实为"
                f" {type(row).__name__}（{line.strip()[:60]}）")
        out.append(row)
    return out


def read_section_tolerant(governance_dir: Path, section: str,
                          filename: str | None = None
                          ) -> tuple[list[dict], list[str]]:
    """容错读整节：坏行**跳过并逐行报告**，不阻断其余行（I-158⑧）。

    与 `read_section` 的区别只在解析失败的处理：本函数返回
    `(有效条目, ["<path>:<lineno>: <原因>", ...])`。专供「读旧账只为去重」
    这类不应被单行损坏卡死的场景（skip-log 首次读去重）；严格校验场景仍
    必须走 `read_section`（台账损坏不是空账）。

    「坏行」含两类（I-158 复核 N-06 补齐第二类）：JSON 语法坏行；**合法 JSON
    但非对象**行（`[]`/`null`/`"x"`）——旧实现只捕 `JSONDecodeError`，非对象
    行塞进返回值后由 `find_skiplog_entry` 的 `.get()` 裸崩 AttributeError
    （跳过路径 fail-closed 阻断，与「坏行跳过」承诺不符）。
    """
    path, text = _read_section_text(governance_dir, section, filename)
    if text is None:
        return [], []
    rows: list[dict] = []
    bad: list[str] = []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            bad.append(f"{path}:{i}: {exc}")
            continue
        if not isinstance(row, dict):
            bad.append(f"{path}:{i}: 非对象 JSON 行（{type(row).__name__}），"
                       f"按坏行跳过：{line.strip()[:60]}")
            continue
        rows.append(row)
    return rows, bad


def find_skiplog_entry(governance_dir: Path, gate: str,
                       pre_commit_sha: str) -> dict | None:
    """同 `(gate, pre_commit_sha)` 的既有 skip-log 行（去重判据单源）。

    I-158⑧：去重使 skip 路径**首次读**旧账——此前任一坏行都会让
    `read_section` 抛 LedgerError，把**所有**跳过连带阻断（且上层误报
    「写入失败」，实为读/账损坏）。去重只需要读旧账，不该被单行损坏卡死：
    坏行逐行 WARNING 跳过（仍可见、不静默），余下有效行照常去重。
    """
    rows, bad = read_section_tolerant(governance_dir, SECTION_SKIP_LOG)
    for detail in bad:
        print(f"⚠️ skip-log 台账坏行已跳过（不阻断去重；请修账）：{detail}",
              file=sys.stderr)
    for row in rows:
        if row.get("gate") == gate and row.get("pre_commit_sha") == pre_commit_sha:
            return row
    return None


def append_skiplog(governance_dir: Path, gate: str, ts: str,
                   pre_commit_sha: str, reason: str) -> tuple[dict, bool]:
    """skip-log 去重写入口（I-153②）：同 `(gate, pre_commit_sha)` 不重复追加。

    病根：同一提交上重跑被拒的 pre-commit（或同一豁免被多个钩子触发）会写出
    多条 `(gate, pre_commit_sha)` 相同的行——「跳过次数」审计因此失真（阈值
    告警与孤儿豁免对账都按行数聚合）。去重后返回既有行 + `False`；新写入
    返回新行 + `True`。判据键 = `(gate, pre_commit_sha)`（时间戳/原因不参与：
    同一次跳过的重试不该因秒数不同而算两次）。
    """
    existing = find_skiplog_entry(governance_dir, gate, pre_commit_sha)
    if existing is not None:
        return existing, False
    entry = append_entry(governance_dir, SECTION_SKIP_LOG,
                         make_skiplog_entry(gate, ts, pre_commit_sha, reason))
    return entry, True


def runtime_read_paths(repo_root: Path, section: str,
                       filename: str | None = None) -> list[Path]:
    """运行时台账节的**读取路径**列表（顺序 = 读取优先级）。

    TK-central-governance-0052 读侧回退：linked worktree 内 gitignored 的运行时
    账本不随 checkout 携带（主检出有、worktree 无）。若只认当前 checkout，读侧
    把「不存在」当「空账」——历史 skip-log 条目全判孤儿豁免，任何提交被拒。

    规则（只读，写侧不跨 checkout）：
      - 主检出 / 非 git 仓：只读当前 checkout（行为与旧版逐字相同）；
      - linked worktree：先读 worktree 自己的文件，**再并读主检出同名文件**
        （调用方按内容去重）——并集语义既覆盖「worktree 内完全缺失」的常见
        形态，也覆盖「worktree 内已新建一份但历史在主检出」的形态。
    """
    gov = Path(repo_root) / ".governance"
    primary = ledger_path(gov, section, filename)
    paths = [primary]
    if is_linked_worktree(repo_root):
        main = main_worktree_root(repo_root)
        if main is not None:
            fallback = ledger_path(Path(main) / ".governance", section, filename)
            if fallback != primary:
                paths.append(fallback)
    return paths


def read_runtime_section(repo_root: Path, section: str,
                         filename: str | None = None
                         ) -> tuple[list[dict], list[Path]]:
    """读运行时台账节（读侧回退主检出）→ (entries, 实际读到的路径)。

    路径由 `runtime_read_paths` 决定；多条路径按顺序并读、按条目规范化 JSON
    去重（append-only 的同一行在两份 checkout 里内容逐字相同）。

    文件不存在 = 该路径无贡献（合法）；行损坏仍按 LedgerError 上抛（error
    语义不因回退放宽——损坏不是空账）。返回的路径列表含实际贡献了文件的路径，
    供调用方报告「本次读取发生了回退」（ENV-INHERENT 可见化）。
    """
    entries: list[dict] = []
    seen: set[str] = set()
    used: list[Path] = []
    for path in runtime_read_paths(repo_root, section, filename):
        if not path.exists():
            continue
        used.append(path)
        for entry in read_section(path.parent, section, path.name):
            key = json.dumps(entry, ensure_ascii=False, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            entries.append(entry)
    return entries, used


def fallback_used(repo_root: Path, section: str, used_paths: list[Path],
                  filename: str | None = None) -> bool:
    """本次运行时读取是否**确实靠主检出兜底**（供调用方可见化 ENV-INHERENT）。

    判据（不是「读了主检出」而是「当前 checkout 缺、主检出在」）：当前
    checkout 的路径**没有**贡献内容，而 `used_paths` 非空（即内容全部来自
    主检出）。worktree 内自带文件的节不报——那份台账本就完整。
    """
    primary = ledger_path(Path(repo_root) / ".governance", section, filename)
    used = [Path(p) for p in used_paths]
    return bool(used) and primary not in used


def filter_by_gate(entries: list[dict], gate: str) -> list[dict]:
    """按 gate 名匹配过滤（要件⑤：commit-msg 检查器读 skip-log 比对台账
    条目的匹配口径——精确等于，非子串）。
    非 dict 条目 → ContractError（A2-07：结构异常不静默吞，归 error 语义）。"""
    for e in entries:
        if not isinstance(e, dict):
            raise ContractError(
                f"台账条目须为 dict，得到 {type(e).__name__}: {e!r}")
    return [e for e in entries if e.get("gate") == gate]


# ── 审核流程注入接口（§7 第 3c 步，E9/E11）────────────────────────
# 事件词表（封闭枚举；新事件类型须改此表 + 模板 schema 同步）——审核
# 执行器按双任务制每轮注入：修复核验轮记 verify 事件，白板轮记 whiteboard
# 事件，裁定/落文记 mutation。
REVIEW_EVENT_TYPES = frozenset({
    "review_start",     # 审核轮开始（source=轮次标识）
    "finding",          # 新发现（extra: severity/location/problem）
    "verdict",          # 轮次判定（extra: pass/fail/收敛结论）
    "mutation",         # 修订落文事件（extra: 修订对象与自证证据）
    "exemption",        # 豁免裁定（与 skip-log 对账——commit-msg-claims 消费）
    "close",            # 收口/收敛封版
})


def make_review_event(event: str, ts: str, source: str,
                      **extra) -> dict:
    """构造 review-ledger 节条目（§7 第 3c 步注入接口的唯一构造口）。
    event 须在封闭词表内；三必填字段非空 str（缺/空即 LedgerError）。
    扩展键随轮次证据携带（severity/location/evidence…），值经
    to_jsonable 宽松化（append_entry 侧统一执行）。"""
    if event not in REVIEW_EVENT_TYPES:
        raise LedgerError(
            f"未知审核事件类型: {event!r}（合法={sorted(REVIEW_EVENT_TYPES)}）")
    for k, v in (("event", event), ("ts", ts), ("source", source)):
        if not isinstance(v, str) or not v.strip():
            raise LedgerError(f"review 事件必填字段 {k} 须为非空白 str")
    entry = {"event": event, "ts": ts, "source": source}
    entry.update(extra)
    return entry


def inject_review_event(governance_dir: Path, event: str, ts: str,
                        source: str, **extra) -> dict:
    """审核流程注入接口：构造 + append（唯一写入方=审核执行器，MODULES.md
    登记）。等价于 append_entry(gov, SECTION_REVIEW_LEDGER,
    make_review_event(...))，供接线方一行调用。"""
    return append_entry(governance_dir, SECTION_REVIEW_LEDGER,
                        make_review_event(event, ts, source, **extra))
