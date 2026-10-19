"""gate_contract — 统一门禁契约常量与报告 schema（DOC-031 §2.2 六要件）。

依赖纪律（方案 §2.1 A-06）：lib/ 零向上依赖——本模块禁 import 任何
engines/ 域模块；报告/台账 schema 唯一定义在 gate_contract + ledger，
域引擎只消费。

双模式导入：本模块零 lib 内依赖，包模式（`python3 -m unittest
engines.lib.test_*`）与 discover 平铺模式（`python3 -m unittest discover
engines/lib`）下均可加载，两种运行方式实跑等价。

六要件对照（#sec-2-2）：
① 退出码：EXIT_PASS=0 过；EXIT_FAIL=1 实红（含 shrink-required 可收紧，
   由 verdict 区分）；EXIT_ERROR=2 配置/引擎错误。一切异常由引擎捕获后
   归 2 且 verdict=error——禁依赖解释器默认退出码；禁 `-f` 条件静默跳过。
② verdict 五枚举：pass / fail / error / skip / shrink-required。
③ 报告 schema：stdout 一行 JSON，字段见 REPORT_FIELDS / make_report；
   dims 元素闭合四键 {name,current,baseline,verdict}，dim 层与顶层同一
   封闭检查。
④ 豁免语义（四路+第五条事实路径封口）：
   - RECORD：基线 --record 只准降；结构性异常禁 --record 吸收。
   - ALLOWLIST：理由+登记人+到期必填（本模块只定义常量与校验函数）。
   - HOOKS_SKIP：全词精确匹配（按逗号切分后整名比对，废子串匹配）。
   - SKIP_ALL_HOOKS：**有意收紧为仅 `=="1"` 视为跳过**（hook-runner 现状
     是任意非空值直通——U-01 盘点 §2）；本收紧在第 3b 步 hook-runner
     改造时同步落地并记录行为差异。skip 仍必须写 skip-log。
   - GATES_ENTRY_HASH：gates.yaml **单条 gate 条目**的 canonical JSON 哈希
     进该 gate 报告的 baseline_ref（按条目粒度，无关条目变更不刷新本 ref，
     A2-01）；台账聚合时哈希变更视同 allowlist 级变更。
⑤ skip→台账联动时序：hook-runner 跳过时写工作树 append-only skip-log
   （gate 名+时间+提交前 SHA）；commit-msg 阶段检查器读 skip-log 比对台账
   （按 gate 名匹配）。本模块提供 skip-log 条目的构造与校验。
   报告→台账字段映射归接线步（§7 第 3b/3c 步），本步不落。
⑥ 并发写协议：--record 原子写（临时文件+fsync+rename）+ **flock 全程锁内
   CAS**（<path>.lock 独占锁覆盖"读锁值→比对→replace"整个 check-then-act
   区间，防陈旧写者覆盖并发写，A2-02）+ recorded_at 锁值含微秒与 uuid4
   后缀保证全局唯一；冲突由调用方归 exit 2（见 ratchet_core.record_baseline）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ── 要件①：退出码 ────────────────────────────────────────────────
EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2

# ── 要件②：verdict 五枚举 ────────────────────────────────────────
VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_ERROR = "error"
VERDICT_SKIP = "skip"
VERDICT_SHRINK_REQUIRED = "shrink-required"
VERDICTS = frozenset({
    VERDICT_PASS, VERDICT_FAIL, VERDICT_ERROR,
    VERDICT_SKIP, VERDICT_SHRINK_REQUIRED,
})

# ── 要件③：报告 schema ──────────────────────────────────────────
REPORT_FIELDS = ("gate", "probe", "dims", "verdict",
                 "exemption_ref", "commit", "baseline_ref", "ts",
                 "contract_version", "annotations")
REPORT_REQUIRED_FIELDS = ("gate", "probe", "dims", "verdict",
                          "baseline_ref", "ts", "contract_version")
# 元审核意见③：契约版本化——报告 schema 的版本号（int，起始 1）。语义变更
# （verdict 枚举增删 / 字段形状变化）时 +1，且必须附变更说明与兼容性声明
# （MODULES.md 登记，allowlist 级留痕，§2.2 豁免哲学）。项目侧 gates.yaml
# 解析方（未来接线）按 contract_version 做兼容判断——本步只留字段与登记，
# 不实现迁移逻辑。
CONTRACT_VERSION = 2
# dims 元素闭合四键（compare_dim 产出即此形态；dim 层与顶层同口径封闭检查）
DIM_FIELDS = ("name", "current", "baseline", "verdict")
# 空 dims 只允许出现在 error/skip（比对未发生）；实判定 verdict 禁空门直通
DIMS_ALLOWED_EMPTY = frozenset({VERDICT_ERROR, VERDICT_SKIP})


class ContractError(ValueError):
    """契约违反（schema 不合/非法 verdict 等）——引擎须归 exit 2。"""


def check_dim(dim: Any) -> None:
    """dim 元素封闭校验：恰为 DIM_FIELDS 四键（缺一/多一都红）。
    WB4-01：current/baseline 浮点须有限（NaN/Infinity 逃逸 schema 会产出
    下游 strict JSON 消费者拒收的报告行）；WB4-02：name 非空 str。"""
    if not isinstance(dim, dict):
        raise ContractError(f"dim 须为 dict: {dim!r}")
    missing = [k for k in DIM_FIELDS if k not in dim]
    if missing:
        raise ContractError(f"dim 缺字段 {missing}: {dim!r}")
    extra = [k for k in dim if k not in DIM_FIELDS]
    if extra:
        raise ContractError(f"dim 含未知字段 {extra}（封闭 schema）: {dim!r}")
    if dim["verdict"] not in VERDICTS:
        raise ContractError(f"dim 非法 verdict: {dim['verdict']!r}")
    _require_nonempty_str(name=dim["name"])  # WB4-02
    for k in ("current", "baseline"):
        v = dim[k]
        if isinstance(v, float) and not math.isfinite(v):
            raise ContractError(
                f"dim.{k} 浮点须有限（NaN/Infinity 禁入 schema，WB4-01）")


# ── DOC-093 第3项：行级诊断（annotation，可选附加面）────────────────
ANNOTATION_FIELDS = ("file", "line", "col", "severity", "rule_id",
                     "message", "remediation")
SEVERITIES = frozenset({"error", "warn", "info"})


def check_annotation(a: Any) -> None:
    """annotation 封闭 schema 校验（缺一/多一/坏值均 ContractError）。"""
    if not isinstance(a, dict):
        raise ContractError(f"annotation 须为 dict: {a!r}")
    missing = [k for k in ANNOTATION_FIELDS if k not in a]
    if missing:
        raise ContractError(f"annotation 缺字段 {missing}: {a!r}")
    extra = [k for k in a if k not in ANNOTATION_FIELDS]
    if extra:
        raise ContractError(f"annotation 含未知字段 {extra}（封闭 schema）: {a!r}")
    if not isinstance(a["file"], str) or not a["file"].strip():
        raise ContractError("annotation.file 须为非空 str")
    if not isinstance(a["line"], int) or a["line"] < 0:
        raise ContractError("annotation.line 须为非负 int")
    if not isinstance(a["col"], int) or a["col"] < 0:
        raise ContractError("annotation.col 须为非负 int")
    if a["severity"] not in SEVERITIES:
        raise ContractError(f"annotation.severity 非法: {a['severity']!r}")
    for k in ("rule_id", "message"):
        if not isinstance(a[k], str) or not a[k].strip():
            raise ContractError(f"annotation.{k} 须为非空 str")


def make_annotation(file: str, line: int, rule_id: str, message: str,
                    severity: str = "error", col: int = 0,
                    remediation: str = "") -> dict:
    """构造一条行级诊断（schema 单源；reporter 层只重渲染不重定义）。"""
    a = {"file": file, "line": int(line), "col": int(col),
         "severity": severity, "rule_id": rule_id, "message": message,
         "remediation": remediation}
    check_annotation(a)
    return a


_AGG_ORDER = ["pass", "shrink-required", "fail", "error"]


def aggregate_verdict(verdicts: list[str]) -> str:
    """多 dim 汇总取最严：error > fail > shrink-required > pass。
    skip 不参与聚合（整体语义，由引擎整体决定，见 make_report）。"""
    if not verdicts:
        raise ContractError("聚合需要至少一个 dim verdict")
    for v in verdicts:
        if v not in _AGG_ORDER:
            raise ContractError(f"非法 verdict: {v!r}")
    return max(verdicts, key=_AGG_ORDER.index)


def _require_nonempty_str(**kv: Any) -> None:
    """标量非空校验（WB2-04：空名穿透台账归属；WB4-07：strip 后判空，
    纯空白串同拒）。"""
    for k, v in kv.items():
        if not isinstance(v, str) or not v.strip():
            raise ContractError(f"{k} 须为非空白 str，得到 {type(v).__name__}: {v!r}")


def _check_dim_name_uniqueness(dims: list[dict]) -> None:
    """WB4-03：实判定报告的 dims 同名去重校验（重复 dim 名归属歧义）。"""
    names = [d["name"] for d in dims]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ContractError(f"dims 存在重复名 {dup}（归属歧义，WB4-03）")


def make_report(gate: str, probe: str, dims: list[dict],
                verdict: str, baseline_ref: str, ts: str,
                exemption_ref: str | None = None,
                commit: str | None = None,
                annotations: list[dict] | None = None) -> dict:
    """构造符合 §2.2 报告 schema 的 dict；非法形态即 ContractError。

    空门直通禁止（A2-09）：dims=[] 且 verdict 属实判定
    （pass/fail/shrink-required）= 门没跑任何维度就放行，拒绝；
    仅 error/skip 允许空 dims。
    顶层一致性（WB2-02）：dims 非空且 verdict 属实判定时，顶层 verdict
    必须等于 dims 聚合（error>fail>shrink-required>pass）——禁"dims 全
    fail + 顶层 pass"自相矛盾报告；error/skip 是整体语义，豁免聚合校验。
    gate/probe/ts 须为非空 str（WB2-04）。
    """
    if verdict not in VERDICTS:
        raise ContractError(f"非法 verdict: {verdict!r}（合法={sorted(VERDICTS)}）")
    _require_nonempty_str(gate=gate, probe=probe, ts=ts)
    if not dims and verdict not in DIMS_ALLOWED_EMPTY:
        raise ContractError(
            f"空 dims 禁止配 verdict={verdict!r}（空门直通=A2-09）；"
            f"仅 {sorted(DIMS_ALLOWED_EMPTY)} 允许空 dims")
    for d in dims:
        check_dim(d)
    if dims and verdict not in DIMS_ALLOWED_EMPTY:
        _check_dim_name_uniqueness(dims)  # WB4-03
        agg = aggregate_verdict([d["verdict"] for d in dims])
        if verdict != agg:
            raise ContractError(
                f"顶层 verdict={verdict!r} 与 dims 聚合={agg!r} 不一致"
                "（自相矛盾报告，WB2-02）")
    annotations = list(annotations or [])
    for a in annotations:
        check_annotation(a)
    out = {
        "gate": gate, "probe": probe, "dims": list(dims),
        "verdict": verdict, "exemption_ref": exemption_ref,
        "commit": commit, "baseline_ref": baseline_ref, "ts": ts,
        "contract_version": CONTRACT_VERSION,
    }
    if annotations:
        out["annotations"] = annotations
    return out


def validate_report(report: dict, warnings: list | None = None) -> None:
    """校验报告 dict 合乎 schema；不合抛 ContractError（要件④对拍口径之一）。
    顶层与 dim 层同一封闭口径（缺字段/未知字段都红）+ 顶层 verdict 与 dims
    聚合一致性（WB2-02）+ gate/probe/ts 非空 str（WB2-04）。

    TK-central-governance-0039①：contract_version 偏移当前已知版本时向
    warnings 追加提示（不抛——版本前向兼容由未来解析方承接，但当前必须有
    探测面；MODULES.md 登记处同款检查项）。R1 双审 P2③：warnings 追加移到
    schema 校验通过之后——schema 不合法的报告本就要抛，不该先污染 warnings；
    探测面只服务「schema 合法但版本偏移」这一真实形态。"""
    if not isinstance(report, dict):
        raise ContractError(f"报告须为 dict: {report!r}")
    missing = [k for k in REPORT_REQUIRED_FIELDS if k not in report]
    if missing:
        raise ContractError(f"报告缺必填字段 {missing}")
    extra = [k for k in report if k not in REPORT_FIELDS]
    if extra:
        raise ContractError(f"报告含未知字段 {extra}（schema 封闭）")
    if report["verdict"] not in VERDICTS:
        raise ContractError(f"非法 verdict: {report['verdict']!r}")
    # 元审核意见③：contract_version 封闭检查（int ≥1，拒 bool）
    cv = report.get("contract_version")
    if not isinstance(cv, int) or isinstance(cv, bool) or cv < 1:
        raise ContractError(
            f"contract_version 须为 ≥1 的 int（当前契约 "
            f"CONTRACT_VERSION={CONTRACT_VERSION}），得到 {cv!r}")
    _require_nonempty_str(gate=report["gate"], probe=report["probe"],
                          ts=report["ts"])
    if not isinstance(report["dims"], list):
        raise ContractError(f"dims 须为 list: {report['dims']!r}")
    if not report["dims"] and report["verdict"] not in DIMS_ALLOWED_EMPTY:
        raise ContractError(f"空 dims 禁止配 verdict={report['verdict']!r}")
    for d in report["dims"]:
        check_dim(d)
    anns = report.get("annotations")
    if anns is not None:
        if not isinstance(anns, list):
            raise ContractError("annotations 须为 list")
        for a in anns:
            check_annotation(a)
    if report["dims"] and report["verdict"] not in DIMS_ALLOWED_EMPTY:
        _check_dim_name_uniqueness(report["dims"])  # WB4-03
        agg = aggregate_verdict([d["verdict"] for d in report["dims"]])
        if report["verdict"] != agg:
            raise ContractError(
                f"顶层 verdict={report['verdict']!r} 与 dims 聚合={agg!r} "
                "不一致（自相矛盾报告，WB2-02）")
    # 0039① + R1 双审 P2③：schema 全过后才追加版本偏移 warnings；此处 cv
    # 已被封闭检查保证为 ≥1 的真 int（bool/浮点已在上面的检查里拒绝，
    # `type(cv) is not int` 形态的穿透不再存在），只需比版本号。
    cv = report.get("contract_version")
    if warnings is not None and cv != CONTRACT_VERSION:
        warnings.append(
            f"contract_version={cv!r} 偏移当前已知版本 {CONTRACT_VERSION}"
            "——请确认解析方兼容（MODULES.md 登记：当前已知版本="
            f"{CONTRACT_VERSION}）")


def render_report_line(report: dict) -> str:
    """stdout 一行 JSON（ensure_ascii=False，键序固定，便于对拍）。
    WB3-06：不可 JSON 化的 dim 值裸 TypeError 收进 ContractError
    （引擎归 exit 2），不逃逸解释器默认异常。"""
    validate_report(report)
    try:
        # WB4-01：allow_nan=False 兜底——NaN/Infinity 不许产出报告行
        # （strict json.loads 消费者会拒收）
        return json.dumps(report, ensure_ascii=False, sort_keys=True,
                          allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ContractError(f"报告含不可 JSON 化值：{exc}") from exc


def print_report_line(report: dict, out=None) -> None:
    """报告行 stdout 写出（writer 编码钉死 UTF-8——增补 B6③）。ASCII
    locale 下 stdout 的 UnicodeEncodeError 收进 ContractError（引擎接线
    归 exit 2），不以解释器默认退出码违反要件①。"""
    line = render_report_line(report)
    stream = out if out is not None else sys.stdout
    try:
        stream.write(line + "\n")
        stream.flush()
    except UnicodeEncodeError as exc:
        raise ContractError(
            f"stdout 编码面非 UTF-8（locale 依赖，{getattr(stream, 'encoding', '?')}）："
            f"{exc}") from exc


# ── 要件④：豁免常量与 HOOKS_SKIP 解析 ───────────────────────────
SKIP_ALL_HOOKS_ENV = "SKIP_ALL_HOOKS"
HOOKS_SKIP_ENV = "HOOKS_SKIP"


def parse_hook_skip(env_value: str | None) -> set[str]:
    """HOOKS_SKIP 值 → gate 名集合。全词精确匹配：按逗号切分、去空白、
    丢弃空段；不做子串包含判断（第 1 轮 C-03：废子串匹配）。"""
    if not env_value:
        return set()
    return {tok.strip() for tok in env_value.split(",") if tok.strip()}


def is_skipped(gate: str, env: dict[str, str] | None = None) -> bool:
    """判定某 gate 是否被显式跳过。

    SKIP_ALL_HOOKS **有意收紧为仅 `=="1"`**（hook-runner 现状是任意非空
    直通——U-01 盘点 §2；第 3b 步改造 hook-runner 时同步收紧并记录差异）。
    HOOKS_SKIP 走全词精确匹配。调用方对 skip 结果仍须写 skip-log（要件⑤）。
    """
    env = os.environ if env is None else env
    if env.get(SKIP_ALL_HOOKS_ENV, "") == "1":
        return True
    return gate in parse_hook_skip(env.get(HOOKS_SKIP_ENV))


# ── 要件⑤：skip-log 条目 ────────────────────────────────────────
SKIPLOG_FIELDS = ("gate", "ts", "pre_commit_sha", "reason")


def make_skiplog_entry(gate: str, ts: str, pre_commit_sha: str,
                       reason: str) -> dict:
    """skip-log 行（append-only，JSONL）。reason 及 gate/ts/pre_commit_sha
    须非空 str（WB2-04：空名穿透台账归属）——缺即 ContractError，
    跳过必须可溯源，不允许默默存在。"""
    _require_nonempty_str(gate=gate, ts=ts, pre_commit_sha=pre_commit_sha,
                          reason=reason)
    return {"gate": gate, "ts": ts, "pre_commit_sha": pre_commit_sha,
            "reason": reason}


# ── 要件④⑤共通：gates.yaml 条目哈希（按单条 gate 条目粒度）─────
def canonical_json(obj: Any) -> str:
    """canonical JSON：键序排序 + 定长分隔，保证同内容同哈希。
    WB3-06：刻意**不设 default=str**——不可 JSON 化的值在此即抛
    TypeError（哈希口径必须与报告输出严格同源，不做宽松化；宽松化只允许
    发生在台账写入路径 to_jsonable，双口径已在各自入口显式声明）。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def content_hash(text: str) -> str:
    """内容哈希（sha256 前 16 hex）。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def make_baseline_ref(gate: str, gate_entry: dict) -> str:
    """baseline_ref = `<gate>@<该 gate 条目的 canonical JSON 哈希>`。

    A2-01 修正：哈希粒度是**单条 gate 条目**而非整个 manifest 文本——
    改无关条目不刷新本 gate 的 ref，第五条封口不产生全量误报。
    台账聚合时哈希变更视同 allowlist 级变更（要件④）。
    """
    return f"{gate}@{content_hash(canonical_json(gate_entry))}"


# ── 要件⑥：并发原子写 + flock CAS 乐观锁 ────────────────────────
class LockConflict(RuntimeError):
    """recorded_at 乐观锁冲突——调用方归 exit 2 并要求重跑。"""


def new_lock_stamp() -> str:
    """新生成全局唯一锁值：UTC 微秒时间戳 + uuid4 后缀（A2-02 修正：
    秒级时间戳可碰撞，唯一后缀保证并发写者锁值互异、CAS 语义成立）。"""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return f"{now}-{uuid.uuid4().hex[:8]}"


def _lock_path(path: Path) -> Path:
    """锁文件：<目标同目录>/.governance/locks/<name>.lock（专目录）。

    WB2-06（已完成口径）：锁统一收进 .governance/locks/ 专目录，
    .gitignore 以 `.governance/locks/` + `**/.governance/locks/` 忽略
    （TK-central-governance-0039② 收口，WB2-06 锁分裂挂账了结）。
    残余风险仍记录在案：外部清理（如 git clean/tmp reaper）删除锁文件
    会造出新 inode，若发生在持锁区间内可致锁分裂（两写者各持新旧
    inode 的锁并发进临界区）。flock 语义依赖"锁文件先于临界区创建
    且全程存在"。
    """
    # R2 P2①：目标已在 .governance/ 内（含 baselines/ 等子目录）时不再
    # 嵌套出 .governance/.governance/ 走样路径——就近归 <.governance>/locks/；
    # 其余用 <目标同目录>/.governance/locks/
    # TK-central-governance-0040③：锁名并入目标相对 .governance 的路径摘要
    # （sha1(relpath)[:12]）——此前仅取 path.name，同 .governance 下不同子目录
    # 的同名基线共享一把锁（假互斥串行）。
    gov_dir = next((a for a in
                    [path.parent, *path.parent.parents]
                    if a.name == ".governance"), None)
    anchor = gov_dir if gov_dir is not None else path.parent
    try:
        rel = path.absolute().relative_to(anchor.absolute())
    except ValueError:  # pragma: no cover — 防御退回腿：path.absolute()
        # 归一后 anchor 恒为祖先（gov_dir 取自 path 自身 parents 链），
        # 本分支在归一语义下不可达；保留为未来锚定策略变更的防御
        rel = Path(path.name)
    digest = hashlib.sha1(str(rel).encode("utf-8")).hexdigest()[:12]
    locks = (gov_dir if gov_dir is not None
             else path.parent / ".governance") / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    return locks / (f"{digest}-{path.name}.lock")


def atomic_write_json(path: Path, payload: dict,
                      expected_recorded_at: str | None = None) -> str:
    """原子写 JSON（临时文件+fsync+os.replace），带 flock 全程 CAS 乐观锁。

    A2-02 修正：expected_recorded_at 非 None 时，"读盘锁值→比对→replace"
    全程持锁文件独占 flock——check 与 act 之间不再有窗口，陈旧写者
    （装载后他人已写）必然被拒，不可能覆盖并发写入。冲突抛 LockConflict
    （调用方归 exit 2 要求重跑）。

    WB2-03 修正（堵 CAS 绕过面）：
    - expected 非 None 但目标文件缺失 → 拒（持锁值却无盘可对=陈旧写者，
      并发失控信号，不是"首写"）；
    - expected 非 None 但盘上 JSON 缺 recorded_at 键 → 拒（并发写者剥离
      锁值可静默覆盖的通道）；
    - expected=None（无条件覆盖语义）仅在目标文件**不存在**时合法；
      文件已存在即拒——防误用绕过 CAS。
    返回 payload 内的 recorded_at（本函数不改 payload 内容）。
    """
    import fcntl  # POSIX；非 POSIX 平台由测试显式 skip
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # R1 双审 P2②：旧位锁向后兼容——0039② 把锁迁到 .governance/locks/ 专
    # 目录前，旧实现把锁留在目标同目录点前缀文件（如
    # .governance/baselines/.baseline.json.lock）。写前检测旧锁残留：旧锁
    # 持有者与新风锁互不感知，flock 互斥会被静默架空——存在即拒并提示迁移。
    legacy_lock = path.parent / ("." + path.name + ".lock")
    # TK-central-governance-0040④：lexists 兜悬空 symlink——旧锁位被换成
    # 指向不存在目标的符号链接时 exists() 为 False，拒写守卫被静默绕过
    # （与 0038 R1 的 .governance 守卫同构面）。
    if os.path.lexists(legacy_lock):
        raise LockConflict(
            f"检测到旧位锁残留：{legacy_lock}——锁已迁 "
            f".governance/locks/ 专目录（TK-central-governance-0039②），"
            "请人工确认无并发写者后删除旧锁再重跑")
    # 增补 B6①：锁文件 open 加 O_NOFOLLOW——锁文件被替换成符号链接时
    # 拒绝打开（防 symlink 诱导 open("w") 截断任意目标文件的攻击面）。
    # 锁分裂残余风险仍按 _lock_path docstring 记录在案（外部清理致
    # inode 更换；本收紧不覆盖该面）。
    lock_fd = os.open(_lock_path(path),
                      os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "w") as lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)
        try:
            if expected_recorded_at is None:
                if os.path.lexists(path):
                    raise LockConflict(
                        f"未提供 expected_recorded_at 且目标已存在：{path}"
                        "——无条件覆盖会绕过 CAS，请先装载并持锁值再写")
            else:
                if not os.path.lexists(path):
                    raise LockConflict(
                        f"持锁值 {expected_recorded_at!r} 但目标文件缺失："
                        f"{path}——陈旧写者（基线被删/并发失控），重跑 check")
                current = _read_recorded_at(path)
                if current != expected_recorded_at:
                    raise LockConflict(
                        f"recorded_at 乐观锁冲突：盘上 {current!r} != 期望 "
                        f"{expected_recorded_at!r}——重跑 check 后再 --record")
            try:
                text = json.dumps(payload, ensure_ascii=False, indent=2,
                                  sort_keys=True) + "\n"
            except (TypeError, ValueError) as exc:
                # WB4-04：写盘入口序列化失败收进契约异常（不裸 TypeError）
                raise ContractError(f"payload 含不可 JSON 化值：{exc}") from exc
            # 增补 B6⑤：SIGKILL 遗留同前缀 .tmp 清扫——本临界区持同前缀
            # 独占锁，能存活到这里的 .tmp 必为陈旧尸体（SIGKILL 后无人
            # 收尸），安全回收；mkstemp 返回的 fd 立即进入 try/unlink
            # 保护（fd 泄漏窗口收口）。
            for stale in path.parent.glob(path.name + ".*.tmp"):
                try:
                    os.unlink(stale)
                except OSError:
                    pass
            fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                       prefix=path.name + ".",
                                       suffix=".tmp")
            try:
                os.chmod(tmp, 0o644)  # WB3-07：mkstemp 默认 0600，还原常规权限
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())  # A2-08：rename 前 fsync
                os.replace(tmp, path)
                # WB3-07：replace 后 fsync 目录——落盘"已 rename"这一事实
                dfd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        finally:
            fcntl.flock(lockf, fcntl.LOCK_UN)
    return str(payload.get("recorded_at", ""))


def baseline_lock_value(doc: dict) -> str | None:
    """基线锁值取值（读侧单源）：顶层 `recorded_at` 优先 → `_meta.recorded_at` 回退。

    TK-sharpautocode-0017：项目侧历史基线可能把 `recorded_at` 内嵌于
    `_meta`（如 SharpAutoCode `.governance/baselines/line_count.json`，
    该处 `_meta.recorded_at` 兼作人工建立留痕）。旧实现只读顶层 ⇒ 取 None
    ⇒ `--record` 恒 LockConflict。本函数是**读侧唯一取值点**——engine 装载
    侧（`ratchet.engine`）与写盘侧（`_read_recorded_at`）共同消费，消除
    两处各写一份取值的漂移面。

    权威位置仍是顶层（`templates/ratchet-baseline.json.tpl`）；`_meta` 回退
    只是**读兼容**——写盘恒落顶层（`ratchet_core.record_baseline`），不搬键、
    不删项目侧留痕。

    非 dict 输入、非「非空 str」值一律返回 None（不抛）——「有无锁值」的
    裁决归调用方：engine 拦 `ContractError`，读盘侧拦 `LockConflict`。
    """
    if not isinstance(doc, dict):
        return None
    top = doc.get("recorded_at")
    if isinstance(top, str) and top:
        return top
    meta = doc.get("_meta")
    if isinstance(meta, dict):
        inner = meta.get("recorded_at")
        if isinstance(inner, str) and inner:
            return inner
    return None


def _read_recorded_at(path: Path) -> str:
    """读盘上锁值。WB2-03：文件存在但**两侧均无**有效锁值 = 并发写者剥离
    锁值的通道，按冲突拒（不再按"首写"放行返回 None）；JSON 损坏同理。
    调用方已保证文件存在。

    TK-sharpautocode-0017：取值改 `baseline_lock_value` 单源——顶层优先、
    `_meta.recorded_at` 回退（与 engine 装载侧同源，两侧判据不再分裂）。
    故 WB2-03「缺 recorded_at 键即拒」自本批起收窄为「**两侧均无**方拒」：
    顶层缺键而 `_meta` 有值时按回退值参与 CAS 比对，不再直接拒。
    """
    try:
        # 增补 B6②：编码钉死 utf-8——locale 依赖会把合法基线误判损坏
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, AttributeError,
            UnicodeDecodeError):
        raise LockConflict(f"基线文件损坏，无法读取 recorded_at 锁值：{path}")
    value = baseline_lock_value(doc)
    if value is None:
        raise LockConflict(
            f"盘上 JSON 缺有效 recorded_at 锁值：{path}——疑似锁值被剥离，拒写")
    return value


def load_json(path: Path) -> dict:
    """读 JSON 文件；缺失抛 FileNotFoundError，损坏抛 ContractError。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    try:
        # 增补 B6②：编码钉死 utf-8；解码失败归契约异常（不裸
        # UnicodeDecodeError 逃出 error 语义）
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError(f"JSON 损坏：{p}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ContractError(f"JSON 非 UTF-8 文本：{p}: {exc}") from exc


def to_jsonable(obj: Any) -> Any:
    """宽松 JSON 化（报告落台账用）。"""
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))
