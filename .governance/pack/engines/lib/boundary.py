"""boundary — 标准边界 fixture 库（DOC-031 §7 第 3 步增补 B1 + 类型矩阵 C2）。

目标：把"想象驱动"的边界测试换成机械枚举——NaN/inf、空串、纯空白、
null byte、二进制 bytes、超长（>1MB）、绝对路径、符号链接、深嵌套 JSON
的现成构造器 + 两级组合断言：

- assert_rejects_all(check_fn, bad_inputs)：全部坏输入必须被拒（缺省
  gc.ContractError），任一漏拒即 AssertionError 并列出漏拒清单。
- assert_rejects_type_matrix(check_fn, field_injector, valid,
  invalid_types)：C2 类型矩阵——一个调用生成整行矩阵测试（invalid 每型
  必拒、valid 必过）。

依赖纪律：engines.lib 内部（gate_contract），零向上依赖；本模块只供
测试消费（fixture 库，非运行时门禁面）。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc

OVERSIZE_LIMIT = 1024 * 1024  # >1MB 口径


# ── 标量构造器 ───────────────────────────────────────────────────
def nan_value() -> float:
    return float("nan")


def inf_value() -> float:
    return math.inf


def neg_inf_value() -> float:
    return -math.inf


def empty_string() -> str:
    return ""


def whitespace_only() -> str:
    return " \t\n\r  "


def null_byte_str() -> str:
    return "a\x00b"


def null_byte_path() -> Path:
    return Path("dir\x00file")


def binary_bytes() -> bytes:
    """UTF-8 解码必炸的字节串（PNG 魔数 + BOM 逆序 + 非法续字节）。"""
    return b"\x89PNG\r\n\x1a\n\xff\xfe\x80\x81"


def oversized_text(size: int = OVERSIZE_LIMIT + 1) -> str:
    if size <= OVERSIZE_LIMIT:
        raise gc.ContractError(
            f"oversized_text 口径为 >1MB，得到 {size}")
    return "x" * size


def absolute_path() -> str:
    """扫描域外的绝对路径（resolve_target 层契约拒绝）。"""
    return "/etc/hosts"


def parent_escape_path() -> str:
    return "../outside.txt"


def deep_nested_json(depth: int = 300) -> dict:
    """深嵌套 JSON（默认 300 层——递归解析器的栈深试探）。"""
    node: dict = {"leaf": 1}
    for _ in range(depth):
        node = {"n": node}
    return node


def symlink_pair(tmp: Path) -> tuple[Path, Path]:
    """在 tmp 下造 (符号链接, 真实目标)；返回 (link, target)。"""
    tmp = Path(tmp)
    target = tmp / "boundary_real_target.txt"
    target.write_text("real\n", encoding="utf-8")
    link = tmp / "boundary_link.txt"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(target)
    return link, target


# ── 坏输入清单（分用途组；项 = (标签, 值)）────────────────────────
def bad_scalars() -> list[tuple[str, object]]:
    """标量坏值组（计数/基线位）。"""
    return [("NaN", nan_value()), ("+inf", inf_value()),
            ("-inf", neg_inf_value()), ("空串", empty_string()),
            ("纯空白", whitespace_only()), ("None", None)]


def bad_targets() -> list[tuple[str, str]]:
    """路径坏值组（targets/文件位——resolve_target 契约面）。"""
    return [("空串", empty_string()), ("null byte", null_byte_str()),
            ("绝对路径", absolute_path()), ("父目录逃逸", parent_escape_path())]


def bad_payloads() -> list[tuple[str, object]]:
    """结构坏值组（config/载荷位）。"""
    return [("null byte 路径", null_byte_path()),
            ("二进制 bytes", binary_bytes()),
            ("深嵌套 JSON", deep_nested_json()),
            ("超长文本", oversized_text())]


def all_bad_inputs() -> list[tuple[str, object]]:
    return bad_scalars() + bad_targets() + bad_payloads()


# ── 组合断言 ─────────────────────────────────────────────────────
def assert_rejects_all(check_fn, bad_inputs, exc=None) -> None:
    """bad_inputs 每项喂给 check_fn，必须逐项抛 exc（缺省 ContractError）。
    任一漏拒/异型 → AssertionError 并列出（漏拒与异型分开列，便于定位）。
    check_fn(value) 内部异常链不裁剪——测试失败时原样回显。"""
    expected = exc or gc.ContractError
    leaked, wrong_type = [], []
    for label, value in bad_inputs:
        try:
            check_fn(value)
        except expected:
            continue
        except Exception as e:  # noqa: BLE001 异型也记（断言面要求精确）
            wrong_type.append(f"{label}: {type(e).__name__}: {e}")
            continue
        leaked.append(f"{label}: {value!r}")
    if leaked or wrong_type:
        raise AssertionError(
            "边界坏输入未被正确拒绝——"
            + (f"漏拒 {leaked}; " if leaked else "")
            + (f"异型（应 {expected.__name__}）{wrong_type}" if wrong_type else ""))


# ── C2：类型矩阵 ─────────────────────────────────────────────────
MATRIX_INVALID_TYPES = ("str 非空", "str 空串", "str 纯空白", "int", "bool",
                        "float", "dict", "list", "None")


def _matrix_values(valid) -> list[tuple[str, object]]:
    """invalid 矩阵行：每型一个代表值（str 非空取与 valid 同型的近邻值，
    避免把"合法值"误当坏型）。"""
    return [
        ("str 非空", "boundary-matrix-哨兵"),
        ("str 空串", ""),
        ("str 纯空白", " \t\n"),
        ("int", 7),
        ("bool", True),
        ("float", 2.5),
        ("dict", {"k": 1}),
        ("list", [1, 2]),
        ("None", None),
    ]


def assert_rejects_type_matrix(check_fn, field_injector, valid,
                               invalid_types=MATRIX_INVALID_TYPES,
                               exc=None) -> None:
    """C2 类型矩阵一行测：field_injector(value) -> check_fn 可调用（把
    value 注入被测参数位的适配器）；valid 必过，invalid 每型必拒。

    用法示例（探针 baseline 位）：
        assert_rejects_type_matrix(
            line_count.check,
            lambda v: (lambda: line_count.check(["f"], v, {"root": d})),
            valid={"f": 1})
    """
    expected = exc or gc.ContractError
    # valid 必过
    try:
        field_injector(valid)()
    except Exception as e:  # noqa: BLE001
        raise AssertionError(
            f"合法值 {valid!r} 被误拒：{type(e).__name__}: {e}") from e
    by_name = dict(_matrix_values(valid))
    chosen = [(name, by_name[name]) for name in invalid_types
              if name in by_name]
    assert_rejects_all(lambda v: field_injector(v)(), chosen, exc=expected)
