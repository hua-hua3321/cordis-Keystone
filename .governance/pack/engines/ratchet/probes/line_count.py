"""line_count — 行数探针（DOC-031 域①收编 #2；flow-ratchet line_counts 维）。

check(targets, baseline, config) -> Report
- 每目标行数 = read_text(utf-8).splitlines() 长度（与 flow-ratchet 口径
  逐字一致：当前全库 LF-only）。
- baseline 为 {target: int}（逐目标 dim；flow-ratchet 对拍形态）；
  count 语义：cur > base = fail，cur < base = shrink-required。
- config: root、gate/gate_entry/ts 等；目标缺失 = ContractError
  （对齐 flow-ratchet fail-loud："文件被移动/删除须显式改基线"）。
"""
from __future__ import annotations

from pathlib import Path

from engines.ratchet.probes._common import (build_report, gc,
                                            rc, read_text_checked,
                                            resolve_target)

SEMANTICS = ("count",)


def count_lines(path: Path) -> int:
    """（兼容保留）check 主路径已改 try-read 判 None（增补 B6⑥），
    本函数仅供旧调用方/测试直用。"""
    return len((read_text_checked(path) or "").splitlines())


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, dict):
        # WB8-01：三处裸 ValueError 家族终结——一切契约违反归 ContractError
        raise gc.ContractError("line_count 基线须为 {target: 行数} 映射")
    root = Path(config.get("root", "."))
    dims = []
    for t in targets:
        p = resolve_target(root, t)
        if t not in baseline:
            # PB2-03：基线缺 key 收 ContractError（不裸 KeyError）
            raise gc.ContractError(f"line_count 基线缺目标 key：{t!r}")
        # 增补 B6⑥（TOCTOU 消除）：exists() 预判改 try-read 判 None——
        # 「读时消失」由 read_text_checked 单点裁决，竞态窗口关闭
        text = read_text_checked(p, missing_ok=True)
        if text is None:
            raise gc.ContractError(f"行数棘轮目标文件缺失：{t}"
                                   "（文件被移动/删除须显式改基线）")
        dims.append(rc.compare_dim(t, "count", len(text.splitlines()),
                                   baseline[t]))
    return build_report(config.get("gate", "line_count"),
                        "line_count", dims, baseline, config)
