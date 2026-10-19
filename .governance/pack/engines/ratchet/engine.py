"""ratchet/engine — 域①引擎接线层（DOC-031 §2.1：probe 注册表 + 装配）。

职责边界：
- 注册表：probe 名 → 模块（探针层唯一装配点）；
- check 装配：gates 条目 {gate, probe, targets, baseline, **options} →
  probe.check(...) Report（探针禁自定义退出行为，退出码归本层）；
- **--record 写盘路径（FV6-01 真实消费点）**：probe 模块的 WRITABLE
  声明在此消费——WRITABLE=False（dead_code，人工 curated）的探针，
  --record 在接线层即拒（ContractError → exit 2），不依赖基线文件
  curated 标记这第二道防线（两道独立，标记者从声明面兜底）。

依赖纪律：本层只依赖 engines/lib + engines/ratchet/probes（单向下）。

§2.2 基线写入权逐探针声明表（U-06 收口，WRITABLE 值=各探针模块声明）：
| probe        | WRITABLE | 写入权                       |
|--------------|----------|------------------------------|
| pattern_count| True     | 引擎 --record（只准降）       |
| line_count   | True     | 引擎 --record（逐维只准降）   |
| vocab_count  | True     | 引擎 --record（逐维只准降）   |
| golden_file  | True     | 引擎 --record（快照更新语义） |
| dep_exports  | True     | 引擎 --record（逐维只准降）   |
| dead_code    | False    | 人工 curated（每条写理由）    |
| structural_set | False  | 人工 curated（结构异常禁 --record 吸收；allowlist 改 manifest 留痕） |
| failure_count | True    | 引擎 --record（失败数只准降；shrink=显式清债须 allow_shrink 留痕） |
"""
from __future__ import annotations

import sys
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.lib import ratchet_core as rc
    from engines.ratchet.probes import (dead_code, dep_exports,  # noqa: F401
                                        failure_count, golden_file,
                                        line_count, pattern_count,
                                        structural_set, vocab_count)
    from engines.ratchet.probes._common import EXIT_CODE_FOR_VERDICT
except ImportError:  # discover 平铺模式
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.lib import ratchet_core as rc
    from engines.ratchet.probes import (dead_code, dep_exports,  # noqa: F401
                                        failure_count, golden_file,
                                        line_count, pattern_count,
                                        structural_set, vocab_count)
    from engines.ratchet.probes._common import EXIT_CODE_FOR_VERDICT

PROBE_REGISTRY = {
    "pattern_count": pattern_count,
    "line_count": line_count,
    "vocab_count": vocab_count,
    "golden_file": golden_file,
    "dep_exports": dep_exports,
    "dead_code": dead_code,
    "structural_set": structural_set,
    "failure_count": failure_count,
}

# 0044①：探针报告里的占位 current 串（非真实观测值）——--record 映射
# 回写时必须跳过（缺失/未扫维应删条目而非把占位串写进基线，否则真实
# sha256 快照被永久覆盖 = 数据丢失）
PLACEHOLDER_CURRENTS = ("(missing)", "(not-scanned)")


def probe_writable(probe: str) -> bool:
    """probe 的基线写入权声明（缺省 True；WRITABLE=False=人工 curated）。
    未知 probe → ContractError（注册表外无写入权可言）。"""
    mod = PROBE_REGISTRY.get(probe)
    if mod is None:
        raise gc.ContractError(
            f"未知 probe: {probe!r}（注册表={sorted(PROBE_REGISTRY)}）")
    return bool(getattr(mod, "WRITABLE", True))


def run_gate(entry: dict, root: Path | None = None,
             warnings: list | None = None) -> dict:
    """单 gate 条目装配：entry={gate, probe, targets, baseline,
    **options} → probe.check Report dict（schema 校验随 make_report）。

    warnings（TK-central-governance-0040②）：接线 validate_report 的版本
    偏移探测面（0039① 建成）——传入列表则收集契约 warnings（如
    contract_version 偏移），调用方负责呈现；生产链路（main）已接线。"""
    if not isinstance(entry, dict):
        raise gc.ContractError(f"gate 条目须为 dict：{entry!r}")
    probe = entry.get("probe")
    if not isinstance(probe, str) or probe not in PROBE_REGISTRY:
        raise gc.ContractError(
            f"gate 条目 probe 未知或缺失：{probe!r}"
            f"（注册表={sorted(PROBE_REGISTRY)}）")
    config = {k: v for k, v in entry.items()
              if k not in ("gate", "probe", "targets", "baseline")}
    config.setdefault("gate", entry.get("gate") or probe)
    report = PROBE_REGISTRY[probe].check(
        entry.get("targets") or [], entry.get("baseline"), config)
    gc.validate_report(report, warnings=warnings)
    return report


def record_probe(probe: str, baseline_path: Path, old_doc: dict,
                 new_baseline, semantics: str,
                 expected_recorded_at: str | None,
                 drop_dims: list[str] | None = None) -> dict:
    """--record 写盘唯一入口（FV6-01）：先消费 probe.WRITABLE 声明
    （False 即拒，接线层第一道），再进 ratchet_core.record_baseline
    （curated 标记第二道 + 只准降 + 原子锁）。drop_dims（0044①）：
    占位维（缺失/未扫）逐条从基线删除，而非写占位串。"""
    if not probe_writable(probe):
        raise gc.ContractError(
            f"probe {probe!r} 声明 WRITABLE=False（人工 curated）——"
            "引擎接线层禁 --record，基线人工修订后提交（FV6-01）")
    return rc.record_baseline(baseline_path, old_doc, probe,
                              new_baseline, semantics,
                              expected_recorded_at, drop_dims=drop_dims)


