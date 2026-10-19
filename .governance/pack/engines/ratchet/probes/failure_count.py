"""failure_count — 测试失败数计数探针（DOC-031 BACKLOG 裁定6 候补转正）。

check(targets, baseline, config) -> Report
- count 语义：失败数只准降（cur > base = fail；cur < base = shrink-required，
  沿 count 棘轮口径——收编 SharpAutoCode check-test-ratchet.sh 形态）。
- config 声明测试报告来源（report_source，三源口径，勿超承诺）：
  * "unittest"：unittest 文本输出（FAILED (failures=N, errors=M) / OK
    汇总行 + "FAIL: 名" / "ERROR: 名" 行）；
  * "pytest_json"：pytest JSON 报告（{"tests": [{"outcome": ...}]}）；
  * "dotnet_output"：dotnet test 中文汇总输出（单行「…失败: N…」形态，
    收编 check-test-ratchet.sh 的 grep 解析语义，供对拍同输入同判定。
    口径限定：以该脚本 grep 为准的单行汇总收编，多行汇总形态未经真机
    验证——迁移 SharpAutoCode 时须真机对拍一次，FV15-03）。
- 新鲜度/来源锚（审核单16-01，防回填旧报告假绿）：报告必须携带
  commit 锚行（文本源："# commit: <sha>" 行）或 JSON 键（"commit"），
  且与 config["commit"] 一致（gates.yaml 条目哈希随 manifest 走，
  报告与判定面同 commit 才有效）——缺锚/不一致 = ContractError。
- 清债显式化（审核单16-01）：cur < base 产生 shrink-required 时，须
  config["allow_shrink"] = {reason, approver} 同时在场才放行，否则
  ContractError（禁静默 exit 0）。**威胁模型如实声明（审核单17-03）**：
  allow_shrink 留痕在 gates.yaml，其防篡改由 gates.yaml 的 golden 守护
  承担（WB6-03 现算口径）——本机制防的是"意外陈旧/顺手清债"，不承诺
  防恶意篡改（恶意面=同时改 golden 基线，属另一道门的对抗）。
- 报告文本经 config["report_text"]（内联）或 config["report_file"]（路径）
  注入；两者皆缺 = 契约异常（fail-loud：无法解析测试结果即红，对齐旧
  脚本「build 失败或运行中断 exit 1」）。报告长度上限 REPORT_MAX_BYTES。
- 结构异常（无法解析汇总/未知 source/基线非 int/未知 outcome）一律
  gc.ContractError。

写入权（U-06）：计数类探针=引擎 --record 写盘（与 line_count 同权）。
"""
from __future__ import annotations

import json
import re
import sys

try:  # 包模式
    from engines.ratchet.probes._common import (build_report, gc, rc,
                                                match_timeout,
                                                read_text_checked,
                                                resolve_target)
except ImportError:  # discover 平铺模式
    from engines.ratchet.probes._common import (build_report, gc, rc,
                                                match_timeout,
                                                read_text_checked,
                                                resolve_target)

REPORT_SOURCES = ("unittest", "pytest_json", "dotnet_output")
SEMANTICS = ("count",)
REPORT_MAX_BYTES = 5 * 1024 * 1024  # 审核单16-08：报告长度上限（无界读收口）
# 审核单16-07：pytest outcome 封闭白名单——failed/error 计失败，
# passed/skipped/xfail/xpassed 显式不计；表外值 = 契约异常（禁静默吞）
PYTEST_FAILURE_OUTCOMES = frozenset({"failed", "error"})
PYTEST_NONCOUNT_OUTCOMES = frozenset({"passed", "skipped", "xfail",
                                      "xpassed"})


