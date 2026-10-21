"""ratchet_core — 统一棘轮内核（DOC-031 §2.1 lib/）。

职责（§7 第 1 步）：
- 基线装载：缺失/损坏/schema 不合/未知 probe → error 语义（全部收进
  BaselineError/ContractError 体系，调用方归 exit 2、verdict=error——
  禁静默跳过，禁 `-f` 静默分支，A2-07）。
- 比对：count / set 双语义（U-05：双语义由探针声明，本内核统一裁决）。
  count 语义 `type(x) is int`（拒 bool，B2-03）；set 语义拒非 list/tuple。
- --record：只准降不准升；上调拒绝（RefuseRaise）；curated 基线禁引擎
  写盘（B2-07）；原子写 tmp+fsync+rename + flock 全程 CAS 乐观锁
  （gate_contract.atomic_write_json），冲突归 exit 2。

依赖纪律：只依赖 engines/lib（gate_contract），禁向上依赖域模块。
"""
from __future__ import annotations

import json
from pathlib import Path

try:  # 包模式（engines.lib.ratchet_core）
    # 本模块自用：ContractError / atomic_write_json / new_lock_stamp。
    # 其余为对 gate_contract 的 re-export——下游经 `rc.aggregate_verdict`
    # 等访问（见 probes/_common）；__all__ 标记 re-export（F401）。
    from .gate_contract import (
        ContractError,
        LockConflict,
        aggregate_verdict,
        atomic_write_json,
        make_report,
        new_lock_stamp,
        render_report_line,
    )
except ImportError:  # discover 平铺模式
    from gate_contract import (
        ContractError,
        LockConflict,
        aggregate_verdict,
        atomic_write_json,
        make_report,
        new_lock_stamp,
        render_report_line,
    )

__all__ = [
    "ContractError",
    "LockConflict",
    "aggregate_verdict",
    "atomic_write_json",
    "make_report",
    "new_lock_stamp",
    "render_report_line",
]

SEMANTICS_COUNT = "count"
SEMANTICS_SET = "set"
SEMANTICS = frozenset({SEMANTICS_COUNT, SEMANTICS_SET})


class BaselineError(ContractError):
    """基线缺失/损坏/schema 不合——error 语义（exit 2 + verdict=error）。"""


# ── 基线装载 ─────────────────────────────────────────────────────
def load_baseline(path: Path) -> dict:
    """装载统一基线（templates/ratchet-baseline.json.tpl schema）。

    缺失 / JSON 损坏 / 非 UTF-8 文本 / 顶层不合 schema（缺 probes 或
    probes 条目缺 baseline）/ 目录形态与其它不可读（OSError 族，含
    `IsADirectoryError`/`PermissionError`——I-097）→ BaselineError。
    一律由调用方归 exit 2，verdict=error——error 不是 fail，更不是 skip。
    """
    p = Path(path)
    try:
        # 增补 B6②：编码钉死 utf-8——locale 依赖会把合法基线误判损坏；
        # 解码失败归 BaselineError（error 语义，与 JSON 损坏同族）
        # F5 族修正（审核单FV16 系）：弃 exists() 预检门（TOCTOU + 沙箱/
        # 虚拟化环境下 exists 探测可能假阴性），直接 open 以
        # FileNotFoundError 归一缺失语义
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BaselineError(f"基线缺失：{p}（error 语义，exit 2）") from None
    except json.JSONDecodeError as exc:
        raise BaselineError(f"基线 JSON 损坏：{p}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise BaselineError(f"基线非 UTF-8 文本：{p}: {exc}") from exc
    except OSError as exc:
        # I-097：OSError 全族收口（目录基线 IsADirectoryError / 不可读
        # PermissionError 等）——只置 FileNotFoundError 之后（子类优先），
        # 不在 engine.main 加宽 except（error 语义归 load_baseline 单点）
        raise BaselineError(
            f"基线不可读：{p}（{type(exc).__name__}: {exc}，error 语义，"
            f"exit 2）") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("probes"), dict):
        raise BaselineError(f"基线 schema 不合（缺 probes 对象）：{p}")
    for probe, entry in doc["probes"].items():
        if not isinstance(entry, dict):
            raise BaselineError(
                f"基线 schema 不合（probes.{probe} 须为 dict，得到 "
                f"{type(entry).__name__}）：{p}")  # FV5-01：文案区分两形态
        if "baseline" not in entry:
            raise BaselineError(
                f"基线 schema 不合（probes.{probe} 缺 baseline）：{p}")
    return doc


