# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""apply_contract — 跨仓写盘通道通用安全契约（TK-central-governance-0055，PIPE-4）。

事故来源（TK-0049 实证）：新增写盘通道（pointerize_agents.py，post-merge 自动
改写 16 项目 AGENTS.md）逐轮缺安全栏——无执行账、无 auto-commit、无主检出校验
（worktree 下 --apply 把 `.worktrees/wt-cg-0049/...` 绝对路径写进项目副本，实测
假漂移 15 仓）、无脏检查一致性。本模块把「合法跨仓写盘通道」的全部安全栏做成
**一个可复用的契约对象**，任何 `--apply` 脚本接入即获得：缺省 dry-run、写前
脏检查、原子写、执行账、auto-commit、主检出守卫、写盘前置断言。

七条安全栏（每条都有对应测试钉死）：

| # | 栏 | 语义 |
|---|---|---|
| ① | 缺省 dry-run | `run()` 未显式 `apply=True` 时零写盘（连执行账都不写——无执行可记） |
| ② | 脏检查 | 目标文件有未提交改动 / 被 gitignore → NEEDS_MANUAL，拒覆写（防摧毁手改、防下轮死锁） |
| ③ | 原子写 | temp + `os.replace` + fsync，绝不截断重写 |
| ④ | 执行账 | `logs/<name>_apply.jsonl` append-only，逐行 ts/mode/status/action/detail |
| ⑤ | auto-commit | 写后随写 commit（pathspec 限定）；失败 → NEEDS_MANUAL，不静默留脏 |
| ⑥ | 主检出守卫 | `assert_main_checkout`：linked worktree 下拒绝 `--apply`（路径伪影面） |
| ⑦ | 写盘前置断言 | 新内容里被引用的路径必须存在且非空（`Reference`）——引用即断言 |

接入方式（三步）：

1. 显式声明接入：模块级常量 `APPLY_CONTRACT = apply_contract.CONTRACT_VERSION`
   （`scripts/check-apply-contract.py` 静态断言所有 `--apply` 脚本都有此声明）。
2. 缺省 dry-run：`--apply` 才 `contract.run(..., apply=True)`。
3. `--apply` 前一行 `apply_contract.assert_main_checkout(ROOT)`（守卫腿）。

`run()` 返回 `Report`——三态（OK/SKIP/NEEDS_MANUAL）逐项报告 + 汇总，
调用方按其退出码约定归 0/1/2（`Report.exit_code()` 给统一映射）。

依赖纪律：只依赖 engines/lib（gate_contract 的契约异常与原子写原语）；
禁向上依赖域模块（tests/test_apply_contract.py 白名单检查实跑）。
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

try:  # 包模式（engines.lib.apply_contract）
    from .gate_contract import ContractError
except ImportError:  # discover 平铺模式
    from gate_contract import ContractError

# 契约版本（语义变更时 +1，MODULES.md allowlist 级留痕）。
# 接入声明形态 = 模块级 `APPLY_CONTRACT = apply_contract.CONTRACT_VERSION`。
CONTRACT_VERSION = 1

# 执行账目录（相对仓根；logs/ 为不入库运行时产物）。
LEDGER_DIR = "logs"
# 运行期互斥锁目录（相对仓根）。I-155：锁曾落 `<仓>/logs/<name>.lock`——
# pack 模板未 ignore `logs/`，doc_governance 一跑就在项目树留未跟踪产物。
# 改落 `.governance/.cache/locks/`：项目侧 5 个语言模板均已 ignore
# `.governance/.cache/`（templates/gitignore/*.tpl），中央 .gitignore 同款；
# 锁是运行期状态，不该出现在工作区 diff 里。
LOCK_DIR = ".governance/.cache/locks"


class ApplyContractError(ContractError):
    """契约违反（前置断言失败/守卫拒绝/配置非法）——调用方归 exit 2。"""


# ── 三态报告 ─────────────────────────────────────────────────────
STATUS_OK = "OK"
STATUS_SKIP = "SKIP"
STATUS_NEEDS_MANUAL = "NEEDS_MANUAL"
EXIT_OK = 0
EXIT_NEEDS_MANUAL = 1
EXIT_ERROR = 2


