"""_common — 探针层共享工具（DOC-031 §7 第 2 步）。

探针协议（§2.1.1 唯一形态）：check(targets: list[str], baseline, config) -> Report
（gate_contract.make_report 实例）。探针禁自定义退出行为——退出码映射由
EXIT_CODE_FOR_VERDICT 统一声明（本步裁定：shrink-required → exit 0，见
docs/plans/DOC-031-parity/DECISIONS.md）。

依赖纪律：探针只依赖 engines/lib（gate_contract/ratchet_core）；
dead_code 探针额外依赖 engines/dead_code_ratchet.py（收编复用，禁复制实现
——A-03）。双模式导入：包模式与 discover 平铺模式等价。

**异常类型家族终结（FV8-01）**：探针层禁裸 ValueError——一切契约违反
（形态/缺键/缺失目标/解析失败/超时）一律 raise gc.ContractError（引擎
接线层只捕 ContractError 归 exit 2）。既有测试断言 ValueError 的已同步改
ContractError（它是 ValueError 子类，兼容存量调用方的 except ValueError）。
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timezone
from pathlib import Path

try:  # 包模式（engines.ratchet.probes._common）
    from engines.lib import gate_contract as gc
    from engines.lib import ratchet_core as rc
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[3])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.lib import ratchet_core as rc

# 退出码映射（§2.2 要件① + 本步裁定）：error/skip 由引擎层整体决定，
# 探针报告只产出 pass/shrink-required/fail。
EXIT_CODE_FOR_VERDICT = {"pass": 0, "shrink-required": 0, "fail": 1,
                         "error": 2, "skip": 0}

MAX_PATTERN_LEN = 1000  # PB2-04：正则长度上限（防 ReDoS 注入的第一道）

# 各探针统一时间戳口径（同一次 check 内一致）
def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_checked(path: Path, missing_ok: bool = False) -> str | None:
    """PB2-03：文本读取异常税则统一收 ContractError——二进制目标
    （UnicodeDecodeError）、目录目标（IsADirectoryError）、权限/IO（OSError）
    一律 error 语义，不裸解释器异常。missing_ok=True 时 FileNotFoundError
    返回 None（由调用方决定缺失语义）。"""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return None
        # WB8-02：exists→read TOCTOU 窗口的 FileNotFoundError 不裸抛
        # （文本侧与 golden_file WB7-06 try-read 同口径）
        raise gc.ContractError(f"目标读取时消失：{path}") from None
    except UnicodeDecodeError as exc:
        raise gc.ContractError(f"目标非 UTF-8 文本（二进制？）：{path}（{exc}）") from exc
    except IsADirectoryError as exc:
        raise gc.ContractError(f"目标是目录而非文件：{path}") from exc
    except OSError as exc:
        raise gc.ContractError(f"目标不可读：{path}（{exc}）") from exc


def _static_scan_items(items):
    """WB10-02 可测内核：对 sre 解析树 items 列表做静态扫描（公开 re 语法
    无法合成未知操作码，测试以伪操作码直驱本函数）。返回违规原因或 None。
    语义详见 _sre_static_scan 与 DECISIONS.md 裁定9（WB10-01/02/03）。"""
    from re import _constants as _c
    MAX = _c.MAXREPEAT
    _REPEAT_OPS = (_c.MAX_REPEAT, _c.MIN_REPEAT,
                   getattr(_c, "POSSESSIVE_REPEAT", _c.MAX_REPEAT))
    _POSSESSIVE = getattr(_c, "POSSESSIVE_REPEAT", object())
    _GROUPREF_EXISTS = getattr(_c, "GROUPREF_EXISTS", object())
    _ATOMIC = getattr(_c, "ATOMIC_GROUP", object())
    # WB10-02：已知叶子操作码白名单——白名单外且非容器的操作码一律
    # 保守拒（未知容器静默放行 = 与保守语义声明不一致）
    _LEAF_OPS = frozenset({_c.LITERAL, _c.NOT_LITERAL, _c.IN, _c.ANY,
                           _c.AT, _c.GROUPREF})

    def _single_repeat_token(body):
        """WB10-03：body 恰为一个 repeat token 时返回 (op, av)——允许
        嵌套单包裹组解包（(a+) 与 ((a+)) 同构）；否则 None。"""
        while len(body) == 1 and body[0][0] is _c.SUBPATTERN:
            body = body[0][1][3]
        if len(body) == 1 and body[0][0] in _REPEAT_OPS:
            return body[0]
        return None

    def _count_repeat(same_rep, prev_token, token, mn, mx):
        """连续重复计数（WB9-01 语义 + WB10-01 豁免）。返回
        (same_rep, prev_token, reason|None)。mn==mx 且有限 = 固定宽度
        （\\d{2}\\d{2}\\d{2} 切分点唯一、可证线性）——不计入连续计数，
        prev_token 记本 token 且 same_rep 复位（后续可变宽度从零重数）。"""
        if mn == mx and mx != MAX:
            return 0, token, None
        same_rep = same_rep + 1 if token == prev_token else 1
        if same_rep >= 3:
            return same_rep, token, f"同一 token 连续重复 ≥3：{token}"
        return same_rep, token, None

    def _scan(items, nested, same_rep, prev_token):
        # WB9-01 勘误后的最终语义：危险特征 = **同一可变宽度 token 连续
        # 重复 ≥3**（a+a+a+ 可把 "aaa" 任意切分 = 指数回溯；\w+\s*\w+
        # 字符集不相交 = 线性，不得误伤——初版"同层累计"与"连续不论 mn"
        # 两个中间版分别漏报和误报，均被审核轮打回）。相邻非重复 token 复位。
        # POSSESSIVE_REPEAT 不可回溯无 ReDoS 面，豁免计数（嵌套拒仍适用）。
        # 单重复组 (a+) 及其嵌套包裹形态 ((a+)) 视作本层等价 repeat token
        # （WB10-03 透传：(a+)((a+))(a+) 与 (a+)(a+)(a+) 同构）。
        for idx, (op, av) in enumerate(items):
            # ⚠️ 解析树操作码是 MAX_REPEAT/MIN_REPEAT/POSSESSIVE_REPEAT
            # （_c.REPEAT 是编译后 opcode，解析树中永不出现）
            if op in _REPEAT_OPS:
                mn, mx, sub = av
                if nested:
                    return "含嵌套重复量词"
                if op is not _POSSESSIVE:
                    same_rep, prev_token, r = _count_repeat(
                        same_rep, prev_token, repr(sub), mn, mx)
                    if r:
                        return r
                r = _scan(sub, True, 0, None)
                if r:
                    return r
            elif op is _c.SUBPATTERN:
                body = av[3]
                tok = _single_repeat_token(body)
                if tok is not None:
                    # (a+)/((a+)) 型单重复组（含包裹解包）：等价 repeat
                    # token，穿透计数（WB10-03）
                    rop, rav = tok
                    if rop is not _POSSESSIVE:
                        same_rep, prev_token, r = _count_repeat(
                            same_rep, prev_token, repr(rav[2]),
                            rav[0], rav[1])
                        if r:
                            return r
                    r = _scan(rav[2], True, 0, None)
                else:
                    r = _scan(body, nested, 0, None)
                if r:
                    return r
                if tok is None:
                    same_rep, prev_token = 0, None  # 非透传组复位
            elif op is _c.BRANCH:
                for b in av[1]:
                    r = _scan(b, nested, 0, None)
                    if r:
                        return r
                same_rep, prev_token = 0, None
            elif op in (_c.ASSERT, _c.ASSERT_NOT):
                r = _scan(av[1], nested, 0, None)
                if r:
                    return r
                same_rep, prev_token = 0, None
            elif op is _GROUPREF_EXISTS:
                # WB10-02：条件组两分支递归扫描（av=(id, yes, no|None)），
                # 不再落入 else 静默放行——(?(1)a+a+a+) 必须可达计数层
                for branch in (av[1], av[2]):
                    if branch is None:
                        continue
                    r = _scan(branch, nested, 0, None)
                    if r:
                        return r
                same_rep, prev_token = 0, None
            elif op is _ATOMIC:
                # WB10-02：原子组组体递归（av=组体 items）
                r = _scan(av, nested, 0, None)
                if r:
                    return r
                same_rep, prev_token = 0, None
            elif op in _LEAF_OPS:
                same_rep, prev_token = 0, None
            else:
                # WB10-02：未知/未处理容器操作码一律保守拒（异常路径之外
                # 的静默放行面封死）
                return f"未知容器操作码 {op}——保守拒（WB10-02）"
        return None

    return _scan(items, False, 0, None)


def _sre_static_scan(pattern: str) -> str | None:
    """WB7-01：基于 re 解析树的静态启发式（sre 层，补文本正则的绕过面）：
    ①REPEAT 嵌套（(a+)+ / (?:x?){N}）即拒；②同一可变宽度 token 连续
    重复 ≥3 即拒（WB10-01：mn==mx 固定宽度豁免计数）。返回违规原因或
    None。扫描内核在 _static_scan_items（WB10-02 可测性）。"""
    try:
        from re import _parser as _rp
        parsed = _rp.parse(pattern)
    except Exception:
        return None  # 解析失败交由 re.compile 的 re.error 分支收口
    import re as _re
    try:
        return _static_scan_items(parsed)
    except Exception as exc:  # 遍历面外的形态：保守拒
        return f"正则解析树不可静态判定（{_re.escape(str(exc))[:80]}; 保守拒）"


def compile_pattern(pattern, what: str = "pattern"):
    """PB2-04 + WB6-01：正则编译统一入口，双道防线之①（静态）——
    非 str/超长/嵌套量词一律 ContractError（R28：字面量级、无嵌套量词）。
    WB6-01 收紧（实证 (a|a)+$ 30 字符 74.6s 指数级，同支交替绕过旧启发式）：
    - 凡「组后跟量词」一律拒（不管组内容——保守但可解释，R28 字面量级
      纪律下无合法场景）；
    - 「含量词的组内含 |」一律拒（交替+量化=指数回溯源）。
    双道防线之②（运行时兜底）见 match_timeout。"""
    if not isinstance(pattern, str):
        raise gc.ContractError(f"{what} 须为 str，得到 {type(pattern).__name__}")
    # 边界 fixture 接线（增补 B1）实测缺口：控制字符（null byte 等）能
    # 通过 re.compile 并静默改变匹配语义——一律拒
    if re.search(r"[\x00-\x1f\x7f]", pattern):
        raise gc.ContractError(f"{what} 含控制字符：{pattern!r}——拒绝编译")
    if len(pattern) > MAX_PATTERN_LEN:
        raise gc.ContractError(
            f"{what} 超长（{len(pattern)} > {MAX_PATTERN_LEN}）——拒绝编译")
    if re.search(r"\)[+*?{]", pattern):
        raise gc.ContractError(
            f"{what} 含「组后跟量词」：{pattern!r}——ReDoS 风险，R28 禁嵌套量词"
            "（WB6-01：不论组内容一律拒）")
    for m in re.finditer(r"\([^()]*\)", pattern):
        body = m.group(0)
        if "|" in body and re.search(r"[+*{]", body):
            raise gc.ContractError(
                f"{what} 含「量词组内交替」：{pattern!r}——指数回溯风险"
                "（WB6-01）")
    reason = _sre_static_scan(pattern)
    if reason:
        raise gc.ContractError(
            f"{what} {reason}：{pattern!r}——ReDoS 风险（WB7-01，"
            "R28 禁嵌套量词）")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise gc.ContractError(f"非法正则 {what}: {pattern!r}（{exc}）") from exc


_ALARM_DEPTH = {"n": 0}  # WB7-02：嵌套深度计数——仅最外层持/清 alarm


def match_timeout(seconds: int = 10):
    """WB6-01 双道防线之②（运行时兜底）：POSIX SIGALRM 超时——超时抛
    ContractError（error 语义），静态拒绝漏网的指数回溯在此被斩。
    WB7-02 修正：①嵌套调用按深度计数，仅最外层设置/清零 alarm（内层
    不再 alarm(0) 取消外层）；②非主线程 signal.signal 会裸 ValueError
    ——降级 no-op（静态层为主防线；引擎接线层如需线程模型再加
    future+timeout）。非 POSIX 平台同降级。"""
    import contextlib
    import signal
    import threading

    @contextlib.contextmanager
    def _ctx():
        if (not hasattr(signal, "SIGALRM")
                or threading.current_thread()
                is not threading.main_thread()):
            yield  # 降级 no-op
            return
        _ALARM_DEPTH["n"] += 1
        if _ALARM_DEPTH["n"] == 1:  # 仅最外层持 alarm
            def _handler(signum, frame):
                raise gc.ContractError(
                    f"单文件匹配超过 {seconds}s——疑似 ReDoS 回溯"
                    "（运行时兜底）")

            old = signal.signal(signal.SIGALRM, _handler)
            signal.alarm(seconds)
        try:
            yield
        finally:
            _ALARM_DEPTH["n"] -= 1
            if _ALARM_DEPTH["n"] == 0:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old)
    return _ctx()


def resolve_target(root: Path, target, what: str = "target") -> Path:
    """WB6-02：目标路径扫描域约束——resolve 后强制在 root 内；
    绝对路径 / ../ 越界 / 空值一律 ContractError（探针不得被诱导读
    扫描域外文件，如 /etc/passwd）。"""
    if not isinstance(target, str) or not target or "\x00" in target:
        # WB8-03：null byte 令 pathlib 裸 ValueError，一并归契约体系
        raise gc.ContractError(f"{what} 须为非空 str 且不含 null byte，得到 {target!r}")
    p = (root / target).resolve()
    if not p.is_relative_to(Path(root).resolve()):
        raise gc.ContractError(
            f"{what} 越界扫描域：{target!r}（root={root}）——禁止读取域外文件")
    return p


def strip_line_comment_cs(line: str) -> str:
    """剥离 // 行注释（/// 同型）；跳过字符串里常见的 :// 形态。
    口径与 SharpAutoCode check_flow_ratchet.strip_line_comment 逐字一致
    （对拍基线，勿"修"近似剥离的已知宽松度）。"""
    idx = line.find("//")
    while idx > 0 and line[idx - 1] == ":":
        idx = line.find("//", idx + 2)
    return line[:idx] if idx >= 0 else line


def strip_line_comment_ts(line: str) -> str:
    """TS 注释口径（envoytask check-test-mock-discipline.strip_comment
    逐字一致）：行首 // 整行跳过；行内首个 // 起剔除。"""
    stripped = line.lstrip()
    if stripped.startswith("//"):
        return ""
    idx = line.find("//")
    return line if idx < 0 else line[:idx]