# ── 比对（count / set 双语义）───────────────────────────────────
def compare_dim(name: str, semantics: str, current, baseline) -> dict:
    """单维比对 → dim 报告元素（闭合四键 {name,current,baseline,verdict}）
    + verdict 裁决。

    count 语义（`type(x) is int`，拒 bool——B2-03）：
      current > baseline = fail（新违例）；current < baseline =
      shrink-required（棘轮可收紧未收紧，合法下降非实红）。
    set 语义（拒非 list/tuple——str 是可迭代但属类型误用，A2-07）：
      current 含 baseline 外新元素 = fail；baseline 含已消失元素 =
      shrink-required；双向一致 = pass。

    类型不合/语义非法抛 ContractError（引擎归 exit 2），不裸抛。
    """
    if not isinstance(semantics, str) or semantics not in SEMANTICS:
        # WB3-03：非字符串语义（如 list）先 isinstance 再判集合成员
        raise ContractError(f"非法比对语义: {semantics!r}（{sorted(SEMANTICS)}）")
    if semantics == SEMANTICS_COUNT:
        if type(current) is not int or type(baseline) is not int:
            raise ContractError(
                f"count 语义要求 int（拒 bool/str/float）：dim={name} "
                f"current={current!r} baseline={baseline!r}")
        if current > baseline:
            verdict = "fail"
        elif current < baseline:
            verdict = "shrink-required"
        else:
            verdict = "pass"
    else:  # set
        for label, val in (("current", current), ("baseline", baseline)):
            if not isinstance(val, (list, tuple)):
                raise ContractError(
                    f"set 语义要求 list/tuple（拒 {type(val).__name__}）："
                    f"dim={name} {label}={val!r}")
        try:
            cur, base = set(current), set(baseline)
        except TypeError as exc:
            # WB2-01：不可哈希元素（如 [dict]）裸 TypeError 收进契约异常
            raise ContractError(
                f"set 语义元素须可哈希：dim={name} current={current!r} "
                f"baseline={baseline!r}（{exc}）") from exc
        new = cur - base
        gone = base - cur
        if new:
            verdict = "fail"
        elif gone:
            verdict = "shrink-required"
        else:
            verdict = "pass"
    return {"name": name, "current": current, "baseline": baseline,
            "verdict": verdict}


# aggregate_verdict 不在此定义——唯一实现在 gate_contract（WB2-02：聚合
# 口径与报告顶层一致性校验同源）；模块顶部 import 供既有调用方兼容使用。


# ── --record：只准降 + 原子写 + flock CAS 乐观锁 ─────────────────
class RefuseRaise(ContractError):
    """--record 上调被拒：棘轮只准降（§2.2 豁免①）。结构性异常应改
    allowlist 留痕，禁 --record 吸收。"""


