#!/usr/bin/env python3
"""ledger_config — 台账链配置唯一真源（TK-sharpautocode-0036 / DOC-105）。

落点：`<repo>/config/ledger.json`（**项目手建**；`config/` 不在 pack 覆盖面内，
无自动分发通道——中央持一份作样例与默认值真源）。

不变量：
- 无配置文件 ⇒ 全部取 `DEFAULTS`（= 中央现行为逐字段相等）⇒ 中央行为零变化；
- 坏 JSON ⇒ `LedgerConfigError`（CLI 腿 fail-loud）；写腿走 `try_resolve_for_path`
  捕获后告警并回落「配置分支恒假」，绝不让一处坏配置阻断全仓写盘；
- `id_pattern` 不含捕获组/交替（派生 `id_re` 与 `row_re` 两个正则时会有歧义）；
- 未知键（非 `_` 前缀）⇒ stderr 告警，不静默吞。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path

CONFIG_REL = Path("config") / "ledger.json"

# head meta 六件（与 render_issues._require_meta 同源）
META_KEYS = ("doc-id", "format", "status", "date", "updated", "title")
# frontmatter 必填键（与 render_issues._parse_frontmatter 的 need 元组同源）
REQUIRED_FM_KEYS = ("id", "title", "status", "date", "updated")

# 占位符：@meta:<name> / @fm_id / @fm_type / @doc_id
_PLACEHOLDER = re.compile(r"^@(?:meta:(?P<meta>[a-z-]+)|(?P<special>fm_id|fm_type|doc_id))$")

DEFAULTS: dict = {
    "version": 1,
    "doc_id": "ISSUES",
    "source": "governance/issues.source.html",
    "target": "docs/ISSUES.md",
    "line_per_row": True,
    "id_pattern": r"^I-\d+$",
    "frontmatter_id": "DOC-015",
    "frontmatter_type": "reference",
    "frontmatter": [
        {"key": "id", "value": "@fm_id"},
        {"key": "title", "value": "@meta:title"},
        {"key": "status", "value": "@meta:status"},
        {"key": "date", "value": "@meta:date"},
        {"key": "updated", "value": "@meta:updated"},
        {"key": "type", "value": "@fm_type"},
    ],
    "sections": {
        "🔴 阻塞（blocked）": "sec-blocked",
        "🟡 待办（open / doing）": "sec-open",
        "✅ 已解决（滚动保留）": "sec-done",
    },
    "tables": {"sec-open": "tbl-open", "sec-done": "tbl-done"},
    # ── DOC-106 / TK-sharpautocode-0035：台账登记工具的六键 ──────────────
    # 逐键带默认值 ⇒ 无配置文件的项目行为零变化（见 Q9 迁移与兼容）。
    "id_prefix": "I-",
    "open_section": "sec-open",
    "done_section": "sec-done",
    "trigger_column": "触发",
    "trigger_values": [
        r"^(—|-)$",
        r"^manual(:.*)?$",
        r"^time:\d{4}-\d{2}-\d{2}(\s.*)?$",
        r"^file:\S+$",
        r"^done:\S+$",
    ],
    "fingerprint_columns": ["问题", "来源"],
}


class LedgerConfigError(ValueError):
    """配置非法（坏 JSON / 版本未知 / 字段类型错 / 正则含捕获组）。"""


def _warn(msg: str) -> None:
    print(f"⚠️ [ledger-config] {msg}", file=sys.stderr)


@lru_cache(maxsize=32)
def derive_id_regexes(pattern: str) -> tuple[re.Pattern, re.Pattern]:
    """`id_pattern` → (id_re 全匹配, row_re 行首识别)。

    单点派生：条目计数语义与条目行识别**同源**，禁止各配一份（双源必漂）。
    含捕获组或交替的 pattern 直接拒绝——派生后分组编号会错位。
    """
    body = pattern.strip()
    if body.startswith("^"):
        body = body[1:]
    if body.endswith("$"):
        body = body[:-1]
    if not body:
        raise LedgerConfigError("id_pattern 去掉 ^$ 后为空")
    if "(" in body or "|" in body:
        raise LedgerConfigError(
            f"id_pattern 不得含捕获组或交替（{pattern!r}）——派生 id_re/row_re 会歧义")
    try:
        id_re = re.compile(rf"^(?:{body})$")
        row_re = re.compile(r"^\|\s*(" + body + r")\s*\|")
    except re.error as exc:
        raise LedgerConfigError(f"id_pattern 非法正则（{pattern!r}）：{exc}") from None
    return id_re, row_re


def _render_value(spec: str, cfg: "LedgerConfig", meta: dict) -> str:
    m = _PLACEHOLDER.match(spec)
    if not m:
        return spec
    if m.group("special"):
        return {"fm_id": cfg.frontmatter_id,
                "fm_type": cfg.frontmatter_type,
                "doc_id": cfg.doc_id}[m.group("special")]
    name = m.group("meta")
    if name not in META_KEYS:
        raise LedgerConfigError(
            f"frontmatter 模板占位 @meta:{name} 超出 head meta 六件"
            f"（{', '.join(META_KEYS)}）")
    return meta.get(name, "")


@dataclass(frozen=True)
class LedgerConfig:
    """台账链配置（不可变）。路径均为相对 `root` 的已校验路径。"""

    root: Path
    doc_id: str
    source: Path
    target: Path
    line_per_row: bool
    id_pattern: str
    frontmatter_id: str
    frontmatter_type: str
    frontmatter: tuple[tuple[str, str], ...]
    sections: tuple[tuple[str, str], ...]
    tables: tuple[tuple[str, str], ...]
    # DOC-106 六键（C1-C6）
    id_prefix: str
    open_section: str
    done_section: str
    trigger_column: str
    trigger_values: tuple[str, ...]
    fingerprint_columns: tuple[str, ...]

    # ── 派生视图 ──────────────────────────────────────────────
    @property
    def id_re(self) -> re.Pattern:
        return derive_id_regexes(self.id_pattern)[0]

    @property
    def row_re(self) -> re.Pattern:
        return derive_id_regexes(self.id_pattern)[1]

    @cached_property
    def trigger_res(self) -> tuple[re.Pattern, ...]:
        """C5 的编译视图（单点编译，避免每次校验重复 compile）。

        `cached_property` 而非普通 `property`：`_check_trigger` 逐格调用，普通
        property 会每格重编译一遍（审核轮 P2-6 实测）。
        """
        return tuple(re.compile(p) for p in self.trigger_values)

    @property
    def section_heads(self) -> dict[str, str]:
        return dict(self.sections)

    @property
    def section_tables(self) -> dict[str, str]:
        return dict(self.tables)

    def frontmatter_lines(self, meta: dict) -> list[str]:
        """按模板产出 frontmatter 行（不含 `---` 围栏）。"""
        return [f"{k}: {_render_value(v, self, meta)}" for k, v in self.frontmatter]


def _as_rel(root: Path, raw: object, key: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise LedgerConfigError(f"{key} 必须是非空字符串")
    p = (root / raw).resolve()
    try:
        p.relative_to(root.resolve())
    except ValueError:
        raise LedgerConfigError(
            f"{key}={raw!r} 越出仓库根（{root}）——路径必须落在 root 之内") from None
    return p


def _derive_prefix(pattern: str) -> str:
    """从 `id_pattern` 推导字面前缀（如 `^Y-\\d+$` → `Y-`）。

    只取 pattern 体开头连续的**字面字符**，遇任一正则元字符即停；推不出（如
    `^[YBS]-\\d+$` 以字符类开头）返回空串。用于「未显式配置 `id_prefix`」时
    免去第二真源——已有 0036 项目只设 `id_pattern` 也照常工作。
    """
    body = pattern.strip()
    if body.startswith("^"):
        body = body[1:]
    meta = set("[](){}*+?|.\\^$")
    out: list[str] = []
    for ch in body:
        if ch in meta:
            break
        out.append(ch)
    return "".join(out)


def from_dict(data: object, root: Path) -> LedgerConfig:
    """dict → LedgerConfig（校验 + 默认值填充）。非法即 LedgerConfigError。"""
    if not isinstance(data, dict):
        raise LedgerConfigError("配置顶层必须是对象")
    merged = dict(DEFAULTS)
    for k, v in data.items():
        if k.startswith("_"):  # `_note` 等注释键：不参与合并、不告警
            continue
        if k not in DEFAULTS:
            _warn(f"未知键 {k!r} 已忽略（合法键：{', '.join(sorted(DEFAULTS))}）")
            continue
        merged[k] = v
    if merged["version"] != 1:
        raise LedgerConfigError(f"不支持的 version={merged['version']!r}（本实现只认 1）")
    for key in ("doc_id", "frontmatter_id", "frontmatter_type"):
        if not isinstance(merged[key], str) or not merged[key]:
            raise LedgerConfigError(f"{key} 必须是非空字符串")
    if not isinstance(merged["line_per_row"], bool):
        raise LedgerConfigError("line_per_row 必须是布尔")
    id_pattern = merged["id_pattern"]
    if not isinstance(id_pattern, str):
        raise LedgerConfigError("id_pattern 必须是字符串")
    derive_id_regexes(id_pattern)  # 早失败

    raw_fm = merged["frontmatter"]
    if not isinstance(raw_fm, list) or not raw_fm:
        raise LedgerConfigError("frontmatter 必须是非空数组")
    fm: list[tuple[str, str]] = []
    for item in raw_fm:
        if not isinstance(item, dict) or set(item) != {"key", "value"}:
            raise LedgerConfigError("frontmatter 每项必须是 {key, value} 对象")
        if not isinstance(item["key"], str) or not isinstance(item["value"], str):
            raise LedgerConfigError("frontmatter 的 key/value 必须是字符串")
        fm.append((item["key"], item["value"]))
    keys = [k for k, _ in fm]
    if len(keys) != len(set(keys)):
        raise LedgerConfigError("frontmatter 模板键重复（每键只能出现一次，防双写漂移）")
    missing = [k for k in REQUIRED_FM_KEYS if k not in keys]
    if missing:
        raise LedgerConfigError(
            f"frontmatter 模板缺必填键 {missing}——必须覆盖 {REQUIRED_FM_KEYS}")

    def _pairs(key: str) -> tuple[tuple[str, str], ...]:
        raw = merged[key]
        if not isinstance(raw, dict) or not raw:
            raise LedgerConfigError(f"{key} 必须是非空对象")
        out = []
        for k, v in raw.items():
            if not isinstance(k, str) or not isinstance(v, str) or not v:
                raise LedgerConfigError(f"{key} 的键/值必须是非空字符串")
            out.append((k, v))
        return tuple(out)

    sections = _pairs("sections")
    tables = _pairs("tables")
    table_sections = [k for k, _ in tables]  # tables 的键 = 有表的区 id

    # ── C1 id_prefix：非空；**显式**给出时须与 id_pattern 一致（防两处漂移）──
    # 未显式给出 ⇒ 从 id_pattern 的字面前缀自动推导（0036 项目只设 id_pattern
    # 即可继续工作，不留第二真源）；推不出则保留默认值，由 next_id 在分配时
    # fail-loud（读侧 list/schema 不受影响）。
    explicit_prefix = isinstance(data, dict) and "id_prefix" in data
    id_prefix = merged["id_prefix"]
    if not isinstance(id_prefix, str) or not id_prefix:
        raise LedgerConfigError("id_prefix 必须是非空字符串")
    if not explicit_prefix:
        derived = _derive_prefix(id_pattern)
        if derived:
            id_prefix = derived
    if explicit_prefix:
        # 一致性探针：优先比「从 pattern 推导出的字面前缀」（与 next_id 同源，
        # 且天然支持定宽编号 `^I-\d{3}$`——试配 `I-1` 会被定宽 pattern 误拒，
        # 审核轮 P1-4 实测）；pattern 以字符类等开头推不出字面前缀时，才回落
        # 「前缀 + 单个数字」试配（`^[YBS]-\d+$` + `Y-` 走这条）。
        derived_prefix = _derive_prefix(id_pattern)
        consistent = (derived_prefix == id_prefix if derived_prefix
                      else bool(derive_id_regexes(id_pattern)[0].match(id_prefix + "1")))
        if not consistent:
            raise LedgerConfigError(
                f"id_prefix={id_prefix!r} 与 id_pattern={id_pattern!r} 不一致："
                f"pattern 的字面前缀是 {derived_prefix or '（无，需试配）'!r}"
                f"（前缀与正则必须同源）")

    # ── C2 待办区：必须是 tables 的键（add 无处可插就是配置错）──────────
    for key in ("open_section", "done_section"):
        val = merged[key]
        if not isinstance(val, str) or not val:
            raise LedgerConfigError(f"{key} 必须是非空字符串")
    if merged["open_section"] not in table_sections:
        raise LedgerConfigError(
            f"open_section={merged['open_section']!r} 不在 tables 的键里"
            f"（有表的区：{', '.join(table_sections)}）——没有表的区无法登记条目")
    # 软校验：`open_section` 不在 `sections` 的值里 ⇒ `list` 的 `items` 不会包含
    # 待办区，而 `due_stats` 仍按待办区统计 ⇒ 同一 payload 里 `count < open`
    # （审核第 3 轮 P2-7）。不硬拒（历史配置可能如此），但必须可见。
    section_ids = [v for _, v in sections]
    if merged["open_section"] not in section_ids:
        _warn(f"open_section={merged['open_section']!r} 不在 sections 的值里"
              f"（{', '.join(section_ids)}）——list 的 items 将不含待办区，"
              f"但 due_stats 仍按待办区统计")
    # C3 已解决区：**不强制**有表（项目可能只记待办、不记已解决；审核轮 P2-5
    # 实测 0036 形态配置 `{"tables": {"sec-open": ...}}` 被此前的硬校验整份拒载，
    # 连带 render_issues 写腿降级）。缺表只在 close 时由 `_table_of` 拒。
    if merged["done_section"] not in table_sections:
        _warn(f"done_section={merged['done_section']!r} 未声明表——close 会拒绝；"
              f"只记待办的项目可忽略")
    if merged["open_section"] == merged["done_section"]:
        raise LedgerConfigError("open_section 与 done_section 不能相同（close 会原地打转）")

    # ── C4 触发列名 ────────────────────────────────────────────────
    trigger_column = merged["trigger_column"]
    if not isinstance(trigger_column, str) or not trigger_column:
        raise LedgerConfigError("trigger_column 必须是非空字符串")

    # ── C5 触发词表（段级正则；空段合法性在求值侧显式放行，不入表）─────
    raw_tv = merged["trigger_values"]
    if not isinstance(raw_tv, list) or not raw_tv:
        raise LedgerConfigError("trigger_values 必须是非空数组")
    trigger_values: list[str] = []
    for item in raw_tv:
        if not isinstance(item, str) or not item:
            raise LedgerConfigError("trigger_values 每项必须是非空字符串")
        try:
            re.compile(item)
        except re.error as exc:
            raise LedgerConfigError(
                f"trigger_values 含非法正则 {item!r}：{exc}") from None
        trigger_values.append(item)

    # ── C6 重复条目指纹列 ─────────────────────────────────────────
    raw_fp = merged["fingerprint_columns"]
    if not isinstance(raw_fp, list) or not raw_fp:
        raise LedgerConfigError("fingerprint_columns 必须是非空数组")
    fingerprint_columns: list[str] = []
    for item in raw_fp:
        if not isinstance(item, str) or not item:
            raise LedgerConfigError("fingerprint_columns 每项必须是非空字符串")
        fingerprint_columns.append(item)

    cfg = LedgerConfig(
        root=root,
        doc_id=merged["doc_id"],
        source=_as_rel(root, merged["source"], "source"),
        target=_as_rel(root, merged["target"], "target"),
        line_per_row=merged["line_per_row"],
        id_pattern=id_pattern,
        frontmatter_id=merged["frontmatter_id"],
        frontmatter_type=merged["frontmatter_type"],
        frontmatter=tuple(fm),
        sections=sections,
        tables=tables,
        id_prefix=id_prefix,
        open_section=merged["open_section"],
        done_section=merged["done_section"],
        trigger_column=trigger_column,
        trigger_values=tuple(trigger_values),
        fingerprint_columns=tuple(fingerprint_columns),
    )
    # 模板占位校验（含 @meta:<name> 越界）
    cfg.frontmatter_lines({k: "" for k in META_KEYS})
    return cfg


def central_root() -> Path:
    """中央库根（本模块位于 `<root>/engines/lib/`）。"""
    return Path(__file__).resolve().parents[2]


def resolve(root: Path | None = None) -> LedgerConfig:
    """读配置；缺文件 → DEFAULTS（root 为解析基准）。坏 JSON → LedgerConfigError。"""
    base = Path(root).resolve() if root is not None else central_root()
    path = base / CONFIG_REL
    if not path.is_file():
        return from_dict({}, base)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LedgerConfigError(f"{path} 解析失败：{exc}（修 JSON 或删除该文件）") from None
    return from_dict(data, base)


def find_root(path: Path, *, max_up: int = 8) -> Path | None:
    """从文件路径上溯找配置根：命中 `config/ledger.json` 或 `.git` 即停。"""
    cur = Path(path).resolve()
    cur = cur.parent if cur.is_file() else cur
    for _ in range(max_up):
        if (cur / CONFIG_REL).is_file() or (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return None
        cur = cur.parent
    return None


def try_resolve_for_path(path: Path) -> LedgerConfig | None:
    """写腿专用：坏配置只告警并返回 None（配置分支恒假），绝不 raise。"""
    try:
        root = find_root(path)
        if root is None or not (root / CONFIG_REL).is_file():
            return None
        return resolve(root)
    except (LedgerConfigError, OSError) as exc:
        _warn(f"配置不可用，按「无配置」处理（{path}）：{exc}")
        return None
