"""sentinel/engine — 模块域②：审计→门禁（DOC-031 §7 第 4 步收编）。

收编对象（方案 §2.1 域②）：mimosa_fp_sentinel 的**架构模式与通用逻辑**——
①审计台账行↔检查器 1:1 Registry；②零屏蔽裁决（fail 不许被静默吞掉，
allowlisted 输出可见）；③显式 allowlist（理由/登记人/到期三必填，到期即
响亮失败）。**envoytask 特定的 P1-P14 台账数据不搬**（项目真值留项目），
检查器由项目侧以 CheckSpec 注入注册表。

组合规则（A-03）：计数基线段可调用 lib/ratchet_core 原语，禁复制实现；
本引擎不定义退出行为以外的探针协议——裁决结果以 gate_contract Report
输出（verdict：fail=存在未豁免 fail；pass=全 pass/allowlisted/manual）。

退出码（WB14-03② 调用方契约，机械面=exit_code()）：pass→0（FV14-01：manual 由 adjudicate 产出面排除，调用方契约见模块 docstring）；
fail→1；ContractError→2。本模块不设 CLI——hook/CI 接线方调用 run() 后
经 exit_code(env) 取退出码。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Literal

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import now_ts
except ImportError:  # discover 平铺模式
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import now_ts

Status = Literal["pass", "fail", "allowlisted", "manual"]

ALLOWLIST_SCHEMA_SUFFIX = "/v1"


# ── 数据模型（mimosa 架构收编；零项目数据）─────────────────────────
@dataclass(frozen=True)
class CheckResult:
    """单检查器结果：check_id + ledger_row 1:1；fail 必附 flag/disposition
    （失效标志原文 + 处置提示——照抄台账口径由项目侧 CheckSpec 提供）。"""
    check_id: str
    ledger_row: str
    status: Status
    evidence: tuple[str, ...] = ()
    flag_triggered: str | None = None
    disposition: str | None = None


@dataclass(frozen=True)
class CheckSpec:
    """检查器规格：fn(ctx) -> CheckResult（ctx=项目侧上下文对象）。"""
    check_id: str
    ledger_row: str
    mode: Literal["auto", "manual"]
    description: str
    fn: Callable[[object], CheckResult]


@dataclass(frozen=True)
class AllowEntry:
    """allowlist 条目：理由/登记人必填，到期可空或 ISO 日期。"""
    check: str
    path: str
    reason: str
    added_by: str
    expires: str | None
    idx: int


@dataclass(frozen=True)
class Allowlist:
    entries: tuple[AllowEntry, ...]

    def match(self, check_id: str, rel_path: str) -> AllowEntry | None:
        """check 精确相等 + 仓库相对 POSIX 路径精确相等（无 glob）。"""
        for e in self.entries:
            if e.check == check_id and e.path == rel_path:
                return e
        return None


@dataclass(frozen=True)
class Registry:
    """台账行↔检查器 1:1 注册表（构造即校验，违反即 ContractError）。"""
    specs: tuple[CheckSpec, ...]

    def __post_init__(self):
        ids = [s.check_id for s in self.specs]
        rows = [s.ledger_row for s in self.specs]
        dup_ids = sorted({x for x in ids if ids.count(x) > 1})
        dup_rows = sorted({x for x in rows if rows.count(x) > 1})
        if dup_ids:
            raise gc.ContractError(
                f"Registry check_id 重复：{dup_ids}（1:1 契约）")
        if dup_rows:
            raise gc.ContractError(
                f"Registry 台账行重复：{dup_rows}（一行一检查器，1:1 契约）")
        for s in self.specs:
            if s.mode not in ("auto", "manual"):
                raise gc.ContractError(
                    f"{s.check_id}: mode 须为 auto|manual，得到 {s.mode!r}")
            if not s.ledger_row.strip() or not s.check_id.strip():
                raise gc.ContractError(
                    "check_id/ledger_row 须非空白（台账归属必填）")

    @property
    def known_checks(self) -> set[str]:
        return {s.check_id for s in self.specs}


# ── allowlist 装载与强校验（违反即 ContractError，error 语义）────────
def load_allowlist(path: Path, registry: Registry,
                   schema_version: str | None = None,
                   root: Path | None = None) -> Allowlist:
    """加载 allowlist JSON：{"schemaVersion": ".../v1", "entries": [...]}。
    校验：schema 前缀、check ∈ Registry、path 在生效根内实存（root 给出
    时）、reason/added_by 非空、expires 为 ISO 日期且未过期（过期=响亮
    失败，须登记人复审续期）。一切违反 → ContractError（exit 2）。"""
    path = Path(path)
    if not path.is_file():
        raise gc.ContractError(
            f"allowlist 缺失：{path}（豁免只走显式 allowlist，禁止静默）")
    data = json_loads(path)  # 解析/解码失败已在 json_loads 收 ContractError
    if schema_version is None:
        schema_version = "sentinel-allowlist" + ALLOWLIST_SCHEMA_SUFFIX
    if not isinstance(data, dict) or data.get("schemaVersion") != schema_version:
        raise gc.ContractError(
            f"allowlist schemaVersion 非法（期望 {schema_version}）")
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise gc.ContractError("allowlist entries 必须为数组")
    known = registry.known_checks
    entries: list[AllowEntry] = []
    for i, raw in enumerate(raw_entries, start=1):
        if not isinstance(raw, dict):
            raise gc.ContractError(f"allowlist 第 {i} 条必须为对象")
        check = raw.get("check")
        epath = raw.get("path")
        reason = raw.get("reason")
        added_by = raw.get("added_by")
        if not (isinstance(check, str) and check in known):
            raise gc.ContractError(
                f"allowlist 第 {i} 条 check 未知或不合法：{check!r}"
                f"（合法集：{sorted(known)}）")
        if not (isinstance(epath, str) and epath.strip()):
            raise gc.ContractError(f"allowlist 第 {i} 条 path 缺失")
        # WB14-03③：path 须为仓库内纯相对 POSIX 路径——绝对形态与 .. 穿越
        # 一律拒（allowlist 匹配口径=仓库相对精确相等，穿越形态无合法场景）
        ep_parts = PurePosixPath(epath).parts
        if os.path.isabs(epath) or ".." in ep_parts or "\\" in epath:
            raise gc.ContractError(
                f"allowlist 第 {i} 条 path 须为仓库内纯相对路径（拒绝对/"
                f" .. 穿越）：{epath!r}")
        if not (isinstance(reason, str) and reason.strip()):
            raise gc.ContractError(
                f"allowlist 第 {i} 条 reason 必填（须引用台账行/审计报告）")
        if not (isinstance(added_by, str) and added_by.strip()):
            raise gc.ContractError(f"allowlist 第 {i} 条 added_by 必填")
        expires = raw.get("expires")
        if expires is not None:
            if not isinstance(expires, str):
                raise gc.ContractError(
                    f"allowlist 第 {i} 条 expires 非法（须 null 或 YYYY-MM-DD）")
            try:
                exp_date = date.fromisoformat(expires)
            except ValueError:
                raise gc.ContractError(
                    f"allowlist 第 {i} 条 expires 非法日期：{expires!r}") from None
            if exp_date < date.today():
                raise gc.ContractError(
                    f"allowlist 第 {i} 条（{check} {epath}）expires 已过期"
                    f"（{expires}），须登记人 {added_by} 复审续期")
        if root is not None and not Path(
                root, *epath.split("/")).exists():
            raise gc.ContractError(
                f"allowlist 第 {i} 条 path 在生效根内不存在：{epath}")
        entries.append(AllowEntry(check, epath, reason, added_by, expires, i))
    return Allowlist(tuple(entries))


def json_loads(path: Path):
    """utf-8 钉死读 + JSON 解析（解码/解析失败收 ContractError）。"""
    try:
        import json
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise gc.ContractError(f"allowlist 不可读：{path}（{exc}）") from exc
    except UnicodeDecodeError as exc:
        raise gc.ContractError(f"allowlist 非 UTF-8：{path}（{exc}）") from exc
    except ValueError as exc:  # json.JSONDecodeError ⊂ ValueError
        raise gc.ContractError(f"allowlist JSON 解析失败：{path}（{exc}）") from exc


# ── 裁决（零屏蔽）与到期预警 ─────────────────────────────────────
def adjudicate(registry: Registry, results: list[CheckResult],
               allowlist: Allowlist) -> dict:
    """零屏蔽裁决：①结果集与 Registry 1:1 对账（缺检查器=配置漂移红）；
    ②allowlist 化的 fail 输出可见（allowlisted 状态保留，不计红）；
    ③存在未豁免 fail → verdict fail。返回 {report, results,
    registry_missing, registry_extra}。"""
    by_id: set[str] = set()
    for r in results:
        if not isinstance(r, CheckResult):
            raise gc.ContractError(
                f"裁决输入须为 CheckResult，得到 {type(r).__name__}: {r!r}")
        by_id.add(r.check_id)
    missing = sorted(registry.known_checks - by_id)
    extra = sorted(by_id - registry.known_checks)
    unshielded = 0
    for r in results:
        if r.status == "fail":
            entry = allowlist.match(r.check_id, _result_path(r))
            if entry is None:
                unshielded += 1
            # else：allowlisted——输出可见（results 原样返回），不计红
    dims = [
        {"name": "unshielded_fail", "current": unshielded, "baseline": 0,
         "verdict": "fail" if unshielded else "pass"},
        {"name": "registry_coverage", "current": len(missing) + len(extra),
         "baseline": 0,
         "verdict": "fail" if (missing or extra) else "pass"},
    ]
    report = gc.make_report(
        gate="sentinel", probe="sentinel.engine", dims=dims,
        verdict=gc.aggregate_verdict([d["verdict"] for d in dims]),
        baseline_ref=gc.content_hash(
            ",".join(s.check_id for s in registry.specs)),
        ts=now_ts())
    return {"report": report, "results": results,
            "registry_missing": missing, "registry_extra": extra}


def _result_path(r: CheckResult) -> str:
    """fail 证据首段的路径锚（"relpath:line …" 形态；无路径证据回退
    check_id——allowlist 按 check+path 精确匹配）。"""
    for ev in r.evidence:
        head = ev.split(":", 1)[0]
        if head and ("/" in head
                     or head.endswith((".py", ".ts", ".js", ".md"))):
            return head
    return r.check_id


def collect_expiring_warnings(allowlist: Allowlist, days: int) -> list[dict]:
    """expires 在 days 天内（含当日）的条目预警（纯预警，不改裁决）。"""
    if days < 0:
        raise gc.ContractError(f"days 须 ≥0，得到 {days}")
    today = date.today()
    horizon = today + timedelta(days=days)
    out = []
    for e in allowlist.entries:
        if e.expires is None:
            continue
        # I-079②：与载入腿（load_allowlist 的 expires 校验）同源判据——
        # Allowlist 可被直接构造，扫描腿裸 `ValueError` 会绕过契约面。
        # I-093：同族非 str 形态（123/1.5/b"…"/list）裸 `TypeError` 同样
        # 逃逸 ⇒ 按载入腿两件套同源补 isinstance 守卫，再收 ValueError。
        if not isinstance(e.expires, str):
            raise gc.ContractError(
                f"allowlist 第 {e.idx} 条 expires 非法（须 null 或 YYYY-MM-DD）")
        try:
            exp = date.fromisoformat(e.expires)
        except ValueError:
            raise gc.ContractError(
                f"allowlist 第 {e.idx} 条 expires 非法日期：{e.expires!r}"
            ) from None
        if today <= exp <= horizon:
            out.append({"index": e.idx, "check": e.check, "path": e.path,
                        "expires": e.expires,
                        "days_left": (exp - today).days,
                        "added_by": e.added_by})
    return out


def exit_code(env: dict) -> int:
    """WB14-03②：退出码契约薄消费（引擎接线单点）：pass→0（FV14-01：manual 由 adjudicate 产出面排除，调用方契约见模块 docstring）、
    fail→1、ContractError 由调用方归 2（与 gc.EXIT_* / probes
    EXIT_CODE_FOR_VERDICT 同口径）。"""
    verdict = env["report"]["verdict"]
    if verdict == "fail":
        return gc.EXIT_FAIL
    if verdict == "pass":
        return gc.EXIT_PASS
    raise gc.ContractError(f"sentinel 非法 verdict: {verdict!r}")


def run(registry: Registry, ctx: object, allowlist: Allowlist) -> dict:
    """Runner（mimosa Template Method 收编）：load 已由调用方完成 →
    逐 spec 执行 → 零屏蔽裁决。manual 检查器原样透传状态。"""
    results: list[CheckResult] = []
    for spec in registry.specs:
        try:
            r = spec.fn(ctx)
        except gc.ContractError:
            raise
        except Exception as exc:  # noqa: BLE001 检查器异常边界归一（WB14-03①）
            raise gc.ContractError(
                f"{spec.check_id}: 检查器执行异常归 error 语义："
                f"{type(exc).__name__}: {exc}") from exc
        if not isinstance(r, CheckResult):
            raise gc.ContractError(
                f"{spec.check_id}: 检查器须返回 CheckResult，得到 "
                f"{type(r).__name__}")
        if r.check_id != spec.check_id or r.ledger_row != spec.ledger_row:
            raise gc.ContractError(
                f"检查器返回身份与 Registry 不一致：{r.check_id}/"
                f"{r.ledger_row} ≠ {spec.check_id}/{spec.ledger_row}")
        if r.status == "fail" and not (r.flag_triggered and r.disposition):
            raise gc.ContractError(
                f"{spec.check_id}: fail 必附 flag_triggered+disposition"
                "（零屏蔽：亮明失效标志与处置）")
        results.append(r)
    return adjudicate(registry, results, allowlist)
