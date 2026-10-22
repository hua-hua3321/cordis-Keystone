"""write_surface — 写盘面**检测**唯一实现（TK-central-governance-0055/0059 R4）。

为什么单独成模块（R4 方向性要求）：R1-R3 三轮的 P0 都是「闸可被绕过」，根因
是把判定寄托在**枚举坏写法**（denylist 原语表）上——denylist 无法证明「不存在
写盘」，每轮只要换一种惯用写法（`Path(t).open("w")` 的 mode 位置参、非常量
mode、`subprocess.run(["cp",…])`、`os.system`、`from shutil import copyfile`、
`from os import replace`、`os.open(O_WRONLY…)`、`tempfile`）就穿。

本模块按 **① 白名单写盘 API + 未知兜底拒绝** 的形态实现：

- **白名单**：只有「明确读」「明确非文件操作」的调用面被排除（`open(name)` 无
  mode / `os.stat` / `Path(...)` 构造 / 纯内存 `str` 方法…）；
- **写入面**：凡「作用在文件对象/路径对象上、且不是已知读」的调用一律判为写
  盘面（`open`/`io.open`/`Path.open` 带任何 mode 或未知 mode；文件句柄上的
  未知方法；`os.*`/`shutil.*`/`tempfile.*` 文件动作；字面写动词的进程调用）；
- **未知兜底拒绝**：判为写盘面的**文件**若不在登记表里 → 闸报红（fail-closed：
  新写盘通道不得默认放行）；登记表里的文件再由**站点基线**（`write-sites.json`）
  逐站点比对，**新增/变更站点即红**。

判据全部走 AST + import 别名归一（`from shutil import copyfile` / `import os as
_o`），不做全文件正则猜测；`.sh` 内 `python… - <<'PY'` heredoc 的正文按 Python
AST 扫（BL016，detector v3：把 hooks/install.sh 这类「shell 包 Python」的跨仓
写盘纳入视野；只认解释器 stdin + 可解析正文，防误报）。v4（I-155）补齐
`cat … <<'PY' | python3 -`（管道喂解释器）、`<<-` 与命令段跨反斜杠续行；
远端 `ssh … python3 -` 与嵌套/动态 heredoc 列入 `KNOWN_UNDETECTABLE`。
已知不可检形态见 `KNOWN_UNDETECTABLE` 与
`scripts/check-apply-contract.py` 的「已知不可检形态」清单（诚实降级：闸只
声明它能证明的；动态分派/C 扩展/外部进程由运行时执法腿兜底）。

依赖纪律：只依赖标准库（engines/lib 内部自洽）。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

# ── 版本（任一检测语义变更即 +1；基线里记录，不匹配即 error 语义）──
# v2 = R4 ★① 白名单写盘 + 未知兜底（取代 v1 denylist 原语表）
# v3 = BL016 heredoc 语言腿：`.sh` 内 `python3 - <<'PY'` 正文按 Python AST
#      扫描（hooks/install.sh 跨仓配置写盘不再在 apply-contract 视野外）
# v4 = I-155 heredoc 形态补全：管道喂解释器（`cat <<'PY' | python3 -`）、
#      命令段跨反斜杠续行（解释器/分隔符不共行）；远端 `ssh … python3 -` 与
#      嵌套/动态 heredoc 如实登记为 KNOWN_UNDETECTABLE（不谎报覆盖）
# v5 = I-158⑦ 远端判据改命令段起始（`echo ssh; python3 - <<'PY'` 本地站点
#      不再漏检）；I-160③ `.replace`/`.rename` 按**接收者**判文件系统 API
#      （`os.path.relpath(...).replace(os.sep,"/")` 字符串 .replace 不再假阳性）
# v6 = I-158 复核 N-01：`import os.path` 只绑 head（`os`，不是 `os.path`）——
#      v5 起 `import os` + `import os.path` 会把 `os` 别名成 `os.path`，令
#      `os.replace/rename/remove/system/…` 等 10 个模块级原语 0 站点；
#      N-02：远端判据的段首包装前缀扩到「赋值/env/timeout/组与子 shell」
DETECTOR_VERSION = 6

# ── 扫描面（★P1-1：DISCOVER_DIRS 与 rglob 统一为**仓根全量**）────────
# 显式 deny 目录表：命中即剪枝（不再靠「白名单目录」隐含排除）。
DENY_DIR_NAMES = frozenset({
    ".git", ".worktrees", "node_modules", "venv", ".venv", "__pycache__",
    ".ruff_cache", ".mypy_cache", ".pytest_cache", ".coverage.d", "env",
    ".tox", ".eggs", "site-packages", "dist", "build",
    # 运行时产物与归档面：非写盘通道载体（如实登记在「不扫面」清单里）
    # P0-2（DOC-090）：outputs/ 与构建缓存同属运行时产物，2026-10-17 实测
    # `outputs/` 中探针 .py 会令 apply-contract fail——加入 deny 表。
    "logs", "outputs", "archive", "docs", "candidates", "rules",
    # 数据面/第三方 vendor 面：非本仓写盘通道载体（tasks.jsonl 是收件箱
    # **数据**不是写盘通道；dsh-harness 是 vendored 编辑器预设资产）
    "inbox",  # 含 governance/inbox/evidence（记录面，P0-2 口径）
    "dsh-harness",
})
# 允许扫描的文本后缀（.tpl 按去掉 .tpl 后的真实语言判定）。
# 只收「有写盘语义可静态判定」的语言：Python AST + POSIX shell 文本。
# JS/TS/C#/Go/powershell 不在扫描面（无对应解析腿；登记在「已知不可检形态」
# 的「非登记后缀的载体」条，由运行时执法腿兜底）。
TEXT_EXTS = frozenset({".py", ".pyw", ".sh", ".bash", ".zsh"})

# ── 已知不可检形态（诚实降级：闸**声明范围之外**的写盘面）──────────
KNOWN_UNDETECTABLE: tuple[tuple[str, str], ...] = (
    ("动态分派", "`getattr(os, name)(…)` / `__import__(m).f(…)` / 字符串拼接出的"
                 "调用名——AST 静态不可判；由 `--runtime-audit` 行为证据兜底"),
    ("C 扩展/第三方包写盘", "numpy/pandas/torch 等扩展模块内部的写盘（savez/"
                           "to_csv/…）不落在被扫文本里；由运行时执法腿看真实"
                           " `open` 审计事件兜底"),
    ("外部进程写盘", "被 spawn 的进程（git/ruff/cp/自定义脚本）在**父进程之外**"
                     "完成的写盘；静态腿只认得出白名单写动词与 shell 串，其余"
                     "由运行时执法腿的 `subprocess.Popen`/`os.system` 事件兜底"),
    ("不可解析源码", "语法错误/非 UTF-8/模板未渲染导致 AST 不可得——该文件"
                     "**不静默跳过**：闸按 `unparsable` 记为一个待判站点"),
    ("非登记后缀的载体", "deny 目录内的内容（archive/docs/logs/candidates/"
                         "rules）与二进制载体不在扫描面内（见 DENY_DIR_NAMES）"),
    ("shell heredoc 内其它语言", "只识别「解释器 stdin + 正文可 AST 解析」的 heredoc"
                             "（BL016 v3；I-155 v4 补 `cat … <<'PY' | python3 -` 管道、"
                             "`<<-`、命令段跨反斜杠续行）。heredoc 里嵌 ruby/perl/node"
                             " 等其它语言、或写进文件的代码不进静态腿"),
    ("远端解释器执行（ssh）", "`ssh host python3 - <<'DELIM'` / `ssh host bash -s` 把正文送到"
                          "**远端主机**执行：写盘发生在远端文件系统，静态腿不把远端路径"
                          "计为本仓写盘站点（否则会把远端写入误判为本地跨仓写）；远端仓"
                          "须用自己的闸/运行时审计覆盖"),
    ("嵌套/动态 heredoc 通道", "`bash -c '…<<PY'` / `eval` / 变量或命令替换拼出的分隔符 / "
                          "正文经 `exec` 动态执行：命令行段无法静态判定「解释器 stdin +"
                          " 正文」，静态腿不猜（由运行时执法腿兜底）"),
)

# ── 写盘白名单（明确读 / 明确非文件操作）────────────────────────────
# `open` 的**读** mode 白名单；其余（含未知/非常量）按写盘面待判。
READ_MODES = frozenset({"", "r", "rb", "rt", "r+b", "rb+", "U", "rU", "br"})
# 明确读/元信息，不作用于文件内容
BENIGN_CALLS = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath",
    "os.stat", "os.lstat", "os.path.join", "os.path.exists", "os.getcwd",
    "os.path.isdir", "os.path.isfile", "os.path.abspath", "os.path.realpath",
    "os.environ.get", "os.getenv", "os.fspath", "os.path.expanduser",
    "os.path.expandvars", "os.path.relpath", "os.listdir", "os.scandir",
    "os.walk", "os.readlink", "os.path.getmtime", "os.path.getsize",
    "sys.exit", "print", "len", "str", "int", "bool", "float", "list",
    "dict", "set", "tuple", "sorted", "any", "all", "isinstance",
    "subprocess.check_output", "Path.read_text", "Path.read_bytes",
    "Path.glob", "Path.rglob", "Path.iterdir", "Path.exists", "Path.is_file",
    "Path.is_dir", "Path.name", "Path.suffix", "Path.resolve", "Path.stat",
    "Path.relative_to", "Path.parts", "Path.as_posix", "Path.with_suffix",
    "Path.with_name", "Path.parent", "Path.is_symlink", "Path.readlink",
    "Path.samefile",
})

# ── 写盘 API 白名单（token → 说明）────────────────────────────────
# 这些 token 出现在调用目标上即「写盘面」；其余「作用在文件对象上的未知调用」
# 走 file-handle 兜底（见 detect_python_sites）。
WRITE_METHOD_TAILS = frozenset({
    "write_text", "write_bytes", "touch", "unlink", "rename", "replace",
    "symlink_to", "hardlink_to", "mkdir", "makedirs", "rmdir", "chmod",
    "chown", "truncate", "write", "writelines", "open", "close", "flush",
})
WRITE_OS_FUNCS = frozenset({
    "replace", "rename", "link", "symlink", "remove", "unlink", "mkdir",
    "makedirs", "rmdir", "removedirs", "chmod", "chown", "truncate",
    "system", "popen", "write", "ftruncate", "dup2",
})
WRITE_SHUTIL_FUNCS = frozenset({
    "copy", "copy2", "copyfile", "copyfileobj", "copymode", "copystat",
    "copytree", "move", "rmtree", "make_archive", "unpack_archive",
})
WRITE_TEMPFILE_FUNCS = frozenset({
    "NamedTemporaryFile", "TemporaryFile", "mkstemp", "mkdtemp",
    "TemporaryDirectory", "SpooledTemporaryFile", "mktemp",
})
# 进程执行面（子进程可能写盘的**间接**载体；白名单只排除「明确读」）
PROCESS_CALLS = frozenset({
    "subprocess.run", "subprocess.call", "subprocess.check_call",
    "subprocess.check_output", "subprocess.Popen", "os.system", "os.popen",
    "os.spawnl", "os.spawnv", "os.execv", "os.execvp", "os.execve",
    "os.execl", "os.execlp",
})
# 进程写动词（argv 里出现「写动词 + 路径样 token」才是写盘面）
PROCESS_WRITE_VERBS = frozenset({
    "cp", "mv", "rm", "tee", "install", "rsync", "dd", "ln", "mkdir",
    "rmdir", "touch", "truncate", "sed", "git", "patch", "chmod", "chown",
})
# git 写子命令（与 `git` 同现即写盘）
GIT_WRITE_SUBCMDS = frozenset({
    "commit", "mv", "add", "rm", "restore", "checkout", "reset", "stash",
    "merge", "rebase", "apply", "clean", "switch",
})
# 明确只读的进程调用（git 读子命令/纯查询）——不因出现 `subprocess.run` 就报
PROCESS_READ_ARGV = frozenset({
    "status", "log", "diff", "show", "rev-parse", "ls-files", "cat-file",
    "symbolic-ref", "config", "describe", "branch", "tag", "remote",
    "check-ignore", "for-each-ref", "grep", "blame", "ls-tree",
})

# shell 写载体（.sh 文本面；与静态白名单同口径）
SH_WRITE_CMD_RE = re.compile(
    r"(?m)(?:^|[;&|(`]\s*)(cp|mv|install|rsync|dd|ln|mkdir|rmdir|rm|touch|"
    r"tee|truncate|sed\s+-i)\b")
SH_REDIRECT_RE = re.compile(
    r"(?m)(?:(?<=[\s;|()])|^)([0-9]?>>?)[ \t]*(?!&)([^\s&|;>)]+)")
SH_TEE_FILE_RE = re.compile(r"\btee\b[^\n|;]*?\s+(\"[^\"]+\"|'[^']+'|\S+)")
SH_NON_WRITE_TARGETS = frozenset({
    "/dev/null", "/dev/stderr", "/dev/stdout", "/dev/zero", "/dev/fd/1",
    "/dev/fd/2",
})
# BL016：shell heredoc 内嵌 Python 的写盘腿。
# 判定谓词 = ② 该行命令段**确实调用了 python 解释器**（heredoc 是其 stdin）
# 且 ③ heredoc 正文能通过 `ast.parse`。只用「分隔符叫 PY」当信号会误报
# `cat <<'PY' > x.py`（内容不是被解释执行的写盘通道，文件写入本身已由
# `>` 站点覆盖）；只用 `ast.parse` 当信号会把「恰好能解析成 Python 的
# 普通文本」（如单个标识符）误判为代码。两条件同时成立才走 AST 腿。
SH_HEREDOC_RE = re.compile(
    r"(?<![<])<<(?P<dash>-?)[ \t]*(?P<q>['\"]?)"
    r"(?P<delim>[A-Za-z_][A-Za-z0-9_]*)(?P=q)")
SH_PY_INTERP_RE = re.compile(
    r"(?:^|[\s;&|(`])(?:[^\s;&|()`]*/)?python[0-9.]*"  # python / python3 / 绝对路径
    r"(?=[\s;&|)`]|$)")
# I-155：管道喂解释器（`cat <<'PY' | python3 -`）——heredoc 是**上游**命令的
# stdin，解释器在下游；只认「段首即解释器」（含 sudo/env 前缀），防止把
# `cat <<PY | grep python3` 误判为代码通道。`-c`/`-m` 不吃 stdin 代码，排除。
SH_PIPE_PY_CMD_RE = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*"
    r"(?:(?:sudo|env|command|exec|time)\s+)*"
    r"(?:[^\s;&|()`]*/)?python[0-9.]*")
# I-155：远端执行（`ssh host python3 -`）——解释器在**远端**跑，正文写盘目标不在
# 本仓文件系统。静态腿不把它计成本仓站点（避免把远端路径误判为本地跨仓写），
# 如实登记在 KNOWN_UNDETECTABLE。I-158⑦：远端判据必须是**命令段起始**——
# 旧式 `[\s;&|(]` 前缀任意位置命中，把 `echo ssh; python3 - <<'PY'` 这类
# **本地** heredoc 误判为远端（审计漏检方向）。段前分隔符只认 `; & |` 与行首。
# I-158 复核 N-02：段首还允许**包装前缀**（组/子 shell/取反/反引号起始、
# `VAR=value` 赋值、`sudo/env/command/exec/nohup/time/timeout/…` 及其选项/时长
# 参数）——`env FOO=1 ssh` / `FOO=1 ssh` / `timeout 30 ssh` / `x=$(ssh …` /
# `{ ssh …` 的**真正执行命令**仍是 ssh，旧实现只认固定 5 个 wrapper 单 token
# ⇒ 判本地（误报方向：把远端写入记成本仓写盘站点、要求录基线）。
# 判定入口 = `_is_remote_segment()`（见 `_segment_before` 之后）。
REMOTE_EXEC_CMDS = ("ssh", "scp", "rsync", "telnet")
REMOTE_EXEC_RE = re.compile(r"(?:" + "|".join(REMOTE_EXEC_CMDS) + r")\b")
REMOTE_WRAPPERS = frozenset({
    "sudo", "env", "command", "exec", "nohup", "time", "timeout",
    "stdbuf", "nice", "ionice", "xargs", "builtin", "unbuffer",
})
# 包装命令里「选项带取值」的常见项（`sudo -u root ssh` / `timeout -k 5 30 ssh`）
REMOTE_OPT_VALUE_OPTS = frozenset({
    "-u", "-g", "-C", "-h", "-r", "-t", "-n", "-s", "-k", "-o", "-e",
    "-p", "-i", "-w", "-d", "-c",
})
_REMOTE_GROUP_START_RE = re.compile(r"(?:\$\(\s*|\(\s*|\{\s*|!\s*|`\s*)")
_REMOTE_ASSIGN_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*=(?:[^\s;&|(){}`]|(?:\"[^\"]*\"|'[^']*'|\$\([^()]*\)))*")
_REMOTE_WORD_RE = re.compile(r"[^\s;&|(){}`$]+")
_REMOTE_OPT_RE = re.compile(r"-[A-Za-z][A-Za-z0-9-]*")
_REMOTE_DURATION_RE = re.compile(r"[0-9][0-9.]*[smhd]?")


@dataclass(frozen=True)
class Site:
    """一个写盘站点：文件 + 函数 + 原语 + 行号 + 内容指纹。

    `key` 是**站点身份**（文件/函数/原语）——基线比对的键；行号与内容指纹
    参与指纹哈希（行漂移/代码改写都算「变更站点」）。
    """

    rel: str
    func: str
    primitive: str
    lineno: int
    digest: str = ""

    @property
    def key(self) -> str:
        return f"{self.rel}::{self.func}::{self.primitive}"

    def fingerprint(self) -> str:
        # 站点身份（rel::func::primitive）+ 函数体内容哈希；**不含行号**
        # （行号是位置信息，不是站点形态——纯行漂移不应报「变更站点」）。
        raw = f"{self.key}#{self.digest}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def to_json(self) -> dict:
        return {"func": self.func, "primitive": self.primitive,
                "lineno": self.lineno, "digest": self.digest,
                "fingerprint": self.fingerprint()}


# ── 扫描面 ───────────────────────────────────────────────────────
def _prune_dirs(root: Path):
    """仓根全量遍历的剪枝目录集（任意深度命中即剪；含嵌套 git 仓）。"""
    pruned: set[str] = set()

    def _walk(d: Path):
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        subdirs = [e for e in entries if e.is_dir() and not e.is_symlink()]
        # 嵌套仓（含 .git 子目录或 .git 文件 = worktree/submodule）→ 整棵剪
        if (d / ".git").exists() and d != root:
            pruned.add(str(d))
            return
        for sd in subdirs:
            if sd.name in DENY_DIR_NAMES:
                pruned.add(str(sd))
                continue
            _walk(sd)

    _walk(root)
    return pruned


def _git_ignored_set(root: Path, paths: list[Path]) -> set[str]:
    """批量求 git check-ignore 命中集（相对 root posix）。

    P0-2：gitignored 单文件（`scripts/_*.py`、`scripts/distill-progress.json`）
    也必须排除，否则临时产物会改变 apply-contract 判定（非 hermetic）。
    engines/lib 不能 import scripts.utils（lib 零向上依赖），故此处本地实现。
    """
    import subprocess
    rels = []
    for p in paths:
        try:
            rels.append(p.relative_to(root).as_posix())
        except ValueError:
            continue
    if not rels:
        return set()
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin", "-z"],
            input="\0".join(rels), capture_output=True, text=True)
    except OSError:
        return set()
    if proc.returncode not in (0, 1):
        return set()
    return {p for p in proc.stdout.split("\0") if p}


def iter_scan_files(root: Path) -> list[Path]:
    """发现面：**仓根全量 rglob** + 显式 deny 目录表 + 跳嵌套仓。

    P1-1：旧实现只扫 `scripts/engines/hooks` 三个白名单目录——`pipelines/`
    之类的新目录里放写盘通道根本不进 discovered（verdict=pass）。本版与
    `_check_ledger_single_source` 用同一套扫描面（★P2⑥ 统一）。
    """
    root = Path(root).resolve()
    pruned = _prune_dirs(root)
    candidates = [p for p in sorted(root.rglob("*"))
                  if p.is_file() and not p.is_symlink()]
    ignored = _git_ignored_set(root, candidates)
    out: list[Path] = []
    for path in candidates:
        if any(str(path.parent) == p or str(path.parent).startswith(p + "/")
               for p in pruned):
            continue
        if rel_of(root, path) in ignored:
            continue

        ext = path.suffix.lower()
        if ext == ".tpl":
            ext = Path(path.stem).suffix.lower()   # a.py.tpl → .py
        if ext not in TEXT_EXTS:
            continue
        out.append(path)
    return out


def rel_of(root: Path, path: Path) -> str:
    """相对 root 的归一路径。

    两侧都过 `resolve()`（macOS `/var` → `/private/var` 符号链接会把
    「同一条路径的两种写法」判成 not-in-subpath——实测）。
    """
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def is_test_path(rel: str) -> bool:
    return (rel.startswith("tests/") or "/tests/" in rel
            or Path(rel).name.startswith("test_"))


# ── import 别名归一 ──────────────────────────────────────────────
def import_aliases(tree: ast.Module) -> dict[str, str]:
    """{局部名 → 真实点名}——含 `import os as _o` / `from os import replace`。

    这是 P0-1「`from shutil import copyfile` / `from os import replace` 绕过」
    的正面修法：别名归一后调用目标还原为 `shutil.copyfile` / `os.replace`。

    **`import a.b` 只绑 head**（I-158 复核 N-01）：`import os.path` 在 Python 里
    绑定的是 `os`（`os.path` 是属性的副作用），不是把 `os` 变成本地名 `os.path`。
    旧实现 `alias[a.name.split(".")[0]] = a.name` 把 `import os.path` 记成
    `{'os': 'os.path'}`，于是同文件（或后出现的 `import os` 被覆盖时）所有
    `os.replace/rename/remove/system/…` 都被归一成 `os.path.replace` 等，
    掉出模块级白名单 ⇒ 10 个原语 0 站点（detector v5 回归）。
    带 asname 的 `import os.path as osp` 仍绑完整点名（`osp` → `os.path`）。
    """
    alias: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    alias[a.asname] = a.name
                else:
                    head = a.name.split(".")[0]
                    alias[head] = head
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for a in node.names:
                alias[a.asname or a.name] = f"{mod}.{a.name}" if mod else a.name
    return alias


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - 极端语法
        return ""


def _str_const(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _mode_is_write(mode_node: ast.AST | None) -> bool:
    """mode 参数是否写盘（白名单读模式之外一律 True——未知兜底）。"""
    m = _str_const(mode_node)
    if m is None:
        return True          # 非常量 mode（变量/表达式）→ 待判（未知兜底）
    return m not in READ_MODES


def _open_site_primitive(node: ast.Call, aliases: dict[str, str],
                         dotted: str) -> str | None:
    """open 类调用 → 原语标签；只读/无 mode → None 不报。

    位置参语义（P0-1 核心）：`open(p, mode)` 的 mode 是**第 2 位置参**；
    `Path(p).open(mode)` 的 mode 是**第 1 位置参**（self 不计）。
    """
    tail = dotted.rpartition(".")[2]
    if dotted in ("open", "io.open"):
        mode_node = node.args[1] if len(node.args) >= 2 else None
        label = dotted
    elif tail == "open":
        mode_node = node.args[0] if node.args else None
        label = dotted
    else:
        return None
    for kw in node.keywords:
        if kw.arg == "mode":
            mode_node = kw.value
    if mode_node is None:
        return None                      # 无 mode = 读（白名单）
    if not _mode_is_write(mode_node):
        return None
    return f"{label}({_unparse(mode_node)})"


def resolve_dotted(func: ast.expr, aliases: dict[str, str]) -> str:
    """调用目标 → 归一点分名（别名还原；`[x]` 下标/复杂 base 用源码近似）。"""
    parts: list[str] = []
    cur: ast.expr | None = func
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    elif isinstance(cur, ast.Call):
        parts.append(resolve_dotted(cur.func, aliases))
    elif cur is not None:
        parts.append(_unparse(cur))
    dotted = ".".join(reversed([p for p in parts if p]))
    if not dotted:
        return ""
    head, _, rest = dotted.partition(".")
    real = aliases.get(head, head)
    return f"{real}.{rest}" if rest else real


# ── 文件句柄绑定（`with open(...) as f: f.write(...)`）─────────────
_HANDLE_METHODS = frozenset({"write", "writelines", "close", "flush",
                             "truncate"})


def _collect_handle_names(tree: ast.Module, aliases: dict[str, str]) -> set[str]:
    """收集「被 open 类调用绑定的名字」——句柄上的未知方法走兜底待判。"""
    names: set[str] = set()

    def _bind(target: ast.expr, value: ast.expr) -> None:
        if not isinstance(target, ast.Name):
            return
        if isinstance(value, ast.Call):
            dotted = resolve_dotted(value.func, aliases)
            tail = dotted.rpartition(".")[2]
            if dotted in ("open", "io.open") or tail in (
                    "open", "NamedTemporaryFile", "TemporaryFile",
                    "mkstemp", "SpooledTemporaryFile"):
                names.add(target.id)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                _bind(t, node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            _bind(node.target, node.value)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    _bind(item.optional_vars, item.context_expr)
    return names


# ── 进程调用判定 ─────────────────────────────────────────────────
def _argv_tokens(node: ast.Call) -> list[str]:
    toks: list[str] = []
    for a in list(node.args) + [kw.value for kw in node.keywords]:
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            toks.append(a.value)
        elif isinstance(a, (ast.List, ast.Tuple)):
            for e in a.elts:
                if isinstance(e, ast.Constant) and isinstance(e.value, str):
                    toks.append(e.value)
        else:
            toks.append(_unparse(a))
    return toks


def process_write_primitive(node: ast.Call, aliases: dict[str, str]) -> str | None:
    """进程调用是否构成写盘面（白名单只排除「明确读」）。

    判据：
    - `os.system(str)` / `os.popen(str)` → 总是待判（字符串命令不可静态展开）；
    - argv 含 `git` 且含写子命令，或含白名单写动词（cp/mv/rm/tee/sed -i…）→
      写盘面；
    - argv 里出现 `shell=True` 或 `bash -c`/`sh -c` → 待判（不可展开）；
    - 其余（如 `git status` / `ruff check`）→ 不报。
    """
    dotted = resolve_dotted(node.func, aliases)
    if dotted not in PROCESS_CALLS:
        return None
    if dotted in ("os.system", "os.popen"):
        return dotted
    toks = _argv_tokens(node)
    shell = any(kw.arg == "shell" and not (
        isinstance(kw.value, ast.Constant) and kw.value.value is False)
        for kw in node.keywords)
    joined = " ".join(toks)
    if shell or re.search(r"\b(bash|sh|zsh)\b\s+(-c|–c)", joined):
        return f"{dotted}(shell)"
    has_git = any(t == "git" or t.endswith("/git") for t in toks)
    if has_git:
        write_sub = [t for t in toks if t in GIT_WRITE_SUBCMDS]
        if write_sub:
            return f"{dotted}(git {write_sub[0]})"
        if any(t in PROCESS_READ_ARGV for t in toks):
            return None
    verbs = [t for t in toks if t in PROCESS_WRITE_VERBS and t != "git"]
    if verbs:
        # 写动词 + 至少一个像路径/多参数的 token（防 `["rm", "-rf"]` 之类噪声）
        if len(toks) >= 2:
            return f"{dotted}({verbs[0]})"
    return None


# ── Python 站点检测（★① 主腿）────────────────────────────────────
def _py_sites_in_body(body: list[ast.stmt], text: str,
                      aliases: dict[str, str],
                      handles: set[str]) -> list[tuple[str, int]]:
    """一段语句序列里的写盘站点 → [(primitive, lineno)]。"""
    hits: list[tuple[str, int]] = []

    class _V(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            prim = self._classify(node)
            if prim:
                hits.append((prim, node.lineno))
            self.generic_visit(node)

        def _classify(self, node: ast.Call) -> str | None:
            dotted = resolve_dotted(node.func, aliases)
            if not dotted:
                return None
            if dotted in BENIGN_CALLS:
                return None
            tail = dotted.rpartition(".")[2]
            # 0) open 类（含 Path.open 的 mode 位置参语义）
            op = _open_site_primitive(node, aliases, dotted)
            if op:
                return op
            # 1) tempfile（`mkstemp` 返回 fd+路径 = 写盘）
            if dotted.startswith("tempfile.") or tail in WRITE_TEMPFILE_FUNCS:
                if tail in WRITE_TEMPFILE_FUNCS:
                    return dotted
            # 2) os.* / shutil.* 白名单动作（只认模块级 `os.xxx`/`shutil.xxx`；
            #    I-160③：`os.path.relpath(...).replace(...)` 的 dotted 也以 `os.`
            #    开头，但不是 os.replace——用段数卡住，避免字符串 .replace 假阳性）
            if dotted.count(".") == 1 and dotted.startswith("os.") \
                    and tail in WRITE_OS_FUNCS:
                return dotted
            if dotted.count(".") == 1 and dotted.startswith("shutil.") \
                    and tail in WRITE_SHUTIL_FUNCS:
                return dotted
            # 3) 通用写方法尾巴（obj.write_text / Path.mkdir / …）
            if tail in WRITE_METHOD_TAILS:
                # `str.replace(a,b)`（2 参）不是写盘；`os.replace(src,dst)` /
                # `Path.replace(dst)` 是。I-160③：按**接收者**判模块面——旧实现
                # 按整串前缀 `os.` 放行，把 `os.path.relpath(...).replace(os.sep,"/")`
                # （字符串 2 参 .replace）误登为写站点。只有接收者是文件系统
                # API（os/shutil/pathlib/Path(...)）才直判；其他接收者仅 1 参
                # （Path 实例的 os.replace 形态）保守计入。
                if tail in ("replace", "rename"):
                    recv = resolve_dotted(node.func.value, aliases)
                    fs_api = (recv in ("os", "shutil", "pathlib", "Path")
                              or (recv or "").endswith(".Path"))
                    if not fs_api and len(node.args) != 1:
                        return None
                if tail == "open":
                    return None      # open 已在 0) 处理（读模式返回 None）
                return f"{dotted}"
            # 4) 进程面（子进程写盘载体）
            pr = process_write_primitive(node, aliases)
            if pr:
                return pr
            # 5) 文件句柄上的未知方法（未知兜底）
            if tail in _HANDLE_METHODS:
                base = dotted.rpartition(".")[0]
                root_name = base.split(".")[0]
                if root_name in handles or base.startswith("open(") \
                        or base in ("open", "io.open"):
                    return f"{dotted}(handle)"
            return None

    _V().visit(ast.Module(body=body, type_ignores=[]))
    return hits


def detect_python_sites(text: str, rel: str,
                        aliases: dict[str, str] | None = None, *,
                        tree: ast.Module | SyntaxError | ValueError | None = None
                        ) -> list[Site]:
    """Python 源码 → 写盘站点（含 `<module>` 与逐函数）。AST 不可得时按
    `unparsable` 记一个待判站点（fail-closed，不静默跳过）。"""
    try:
        if isinstance(tree, (SyntaxError, ValueError)):
            raise tree
        if tree is None:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [Site(rel, "<unparsable>", "unparsable", 1,
                     hashlib.sha256(text.encode("utf-8", "replace")
                                    ).hexdigest()[:16])]
    al = aliases if aliases is not None else import_aliases(tree)
    handles = _collect_handle_names(tree, al)
    out: list[Site] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = [n for n in _walk_no_nested(fn)]
        # 指纹 = **函数体 AST 归一形态**的哈希（`ast.dump` 不含行号）——
        # 纯行漂移（其它地方增删行）不改指纹，函数体真实改写才改指纹。
        # 行号另存为报告字段，**不参与指纹**（否则每次行漂移都误报「变更」）。
        sig = hashlib.sha256(
            ast.dump(fn, annotate_fields=False).encode("utf-8")
        ).hexdigest()[:16]
        for prim, lineno in _py_sites_in_body(body, text, al, handles):
            out.append(Site(rel, fn.name, prim, lineno, sig))
    top = [s for s in tree.body
           if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef))]
    for prim, lineno in _py_sites_in_body(top, text, al, handles):
        out.append(Site(rel, "<module>", prim, lineno, ""))
    return out


def _walk_no_nested(node: ast.AST):
    """遍历但不钻进嵌套 FunctionDef/ClassDef（写盘站点归属当前函数）。"""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef,
                            ast.ClassDef, ast.Lambda)):
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


# ── shell 站点检测 ───────────────────────────────────────────────
def _strip_shell_comments(text: str) -> str:
    out = []
    for line in text.split("\n"):
        out.append("" if line.lstrip().startswith("#") else line)
    return "\n".join(out)


def _looks_like_path(target: str) -> bool:
    t = target.strip("\"'")
    if not t or t in SH_NON_WRITE_TARGETS:
        return False
    return (t.startswith(("/", "~", "$", "./", "../")) or "/" in t
            or "." in t)


def _continued_prefix(clean_lines: list[str], i: int, col: int) -> str:
    """第 i 行 col 之前的命令段 + **行尾反斜杠续行**的前序行（I-155）。

    `python3 - \\` + 换行 + `  <<'PY'` 的分隔符在续行上：只看本行会漏掉
    「解释器 stdin」这一判据，正文因此不进 AST 腿。
    """
    parts = [clean_lines[i][:col]]
    k = i - 1
    while k >= 0:
        prev = clean_lines[k].rstrip()
        if not prev.endswith("\\"):
            break
        parts.insert(0, prev[:-1])
        k -= 1
    return "\n".join(parts)


def _continued_suffix(clean_lines: list[str], i: int, col: int) -> str:
    """第 i 行 col 之后的命令段 + 行尾反斜杠续行的后续行（I-155 管道形态）。"""
    parts = [clean_lines[i][col:]]
    k = i + 1
    while parts[-1].rstrip().endswith("\\") and k < len(clean_lines):
        parts[-1] = parts[-1].rstrip()[:-1]
        parts.append(clean_lines[k])
        k += 1
    return "\n".join(parts)


def _segment_before(text: str, pos: int) -> str:
    """`text[:pos]` 中**最后一个命令分隔符之后**的片段（I-158⑦）。

    远端判据必须按段判：`scp a b; python3 - <<'PY'` 里 scp 在**上一段**，
    它不使本段（python3 本地执行）变远端；`ssh host python3 -` 才是远端。
    段界 = `; & |`。换行来自反斜杠续行拼接（`_continued_prefix`），续行是
    **同一条逻辑命令**，故先压成空格——否则 `ssh host \\` + 续行 `python3 -`
    会被误判为本地。
    """
    flat = text[:pos].replace("\n", " ")
    start = 0
    for m in re.finditer(r"[;&|]", flat):
        start = m.end()
    return flat[start:pos].lstrip(" \t(")


def _is_remote_segment(seg: str) -> bool:
    """命令段是否以「远端执行命令」开头（I-158⑦ + 复核 N-02 包装前缀）。

    `seg` 是 `_segment_before()` 切出的**本段**文本（段界 `; & |`）。判据：
    剥掉不改语义的段首前缀后，第一个命令词必须落在 `REMOTE_EXEC_CMDS`。

    剥除的包装前缀（逐层）：
    - 组/子 shell/取反/反引号起始：`(`、`{`、`$(`、`!`、反引号；
    - 变量赋值：`VAR=value`（值可为引号串/`$(…)`/裸词）；
    - 包装命令：`REMOTE_WRAPPERS`（sudo/env/command/exec/nohup/time/timeout/…）
      及其选项（`sudo -u root`）与 timeout 时长（`timeout 30`）。

    保守性：**只有**剥完前缀后紧邻远端命令才判远端；`echo ssh`（ssh 是参数
    不是命令）、`FOO=1 python3 -`（本地解释器）仍判本地——否则会把本仓写盘
    站点误吞成「远端」。
    """
    rest = seg.lstrip(" \t")
    for _ in range(64):  # 前缀层数有限；上限只防病态输入
        rest = rest.lstrip(" \t")
        if not rest:
            return False
        m = _REMOTE_GROUP_START_RE.match(rest)
        if m:
            rest = rest[m.end():]
            continue
        m = _REMOTE_ASSIGN_RE.match(rest)
        if m and m.end() > 0:
            rest = rest[m.end():]
            continue
        m = _REMOTE_WORD_RE.match(rest)
        if not m or m.group(0) not in REMOTE_WRAPPERS:
            break
        word = m.group(0)
        rest = rest[m.end():]
        # 吃掉包装命令自身的参数：选项（含已知带值选项的取值）/ timeout 时长
        while True:
            sp = re.match(r"\s+", rest)
            if not sp:
                break
            after = rest[sp.end():]
            opt = _REMOTE_OPT_RE.match(after)
            if opt:
                rest = after[opt.end():]
                if opt.group(0) in REMOTE_OPT_VALUE_OPTS:
                    val = _REMOTE_WORD_RE.match(rest.lstrip(" \t"))
                    if val:
                        skip = len(rest) - len(rest.lstrip(" \t"))
                        rest = rest[skip + val.end():]
                continue
            if word == "timeout":
                dur = _REMOTE_DURATION_RE.match(after)
                if dur:
                    rest = after[dur.end():]
                    continue
            break
    return bool(REMOTE_EXEC_RE.match(rest))


def _pipe_feeds_python(tail: str) -> bool:
    """heredoc 输出经管道喂给下游解释器（`cat <<'PY' | python3 -`）。

    段首必须是解释器（可带 sudo/env/赋值前缀）；`-c`/`-m` 不读 stdin 代码。
    """
    for seg in tail.split("|")[1:]:
        seg = seg.strip()
        if _is_remote_segment(seg):
            continue  # 远端解释器（ssh …）不计本仓站点，见 KNOWN_UNDETECTABLE
        m = SH_PIPE_PY_CMD_RE.match(seg)
        if not m:
            continue
        rest = seg[m.end():].lstrip()
        if rest.startswith("-c") or rest.startswith("-m"):
            continue
        return True
    return False


def _shell_py_heredocs(clean: str, text: str) -> list[tuple[int, str, str]]:
    """`.sh` 内「python 解释器 stdin heredoc」→ [(正文起始行, 分隔符, 正文)]。

    - 用 `clean`（整行 shell 注释已置空，行号与原文对齐）定位 opener，避免把
      注释里的 `python3 - <<'PY'` 当真实通道；
    - 正文从 **原文** `text` 切（不能用 clean——正文里的 `#` 行是 Python
      注释/字符串内容，清空会改变 AST）；
    - `<<-` 按 shell 语义剥除正文行首 tab；
    - **续行**（命令段跨行，分隔符在续行/解释器在续行）按反斜杠续行拼接判定；
    - **管道喂解释器**（`cat <<'PY' | python3 -`）在下游段首为解释器时成立；
    - 未闭合 heredoc 不猜内容（防止把余下全文当正文），跳过。
    """
    lines = text.split("\n")
    clean_lines = clean.split("\n")
    n = len(lines)
    out: list[tuple[int, str, str]] = []
    i = 0
    while i < n:
        line = clean_lines[i] if i < len(clean_lines) else ""
        if "<<" not in line:
            i += 1
            continue
        openers = []
        for m in SH_HEREDOC_RE.finditer(line):
            prefix = _continued_prefix(clean_lines, i, m.start())
            py = SH_PY_INTERP_RE.search(prefix)
            if py:
                # 解释器所在**命令段**段首即 ssh/scp ⇒ 远端执行，不计本仓站点。
                # I-158⑦：必须按段判——前缀任意位置出现 ssh 会被 `echo ssh; …`
                # 误判远端（审计漏检）。
                if not _is_remote_segment(_segment_before(prefix, py.start())):
                    openers.append(m)
                    continue
            if _pipe_feeds_python(_continued_suffix(clean_lines, i, m.end())):
                openers.append(m)
        if not openers:
            i += 1
            continue
        cursor = i + 1
        # 续行：整条逻辑命令可能跨行（`| \` 或参数续行），heredoc 正文从
        # **整条命令之后**开始——否则续行上的解释器/参数会被误当正文。
        while cursor < n and clean_lines[cursor - 1].rstrip().endswith("\\"):
            cursor += 1
        for m in openers:
            delim = m.group("delim")
            dash = bool(m.group("dash"))
            j = cursor
            while j < n and lines[j].strip() != delim:
                j += 1
            if j >= n:  # 未闭合：不猜正文
                break
            body_lines = lines[cursor:j]
            if dash:
                body_lines = [ln.lstrip("\t") for ln in body_lines]
            out.append((cursor + 1, delim, "\n".join(body_lines)))
            cursor = j + 1
        i = max(cursor, i + 1)
    return out


def detect_shell_sites(text: str, rel: str) -> list[Site]:
    clean = _strip_shell_comments(text)
    out: list[Site] = []
    for m in SH_WRITE_CMD_RE.finditer(clean):
        ln = clean.count("\n", 0, m.start()) + 1
        out.append(Site(rel, "<shell>", m.group(1).strip(), ln))
    for m in SH_REDIRECT_RE.finditer(clean):
        if _looks_like_path(m.group(2)):
            ln = clean.count("\n", 0, m.start()) + 1
            out.append(Site(rel, "<shell>", ">", ln))
    for m in SH_TEE_FILE_RE.finditer(clean):
        if _looks_like_path(m.group(1)):
            ln = clean.count("\n", 0, m.start()) + 1
            out.append(Site(rel, "<shell>", "tee", ln))
    # BL016：heredoc 语言腿——正文能解析为 Python 才走 AST（否则不是代码，
    # 不猜）；站点函数名带 `<heredoc:PY>` 前缀，跨 heredoc/文件不串键。
    import warnings
    for start, delim, body in _shell_py_heredocs(clean, text):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(body)
        except (SyntaxError, ValueError):
            continue
        for s in detect_python_sites(body, rel, tree=tree):
            out.append(Site(rel, f"<heredoc:{delim}>/{s.func}", s.primitive,
                            start + s.lineno - 1, s.digest))
    return out


def dedup_sites(sites) -> list[Site]:
    """按 `(rel, func, primitive, lineno)` 去重（P2⑩：`tee` 等同行多正则会重复计数）。

    同一行被两条正则各命中（如 `tee` 既中写动词又中 tee 文件靶）时只算一个站点。
    """
    seen: dict[tuple, Site] = {}
    for s in sites:
        seen.setdefault((s.rel, s.func, s.primitive, s.lineno), s)
    return list(seen.values())


def detect_file_sites(root: Path, path: Path) -> list[Site]:
    """单文件写盘站点（按去掉 .tpl 的真实语言选腿）。"""
    root = Path(root).resolve()
    rel = rel_of(root, path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return dedup_sites(_detect_text_sites(path, text, rel))


def _detect_text_sites(path: Path, text: str, rel: str, *, tree=None) -> list[Site]:
    ext = path.suffix.lower()
    if ext == ".tpl":
        ext = Path(path.stem).suffix.lower()
    if ext == ".py":
        return detect_python_sites(text, rel, tree=tree)
    # 非 Python 文本仍走原有 shell 保守检测腿。
    return detect_shell_sites(text, rel)


# 安全评审（TK-0099）：**禁止**再启用跨 run 磁盘缓存。本地可写缓存可被伪造成
# 空站点，使写盘契约门禁假绿；每次必须按当前文件内容重新 AST 计算。


class ScanSnapshot:
    """单次检查拥有的惰性扫描快照；不跨调用或根目录共享。"""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self._files: list[Path] | None = None
        self._texts: dict[Path, str | OSError | UnicodeDecodeError] = {}
        self._trees: dict[Path, ast.Module | SyntaxError | ValueError] = {}
        self._raw_sites: dict[Path, list[Site]] = {}
        self._legacy_sites: dict[Path, list[Site]] = {}

    def files(self) -> list[Path]:
        if self._files is None:
            self._files = iter_scan_files(self.root)
        return self._files

    def read_text(self, path: Path) -> str:
        if path not in self._texts:
            try:
                self._texts[path] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                self._texts[path] = exc
        value = self._texts[path]
        if isinstance(value, (OSError, UnicodeDecodeError)):
            raise value
        return value

    def _tree(self, path: Path):
        if path not in self._trees:
            text = self.read_text(path)
            try:
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    self._trees[path] = ast.parse(text)
            except (SyntaxError, ValueError) as exc:
                self._trees[path] = exc
        return self._trees[path]

    def parse(self, path: Path) -> ast.Module | None:
        try:
            tree = self._tree(path)
            if isinstance(tree, SyntaxError):
                return None
            if isinstance(tree, ValueError):
                raise tree
            return tree
        except (OSError, UnicodeDecodeError):
            return None

    def _detect(self, path: Path) -> list[Site]:
        if path not in self._raw_sites:
            try:
                text = self.read_text(path)
            except (OSError, UnicodeDecodeError):
                self._raw_sites[path] = []
            else:
                ext = path.suffix.lower()
                if ext == ".tpl":
                    ext = Path(path.stem).suffix.lower()
                if ext == ".py":
                    # P1-10/安全评审：不信任可写磁盘缓存（可伪造为空站点），
                    # 每次按当前内容解析；detector 版本/hash 仅保留供诊断。
                    tree = self._tree(path)
                    sites = _detect_text_sites(path, text,
                                               rel_of(self.root, path), tree=tree)
                else:
                    tree = None
                    sites = _detect_text_sites(path, text, rel_of(self.root, path), tree=tree)
                self._raw_sites[path] = sites
        return self._raw_sites[path]

    def sites(self, path: Path) -> list[Site]:
        return dedup_sites(self._detect(path))

    def primitives(self, path: Path) -> list[tuple[str, int]]:
        # 兼容旧 file_write_primitives：只有精确 .sh 走 shell，其余走 Python。
        ext = path.suffix.lower()
        if ext == ".tpl":
            ext = Path(path.stem).suffix.lower()
        if ext == ".py" or path.suffix == ".sh":
            sites = self._detect(path)
        else:
            if path not in self._legacy_sites:
                try:
                    text = self.read_text(path)
                except (OSError, UnicodeDecodeError):
                    self._legacy_sites[path] = []
                else:
                    self._legacy_sites[path] = detect_python_sites(
                        text, "x", tree=self._tree(path))
            sites = self._legacy_sites[path]
        return [(s.primitive, s.lineno) for s in sites]


def detect_repo_sites(root: Path) -> list[Site]:
    """仓根全量写盘站点（跳过测试面；self 由调用方另行排除）。"""
    out: list[Site] = []
    for path in iter_scan_files(root):
        rel = rel_of(root, path)
        if is_test_path(rel):
            continue
        out.extend(detect_file_sites(root, path))
    return dedup_sites(out)


# ── shell 通道缺省形态（P2⑨）────────────────────────────────────
# 形态：shell 通道用 `DRY_RUN=true` 起步、`--apply|--write) DRY_RUN=false`
# 切换。缺省即写盘的 shell 通道与全批「缺省 dry-run」纪律反向。
SHELL_TOGGLE_RE = re.compile(
    r"(?m)^\s*(?:export\s+)?([A-Z_]*DRY[A-Z_]*|[A-Z_]*APPLY[A-Z_]*)"
    r"\s*=\s*(true|false|1|0)\b")
SHELL_APPLY_ARM_RE = re.compile(
    r"(?m)(?:--apply|--write|--fix|-a\b)[^)\n]*\)\s*[^\n]*"
    r"(?:DRY[A-Z_]*\s*=\s*(?:false|0))")


def shell_dry_run_issues(rel: str, text: str) -> list[str]:
    """P2⑨：`.sh` 通道缺省 dry-run 形态断言。

    判据：
    - 声明了 `--apply`/`--write`/`--fix` 类臂（`... ) DRY_RUN=false`）却
      **没有**任何 `DRY/APPLY` 布尔初始化 → 无法证明缺省是 dry-run → 红；
    - 初始化成「写」（`DRY_RUN=false` / `APPLY=1`）→ 红；
    - 未声明 apply 臂的脚本不判（无旗标可切，缺省写盘由 `★⑥` 静态腿覆盖）。
    """
    out: list[str] = []
    has_apply_arm = bool(SHELL_APPLY_ARM_RE.search(text))
    inits = SHELL_TOGGLE_RE.findall(text)
    if not has_apply_arm:
        return out
    if not inits:
        out.append(
            f"{rel}: shell 通道声明了 --apply/--write 臂但无 DRY/APPLY 布尔"
            "初始化——无法证明缺省是 dry-run（P2⑨）")
        return out
    for name, value in inits:
        if name.upper().startswith("DRY") and value in ("false", "0"):
            out.append(
                f"{rel}: `{name}={value}` —— 缺省即写盘（P2⑨ 缺省 dry-run "
                "不变量：DRY_RUN 必须初始化为 true/1）")
        if name.upper().startswith("APPLY") and value in ("true", "1"):
            out.append(
                f"{rel}: `{name}={value}` —— 缺省即写盘（P2⑨）")
    return out


# ── 跨进程写盘目标（P2② 传递闭包断言）────────────────────────────
# 形态：`subprocess.run([sys.executable, "scripts/x.py", "--fix"])` /
# `bash scripts/y.sh --apply` —— 父进程把写盘**委托**给子进程。静态腿看不见
# 子进程内部的写，所以至少要断言「被 spawn 的目标脚本本身在归类表里」，
# 否则父进程可借子进程绕过写盘单点（governance.py:935 → check-sync.py --fix
# 的传递闭包面）。
_QUOTED_RE = re.compile(r'''["\']([^"\'\n]+)["\']''')
_TARGET_TOKEN_RE = re.compile(r"^[\w./-]+\.(py|sh|bash)$")


def process_targets(text: str) -> set[str]:
    """从源码文本里抽出「像脚本路径」的字符串字面量（跨进程写盘目标候选）。

    只看字符串常量（`"scripts/check-sync.py"`），不做数据流——保守腿：
    漏掉的目标由「已知不可检形态」如实声明。
    """
    out: set[str] = set()
    for m in _QUOTED_RE.finditer(text):
        tok = m.group(1).strip()
        if _TARGET_TOKEN_RE.match(tok):
            out.add(tok.lstrip("./"))
    return out


def _resolve_target(target: str, root: Path) -> str | None:
    """脚本路径 → 相对 root 的归一 rel（不在此仓则 None）。"""
    p = (Path(root) / target).resolve()
    try:
        return p.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None


def delegated_write_targets(root: Path, text: str) -> set[str]:
    """本文件 spawn 的**仓内脚本目标**（相对 root；去重）。"""
    out: set[str] = set()
    for t in process_targets(text):
        rel = _resolve_target(t, root)
        if rel:
            out.add(rel)
    return out


def subprocess_closure_issues(root: Path, rel: str, text: str,
                              classified: set[str], *,
                              snapshot: ScanSnapshot | None = None) -> list[str]:
    """P2②：跨进程写盘**传递闭包**断言。

    本文件 spawn 的每个仓内脚本目标必须：
    - 在归类表（CLASSIFIED：CONTRACTED/WRITE_PENDING/LEGACY/…）里出现，
      或其源码**本身无写盘站点**（纯读腿）；或
    - 在本文件源码里与该目标同现一个「委托语义」标记
      （`# DELEGATED:` / `DELEGATED_WRITE_TARGETS = {…}`）。
    否则父进程可借未登记的子进程绕过写盘单点。
    """
    out: list[str] = []
    targets = delegated_write_targets(root, text)
    if not targets:
        return out
    delegated = "DELEGATED_WRITE_TARGETS" in text or "# DELEGATED:" in text
    for t in sorted(targets):
        f = root / t
        if not f.is_file():
            continue                      # 非本仓脚本（目标不存在）——不判
        if t in classified or delegated:
            continue
        try:
            snapshot.read_text(f) if snapshot is not None else f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        sites = snapshot.sites(f) if snapshot is not None else detect_file_sites(root, f)
        if sites:
            out.append(
                f"{rel}: 跨进程写盘目标 `{t}` 未登记（该脚本自身含写盘站点）"
                "——P2② 传递闭包：spawn 的写盘目标必须在归类表里，或在本文件"
                "声明 DELEGATED_WRITE_TARGETS")
    return out


# ── 站点基线（★③ 基线快照 + 棘轮）───────────────────────────────
BASELINE_REL = ".governance/baselines/write-sites.json"


def load_site_baseline(path: Path) -> dict:
    """站点基线装载；缺失/损坏/schema 不合 → ValueError（调用方归 exit 2）。"""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"站点基线缺失：{path}（先 `--record-baseline`）")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"站点基线损坏：{path}: {exc}")
    if not isinstance(doc, dict) or "sites" not in doc:
        raise ValueError(f"站点基线 schema 不合（缺 sites）：{path}")
    if not isinstance(doc["sites"], dict):
        raise ValueError(f"站点基线 sites 非对象：{path}")
    ver = doc.get("detector_version")
    if ver != DETECTOR_VERSION:
        raise ValueError(
            f"站点基线 detector_version={ver!r} ≠ 当前 {DETECTOR_VERSION}"
            "——检测语义已变更，须重新 `--record-baseline`")
    return doc


def build_site_baseline(sites) -> dict:
    """站点集合 → 基线文档（按 rel 分组；sites 内按 func/primitive 稳定序）。"""
    out: dict[str, list[dict]] = {}
    for s in sorted(sites, key=lambda x: (x.rel, x.func, x.primitive,
                                          x.lineno)):
        out.setdefault(s.rel, []).append(s.to_json())
    return {
        "schema": "write-sites/v1",
        "detector_version": DETECTOR_VERSION,
        "note": ("写盘站点基线（★③）：每文件每个写盘站点的指纹"
                 "（函数名/原语/行/内容 digits）。新增或变更站点 = 红；"
                 "删除站点 = 棘轮下降（允许）。批准新增请"
                 " `--record-baseline` 并随提交留痕。"),
        "sites": out,
    }


def site_baseline_issues(doc: dict, sites) -> list[str]:
    """当前站点 vs 基线 → 违规清单（★③；棘轮语义「只减不增」）。

    逐文件、逐函数比对（键 = 函数名 + 原语）：

    - 基线与当前都有的函数：站点集合**恰好相等**且指纹一致 → 通过；
      站点集合有增（新站点）→ 红；指纹不一致且站点集合未减 → 红
      （函数体内容被改）。**站点集合净减**（删站点）→ 棘轮下降，放行
      ——纯删站点的函数体变化不算「变更站点」。
    - 基线有、当前无的函数：整函数删除 = 棘轮下降 → 放行。
    - 当前有、基线无的函数：新增写盘面 → 红。
    """
    base_sites = doc.get("sites", {})
    current: dict[str, list[Site]] = {}
    for s in sites:
        current.setdefault(s.rel, []).append(s)
    issues: list[str] = []
    for rel, cur in sorted(current.items()):
        base = base_sites.get(rel)
        if base is None:
            issues.append(
                f"{rel}: 站点基线里没有该文件——新写盘面（{len(cur)} 个站点："
                + ", ".join(sorted({f'{s.func}:{s.primitive}' for s in cur})[:3])
                + "）须走登记表 + `--record-baseline` 审批")
            continue
        base_by_func: dict[str, list[dict]] = {}
        for b in base:
            base_by_func.setdefault(b.get("func", ""), []).append(b)
        cur_by_func: dict[str, list[Site]] = {}
        for s in cur:
            cur_by_func.setdefault(s.func, []).append(s)
        for func, cur_list in sorted(cur_by_func.items()):
            base_list = base_by_func.get(func)
            if base_list is None:
                issues.append(
                    f"{rel}:{cur_list[0].lineno}: 新增写盘站点 `{func}` / "
                    f"`{cur_list[0].primitive}`（基线无此函数）——★③ 新站点即红")
                continue
            base_idx = {(b.get("primitive")): b for b in base_list}
            cur_idx = {s.primitive: s for s in cur_list}
            if set(cur_idx) - set(base_idx):
                for prim in sorted(set(cur_idx) - set(base_idx)):
                    issues.append(
                        f"{rel}:{cur_idx[prim].lineno}: 新增写盘站点 `{func}` / "
                        f"`{prim}`（基线无此站点）——★③ 新站点即红")
            if set(cur_idx) < set(base_idx):
                # 棘轮下降（站点净减）：内容变化由「删站点」解释，放行
                continue
            for prim, s in cur_idx.items():
                b = base_idx.get(prim)
                if b is not None and b.get("fingerprint") != s.fingerprint():
                    issues.append(
                        f"{rel}:{s.lineno}: 写盘站点指纹变更 `{func}` / "
                        f"`{prim}`（{b.get('fingerprint')} → "
                        f"{s.fingerprint()}；基线行 {b.get('lineno')}）——★③")
    return issues


def baseline_ratchet_delta(doc: dict, sites) -> tuple[int, int]:
    """(baseline_count, current_count)——仅供报告「只减不增」实证。"""
    base_n = sum(len(v) for v in doc.get("sites", {}).values())
    return base_n, len(list(sites))


def dump_site_baseline(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