def strip_line(line: str, comment_style: str) -> str:
    """comment_style: none | cs（:// 保护）| ts（mock-discipline 口径）。"""
    if comment_style == "cs":
        return strip_line_comment_cs(line)
    if comment_style == "ts":
        return strip_line_comment_ts(line)
    return line


def build_report(gate: str, probe: str, dims: list[dict],
                 baseline, config: dict) -> dict:
    """统一报告装配：聚合 verdict（error/skip 由引擎层决定，不在此产出）、
    baseline_ref（gate 条目哈希或基线值哈希）、统一时间戳。

    PB2-06：ts 禁 config 覆盖（统一 now_ts()；测试注入走 _ts 形参——
    唯一注入点，生产 config 无权伪造报告时间）；commit 须匹配
    ^[0-9a-f]{7,40}$（short/full SHA），否则 ContractError；
    exemption_ref 的登记口径校验（理由/登记人/到期）归引擎层接线（§7
    第 3 步），本层只透传。
    WB6-03：baseline_ref 一律由 gate+baseline **现算**（哈希真源=本次
    check 实际消费的基线值），config 的 gate_entry/baseline_ref 键不再
    被消费——config 注入无法伪造溯源哈希；校验方（台账聚合）可用同输入
    重算核对。
    """
    commit = config.get("commit")
    if commit is not None and not re.fullmatch(r"[0-9a-f]{7,40}", str(commit)):
        raise gc.ContractError(
            f"commit 须为 7-40 位 hex SHA：{commit!r}（PB2-06）")
    verdict = (rc.aggregate_verdict([d["verdict"] for d in dims])
               if dims else "pass")
    ref = gc.make_baseline_ref(gate, {"baseline": baseline})  # WB6-03 现算
    return gc.make_report(
        gate=gate, probe=probe, dims=dims, verdict=verdict,
        baseline_ref=ref, ts=now_ts(),
        exemption_ref=config.get("exemption_ref"),
        commit=commit)