@dataclass
class Row:
    """一行执行结果（item 为人类可读的目标标识）。"""

    item: str
    status: str
    action: str = ""      # ADD / UPDATE / LINK / WRITE / …
    detail: str = ""
    path: str = ""        # 相对仓根的目标路径（执行账按此落行）
    source: str = ""      # 行来源：test/real/unknown 或调用方显式覆盖
    dirty_list: list[str] = field(default_factory=list)  # 显式脏清单（--apply 被拒项）


class Report:
    """三态报告聚合（部署/同步/指针化三通道共用口径）。"""

    def __init__(self, name: str):
        if not name or not str(name).strip():
            raise ApplyContractError("契约名非空必填（执行账文件名派生自它）")
        self.name = str(name)
        self.rows: list[Row] = []
        self.applied: list[str] = []          # 已纳入 auto-commit 的绝对路径
        # P1-3：**所有**成功写入的绝对路径（含 `Item.commit=False` 的项）。
        # 旧实现只记 applied，四通道 Item 全 commit=False ⇒ 既无 commit 也无
        # 显式脏清单 ⇒ run() 返回 OK/exit 0 而目标仓被静默留脏。
        self.written: list[str] = []
        self.notes: list[str] = []            # 汇总备注（auto-commit 失败等）

    def add(self, item: str, status: str, **kw: Any) -> Row:
        if status not in (STATUS_OK, STATUS_SKIP, STATUS_NEEDS_MANUAL):
            raise ApplyContractError(f"非法状态 {status!r}")
        row = Row(item=item, status=status, **kw)
        self.rows.append(row)
        return row

    def needs_manual(self) -> list[Row]:
        return [r for r in self.rows if r.status == STATUS_NEEDS_MANUAL]

    def dirty_manifest(self) -> list[str]:
        """显式脏清单：被拒/待人工项 + **已写未提交**项（空 = 无脏项）。

        P1-3：脏清单与 `Item.commit` 解耦——只要写了没进 commit（含
        `commit=False` 或逐项 `commit=False`），就必须在此逐条列出，
        不再是「静默留脏」。
        """
        return [f"{r.item}: {r.detail}" for r in self.rows
                if r.status == STATUS_NEEDS_MANUAL or r.dirty_list]

    def exit_code(self) -> int:
        """统一退出码映射：NEEDS_MANUAL > SKIP/OK。"""
        return EXIT_NEEDS_MANUAL if self.needs_manual() else EXIT_OK


# ── 六⑦：写盘前置断言（引用即断言）────────────────────────────────
@dataclass(frozen=True)
class Reference:
    """新生成文件中的一条外部路径引用；写盘前断言其存在且非空。

    `rel` 为相对 target_root 的路径（绝对路径按原样判定）。空串/纯空白
    直接非法（边界七件套：空串面）。
    """

    rel: str
    kind: str = "file"     # file / dir

    def resolve(self, target_root: Path) -> Path:
        p = Path(self.rel)
        return p if p.is_absolute() else Path(target_root) / p


def check_references(target_root: Path,
                     refs: Iterable[Reference]) -> list[str]:
    """返回违规描述清单（空 = 全部通过）。

    判据：路径必须存在；kind=file 时必须是常规文件且非空（size>0）；
    kind=dir 时必须是非空目录。任何不满足 → 一条违规（引用即断言，
    引用了不存在的路径说明生成内容与目标仓现实不符）。
    """
    bad: list[str] = []
    for ref in refs:
        if not isinstance(ref.rel, str) or not ref.rel.strip():
            bad.append("引用路径为空/纯空白（非法引用）")
            continue
        p = ref.resolve(target_root)
        if ref.kind == "dir":
            try:
                if not p.is_dir():
                    bad.append(f"{ref.rel}: 引用目录不存在")
                    continue
                if not any(p.iterdir()):
                    bad.append(f"{ref.rel}: 引用目录为空")
            except OSError as exc:
                bad.append(f"{ref.rel}: 引用目录不可读（{exc}）")
            continue
        try:
            if not p.exists():
                bad.append(f"{ref.rel}: 引用文件不存在")
            elif not p.is_file():
                bad.append(f"{ref.rel}: 引用路径不是常规文件")
            elif p.stat().st_size == 0:
                bad.append(f"{ref.rel}: 引用文件为空（0 字节）")
        except OSError as exc:
            bad.append(f"{ref.rel}: 引用文件不可读（{exc}）")
    return bad


