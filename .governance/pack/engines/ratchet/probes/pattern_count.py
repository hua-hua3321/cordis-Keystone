"""pattern_count — 模式计数探针（DOC-031 域①收编 #1，§7 第 2 步最先）。

支持 count / set 双语义（U-05；对拍实例：
- envoytask check-test-mock-discipline.py [set 语义]
- SharpAutoCode check_flow_ratchet.py cross_layer_refs [count/pattern 语义]
- SharpAutoCode check_ratchet.py [文档维度——比较层对拍，扫描逻辑随域④迁入]）

check(targets, baseline, config) -> Report
- semantics=count（默认）：每 target 匹配计数；baseline 为 int（总量单一
  dim）或 {target: int}（逐 target dim）。
- semantics=set：每 target 命中行文本集（去空白排序）；baseline 为
  {target: [行文本]}。对拍口径 = mock-discipline：新增行 fail，已清行为
  shrink-required（不阻断，重录收紧）。
- config: pattern（必填正则）、comment_style: none|cs|ts、root（targets
  相对根，缺省 CWD）、gate/gate_entry/ts 等（见 _common.build_report）。

探针禁自定义退出行为——退出码由引擎层按 _common.EXIT_CODE_FOR_VERDICT 映射。
"""
from __future__ import annotations

from pathlib import Path

from engines.ratchet.probes._common import (build_report, gc,
                                            rc, compile_pattern,
                                            match_timeout,
                                            read_text_checked,
                                            resolve_target, strip_line)

SEMANTICS = ("count", "set")  # 本探针声明支持的双语义（U-05）


def _iter_lines(path: Path, comment_style: str):
    text = read_text_checked(path, missing_ok=False)
    for line in (text or "").splitlines():
        yield strip_line(line, comment_style)


def count_in_file(path: Path, rx, comment_style: str) -> int:
    with match_timeout():
        return sum(len(rx.findall(l)) for l in _iter_lines(path, comment_style))


def lines_in_file(path: Path, rx, comment_style: str) -> list[str]:
    """set 语义口径（与 mock-discipline.scan 逐字一致）：注释剥离只用于
    **匹配判定**，登记的是原始行 strip() 后的全文——勿改为登记剥离后行。"""
    out = set()
    with match_timeout():
        text = read_text_checked(path, missing_ok=False) or ""
        for raw in text.splitlines():
            if rx.search(strip_line(raw, comment_style)):
                out.add(raw.strip())
    return sorted(out)


def check(targets: list[str], baseline, config: dict) -> dict:
    semantics = config.get("semantics", "count")
    if semantics not in SEMANTICS:
        raise gc.ContractError(f"pattern_count 不支持语义 {semantics!r}（{SEMANTICS}）")
    rx = compile_pattern(config.get("pattern"), "config.pattern")
    style = config.get("comment_style", "none")
    root = Path(config.get("root", "."))
    # WB6-05：缺失目标策略——默认 fail-loud（收紧：搬文件不得白送清债）；
    # 旧行为（静默清债，锚点 mock-discipline）经 missing_targets="skip"
    # 显式声明保留（DECISIONS.md 裁定8 订正）。
    missing_policy = config.get("missing_targets", "fail")
    if missing_policy not in ("fail", "skip"):
        raise gc.ContractError(f"missing_targets 须为 fail|skip，得到 {missing_policy!r}")
    dims = []
    if semantics == "set":
        # WB7-04 同族：set 分支 baseline 须为映射（str 会被 .get 打穿）
        if baseline is not None and not isinstance(baseline, dict):
            raise gc.ContractError(
                "pattern_count set 语义基线须为 {target: [行文本]} 映射，"
                f"得到 {type(baseline).__name__}")
        base_map = baseline or {}
        for t in targets:
            tp = resolve_target(root, t)
            # 增补 B6⑥（TOCTOU 消除）：缺失裁决改 try-read 判 None
            if read_text_checked(tp, missing_ok=True) is None:
                if missing_policy == "fail":
                    raise gc.ContractError(f"pattern_count 目标文件缺失：{t}"
                                           "（搬文件须显式改基线；旧行为用 "
                                           "missing_targets='skip'）")
                cur = []
            else:
                cur = lines_in_file(tp, rx, style)
            dims.append(rc.compare_dim(t, "set", cur,
                                       sorted(base_map.get(t, []))))
        # WB7-05：僵尸基线封口（对齐 golden_file 的 WB6-07 原则）——
        # 基线登记但 targets 缩水不再审查的条目 → shrink-required
        for t in sorted(set(base_map) - set(targets)):
            dims.append(rc.compare_dim(t, "set", [],
                                       sorted(base_map.get(t, []))))
    elif isinstance(baseline, dict):
        for t in targets:
            tp = resolve_target(root, t)
            # 增补 B6⑥（TOCTOU 消除）：缺失裁决改 try-read 判 None
            if read_text_checked(tp, missing_ok=True) is None:
                if missing_policy == "fail":
                    raise gc.ContractError(f"pattern_count 目标文件缺失：{t}"
                                           "（搬文件须显式改基线；旧行为用 "
                                           "missing_targets='skip'）")
                cur = 0
            else:
                cur = count_in_file(tp, rx, style)
            dims.append(rc.compare_dim(t, "count", cur,
                                       baseline.get(t, 0)))
        # WB7-05：count-dict 分支同款僵尸封口（0 < 基线 → shrink-required）
        for t in sorted(set(baseline) - set(targets)):
            dims.append(rc.compare_dim(t, "count", 0, baseline.get(t, 0)))
    else:
        # WB7-04：total 分支基线类型收口——str '5'/bool 被 int() 静默
        # 转化绕过 compare_dim 的 type-is-int 契约，显式拒
        if baseline is not None and (
                not isinstance(baseline, int) or isinstance(baseline, bool)):
            raise gc.ContractError(
                f"pattern_count count 语义总量基线须为 int/None，得到 "
                f"{type(baseline).__name__}（{baseline!r}）")
        base_total = int(baseline or 0)
        total = 0
        for t in targets:
            tp = resolve_target(root, t)
            # 增补 B6⑥（TOCTOU 消除）：缺失裁决改 try-read 判 None
            if read_text_checked(tp, missing_ok=True) is None:
                if missing_policy == "fail":
                    raise gc.ContractError(f"pattern_count 目标文件缺失：{t}"
                                           "（搬文件须显式改基线；旧行为用 "
                                           "missing_targets='skip'）")
            else:
                total += count_in_file(tp, rx, style)
        dims = [rc.compare_dim("(total)", "count", total, base_total)]
    return build_report(config.get("gate", "pattern_count"),
                        "pattern_count", dims, baseline, config)