def main(argv: list[str] | None = None) -> int:
    """CLI：`engine check --manifest gates.json [--record]`。
    manifest 形态：{"gates": [ {gate, probe, targets, baseline, ...} ]}；
    baseline 字段为基线文件路径时自动装载对应 probe 条目。退出码按
    gate_contract.EXIT_CODE_FOR_VERDICT；ContractError 归 2。"""
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="ratchet.engine",
                                 description="统一棘轮引擎接线（域①）")
    ap.add_argument("command", choices=["check"])
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--record", action="store_true",
                    help="把实降（shrink-required）写回基线；WRITABLE=False"
                         " 的探针在接线层即拒")
    args = ap.parse_args(argv)
    try:
        try:
            # 双审 R1【P1】：manifest 读入失败（路径不存在/坏 JSON）归
            # 契约异常 exit 2（与文件尾 except ContractError 同口径）——
            # 裸 FileNotFoundError/JSONDecodeError exit 1 违反要件①
            # 「一切异常归 2」，错路径是最常见 CLI 误用
            manifest = json.loads(
                Path(args.manifest).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise gc.ContractError(
                f"manifest 不可读或非法 JSON：{args.manifest}"
                f"（{exc}）") from exc
        gates = manifest.get("gates") if isinstance(manifest, dict) else None
        if not isinstance(gates, list):
            raise gc.ContractError(
                f"manifest 须含 gates 数组：{args.manifest}")
        worst = gc.EXIT_PASS
        for entry in gates:
            if not isinstance(entry, dict):
                raise gc.ContractError(f"gate 条目须为 dict：{entry!r}")
            base_path = entry.get("baseline")
            if isinstance(base_path, (str, Path)):
                old_doc = rc.load_baseline(Path(base_path))
                # 0044②：manifest 条目缺 probe 键不得裸 KeyError（exit 1
                # 违反要件①「一切异常归 2」）——取值前校验缺失即契约异常
                pname = entry.get("probe")
                if not isinstance(pname, str) or not pname:
                    raise gc.ContractError(
                        f"gate 条目缺 'probe' 键或非 str：{entry!r}")
                probes = old_doc.get("probes")
                if not isinstance(probes, dict) or pname not in probes:
                    raise gc.ContractError(
                        f"基线缺 probe 条目 {pname!r}：{base_path}")
                entry = {**entry, "baseline": probes[pname]["baseline"]}
                entry.setdefault("baseline_ref_path", str(base_path))
            gate_warnings: list[str] = []
            report = run_gate(entry, warnings=gate_warnings)
            if args.record and report["verdict"] == "shrink-required" \
                    and isinstance(base_path, (str, Path)):
                pname = entry["probe"]
                old_doc = rc.load_baseline(Path(base_path))
                old_base = old_doc["probes"][pname]["baseline"]
                drop_dims: list[str] | None = None
                if isinstance(old_base, dict):
                    # 映射形态：逐维写当前值（只准降由内核逐维裁决）；
                    # 0044①：占位 current（缺失/未扫）不入写回映射，改为
                    # 逐条删基线条目——缺失应删条目而非记占位（防真实
                    # sha256 快照被 "(missing)" 永久覆盖）
                    # 双审 R2 P2-4：dims 条目缺 name 键不再裸 KeyError——
                    # 跳过该维并记 warning（接线层与内核 get 口径对称）
                    drop_dims = []
                    new_baseline = {}
                    for d in report["dims"]:
                        name = d.get("name")
                        if not isinstance(name, str) or not name:
                            gate_warnings.append(
                                f"--record: probe {pname!r} 维条目缺 "
                                f"'name' 键，已跳过：{d!r}")
                            continue
                        if d.get("current") in PLACEHOLDER_CURRENTS:
                            drop_dims.append(name)
                        else:
                            new_baseline[name] = d["current"]
                    semantics = "count"  # 映射路径形参仅过 SEMANTICS 校验，
                    # 逐维语义由内核 _dim_semantics 推断
                elif isinstance(old_base, bool) or \
                        not isinstance(old_base, (int, list, tuple)):
                    # WB14-04：标量/list 之外形态（str 快照单值等）不设
                    # --record 语义——显式指明限制，不硬塞 count
                    raise gc.ContractError(
                        f"probe {pname!r} 基线形态 {type(old_base).__name__} "
                        "不支持 --record（仅 count 标量/set 列表/映射形态）")
                else:
                    # 标量/list 形态：单维当前值整体写回，语义按基线形态
                    # 推断（int→count、list/tuple→set，同 ratchet_core
                    # _dim_semantics 口径单源）
                    semantics = rc._dim_semantics(old_base)
                    new_baseline = report["dims"][0]["current"]
                record_probe(pname, Path(base_path), old_doc,
                             new_baseline, semantics,
                             gc.baseline_lock_value(old_doc),
                             drop_dims=drop_dims)
            gc.print_report_line(report)
            # 0040②：契约 warnings 呈现到输出侧（stderr，不占报告 JSON 行、
            # 不改退出码——版本偏移是提示非失败，探测器不可再无人消费）
            for w in gate_warnings:
                print(f"ratchet.engine warning：{w}", file=sys.stderr)
            code = EXIT_CODE_FOR_VERDICT[report["verdict"]]
            worst = max(worst, code)
        return worst
    except (gc.ContractError, gc.LockConflict) as exc:
        # TK-sharpautocode-0017 C3：LockConflict（RuntimeError 子类）此前无
        # 捕获面 ⇒ 裸 traceback exit 1，违反要件①「一切异常归 2」，且与
        # ratchet_core 声明「冲突抛 LockConflict → exit 2」不符。此处与
        # ContractError 同归 2。
        print(f"ratchet.engine exit 2：{exc}", file=sys.stderr)
        return gc.EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    sys.exit(main())
