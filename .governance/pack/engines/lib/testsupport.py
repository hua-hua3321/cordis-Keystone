"""testsupport — lib 自检共享工具（白名单制 import 纪律检查，A2-04）。

非测试收集对象（文件名不以 test_ 开头）。三个验收测试共用，替代原
"黑名单 grep"口径。

WB3-02（≡FV3-01）修正：白名单改为**全路径判定**——module 形如 engines.*
时下钻第二级，仅放行 engines.lib（含自身）；顶层名 "engines" 不在白名单，
`import engines.chain_audit` / `from engines import chain_audit` 一律红
（原"顶层名 engines 放行"是一条静态后门：包路径域导入完全漏检）。
engines/ 域模块名单从磁盘实存动态取（新增域引擎自动入禁名单）。
FV2-01：importlib 整模块列白名单外；__import__ / …import_module(…) /
getattr(…, '__import__'/'import_module') 任何位置出现即红（FV3-02：
不要求处于 Call.func 位，别名缓存形态同样封口）。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

# P0-1（DOC-090 / TK-central-governance-0094，2026-10-17 裁决）：
# `worktree` 是**纯 stdlib 只读拓扑原语**（git worktree 主检出/链接检出解析，
# 不依赖任何 engines 域模块）；ledger 读侧回退（runtime_read_paths 跨 checkout
# 读取）必须用它。裁决=纳入 lib 白名单并留痕（不改代码分层，避免为一条纯函数
# 造新模块）；若未来 worktree 引入域依赖，本裁决随之失效。
LIB_MODULES = {"gate_contract", "ratchet_core", "ledger", "testsupport",
               "boundary", "worktree"}
# 动态导入豁免（P0-1 / DOC-090 / TK-central-governance-0094，2026-10-17 裁决）：
# `runtime_audit.py` 的**唯一职责**是把待审脚本按路径载入并插桩
# （`spec_from_file_location`），动态导入即其 API，不是 import 纪律旁路。
# 仅**此一个文件**豁免 importlib 列；`__import__`/动态调用仍禁止；
# 若未来出现第二个文件名，须重新裁决并更新本条（回归锁见 test_gate_contract）。
DYNAMIC_IMPORT_EXEMPT = {"runtime_audit.py"}
_DYNAMIC_ATTRS = ("__import__", "import_module")


def engines_domain_modules() -> set[str]:
    """engines/ 实存域模块名单（动态取，防名单漂移）。"""
    engines_dir = Path(__file__).resolve().parent.parent
    return {p.stem for p in engines_dir.glob("*.py")
            if p.stem not in LIB_MODULES and p.stem != "__init__"}


# ── B2：断言最窄化扫描（AST 静态；告警不阻断）────────────────────
# 契约异常名单（lib 层全部契约异常类名）；父类断言名单 = 假绿面
CONTRACT_EXC_NAMES = frozenset({"ContractError", "LedgerError",
                                "BaselineError"})
PARENT_EXC_NAMES = frozenset({"ValueError", "Exception", "BaseException"})


def scan_widened_assert_raises(test_files) -> list[str]:
    """AST 扫描测试文件中 assertRaises(<契约异常父类>) 的位置——断言
    父类 = 假绿面（ContractError ⊂ ValueError，断言父类时任何 ValueError
    都会假绿放行）。**告警不阻断**：返回 ["文件:行号: assertRaises(X)…"]
    清单，由调用方决定展示方式（禁在 CI 里转成硬失败——存量口径过渡期）。
    非 ast 可解析文件跳过（测试文件语法错误由测试运行器自己暴露）。"""
    warnings: list[str] = []
    for tf in map(Path, test_files):
        try:
            tree = ast.parse(tf.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "assertRaises"
                    and node.args):
                continue
            arg = node.args[0]
            name = (arg.id if isinstance(arg, ast.Name)
                    else (arg.attr if isinstance(arg, ast.Attribute) else None))
            if name in PARENT_EXC_NAMES:
                warnings.append(
                    f"{tf}:{node.lineno}: assertRaises({name})——契约异常"
                    f"父类断言（假绿面；应收窄到 "
                    f"{sorted(CONTRACT_EXC_NAMES)} 之一）")
    return warnings


def _import_targets(tree: ast.AST) -> list[str]:
    """收集全部 import 目标全路径（`from engines import x` 展开为
    `engines.x`；`from engines import *` 记为 `engines.*`）。"""
    targets: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                targets.append("__relative__")
            elif node.module:
                for a in node.names:
                    star = "." if a.name == "*" else f".{a.name}"
                    targets.append(node.module + star)
    return targets


def _import_violations(targets: list[str],
                       domain: set[str] | None = None) -> list[str]:
    """全路径白名单判定；返回违规描述列表。
    WB4-10：domain（engines/ 实存域名单）真实接入判定——engines.* 违规
    消息标注命中域模块与否，声明与实现不再漂移。"""
    allowed_tops = set(sys.stdlib_module_names) | {"__relative__"} | LIB_MODULES
    domain = domain if domain is not None else set()
    bad = []
    for t in targets:
        parts = t.split(".")
        if parts[0] == "__relative__":
            continue  # 相对导入 = lib 内部
        if parts[0] == "engines":
            # WB3-02：包路径下钻——仅放行 engines.lib（含 engines.lib.*）
            if len(parts) < 2 or parts[1] != "lib":
                hit = ("域模块" if len(parts) > 1 and parts[1] in domain
                       else "非 lib 包路径")
                bad.append(f"{t}（engines 包路径仅许 engines.lib；{hit}）")
            continue
        if parts[0] not in allowed_tops:
            bad.append(f"{t}（非白名单顶层 {parts[0]!r}）")
    return bad


def _collect_importlib_module_uses(tree: ast.AST) -> list[str]:
    """importlib 整模块列白名单外（FV2-01）：import/from-import 一律红。"""
    uses = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] == "importlib":
                    uses.append(f"import {a.name}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module and node.module.split(".")[0] == "importlib":
                names = ", ".join(a.name for a in node.names)
                uses.append(f"from importlib import {names}")
    return uses


def _collect_dynamic_import_calls(tree: ast.AST) -> list[str]:
    bad = []
    for node in ast.walk(tree):
        # WB4-10：exec/eval/compile 动态执行面同封（绕过静态检查的兄弟通道）
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("exec", "eval", "compile")):
            bad.append(f"{node.func.id}(…)")
        # FV3-02：getattr(…, '__import__'/'import_module') 不论是否处于
        # Call.func 位（别名缓存形态）一律红——AST 出现即违规
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"):
            for a in node.args:
                if isinstance(a, ast.Constant) and a.value in _DYNAMIC_ATTRS:
                    bad.append(f"getattr(…, {a.value!r})")
        if isinstance(node, ast.Call):
            fn = node.func
            # 任何 attr 名为 __import__ 的调用与任何 import_module 调用——
            # 不枚举接收者，形态级封口
            if isinstance(fn, ast.Attribute) and fn.attr in _DYNAMIC_ATTRS:
                bad.append(f"…{fn.attr}(…)")
            elif isinstance(fn, ast.Name) and fn.id == "__import__":
                bad.append("__import__()")
    return bad


def assert_lib_imports_clean(lib_file: Path) -> None:
    """白名单制 import 纪律检查；违规抛 AssertionError（unittest 语义）。

    白名单（WB3-02 全路径口径）：stdlib 顶层 + __relative__（相对导入）+
    LIB_MODULES 顶层 + engines.lib 子路径（唯一放行的包路径，含自身）；
    顶层 "engines" 本身**不**在白名单——import engines / from engines
    import <域模块> 都红。
    """
    lib_file = Path(lib_file)
    tree = ast.parse(lib_file.read_text())
    violations = _import_violations(_import_targets(tree),
                                    domain=engines_domain_modules())
    assert not violations, (
        f"{lib_file.name}: 向上/越界 import {violations}——lib 零向上依赖")
    _assert_no_dynamic(tree, lib_file)


# 探针层（engines/ratchet/probes/*）额外放行的包路径：lib（下层契约）、
# dead_code_ratchet（收编复用，A-03 禁复制实现）、ratchet 自包子树。
PROBE_ALLOWED_ENGINES_SUB = {"lib", "dead_code_ratchet", "ratchet"}


def assert_probe_imports_clean(probe_file: Path) -> None:
    """探针层 import 纪律（§7 第 2 步起）：stdlib + engines.lib +
    engines.dead_code_ratchet（收编复用）+ engines.ratchet.*（自身子树）+
    相对导入；其余 engines.* 域模块一律红（如 engines.chain_audit）。"""
    probe_file = Path(probe_file)
    tree = ast.parse(probe_file.read_text())
    allowed_tops = (set(sys.stdlib_module_names) | {"__relative__"}
                    | LIB_MODULES)
    bad = []
    for t in _import_targets(tree):
        parts = t.split(".")
        if parts[0] == "__relative__":
            continue
        if parts[0] == "engines":
            if len(parts) < 2 or parts[1] not in PROBE_ALLOWED_ENGINES_SUB:
                bad.append(f"{t}（探针仅许 engines.lib / "
                           "engines.dead_code_ratchet / engines.ratchet.*）")
            continue
        if parts[0] not in allowed_tops:
            bad.append(f"{t}（非白名单顶层 {parts[0]!r}）")
    assert not bad, (
        f"{probe_file.name}: 向上/越界 import {bad}——探针依赖纪律")
    _assert_no_dynamic(tree, probe_file)


def _assert_no_dynamic(tree: ast.AST, lib_file: Path) -> None:
    if Path(lib_file).name not in DYNAMIC_IMPORT_EXEMPT:
        importlib_uses = _collect_importlib_module_uses(tree)
        assert not importlib_uses, (
            f"{lib_file.name}: importlib 动态导入绕过面 {importlib_uses}"
            "——禁一切动态导入")
    calls = _collect_dynamic_import_calls(tree)
    assert not calls, (
        f"{lib_file.name}: 动态导入/执行调用 {calls} 绕过静态检查面")
