"""vocab_count — 词表规模探针（DOC-031 域①收编 #6；flow-ratchet vocab_counts 维）。

check(targets, baseline, config) -> Report
- config["dims"]: {维名: spec}；spec 两种形态（与 flow-ratchet 逐字同口径）：
  - {"file": 相对路径, "pattern": 正则} —— 剥 // 注释（:// 保护）后计数
  - {"file": 相对路径, "mode": "array_ids", "anchor": 锚点名} —— 锚点声明
    到收尾 "];" 之间的字符串字面量列表长度
- baseline: {维名: int}；count 语义逐维比对；目标文件缺失 = ContractError
  （flow-ratchet fail-loud 同口径）。
"""
from __future__ import annotations

import re
from pathlib import Path

from engines.ratchet.probes._common import (build_report, gc,
                                            rc, compile_pattern,
                                            match_timeout,
                                            read_text_checked,
                                            resolve_target,
                                            strip_line_comment_cs)

SEMANTICS = ("count",)


def count_pattern(path: Path, pattern: str, timeout_s: int = 10) -> int:
    """flow-ratchet count_pattern 同口径：剥 // 注释（:// 保护）后逐行 findall。
    WB7-01：整体包 match_timeout（运行时兜底，与 pattern_count 同款）。"""
    rx = compile_pattern(pattern, f"vocab pattern {pattern!r}")
    total = 0
    with match_timeout(timeout_s):
        for line in (read_text_checked(path) or "").splitlines():
            total += len(rx.findall(strip_line_comment_cs(line)))
    return total


def catalog_array_ids(path: Path, anchor: str) -> list[str]:
    """flow-ratchet catalog_array_ids 同口径：anchor 声明到收尾 '];' 之间
    的字符串字面量列表；锚点缺失/未闭合 fail-loud。"""
    text = read_text_checked(path) or ""
    start = text.find(anchor)
    if start < 0:
        raise gc.ContractError(f"分流目录锚点未找到：{anchor}（{path}）")
    end = text.find("];", start)
    if end < 0:
        raise gc.ContractError(f"分流目录未闭合（缺 '];'）：{anchor}（{path}）")
    return re.findall(r'"([^"\n]+)"', text[start:end])


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, dict):
        raise gc.ContractError("vocab_count 基线须为 {维名: int} 映射")
    root = Path(config.get("root", "."))
    timeout_s = config.get("timeout_s", 10)
    # WB7-03 同族：缺 dims 指名报错；targets 非空显式拒绝（扫描域由
    # config["dims"] 定义——优于静默忽略）
    if "dims" not in config:
        raise gc.ContractError("vocab_count 探针 config 缺必填键 'dims'")
    if targets:
        raise gc.ContractError("vocab_count 探针不接受 targets（扫描域由 "
                               f"config['dims'] 定义），得到 {targets!r}")
    dims = []
    for key, spec in config["dims"].items():
        # WB8-05：spec 须为 dict——str 走 `req not in spec` 子串语义
        # 误判通过后在 spec.get 裸 AttributeError
        if not isinstance(spec, dict):
            raise gc.ContractError(
                f"vocab_count 维 {key!r} spec 须为 dict，"
                f"得到 {type(spec).__name__}")
        # WB6-04：spec 缺键收 ContractError 并指名（不裸 KeyError）
        for req in ("file",):
            if req not in spec:
                raise gc.ContractError(f"vocab_count 维 {key!r} spec 缺 {req!r}")
        if spec.get("mode") == "array_ids":
            if "anchor" not in spec:
                raise gc.ContractError(f"vocab_count 维 {key!r} spec 缺 'anchor'"
                                 "（array_ids 形态必填）")
        elif "pattern" not in spec:
            raise gc.ContractError(f"vocab_count 维 {key!r} spec 缺 'pattern'")
        p = resolve_target(root, spec["file"], what=f"vocab 维 {key!r} 目标")
        if key not in baseline:
            # PB2-03：基线缺 key 收 ContractError（不裸 KeyError）
            raise gc.ContractError(f"vocab_count 基线缺维 key：{key!r}")
        # 增补 B6⑥（TOCTOU 消除）：exists() 预判改 try-read 判 None
        if read_text_checked(p, missing_ok=True) is None:
            raise gc.ContractError(f"词表棘轮目标文件缺失：{spec['file']}")
        if spec.get("mode") == "array_ids":
            value = len(catalog_array_ids(p, spec["anchor"]))
        else:
            value = count_pattern(p, spec["pattern"], timeout_s=timeout_s)
        dims.append(rc.compare_dim(key, "count", value, baseline[key]))
    return build_report(config.get("gate", "vocab_count"),
                        "vocab_count", dims, baseline, config)