def _load_report(config: dict) -> str:
    """报告文本装载：内联或文件；两者皆缺/文件缺失 = 契约异常。"""
    if "report_text" in config:
        text = config["report_text"]
        if not isinstance(text, str):
            raise gc.ContractError("report_text 须为 str")
        if len(text.encode("utf-8")) > REPORT_MAX_BYTES:
            raise gc.ContractError(
                f"报告超长度上限（{REPORT_MAX_BYTES} 字节，审核单16-08）")
        return text
    if "report_file" in config:
        p = resolve_target(Path_root(config), config["report_file"],
                           what="failure_count 报告文件")
        # 审核单17-04：读前 stat 预检（无界读不再先吃满内存）；
        # stat 失败（缺失/权限）同样归契约异常（异常税则统一）
        try:
            size = p.stat().st_size
        except OSError as exc:
            raise gc.ContractError(
                f"报告文件不可读：{p}（{exc}）") from exc
        if size > REPORT_MAX_BYTES:
            raise gc.ContractError(
                f"报告超长度上限（{size} > {REPORT_MAX_BYTES} 字节，"
                "审核单16-08/17-04 读前预检）")
        data = read_text_checked(p) or ""
        if len(data.encode("utf-8")) > REPORT_MAX_BYTES:
            raise gc.ContractError(
                f"报告超长度上限（{REPORT_MAX_BYTES} 字节，审核单16-08）")
        return data
    raise gc.ContractError(
        "failure_count config 缺报告来源（report_text/report_file "
        "二选一）——无法解析测试结果即红（fail-loud）")


def Path_root(config: dict):
    from pathlib import Path
    return Path(config.get("root", "."))


def parse_failure_count(source: str, report: str) -> tuple[int, list[str]]:
    """解析器：返回 (失败数, 失败名清单)。无法解析 = gc.ContractError。
    正则面整体包 match_timeout（审核单16-02 同族：双道防线②）。"""
    with match_timeout(10):
        return _parse_failure_count(source, report)


