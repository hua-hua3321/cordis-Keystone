"""golden_file — 逐字节快照探针（DOC-031 域①收编 #4；cognitive-tree-csharp g1sim 模式）。

check(targets, baseline, config) -> Report
- 每目标 current = 文件字节 sha256（逐字节快照）；baseline 为
  {target: hex 摘要}；snapshot 语义（无方向性——内容不匹配即 fail，
  不存在"只准降"）：
  - 目标缺失且基线有登记 → shrink-required（快照对象被删，可收紧重录）
  - 基线无登记的现存目标 → fail（新对象未纳入快照契约）
  - 哈希不一致 → fail（快照被改动）
- config: root、gate/gate_entry/ts 等。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from engines.ratchet.probes._common import build_report, \
    gc, resolve_target

SEMANTICS = ("snapshot",)


def file_digest(path: Path) -> str:
    """PB2-03 + WB7-06：exists→read 的 TOCTOU 窗口改 try-read 判
    FileNotFoundError（由调用方 check 决定缺失语义）；目录/IO 收
    ContractError（异常家族统一——FV8-01）。"""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        raise
    except IsADirectoryError as exc:
        raise gc.ContractError(f"golden 目标是目录而非文件：{path}") from exc
    except OSError as exc:
        raise gc.ContractError(f"golden 目标不可读：{path}（{exc}）") from exc


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, dict):
        raise gc.ContractError("golden_file 基线须为 {target: sha256} 映射")
    root = Path(config.get("root", "."))
    dims = []
    seen = set()
    for t in targets:
        p = resolve_target(root, t)
        seen.add(t)
        # WB7-06：删 exists() 预判——直接 try-read 以 FileNotFoundError
        # 判缺失，封掉 exists 通过后文件被删的 TOCTOU 裸 FileNotFoundError
        try:
            cur = file_digest(p)
        except FileNotFoundError:
            dims.append({"name": t, "current": "(missing)",
                         "baseline": baseline.get(t, "(absent)"),
                         "verdict": ("shrink-required" if t in baseline
                                     else "fail")})
            continue
        if t not in baseline:
            dims.append({"name": t, "current": cur, "baseline": "(absent)",
                         "verdict": "fail"})
        else:
            dims.append({"name": t, "current": cur, "baseline": baseline[t],
                         "verdict": "pass" if cur == baseline[t] else "fail"})
    # WB6-07：基线里登记但未进 targets 的僵尸条目 → shrink-required
    # （单向膨胀封口：快照契约条目只许减，须随 targets 显式重申）
    for t in sorted(set(baseline) - seen):
        dims.append({"name": t, "current": "(not-scanned)",
                     "baseline": baseline[t], "verdict": "shrink-required"})
    return build_report(config.get("gate", "golden_file"),
                        "golden_file", dims, baseline, config)
