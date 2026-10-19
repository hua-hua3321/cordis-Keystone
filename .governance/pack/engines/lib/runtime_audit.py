"""runtime_audit — 运行时执法腿（TK-central-governance-0059 R4 ★②，**主证据**）。

为什么需要它（R4 方向性要求的核心）：静态 denylist 无法证明「不存在写盘」
（R1-R3 三轮三种绕过）。运行时审计钩子是**行为证据**——不依赖语法猜测：
把 `sys.addaudithook` 装在生产入口上跑一遍，看**真实发生**了哪些文件系统写
事件、它们从哪个模块发起。

审计事件（CPython `sys.addaudithook` 语义）：
- `open`（含内建 `open()` / `io.open` / `Path.open` / `os.open`）：写模式才算
  写事件（读模式忽略——否则噪声淹没信号）；
- `os.remove` / `os.rename` / `os.link` / `os.symlink` / `os.mkdir` /
  `os.rmdir` / `os.chmod` / `os.truncate` / `os.replace` / `os.utime`：写事件；
- `os.system` / `subprocess.Popen`：**进程写事件**（外部进程可能写盘）；
- `shutil.copyfile` / `shutil.copymode` / `shutil.copystat` / `shutil.move` /
  `shutil.rmtree`：写事件。

判定（`audit_summary`）：
- `dry_run=True` → 断言**零写事件**（连执行账都不写；契约第①栏的运行时镜像）；
- 否则 → 断言所有写事件**均来自契约模块**
  （`engines/lib/apply_contract.py` / `gate_contract.py` / `ledger.py` /
  `write_surface.py`）或显式允许面（测试/tmp/解释器内部）。

**注入隔离**：目标代码以 **subprocess** 运行（`--worker` 子命令）——被审代码
无法清除本进程的审计钩子（`sys.addaudithook` 一旦装上在 CPython 里不可移除，
且独立进程无法影响父进程）。

已知边界（与静态腿的「诚实降级」呼应）：审计钩子看得到**父进程内**发起的写
系统调用；被 spawn 的外部进程**内部**的写盘只以 `subprocess.Popen`/`os.system`
事件暴露（外部进程自己不再被插桩）。这是行为证据的天然边界，如实记录。

退出码：0 = 与契约一致；1 = 违规（写事件越界/dry-run 有写）；2 = 参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# 契约模块（写盘的唯一合法来源）
CONTRACT_MODULES = frozenset({
    "engines/lib/apply_contract.py",
    "engines/lib/gate_contract.py",
    "engines/lib/ledger.py",
    "engines/lib/write_surface.py",
})
# 允许面（非「跨仓写盘」语义）：测试面、临时目录、解释器内部
ALLOWED_PATH_HINTS = ("/tmp/", "/var/folders/", "/private/var/folders/",
                      "/dev/null", "/dev/urandom", "/dev/random")
ALLOWED_MODULE_HINTS = ("runtime_audit.py", "/unittest/", "/pytest",
                        "site-packages/coverage", "/importlib/")
# 解释器内部产物：`__pycache__`/`.pyc` 写盘不是「通道写盘」，且由
# `PYTHONDONTWRITEBYTECODE=1` 之外的因素（import 时机）触发——不当写事件。
INTERNAL_WRITE_HINTS = ("__pycache__", ".pyc")

# 写模式判定（与静态腿同一口径）
_WRITE_MODE_CHARS = "wax+"
WRITE_AUDIT_EVENTS = frozenset({
    "open", "os.remove", "os.rename", "os.link", "os.symlink", "os.mkdir",
    "os.rmdir", "os.chmod", "os.truncate", "os.replace", "os.utime",
    "os.system", "subprocess.Popen", "shutil.copyfile", "shutil.copymode",
    "shutil.copystat", "shutil.move", "shutil.rmtree",
})
PROCESS_EVENTS = frozenset({"os.system", "subprocess.Popen"})


@dataclass
class WriteEvent:
    event: str
    detail: str
    caller: str
    is_write: bool = True

    def to_json(self) -> dict:
        return {"event": self.event, "detail": self.detail,
                "caller": self.caller}


@dataclass
class AuditReport:
    events: list[WriteEvent] = field(default_factory=list)
    total_considered: int = 0
    error: str = ""

    def write_events(self) -> list[WriteEvent]:
        return [e for e in self.events if e.is_write]


def _caller_modules(skip: int = 0) -> list[str]:
    """当前调用栈的文件路径（从最外层开始；`skip` 跳过本模块内部帧）。

    用 `frame.f_code.co_filename` 而非 inspect（审计钩子内性能敏感且要
    避免再触发事件）。
    """
    out: list[str] = []
    f = sys._getframe(1)  # noqa: SLF001 - 审计钩子内部必须极简
    while f is not None:
        out.append(f.f_code.co_filename)
        f = f.f_back
    return list(reversed(out))


def _mode_is_write(mode) -> bool:
    if not isinstance(mode, str):
        return True                      # 未知/非常量 mode → 待判（保守）
    return any(c in mode for c in _WRITE_MODE_CHARS)


def _event_is_write(event: str, args: tuple) -> bool:
    if event not in WRITE_AUDIT_EVENTS:
        return False
    if event == "open":
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else None
        if isinstance(mode, str) and mode:
            return _mode_is_write(mode)
        if isinstance(flags, int):
            # os.open(path, flags)：O_WRONLY/O_RDWR/O_CREAT/O_APPEND/O_TRUNC
            wbits = (getattr(os, "O_WRONLY", 1) | getattr(os, "O_RDWR", 2)
                     | getattr(os, "O_CREAT", 64) | getattr(os, "O_APPEND", 8)
                     | getattr(os, "O_TRUNC", 512))
            return bool(flags & wbits)
        return False                     # 纯读 open（内建 open 默认 'r'）
    return True


class _Recorder:
    """审计钩子记录器（只记录，不阻断——行为证据腿）。"""

    def __init__(self, max_events: int = 20000):
        self.events: list[WriteEvent] = []
        self.considered = 0
        self.max_events = max_events
        self.busy = False

    def hook(self, event: str, args: tuple) -> None:
        if self.busy or event not in WRITE_AUDIT_EVENTS:
            return
        self.busy = True
        try:
            self.considered += 1
            if not _event_is_write(event, args):
                return
            if len(self.events) >= self.max_events:
                return
            detail = ""
            if args:
                first = args[0]
                if isinstance(first, (str, bytes, os.PathLike)):
                    detail = os.fspath(first) if not isinstance(first, bytes) \
                        else first.decode("utf-8", "replace")
                else:
                    detail = repr(first)[:200]
            if any(h in detail for h in INTERNAL_WRITE_HINTS):
                return              # 解释器内部产物（__pycache__/.pyc）
            stack_pre = _caller_modules()
            if _is_worker_self_report(event, args, detail, stack_pre):
                return              # 证据腿自身写（worker 报告/内部 fd），非目标写
            if event == "open" and len(args) > 1 and isinstance(args[1], str):
                detail = f"{detail} [mode={args[1]}]"
            stack = _caller_modules()
            caller = _attribute_caller(stack)
            self.events.append(WriteEvent(event=event, detail=detail,
                                          caller=caller))
        finally:
            self.busy = False


_SELF_FILES = frozenset()


def _is_worker_self_report(event: str, args: tuple, detail: str,
                           stack: list[str]) -> bool:
    """是否**证据腿自身**的写（worker 报告输出 / 内部 fd 分配）。

    这类写不属被审目标——必须排除，否则 dry-run 恒红（实测：装钩子后
    首次审计事件带 `open 3 [mode=w]`，caller 归因到本模块；它是 worker
    启动期的内部 fd 分配，不是目标写的文件）。
    判据：调用栈里**只剩**本模块帧（目标代码未参与）→ 内部写。
    """
    if event in ("os.write", "os.fsync"):
        return True
    if event == "open":
        first = args[0] if args else None
        if first == 1:
            return True
        if "AUDIT_REPORT" in detail:
            return True
        # 目标代码未参与调用栈 → 本模块内部写
        non_self = [p for p in stack
                    if "runtime_audit.py" not in p and not p.startswith("<")]
        if not non_self:
            return True
    return False


def _attribute_caller(stack: list[str]) -> str:
    """把写事件归因到**最靠近目标代码**的那一帧（跳过本模块与标准库帧）。

    例：`Path.write_text` 的实际 `open` 在 `pathlib/__init__.py` 里发起，
    但归因应指向调用 `write_text` 的项目模块（否则「越界写事件」报告会
    全指向标准库，失去可操作性）。
    """
    for p in reversed(stack):
        if "runtime_audit.py" in p:
            continue
        if "/lib/python" in p or p.startswith("<"):
            continue
        return p
    return stack[-1] if stack else "<unknown>"


def install_recorder(max_events: int = 20000) -> _Recorder:
    rec = _Recorder(max_events=max_events)
    sys.addaudithook(rec.hook)
    return rec


# ── 判定 ─────────────────────────────────────────────────────────
def _is_allowed_event(ev: WriteEvent, root: Path) -> tuple[bool, str]:
    caller = ev.caller.replace("\\", "/")
    detail = ev.detail
    for mod in CONTRACT_MODULES:
        if caller.endswith(mod):
            return True, f"契约模块（{mod}）"
    for hint in ALLOWED_MODULE_HINTS:
        if hint in caller:
            return True, f"允许面（模块 {hint}）"
    for hint in ALLOWED_PATH_HINTS:
        if hint in detail:
            return True, f"允许面（路径 {hint}）"
    try:
        rel = str(Path(detail.split(" ")[0]).resolve().relative_to(root))
        if rel.startswith("logs/"):
            return True, "仓内 logs/ 运行时产物面"
    except (ValueError, OSError):
        pass
    return False, ""


def audit_summary(report: AuditReport, *, root: Path,
                  dry_run: bool) -> tuple[str, list[str]]:
    """返回 (verdict, issues)。verdict ∈ {pass, fail}。

    - `dry_run=True`：零写事件才算 pass（契约「缺省 dry-run」的运行时镜像）；
    - 否则：每个写事件必须来自契约模块或显式允许面（否则 list 出来）。
    """
    writes = report.write_events()
    issues: list[str] = []
    if report.error:
        issues.append(f"被审目标异常终止：{report.error}")
    if dry_run:
        for ev in writes:
            issues.append(
                f"dry-run 出现写事件：{ev.event} {ev.detail}（caller="
                f"{_short(ev.caller, root)}）——缺省 dry-run 要求零写盘")
        return ("fail" if issues else "pass"), issues
    for ev in writes:
        ok, why = _is_allowed_event(ev, root)
        if not ok:
            issues.append(
                f"写事件越界：{ev.event} {ev.detail}（caller="
                f"{_short(ev.caller, root)}）——非契约模块发起（★② 运行时"
                "执法：写盘必须经 engines/lib 契约层）")
    return ("fail" if issues else "pass"), issues


def _short(path: str, root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(root))
    except (ValueError, OSError):
        return path


# ── 被审目标的装载与执行 ─────────────────────────────────────────
def load_target(root: Path, script: str):
    """把目标脚本当模块装载（不执行 `__main__` 块）。返回模块。"""
    import importlib.util
    p = Path(script)
    if not p.is_absolute():
        p = (root / script).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"被审脚本不存在：{p}")
    name = f"_audit_target_{p.stem}"
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_worker(payload: dict) -> int:
    """子进程 worker：装钩子 → 跑目标 → 把报告写 stdout（一行 JSON）。

    报告输出走 fd 1 的 `os.write`（**先于**目标执行完成但**在**钩子内被
    内部面过滤）：`open(1,'w')` 与 `os.write(1,…)` 都在审计事件面内，故
    它们必须归属于「被审目标之外」（否则 worker 自报本身会被记成写事件，
    污染 dry-run 零写断言——实测假红面）。
    """
    root = Path(payload["root"])
    rec = install_recorder()
    err = ""
    fname = payload.get("func") or "main"
    argv = payload.get("argv") or []
    old_argv = sys.argv[:]
    sys.argv = [payload["script"], *argv]
    try:
        mod = load_target(root, payload["script"])
        fn = getattr(mod, fname, None)
        if fn is None:
            raise AttributeError(f"{payload['script']} 无 {fname}() 入口")
        fn()
    except BaseException as exc:  # noqa: BLE001 - 目标异常要如实记录
        err = f"{type(exc).__name__}: {exc}"
    finally:
        sys.argv = old_argv
    report = {"events": [e.to_json() for e in rec.events],
              "considered": rec.considered, "error": err}
    # 报告落 stdout：用 os.write(1, …)（不经 open），且该事件由
    # `_is_internal_write` 归为「worker 自报面」不计入目标写事件。
    data = ("\n__AUDIT_REPORT__"
            + json.dumps(report, ensure_ascii=False) + "\n").encode("utf-8")
    os.write(1, data)
    return 0


def run_audit(root: Path, script: str, *, func: str = "main",
              argv: list[str] | None = None, dry_run: bool = False,
              env_extra: dict | None = None) -> AuditReport:
    """在**子进程**里插桩跑目标脚本，回收写事件报告。"""
    payload = json.dumps({"root": str(root), "script": script, "func": func,
                          "argv": argv or []})
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"      # 禁 .pyc 噪声写
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker"],
        input=payload, capture_output=True, text=True, cwd=str(root),
        timeout=300, env=env)
    report = AuditReport()
    for line in (proc.stdout or "").splitlines():
        if line.startswith("__AUDIT_REPORT__"):
            doc = json.loads(line[len("__AUDIT_REPORT__"):])
            report.events = [WriteEvent(**e) for e in doc.get("events", [])]
            report.total_considered = doc.get("considered", 0)
            report.error = doc.get("error", "")
            return report
    report.error = (f"worker 未产出报告（rc={proc.returncode}）："
                    f"{(proc.stderr or '')[-400:]}")
    return report


def run_audit_main(root: Path, argv: list[str]) -> int:
    """`check-apply-contract.py --runtime-audit [--dry-run] -- <script> [args]`。"""
    ap = argparse.ArgumentParser(prog="runtime-audit",
                                 description="写作通道运行时执法（审计钩子）")
    ap.add_argument("--script", required=False,
                    help="被审生产入口脚本（相对仓根或绝对路径）")
    ap.add_argument("--func", default="main", help="入口函数名（缺省 main）")
    ap.add_argument("--dry-run", action="store_true",
                    help="断言零写事件（缺省 dry-run 的运行时镜像）")
    ap.add_argument("--json", action="store_true", help="单行 JSON 报告")
    # `--` 之后是目标脚本 argv（平铺进 payload 的 argv 字段）
    split = argv.index("--") if "--" in argv else len(argv)
    own, target_argv = argv[:split], argv[split + 1:]
    args = ap.parse_args(own)
    if not args.script:
        print("需 --script <生产入口>（或 --script 已在 -- 之前给出）",
              file=sys.stderr)
        return 2
    report = run_audit(root, args.script, func=args.func,
                       argv=target_argv, dry_run=args.dry_run)
    verdict, issues = audit_summary(report, root=root, dry_run=args.dry_run)
    if args.json:
        print(json.dumps({"gate": "check-apply-contract",
                          "mode": "runtime-audit",
                          "dry_run": args.dry_run,
                          "script": args.script,
                          "verdict": verdict,
                          "events_considered": report.total_considered,
                          "write_events": [e.to_json()
                                           for e in report.write_events()],
                          "issues": issues},
                         ensure_ascii=False, sort_keys=True))
    else:
        print(f"[runtime-audit] script={args.script} dry_run={args.dry_run}")
        print(f"[runtime-audit] 写事件 {len(report.write_events())} 个"
              f"（候选事件 {report.total_considered}）")
        for ev in report.write_events():
            ok, why = _is_allowed_event(ev, root)
            print(f"  {'✅' if ok else '❌'} {ev.event} {ev.detail}"
                  f"  ← {_short(ev.caller, root)}{'（' + why + '）' if why else ''}")
        for it in issues:
            print(f"  ❌ {it}")
        print(f"[runtime-audit] verdict={verdict} issues={len(issues)}")
    return 0 if verdict == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--worker":
        payload = json.loads(sys.stdin.read())
        return run_worker(payload)
    root = Path.cwd()
    return run_audit_main(root, argv)


if __name__ == "__main__":
    raise SystemExit(main())