# ── 六⑥：主检出守卫 ──────────────────────────────────────────────
def is_main_checkout(repo_root: Path) -> bool:
    """仓根是否为主检出（非 linked worktree）。

    三重判定（任一说「非主检出」即 False）：
    - 路径含 `.worktrees` 段（中央库 worktree 约定）；
    - `git rev-parse --git-dir` != `--git-common-dir`（linked worktree 的
      git-dir 指向主仓 .git/worktrees/<名>）；
    - 非 git 仓（无法证明是主检出 → 保守拒绝 `--apply`）。
    """
    root = Path(repo_root).absolute()
    if ".worktrees" in root.parts:
        return False
    gd = _git_out(root, "rev-parse", "--git-dir")
    gcd = _git_out(root, "rev-parse", "--git-common-dir")
    if gd is None or gcd is None:
        return False
    return os.path.realpath(root / gd) == os.path.realpath(root / gcd)


def assert_main_checkout(repo_root: Path, apply: bool = True) -> None:
    """`--apply` 前的守卫腿：非主检出时抛 ApplyContractError。

    dry-run 不触发（读腿无路径伪影风险）。调用方捕获后归 exit 2
    （守卫拒绝 = 配置/环境错误，不是「运行结果」）。
    """
    if not apply:
        return
    if not is_main_checkout(repo_root):
        raise ApplyContractError(
            f"非主检出（{Path(repo_root)}）：拒绝 --apply——linked worktree 下"
            "写盘会把 worktree 路径写进外部仓（TK-0049 事故形态）；"
            "请在主检出运行，或仅跑 dry-run")


def _git_out(cwd: Path, *args: str) -> str | None:
    """跑 git 并返回 stdout（去尾换行）；失败/无 git 返回 None。"""
    return _git_out_with(subprocess.run, cwd, *args)