def check_record_allowed(old_baseline, new_baseline, semantics: str,
                         dim_name: str = "(default)") -> None:
    """校验新基线相对旧基线只降不升；上调抛 RefuseRaise（调用方 exit 2）。
    判定口径与 compare_dim 一致（count 比数值；set 比集合包含）；
    形态不合复用 compare_dim 的类型校验（收进 ContractError 体系，A2-07）。"""
    if not isinstance(semantics, str) or semantics not in SEMANTICS:
        # WB3-03：非字符串语义（如 list）先 isinstance 再判集合成员，
        # 防 `in frozenset` 裸 TypeError（compare_dim / check_record_allowed
        # 两处同口径）
        raise ContractError(f"非法比对语义: {semantics!r}（{sorted(SEMANTICS)}）")
    if semantics == SEMANTICS_COUNT:
        if type(new_baseline) is not int or type(old_baseline) is not int:
            raise ContractError(
                f"count 语义要求 int：dim={dim_name} "
                f"old={old_baseline!r} new={new_baseline!r}")
        if new_baseline > old_baseline:
            raise RefuseRaise(
                f"--record 上调被拒（只准降）：dim={dim_name} "
                f"{old_baseline} → {new_baseline}")
    else:
        # 复用 compare_dim 做类型校验（非法形态抛 ContractError）
        compare_dim(dim_name, semantics, new_baseline, old_baseline)
        new_set, old_set = set(new_baseline), set(old_baseline)
        if not new_set <= old_set:
            # WB3-04：混合类型元素 sorted 裸 TypeError → key=str 兜底排序
            raise RefuseRaise(
                f"--record 上调被拒（只准降）：dim={dim_name} 新增 "
                f"{sorted((str(x) for x in new_set - old_set))}")


def _dim_semantics(value) -> str:
    """按维值形态推断单维语义（映射形态基线逐维判定用）：int→count，
    list/tuple→set；其余 ContractError。"""
    if type(value) is int:
        return SEMANTICS_COUNT
    if isinstance(value, (list, tuple)):
        return SEMANTICS_SET
    raise ContractError(
        f"映射形态基线维值须 int 或 list/tuple，得到 "
        f"{type(value).__name__}: {value!r}")


# 0044①：探针占位 current 串——非真实观测值，禁止 --record 写进基线
# （真实快照 sha256 被占位串覆盖 = 数据丢失；此为内核侧兜底防线）
PLACEHOLDER_BASELINE_VALUES = ("(missing)", "(not-scanned)", "(absent)")


