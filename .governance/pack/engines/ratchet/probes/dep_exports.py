"""dep_exports — 导出/依赖违例集探针（DOC-031 域①收编 #5；envoytask wiring-knip）。

check(targets, baseline, config) -> Report
- 解析 knip --reporter json 输出为排序违例集（`name@file`，与
  wiring-knip-ratchet.py 逐字同口径：file 取 `:` 前段、无 exports 的
  文件记 `?@file`、兼容旧 dict 结构）；knip 本体的调由引擎层接线——
  本探针收编的是**解析+棘轮比对**两层（对拍证据见
  docs/plans/DOC-031-parity/）。
- baseline：排序违例行集（list[str]，如 scripts/wiring-knip-baseline.txt
  的行集）；set 语义：新违例 fail，已清违例 shrink-required。
- config: knip_json（knip stdout 文本，必填）、gate/gate_entry/ts 等。
"""
from __future__ import annotations

import json

from engines.ratchet.probes._common import build_report, gc, rc

SEMANTICS = ("set",)


def parse_knip_json(raw: str) -> list[str]:
    """knip JSON → 排序违例集（wiring-knip-ratchet.run_knip 解析段同口径）。
    PB2-03：畸形 JSON/结构收 ContractError（error 语义）；
    PB2-07：name 键 null → '?'（旧实现的 'None@…' 垃圾行有意收紧）。
    FV8-01 家族终结：探针层禁裸 ValueError，一切契约违反归 ContractError。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise gc.ContractError(f"knip 输出非 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise gc.ContractError(f"knip 输出顶层须为对象，得到 {type(data).__name__}")
    violations: set = set()
    issues = data.get("issues") or []
    if isinstance(issues, dict):  # 兼容旧结构
        flat = [x for lst in issues.values() for x in lst]
    elif isinstance(issues, list):
        flat = issues
    else:
        raise gc.ContractError(f"knip issues 须为 list/dict，得到 {type(issues).__name__}")
    for item in flat:
        if not isinstance(item, dict):
            continue
        f = str(item.get("file") or "?").split(":")[0]
        exports = item.get("exports") or []
        if exports:
            for ex in exports:
                if not isinstance(ex, dict):
                    violations.add(f"?@{f}")
                    continue
                violations.add(f"{ex.get('name') or '?'}@{f}")  # PB2-07
        else:
            violations.add(f"?@{f}")
    return sorted(violations)


def check(targets: list[str], baseline, config: dict) -> dict:
    # WB6-06：baseline 非 list/tuple/None（如 dict）→ sorted 产 key 集合
    # 静默 pass——显式拒
    if baseline is not None and not isinstance(baseline, (list, tuple)):
        raise gc.ContractError(f"dep_exports 基线须为 list/tuple/None，得到 "
                               f"{type(baseline).__name__}")
    # WB7-03：缺 knip_json 指名报错（不裸 KeyError）；targets 非空显式
    # 拒绝（扫描域由 knip_json 定义——PB2-08 同族，优于静默忽略）
    if "knip_json" not in config:
        raise gc.ContractError("dep_exports 探针 config 缺必填键 'knip_json'")
    if targets:
        raise gc.ContractError("dep_exports 探针不接受 targets（扫描域由 "
                               f"knip_json 定义），得到 {targets!r}")
    current = parse_knip_json(config["knip_json"])
    dims = [rc.compare_dim("dep_exports", "set",
                           current, sorted(baseline or []))]
    return build_report(config.get("gate", "dep_exports"),
                        "dep_exports", dims, sorted(baseline or []),
                        config)