def _parse_failure_count(source: str, report: str) -> tuple[int, list[str]]:
    if source == "unittest":
        summary = re.search(
            r"^FAILED \((?:failures=(\d+))?(?:, )?(?:errors=(\d+))?\)",
            report, re.MULTILINE)
        if not summary:
            if re.search(r"^OK\b", report, re.MULTILINE):
                names = sorted(set(re.findall(
                    r"^(?:FAIL|ERROR): (.+)$", report, re.MULTILINE)))
                if names:
                    return len(names), names  # OK 却列失败 = 以失败行为准
                return 0, []
            raise gc.ContractError(
                "unittest 输出无法解析（缺 FAILED/OK 汇总行）")
        failures = int(summary.group(1) or 0)
        errors = int(summary.group(2) or 0)
        names = sorted(set(re.findall(
            r"^(?:FAIL|ERROR): (.+?)\s*(?:\([^)]*\))?$", report,
            re.MULTILINE)))
        return failures + errors, names
    if source == "pytest_json":
        try:
            data = json.loads(report)
        except json.JSONDecodeError as exc:
            raise gc.ContractError(f"pytest JSON 损坏：{exc}") from exc
        if not isinstance(data, dict) or not isinstance(
                data.get("tests"), list):
            raise gc.ContractError("pytest JSON 顶层须为 {tests: [...]}")
        failed = []
        for entry in data["tests"]:
            if not isinstance(entry, dict):
                continue
            outcome = entry.get("outcome")
            if outcome in PYTEST_FAILURE_OUTCOMES:
                failed.append(entry.get("nodeid", "?"))
            elif outcome not in PYTEST_NONCOUNT_OUTCOMES:
                # 审核单16-07：表外 outcome 值显式红（禁静默吞）
                raise gc.ContractError(
                    f"pytest JSON 未知 outcome 值：{outcome!r}"
                    f"（白名单={sorted(PYTEST_FAILURE_OUTCOMES | PYTEST_NONCOUNT_OUTCOMES)}）")
        return len(failed), sorted(failed)
    if source == "dotnet_output":
        # check-test-ratchet.sh 解析语义收编：汇总行（通过!/失败!）取
        # 「失败: N」；解析不出 = 红（旧口径：build 失败或运行中断 exit 1）
        summary_lines = [ln for ln in report.splitlines()
                         if re.search(r"通过!|失败!", ln)]
        if not summary_lines:
            raise gc.ContractError(
                "dotnet 输出无法解析（缺通过!/失败! 汇总行）——build 失败"
                "或运行中断即红")
        summary = summary_lines[-1]
        m = re.search(r"失败:\s*(\d+)", summary)
        if not m:
            raise gc.ContractError(
                f"dotnet 汇总行缺「失败: N」：{summary!r}")
        names = sorted(set(re.findall(
            r"^\s+失败 \S+\.(\S+)\s", report, re.MULTILINE)))
        return int(m.group(1)), names
    raise gc.ContractError(f"未知 report_source：{source!r}（{REPORT_SOURCES}）")


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, int) or isinstance(baseline, bool):
        raise gc.ContractError(
            f"failure_count 基线须为 int（失败数），得到 "
            f"{type(baseline).__name__}")
    if targets:
        raise gc.ContractError(
            f"failure_count 探针不接受 targets，得到 {targets!r}")
    source = config.get("report_source")
    if source not in REPORT_SOURCES:
        raise gc.ContractError(
            f"failure_count 缺/未知 report_source {source!r}"
            f"（{REPORT_SOURCES}）")
    report = _load_report(config)
    count, names = parse_failure_count(source, report)
    # 审核单16-01①：新鲜度/来源锚——报告内 commit 必须与 config.commit
    # 一致（gates.yaml 条目哈希入 baseline_ref，报告与判定面同源）
    declared = config.get("commit")
    if not isinstance(declared, str) or not declared.strip():
        raise gc.ContractError(
            "failure_count config 缺 'commit'（报告来源锚必填——防回填"
            "旧报告假绿，审核单16-01）")
    m = (re.search(r"^#\s*commit:\s*([0-9a-fA-F]{7,40})\s*$", report,
                   re.MULTILINE)
         or re.search(r'"commit"\s*:\s*"([0-9a-fA-F]{7,40})"', report))
    if not m:
        raise gc.ContractError(
            "报告缺 commit 锚（文本源须含 '# commit: <sha>' 行 / JSON 源"
            "须含 'commit' 键）——拒绝无来源报告")
    if m.group(1).lower() != declared.strip().lower():
        raise gc.ContractError(
            f"报告 commit 锚 {m.group(1)!r} 与 config.commit "
            f"{declared!r} 不一致——报告非本轮运行产物")
    dim = rc.compare_dim("test_failures", "count", count, baseline)
    # 审核单16-01②：shrink（失败数下降）= 显式清债动作——须 allow_shrink
    # {reason, approver} 在场（gates.yaml 留痕，哈希入 baseline_ref），
    # 否则红（禁静默 exit 0）
    if dim["verdict"] == "shrink-required":
        shrink = config.get("allow_shrink")
        ok = (isinstance(shrink, dict)
              and isinstance(shrink.get("reason"), str) and shrink["reason"].strip()
              and isinstance(shrink.get("approver"), str) and shrink["approver"].strip())
        if not ok:
            raise gc.ContractError(
                "失败数下降（shrink-required）须显式清债留痕：config."
                "allow_shrink = {reason, approver}（审核单16-01——禁静默 "
                "exit 0）")
    if names:
        # 0044③：失败清单走 stderr——要件③「stdout 一行 JSON」报告契约
        # 禁被杂散行污染（按行 parse 的台账聚合方会把杂散行当损坏）
        print("[failure_count] 当前失败清单：", file=sys.stderr)
        for n in names:
            print(f"  - {n}", file=sys.stderr)
    return build_report(config.get("gate", "failure_count"),
                        "failure_count", [dim], baseline, config)