def record_baseline(path: Path, old_doc: dict, probe: str,
                    new_baseline, semantics: str,
                    expected_recorded_at: str | None,
                    drop_dims: list[str] | None = None) -> dict:
    """--record 写盘：更新 probes.<probe>.baseline（只准降）+ 刷新
    recorded_at（new_lock_stamp：微秒+uuid4 全局唯一），flock CAS 原子写
    （冲突抛 LockConflict → exit 2）。

    - 未知 probe → ContractError（A2-07，不再 KeyError 裸抛）。
    - curated 基线禁引擎写盘（B2-07）：entry['curated'] 为真即抛
      ContractError——人工基线（如 dead_code 每条写理由）只许人工改。
    - WB3-01（映射形态）：旧基线为「维名→值」dict 时（line_count /
      vocab_count / golden_file / dep_exports 等映射探针，与
      templates/ratchet-baseline.json.tpl 一致），new_baseline 须同为
      dict；**逐维**只准降（维值 int 按 count、list/tuple 按 set），
      不许新增维（新维=上调，RefuseRaise）；未提及的维原样合并写回——
      映射探针经 lib 可正常 --record，不再恒 exit 2。
    - old_doc 须为 load_baseline() 返回值；expected_recorded_at 取**装载时**
      锁值——flock 锁内 CAS 保证装载后被他人写过即冲突，要求重跑。
    - TK-sharpautocode-0017：expected_recorded_at 为 None（基线无锁值）时
      前置拦为 ContractError（文案直指缺锁值），不再落到 atomic_write_json
      的通用 CAS 文案；锁值取值见 gate_contract.baseline_lock_value（顶层
      优先、_meta 回退）。
    """
    probes = old_doc.get("probes") if isinstance(old_doc, dict) else None
    if not isinstance(probes, dict) or probe not in probes:
        raise ContractError(
            f"--record 未知 probe: {probe!r}（基线 probes={sorted(probes) if isinstance(probes, dict) else type(probes).__name__}）")  # noqa: E501 —— f-string 不可安全拆分
    if not isinstance(probes[probe], dict):
        # WB4-06：probe 条目形态防呆（非 dict 条目不再隐式续走 .get 崩溃）
        raise ContractError(
            f"probe {probe!r} 条目须为 dict，得到 "
            f"{type(probes[probe]).__name__}")
    if probes[probe].get("curated"):
        raise ContractError(
            f"probe {probe!r} 基线为人工 curated（probes.{probe}.curated=true），"
            "禁引擎 --record 写盘——人工修订后提交（B2-07）")
    old_baseline = probes[probe]["baseline"]
    if isinstance(old_baseline, dict):
        # WB3-01 映射形态：逐维只准降 + 合并写回
        if not isinstance(semantics, str) or semantics not in SEMANTICS:
            # WB4-06：映射路径 semantics 形参仍过 SEMANTICS 校验（引擎声明
            # 的探针语义与映射逐维推断是两层，形参非法即拒）
            raise ContractError(
                f"非法比对语义: {semantics!r}（{sorted(SEMANTICS)}）")
        if not isinstance(new_baseline, dict):
            raise ContractError(
                f"probe {probe!r} 基线为映射形态（维名→值），--record "
                f"须传同形 dict，得到 {type(new_baseline).__name__}")
        merged = dict(old_baseline)
        # 0044①：drop_dims——占位维（缺失/未扫）从基线删除条目（收缩），
        # 而非写占位串；仅删旧基线在册且未被 new_baseline 重申的维
        for dim in (drop_dims or []):
            if dim in old_baseline and dim not in new_baseline:
                del merged[dim]
        for dim, val in new_baseline.items():
            if dim not in old_baseline:
                raise RefuseRaise(
                    f"--record 新增维被拒（只准降）：probe={probe} "
                    f"新维 {dim!r}")
            old_dim = old_baseline[dim]
            if isinstance(old_dim, str):
                # 快照维（golden_file 内容哈希等）：str 无方向性，--record
                # 即快照更新语义，允许改写（探针侧判定另行把守）；
                # WB4-05：新值也须非空 str——dict 覆写禁静默改坏基线形态；
                # 0044①：占位串禁入基线——快照维新值为占位串（缺失/未扫
                # 等）即拒，防真实 sha256 快照被永久覆盖（数据丢失）
                if not isinstance(val, str) or not val:
                    raise ContractError(
                        f"快照维 {probe}.{dim} 旧值为 str，新值须非空 str，"
                        f"得到 {type(val).__name__}: {val!r}")
                if val in PLACEHOLDER_BASELINE_VALUES:
                    raise ContractError(
                        f"快照维 {probe}.{dim} 新值为占位串 {val!r}——"
                        "禁 --record 写占位（真实快照不许覆盖，缺失应删条目）")
                merged[dim] = val
                continue
            check_record_allowed(old_dim, val, _dim_semantics(old_dim),
                                 dim_name=f"{probe}.{dim}")
            merged[dim] = val
        new_doc = json.loads(json.dumps(old_doc, ensure_ascii=False))
        new_doc["probes"][probe]["baseline"] = merged
    else:
        check_record_allowed(old_baseline, new_baseline, semantics,
                             dim_name=probe)
        new_doc = json.loads(json.dumps(old_doc, ensure_ascii=False))
        new_doc["probes"][probe]["baseline"] = new_baseline
    if expected_recorded_at is None:
        # TK-sharpautocode-0017 C4：无锁值基线的 --record 明确拒绝。旧路径
        # 落到 atomic_write_json 的通用 CAS 文案（「未提供 expected_recorded_at
        # 且目标已存在」），未指向根因。此处前置拦（在 WRITABLE/curated/只准降
        # 三道防线之后、写盘之前），文案直指「基线缺锁值」——仍归 exit 2。
        raise ContractError(
            f"基线 {path} 缺 recorded_at 锁值（顶层与 _meta.recorded_at 均无）"
            "——--record 需 CAS 锁值：请人工补 recorded_at，或迁移到 "
            "templates/ratchet-baseline.json.tpl 形态")
    new_doc["recorded_at"] = new_lock_stamp()
    atomic_write_json(path, new_doc, expected_recorded_at=expected_recorded_at)
    return new_doc