def _git_out_with(runner: Callable[..., Any], cwd: Path,
                  *args: str) -> str | None:
    """`_git_out` 的注入版：runner 缺省 subprocess.run（单测替换面）。"""
    try:
        r = runner(["git", "-C", str(cwd), *args],
                   capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


# ── 六②：脏检查（双腿一致）───────────────────────────────────────
def dirty_scan(repo_root: Path, paths: Iterable[Path]
               ) -> tuple[list[str], list[str]]:
    """返回 (dirty, undecided)——**两腿名字如实**，不再把未判项叫 clean。

    P2④（TK-0059 双审 R1）：旧实现把结果变量命名 `clean` 而语义是「脏项
    清单」（名字与语义相反），且 git 异常/非 0 返回时该路径直接**当干净
    放过**（fail-open）。现拆分：

    - `dirty`：确认脏（被 gitignore / `status --porcelain` 非空）；
    - `undecided`：**未能判定**（git 命令非 0/异常/超时）——调用方必须
      显式记录（`run()` 归 NEEDS_MANUAL），不得当干净。

    判据（与 sync_agents_clauses 写前脏检查同口径，但按路径批量）：
    - 被 gitignore（`git check-ignore` 命中）→ 脏（porcelain 恒看不见，
      照写会静默覆盖不可提交内容）；
    - `git status --porcelain -- <path>` 非空 → 脏。
    非 git 仓 → 无锁可死（bootstrap 首次注入场景）：dirty=[] / undecided=[]。
    """
    dirty: list[str] = []
    undecided: list[str] = []
    if not _is_git_repo(repo_root):
        return dirty, undecided
    for p in paths:
        p = Path(p)
        if not p.exists() and not p.is_symlink():
            continue  # 新建目标无脏可言
        try:
            ig = subprocess.run(
                ["git", "-C", str(repo_root), "check-ignore", "--", str(p)],
                capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            ig = None
        if ig is not None and ig.returncode == 0:
            dirty.append(str(p))
            continue
        if ig is not None and ig.returncode not in (0, 1):
            # check-ignore 非 0/1（配置损坏等）→ 无法判定，不得当干净
            undecided.append(f"{p}（git check-ignore rc={ig.returncode}）")
            continue
        try:
            st = subprocess.run(
                ["git", "-C", str(repo_root), "status", "--porcelain",
                 "--", str(p)],
                capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            undecided.append(f"{p}（git status 异常/超时，未判定）")
            continue
        if st.returncode == 0:
            if st.stdout.strip():
                dirty.append(str(p))
        else:
            undecided.append(f"{p}（git status rc={st.returncode}，未判定）")
    return dirty, undecided


def dirty_paths(repo_root: Path, paths: Iterable[Path]) -> list[str]:
    """确认脏的相对路径清单（`dirty_scan` 的兼容包装，只取 dirty 腿）。

    需要区分「未判定」时用 `dirty_scan`——未判定 ≠ 干净（fail-open 面）。
    """
    return dirty_scan(repo_root, paths)[0]


def _is_git_repo(path: Path) -> bool:
    return _git_out(path, "rev-parse", "--is-inside-work-tree") == "true"


def _is_git_repo_with(runner: Callable[..., Any], path: Path) -> bool:
    return _git_out_with(runner, path,
                         "rev-parse", "--is-inside-work-tree") == "true"


# ── 六③：原子写 ──────────────────────────────────────────────────
def atomic_write_text(path: Path, text: str) -> None:
    """temp + `os.replace` + 目录 fsync——绝不截断重写半途崩溃留半截文件。

    temp 与目标同目录（保证 `os.replace` 同文件系统原子）；任何异常先
    unlink temp 再抛（不留 `.tmp` 尸体）。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── 写盘单点（★①）：其余文件系统写原语也收编在此 ──────────────────
# 结构不变量：`scripts/check-apply-contract.py` 断言「含写盘原语的文件集合 ⊆
# 契约模块 + 测试 + 显式挂账」。所有会写盘的非文本动作（软链/删除/移动/
# 建目录/追加 JSONL）都必须经本模块——调用方不得再持裸原语。
def ensure_dir(path: Path) -> None:
    """建目录（含父级，幂等）——目录写原语的契约单点。"""
    Path(path).mkdir(parents=True, exist_ok=True)


def remove_file(path: Path) -> bool:
    """删除文件/软链（目录拒删——防误删整树）。返回是否实际删除。"""
    p = Path(path)
    if p.is_dir() and not p.is_symlink():
        raise ApplyContractError(
            f"拒绝删除目录（{p}）——remove_file 只处理文件/软链；"
            "目录删除须人工裁决")
    try:
        p.unlink()
        return True
    except FileNotFoundError:
        return False


def move_path(src: Path, dst: Path) -> None:
    """同盘 `os.replace`；跨盘退化为 `shutil.move`（目录亦可）。"""
    src, dst = Path(src), Path(dst)
    ensure_dir(dst.parent)
    try:
        os.replace(src, dst)
    except OSError:
        import shutil
        shutil.move(str(src), str(dst))


def atomic_symlink(link: Path, target: str | Path) -> None:
    """原子建/换软链：同目录 tmp + `os.replace`（不留下半截链接）。

    `target` 原样写入（调用方给相对路径，禁本函数自行 relpath——
    相对基准属调用方语义）。
    """
    link = Path(link)
    ensure_dir(link.parent)
    tmp = link.parent / f".{link.name}.{os.getpid()}.linktmp"
    try:
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(str(target), tmp)
        os.replace(tmp, link)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _append_bytes(path: Path, data: bytes) -> None:
    """append-only 单次写 + fsync（短写循环：一行不撕裂的前提是写满）。"""
    path = Path(path)
    ensure_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def append_jsonl_record(path: Path, record: dict) -> Path:
    """追加一条 JSONL 记录（非执行账台账如 decisions.jsonl 的写单点）。"""
    path = Path(path)
    _append_bytes(path,
                  (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
    return path


def git_mv(repo_root: Path, src: Path, dst: Path) -> None:
    """`git mv`（保留历史）——迁移腿的唯一 git mv 原语落点。

    非 git 仓/未跟踪文件由调用方改走 `move_path`。失败抛
    `subprocess.CalledProcessError`（调用方转 NEEDS_MANUAL）。
    """
    ensure_dir(Path(dst).parent)
    subprocess.run(["git", "-C", str(repo_root), "mv", str(src), str(dst)],
                   check=True, capture_output=True)


# ── 六⑤：auto-commit ─────────────────────────────────────────────
def auto_commit(repo_root: Path, paths: Iterable[Path], message: str,
                *, git_runner: Callable[..., Any] | None = None) -> str:
    """把 paths 圈进一次 commit（pathspec 限定，不动侧写暂存内容）。

    返回空串 = 成功；非空 = 失败原因（调用方记 NEEDS_MANUAL，不静默留脏）。
    非 git 仓 = 成功（bootstrap 初始态无锁可死）。提交失败一律**不**回滚
    已写入内容——内容已落盘是事实，交人工收尾。
    `git_runner` 为注入面（缺省 subprocess.run；单测替换，不改生产语义）。
    """
    runner = git_runner or subprocess.run
    paths = [str(Path(p)) for p in paths]
    if not paths:
        return ""
    if not _is_git_repo_with(runner, repo_root):
        return ""
    try:
        runner(["git", "-C", str(repo_root), "add", "--", *paths],
               capture_output=True, timeout=30, check=True)
        r = runner(["git", "-C", str(repo_root), "commit", "-m", message,
                    "--", *paths],
                   capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        return tail[-1] if tail else f"git commit rc={r.returncode}"
    return ""


# ── 六④：执行账 ──────────────────────────────────────────────────
def ledger_path(repo_root: Path, name: str) -> Path:
    """执行账路径：`<repo_root>/logs/<name>_apply.jsonl`（唯一形态）。

    name 只允许 [A-Za-z0-9_.-]，禁路径分隔符（防借 name 逃逸 logs/ 目录）。
    """
    if not name or not str(name).strip():
        raise ApplyContractError("执行账名非空必填")
    if any(c in str(name) for c in ("/", "\\")) or str(name) in (".", "..") \
            or ".." in str(name):
        raise ApplyContractError(f"执行账名非法（含路径分隔符/上级引用）：{name!r}")
    return Path(repo_root) / LEDGER_DIR / f"{name}_apply.jsonl"


def ledger_records(rows: Iterable[Row | WriteRecord],
                   default_action: str = "") -> list[WriteRecord]:
    """Row / WriteRecord 混合集 → 执行账记录集（**SKIP 丢弃**）。

    P0-2「账本仅写/拒写动作入账」：dry-run 的计划项（STATUS_SKIP）不是执行，
    不得落账——`<auto-commit>` 这类 OK 行 action 为空时补 `default_action`。
    本函数是「哪些行进账」的**唯一判据**，`run()`/`mark()` 共用。
    """
    out: list[WriteRecord] = []
    for r in rows:
        if isinstance(r, WriteRecord):
            rec = r
        else:
            if r.status == STATUS_SKIP:
                continue
            rec = WriteRecord(item=r.item, action=r.action or default_action,
                              detail=r.detail, path=r.path, status=r.status,
                              dirty_list=list(r.dirty_list))
        if rec.status == STATUS_SKIP:
            continue
        out.append(rec)
    return out


def append_ledger(repo_root: Path, name: str,
                  rows: Iterable[Row | WriteRecord],
                  extra: dict | None = None) -> Path | None:
    """追加执行账（append-only JSONL，单次写 + fsync）。

    只在 `--apply` 实跑后调用（dry-run 无执行可记）。每行**唯一 schema**：
    ts/mode/name/script/item/status/action/detail/path（+可选 dirty_list，
    +extra）。SKIP 项被 `ledger_records` 丢弃——全 SKIP 时不落任何空文件
    （「无执行可记」）。返回落盘路径；无可记项时返回 None（未创建文件）。
    """
    records = ledger_records(rows)
    if not records:
        return None
    path = ledger_path(repo_root, name)
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    lines = []
    for r in records:
        rec = {"ts": ts, "mode": "apply", "name": name,
               "item": r.item, "status": r.status, "action": r.action,
               "detail": r.detail, "path": r.path}
        if r.source:
            rec["source"] = r.source
        if r.dirty_list:
            rec["dirty_list"] = list(r.dirty_list)
        if extra:
            rec.update(extra)
        lines.append(json.dumps(rec, ensure_ascii=False) + "\n")
    _append_bytes(path, "".join(lines).encode("utf-8"))
    return path


def observability_path(repo_root: Path, name: str) -> Path:
    """观测账路径：`<repo_root>/logs/<name>.jsonl`（与执行账分名，防混淆）。

    与 `ledger_path` 同一校验规则（name 仅 [A-Za-z0-9_.-]，禁路径分隔符）。
    观测账用于「只读快照/统计」，无执行动作语义，故不带 `_apply` 后缀。
    """
    if not name or not str(name).strip():
        raise ApplyContractError("观测账名非空必填")
    if any(c in str(name) for c in ("/", "\\")) or str(name) in (".", "..") \
            or ".." in str(name):
        raise ApplyContractError(f"观测账名非法（含路径分隔符/上级引用）：{name!r}")
    return Path(repo_root) / LEDGER_DIR / f"{name}.jsonl"


def append_observability(repo_root: Path, name: str,
                         records: Iterable[dict], *,
                         path: Path | None = None) -> Path | None:
    """追加观测账（append-only JSONL，单次写 + fsync）；空集不建文件。"""
    recs = [r for r in records if isinstance(r, dict)]
    if not recs:
        return None
    target = Path(path) if path is not None else observability_path(repo_root, name)
    payload = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                      for r in recs)
    _append_bytes(target, payload.encode("utf-8"))
    return target


def acquire_lock(repo_root: Path, name: str):
    """非阻塞独占文件锁（发布/长任务串行）；返回持有句柄（close 释放），被占则 None。

    路径固定 `<repo_root>/.governance/.cache/locks/<name>.lock`（I-155：原
    `logs/<name>.lock` 会在项目树留未跟踪产物）；仅用于运行期互斥，若文件
    已存在直接复用（锁内容不承载状态）。
    """
    import fcntl
    if not name or any(c in str(name) for c in ("/", "\\")) or ".." in str(name):
        raise ApplyContractError(f"锁名非法：{name!r}")
    path = Path(repo_root) / LOCK_DIR / f"{name}.lock"
    ensure_dir(path.parent)
    fh = open(path, "a", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def with_lock(repo_root: Path, name: str, func):
    """在独占文件锁内执行 func()；锁被占返回 None（调用方决定 rc/提示）。

    锁句柄生命周期完全在本模块内（调用方不接触 open/close），避免契约
    半接入检测把 close 当裸写盘站点。
    """
    fh = acquire_lock(repo_root, name)
    if fh is None:
        return None
    try:
        return func()
    finally:
        fh.close()


# ── 契约本体 ─────────────────────────────────────────────────────
@dataclass
class Item:
    """一个写盘目标（调用方逐个声明，契约统一执行安全栏）。

    `target_root` 为该条**前置断言**的相对引用解析基准（缺省取契约的
    `target_root`）——跨仓通道里同一轮可能写多个不同项目仓，逐条覆盖。
    """

    path: Path                                  # 绝对目标路径
    content: str = ""                           # 目标写入内容（new_text 已算好）
    action: str = "WRITE"                       # ADD / UPDATE / WRITE / LINK
    item: str = ""                              # 报告标识（缺省取 path 名）
    refs: list[Reference] = field(default_factory=list)  # 写盘前置断言
    commit: bool = True                         # 是否纳入 auto-commit
    target_root: Path | None = None             # 逐条断言基准（缺省=契约值）
    dirty: bool | None = None                   # 逐条脏检查覆盖（None=用 run 缺省；
                                                # False = 本项由调用方自身产生，显式豁免）

    def label(self) -> str:
        return self.item or str(self.path)

    def rel(self, repo_root: Path) -> str:
        try:
            return str(Path(self.path).relative_to(repo_root))
        except ValueError:
            return str(self.path)


@dataclass(frozen=True)
class WriteRecord:
    """一条**待入执行账**的记录（非 `run()` 主腿的写盘动作也走它）。

    P0-2 单 schema：执行账八键 ts/mode/name/item/status/action/detail/path
    由 `append_ledger` 统一产出；调用方只能提供这七个内容字段，**永远拿不到
    文件句柄**——裸账本写入面在契约外不存在。
    `status` 恒为 STATUS_OK（写入/重定向）或 STATUS_NEEDS_MANUAL（拒写）；
    缺省 dry-run 的计划项（STATUS_SKIP）由 `append_ledger` 丢弃。
    """

    item: str
    action: str
    detail: str = ""
    path: str = ""
    status: str = STATUS_OK
    source: str = ""
    dirty_list: list[str] = field(default_factory=list)

    def to_row(self) -> "Row":
        return Row(item=self.item, status=self.status, action=self.action,
                   detail=self.detail, path=self.path, source=self.source,
                   dirty_list=list(self.dirty_list))


class ApplyContract:
    """跨仓写盘通道契约对象（一个脚本一个实例）。

    `name` 用于执行账文件名（`logs/<name>_apply.jsonl`）与 auto-commit 消息。
    `repo_root` 为**被写仓**根（脏检查/auto-commit 的作用域）；
    `target_root` 为写盘目标的根（前置断言里相对引用的解析基准，缺省=repo_root）。
    """

    def __init__(self, name: str, repo_root: Path, *,
                 target_root: Path | None = None,
                 commit_message: str | None = None,
                 ledger_root: Path | None = None):
        self.name = str(name)
        self.repo_root = Path(repo_root).absolute()
        self.target_root = Path(target_root).absolute() if target_root \
            else self.repo_root
        # P2②：执行账落点可与被写仓解耦——跨项目批量通道统一把账本落在
        # **调用方根**（部署根/中央库），不再逐项目仓各写一份（口径不一，
        # 且项目仓不可写时 OSError 会中断整轮）。缺省=被写仓（单仓语义）。
        self.ledger_root = Path(ledger_root).absolute() if ledger_root \
            else self.repo_root
        self.commit_message = commit_message or (
            f"chore(governance): {self.name} 跨仓写盘自动同步")

    # 六⑦：写盘前置断言（独立入口，供调用方在算内容时就近调用）
    def assert_references(self, refs: Iterable[Reference]) -> None:
        bad = check_references(self.target_root, refs)
        if bad:
            raise ApplyContractError(
                f"写盘前置断言失败（引用即断言）：{'; '.join(bad)}")

    # 六①：主执行面
    def run(self, items: Iterable[Item], *, apply: bool = False,
            dirty: bool = True, commit: bool = True,
            ledger: bool = True, guard: bool = True,
            dirty_manifest: bool = True) -> Report:
        """按安全栏执行 items；返回三态 Report。

        - `apply=False`（缺省）= dry-run：只判定与报告，零写盘、零执行账。
        - `apply=True`：主检出守卫 → 逐项脏检查 → 前置断言 → 原子写 →
          批量 auto-commit → 执行账。
        - `dirty=False`：调用方已自行完成脏检查（如按文件粒度预判），
          契约不再重复检查；关闭是**显式**的，报告如实标注。
        - `commit=False`：显式不 auto-commit（报告里转显式脏清单）。
        - `dirty_manifest=True`（缺省）：**已写未提交**项逐条产出显式脏清单
          行（P1-3，与 `Item.commit` 解耦）——OK 且未 commit 不再静默。
        - `ledger=False`：调用方自行收口执行账（跨项目批量轮里账本落在
          部署根而非逐项目仓）——返回的 Report 由调用方交 `append_ledger`/
          `mark()` 入账；契约仍是**唯一** schema 产出点。
        - `guard=False`：调用方已对目标仓显式调用 `assert_main_checkout`
          （逐仓守卫腿）——签名保留 `guard` 参数使该委托在源码中可见，
          闸侧据此断言（P1-1）。缺省 `True` = 契约自带守卫，不静默放行。
        """
        items = list(items)
        rep = Report(self.name)
        # 六⑥：主检出守卫先于一切写盘判定（worktree 下直接拒绝整轮）。
        # guard=False 只在调用方已逐仓显式守卫时使用（P0-1 逐仓守卫腿）。
        if guard:
            assert_main_checkout(self.repo_root, apply=apply)
        if not apply:
            for it in items:
                rep.add(it.label(), STATUS_SKIP, action=it.action,
                        detail="[dry-run] 将执行（未执行）", path=it.rel(self.repo_root))
            rep.notes.append("dry-run：零写盘、零执行账（无执行可记）")
            return rep
        if not dirty:
            rep.notes.append("脏检查显式关闭（调用方自检）")
        for it in items:
            label = it.label()
            rel = it.rel(self.repo_root)
            # 六②：脏检查（目标有未提交改动 → 拒覆写；**未判定**也拒，P2④）
            # 逐条 `Item.dirty` 可覆盖：`False` = 本项由调用方自身产生
            # （如迁移腿自己的 staged rename），显式豁免并留痕。
            check_dirty = dirty if it.dirty is None else it.dirty
            if check_dirty:
                d, undecided = dirty_scan(self.repo_root, [it.path])
                if d:
                    rep.add(label, STATUS_NEEDS_MANUAL, action=it.action,
                            detail="目标有未提交改动（git 脏/gitignore）——拒绝覆写",
                            path=rel, dirty_list=[str(it.path)])
                    continue
                if undecided:
                    rep.add(label, STATUS_NEEDS_MANUAL, action=it.action,
                            detail="脏检查未判定（git 异常/非 0）——显式记未判项，"
                                    "不当干净放过：" + "；".join(undecided),
                            path=rel, dirty_list=undecided)
                    continue
            elif it.dirty is False:
                rep.notes.append(
                    f"{label}: 脏检查显式豁免（Item.dirty=False——调用方自身"
                    "产生的写，已在账本留痕）")
            # 六⑦：写盘前置断言（引用即断言；逐条基准可覆盖）
            try:
                if it.target_root is not None:
                    bad = check_references(it.target_root, it.refs)
                    if bad:
                        raise ApplyContractError(
                            f"写盘前置断言失败（引用即断言）：{'; '.join(bad)}")
                else:
                    self.assert_references(it.refs)
            except ApplyContractError as exc:
                rep.add(label, STATUS_NEEDS_MANUAL, action=it.action,
                        detail=str(exc), path=rel)
                continue
            # 六③：原子写
            try:
                atomic_write_text(it.path, it.content)
            except OSError as exc:
                rep.add(label, STATUS_NEEDS_MANUAL, action=it.action,
                        detail=f"不可写：{exc}", path=rel)
                continue
            rep.add(label, STATUS_OK, action=it.action,
                    detail=f"已写入（{len(it.content)} 字符）", path=rel)
            rep.written.append(str(it.path))
            if it.commit:
                rep.applied.append(str(it.path))
        # 六⑤：auto-commit（批量一次；失败转 NEEDS_MANUAL 不静默留脏）
        committed: set[str] = set()
        if commit and rep.applied:
            err = auto_commit(self.repo_root, rep.applied,
                              self.commit_message)
            if err:
                rep.add("<auto-commit>", STATUS_NEEDS_MANUAL,
                        detail=f"已写入但自动 commit 失败（{err}）——请人工收尾")
                rep.notes.append("auto-commit 失败：写入内容保留，脏状态交人工")
            else:
                committed = set(rep.applied)
        elif not commit and rep.applied:
            rep.add("<auto-commit>", STATUS_NEEDS_MANUAL,
                    detail="显式未 auto-commit（commit=False）——显式脏清单",
                    dirty_list=list(rep.applied))
        # P1-3：显式脏清单——凡写了但没进任何 commit 的项逐条列出（与
        # `Item.commit` 解耦：commit=False 的项过去既不提交也不入清单）。
        if dirty_manifest:
            label_by_path = {str(it.path): it.label() for it in items}
            rel_by_path = {str(it.path): it.rel(self.repo_root) for it in items}
            for path in rep.written:
                if path in committed:
                    continue
                rep.add("<dirty-manifest>", STATUS_OK, action="DIRTY",
                        detail="已写入但未 auto-commit——显式脏清单，"
                               "须人工提交或调用方显式收口",
                        path=rel_by_path.get(path, ""),
                        dirty_list=[path])
                rep.notes.append(
                    f"显式脏清单：{label_by_path.get(path, path)} 已写入未提交")
        # 六④：执行账（仅 apply 实跑；SKIP 项不入账——P0-2「SKIP 不入账」）
        if ledger:
            append_ledger(self.ledger_root, self.name,
                          ledger_records(rep.rows, default_action="WRITE"))
        return rep

    # 六④：非 run() 主腿的写盘动作入账面（P0-1）
    def mark(self, item: str, *, action: str, detail: str = "",
             path: str = "", status: str = STATUS_OK,
             dirty_list: Iterable[str] | None = None) -> Row:
        """记一条执行账动作并返回契约 `Row`。

        给软链/`git mv`/目录操作等**非文本直写**的写盘动作用：调用方先自行
        完成该动作（安全栏各自判定），再经此入账——账本仍是
        `append_ledger` 单点产出（同一 schema、同一 fsync、同一 SKIP 过滤）。
        `status` 只接受 OK / NEEDS_MANUAL（拒写也必须入账，SKIP 不入账）。
        """
        if status not in (STATUS_OK, STATUS_NEEDS_MANUAL):
            raise ApplyContractError(
                f"执行账只收写入/拒写动作（OK/NEEDS_MANUAL），got {status!r}"
                "——dry-run 计划项（SKIP）不入账")
        rec = WriteRecord(item=item, action=action, detail=detail, path=path,
                          status=status, dirty_list=list(dirty_list or []))
        append_ledger(self.ledger_root, self.name, [rec])
        return rec.to_row()
