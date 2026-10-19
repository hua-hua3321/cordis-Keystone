"""engine — 裁定期核验引擎（DOC-031 §7 第 3a 步 + 同族清零 + 本轮 diff 扫描节）。

流水线（§2.1 域③口径）：
  裁定期解析 → 目标节 grep 自证 → 测试义务逐号对账 → 同族清零（模式 grep）
  → 本轮 diff 新引入面扫描（B8 必填节）

三种裁定期输入（首版形态，U-03 期式格式的落地面）：
①期式行："R-Gxx（P1·已执行）"——ID + 严重度 + 状态三段式；
②无编号降级："（P2·待修）"裸期式——id=None，自证键降级为发现文本头；
③修复单主体降级：git 提交主题 "fix(scope): <ID>——描述"——fix 前缀即
  "已修"声明（真实收敛记录的第一载体）。

自证口径（可机械复核的最小闭环；审核单11-01 收紧）：已关闭条目的自证键
总命中 ≥ min_self_evidence（缺省 2），**且至少 1 次来自 doc 之外的落文面
（evidence_roots/台账）**——只改裁定期文档自身不构成自证。

已知盲区（如实声明，FV10-02）：纯散文、无编号、doc 外也无落文痕迹的
"已修"声明，只能以降级告警面（findings.prose_closed_claims）列出不充当
证据；其是否真修须人工核——本引擎不把不可机械验证的声称包装成通过。

同族清零（机械化规则）：修复单每条可标缺陷类标签；收口判定前对每个
被引用缺陷类执行其模式 grep，计数 > 0 即 fail 并列出位置——不论该类
是否已全部关闭（已关闭类残留 = 清债不实，同 FAIL）。

修复后扇出（TK-central-governance-0056，补 R37 的另一半）：R37/family_extract
只做「审核前注入当期未清偿族清单」；本引擎 `--family-spec`（可多次）再吃
「已修 pattern」规格（defect/fixed 正则 + scope/include + 豁免四必填），
全仓扇出成三态表（待修/已修/声明豁免），待修或过期豁免 > 0 即新增维度
`family_fanout` fail——未清零不得进审核轮。规格由
`engines/verdict_verify/family_fanout.py` 单源实现（本引擎不复制判定）。

报告 schema（要件③ + B8）：dims **基础三维** = `self_evidence` / `family_residue`
/ `diff_scan`（`diff_scan` 恒在，计数 = 本轮 diff 新引入违规数）；**条件增维** =
`test_obligations`（给了 `--tests-dir` 时插在索引 1）/ `family_fanout`（给了族
规格时追加）；信封顶层另有 `diff_scan` 必填节（与同名 dim 同源，`gc.REPORT_FIELDS`
的封闭校验只约束九个标准字段，故扩展节以信封同层输出）。
**未执行维度如实标注**（I-100）：缺 `--tests-dir` 时 `test_obligations`
**不入 dims**（禁把未跑记成 pass 计入聚合），改在信封顶层 `skipped_dims`
列明（含 `unverified_obligations` 计数）并走 stderr 告警行；无族规格时
`family_fanout` 维本就不产出、不参与聚合（它从未被当作 pass 计入，故无需标注）。

退出码：EXIT_CODE_FOR_VERDICT 单源映射；一切契约违反 raise
gc.ContractError，main() 单点 except 归 exit 2。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:  # 包模式
    from engines import commit_msg_gate as cmg
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import (EXIT_CODE_FOR_VERDICT,
                                                now_ts, rc)
    from engines.verdict_verify import family_fanout as ff
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines import commit_msg_gate as cmg
    from engines.lib import gate_contract as gc
    from engines.ratchet.probes._common import (EXIT_CODE_FOR_VERDICT,
                                                now_ts, rc)
    from engines.verdict_verify import family_fanout as ff

# ── 期式解析 ─────────────────────────────────────────────────────
# ID 形态：1-4 位大写前缀（可带代次数字）+ 至少一段连字符段
# （R-G01 / WB-01 / FV9-01 / TK-0017 均命中；纯词如 DOC 不命中——
#  真实收敛记录实测 FV9-01 形态，首版 "[A-Z]{1,4}-…" 漏检，此处放宽）
ID_RE = r"[A-Z]{1,4}[0-9]*-[A-Za-z0-9]*[0-9][A-Za-z0-9]*(?:-[A-Za-z0-9]*[0-9][A-Za-z0-9]*)*"
# 期式：[ID]（Px·状态）——ID 可缺席（无编号降级）；全半角括号/间隔号兼容
PERIOD_RE = re.compile(
    r"(?P<id>" + ID_RE + r")?\s*[（(]\s*(?P<sev>P[0-2])\s*[·•/]\s*"
    r"(?P<status>[^（）()]+?)\s*[）)]")

# 已关闭状态词表（strip 后精确匹配；未收录 = 未关闭/进行中）
CLOSED_STATUSES = frozenset({
    "已执行", "已修", "已修复", "已采纳", "已关闭", "已解决", "已落地",
})

# 修复单主体（git 主题）形态：<fix 前缀> 声明"已修"；非 fix 前缀无核验意义
COMMIT_FIX_RE = re.compile(
    r"^\s*fix(?:\([^)]*\))?\s*[:：]\s*(?P<body>.+)$")

# 测试义务标记：修复条目内 "义务:test_xxx" / "义务：test-xxx"
OBLIGATION_RE = re.compile(r"义务\s*[:：]\s*([A-Za-z0-9_.\-]+)")

# ── 缺陷类标签（同族清零的机械化面）─────────────────────────────
# 关键词组：裁定期文本中出现的标签词 → 归入缺陷类
FAMILY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "裸ValueError": ("裸 ValueError", "裸ValueError", "raise ValueError"),
    "断言父类假绿": ("assertRaises(ValueError)", "断言父类", "假绿"),
    "异常逃逸": ("异常逃逸",),
    "ReDoS": ("ReDoS", "正则回溯"),
    "TOCTOU": ("TOCTOU", "竞态窗口"),
    "注入": ("注入",),
    "路径逃逸": ("路径逃逸",),
}
# 可机械化 grep 的缺陷类 → 违规模式（其余类标注"无机械模式，人工面"）
FAMILY_PATTERNS: dict[str, str] = {
    "裸ValueError": r"raise\s+ValueError\b",
    "断言父类假绿": r"assertRaises\(\s*(?:ValueError|Exception)\s*\)",
    "注入": r"shell\s*=\s*True",
    "动态导入": r"importlib\.import_module\(|\b__import__\(",
}


def _finding(fid: str | None, severity: str | None, status: str,
             closed: bool, line_no: int, raw: str,
             desc: str) -> dict:
    return {"id": fid, "severity": severity, "status": status,
            "closed": closed, "line": line_no, "raw": raw, "desc": desc}


def parse_verdict_periods(text: str) -> list[dict]:
    """期式行解析（形态①②）。一行多个期式逐个产出；无期式的行跳过。"""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        for m in PERIOD_RE.finditer(line):
            status = m.group("status").strip()
            closed = status in CLOSED_STATUSES
            out.append(_finding(m.group("id"), m.group("sev"), status,
                                closed, no, line.strip(),
                                (m.group("id") or "") + line[:m.start()]))
    return out


def parse_commit_subjects(subjects: list[str], known_ids: set[str] | None
                          = None) -> tuple[list[dict], list[str]]:
    """修复单主体解析（形态③）：fix 前缀主题内的每个 ID = 一条已关闭
    声明（severity 未知记 None）；非 fix 前缀主题不产条目。

    known_ids（增补：审核单11-06）：裁定期已解析出的 ID 集——subject 里
    提取的 ID 必须先在裁定期 findings 出现才采信（防 UTF-8/HTTP-2 类
    协议词伪 ID 噪声混入修复声明面）；被滤除的 ID 返回给调用方存证。
    known_ids=None 时不过滤（独立调用方兼容面）。"""
    out, dropped = [], []
    for raw in subjects:
        m = COMMIT_FIX_RE.match(raw)
        if not m:
            continue
        body = m.group("body")
        ids = re.findall(ID_RE, body)
        if known_ids is not None:
            filtered = [i for i in ids if i in known_ids]
            dropped += [i for i in ids if i not in known_ids]
            ids = filtered
        if not ids:
            # fix 声明但无编号（或全部被滤）：降级为无编号条目（desc 即主体）
            out.append(_finding(None, None, "已修", True, 0, raw, body))
            continue
        for fid in ids:
            out.append(_finding(fid, None, "已修", True, 0, raw, body))
    return out, dropped


def self_evidence_key(f: dict) -> str:
    """条目自证键：有 ID 用 ID；无编号降级用发现文本头（前 12 非空白字符）。
    键为空 = 无可自证面（直接算缺口）。"""
    if f["id"]:
        return f["id"]
    head = "".join(f["desc"].split())[:12]
    return head


def self_evidence_gaps(findings: list[dict], corpus: str,
                       external: str = "", min_count: int = 2
                       ) -> list[dict]:
    """已关闭条目的落文自证对账（审核单11-01：语料与落文面分离）。

    双重判据，缺一即缺口：
    ①总命中（corpus + external）≥ min_count；
    ②**至少 1 次命中来自 doc 之外的落文面（external：evidence_roots/
       台账等）**——只改裁定期文档自身（把 ID 写两遍）不再构成自证，
       封死"doc 内自满足"绕过。
    未关闭条目不对账（未声称已修，无欠账可言）。"""
    if min_count < 1:
        raise gc.ContractError(f"min_count 须 ≥1，得到 {min_count}")
    gaps = []
    for f in findings:
        if not f["closed"]:
            continue
        key = self_evidence_key(f)
        if not key:
            gaps.append({**f, "evidence_key": "", "count": 0,
                         "external_count": 0})
            continue
        rx = re.compile(re.escape(key))
        count = len(rx.findall(corpus)) + len(rx.findall(external))
        external_count = len(rx.findall(external))
        if count < min_count or external_count < 1:
            gaps.append({**f, "evidence_key": key, "count": count,
                         "external_count": external_count})
    return gaps


def _obligation_pairs(findings: list[dict]) -> list[tuple[dict, str]]:
    """（finding, 义务名）配对——义务提取的**唯一内部点**（R24 单源）。"""
    pairs: list[tuple[dict, str]] = []
    for f in findings:
        for name in OBLIGATION_RE.findall(f["raw"]):
            pairs.append((f, name))
    return pairs


def obligation_names(findings: list[dict]) -> list[str]:
    """提取 findings 中全部「义务:NAME」标记名（**单一提取点**，R24 单源）。

    I-100：义务名提取此前内联在 `obligation_gaps` 内，导致「该维未执行」
    时无法报出未对账的义务条数。提为独立函数后，`obligation_gaps` 与
    `run_verification` 的 `skipped_dims` 标注共同消费同一提取口径。
    """
    return [name for _, name in _obligation_pairs(findings)]


def obligation_gaps(findings: list[dict], tests_dir: Path | None) -> list[dict]:
    """测试义务逐号对账：条目带"义务:NAME"标记的，NAME 必须能在 tests_dir
    下的任一测试文件文本中命中；命中不了 = 义务缺口。tests_dir 为 None
    时**本函数**返空（该面未对账）——调用方 `run_verification` 负责把
    「未执行」如实标注进信封 `skipped_dims`（I-100：禁把未跑记成 pass，
    也禁在 dim 层虚报 0=pass 计入聚合）。"""
    pairs = _obligation_pairs(findings)
    if not pairs or tests_dir is None:
        return []
    corpus = _read_corpus_tree(tests_dir)
    missing = []
    for f, name in pairs:
        if not re.search(re.escape(name), corpus):
            missing.append({"id": f["id"], "obligation": name,
                            "line": f["line"]})
    return missing


def _content_fingerprint(text: str) -> str:
    """WB13-03：doc 正文规范化指纹（去全部空白后内容哈希）——硬链接/普通
    副本换目录喂回来时路径排除失效，按内容排除兜底。"""
    return gc.content_hash("".join(text.split()))


def _read_corpus_tree(root: Path, exclude: set[Path] | None = None,
                      exclude_fps: set[str] | None = None) -> str:
    """递归读目录全部文本（utf-8，坏字节容错替换——对账语料不做解码
    拒判，目标文件级契约由各探针自己守）。exclude：与裁定期文档同源的
    文件不入落文面（审核单12-02②，路径级）；exclude_fps：与裁定期文档
    正文同文的文件不入落文面（WB13-03，内容指纹级——硬链接/副本排除）。"""
    root = Path(root)
    if not root.is_dir():
        raise gc.ContractError(f"对账目录不存在或非目录：{root}")
    chunks = []
    for p in sorted(root.rglob("*")):
        if not (p.is_file() and p.resolve() not in (exclude or set())):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if _content_fingerprint(text) in (exclude_fps or set()):
            continue  # WB13-03：同文副本/硬链接不算落文面
        chunks.append(text)
    return "\n".join(chunks)


def classify_families(text: str) -> dict[str, int]:
    """缺陷类标签识别：文本 → {缺陷类: 命中数}（关键词组任一命中即计）。"""
    hits: dict[str, int] = {}
    for fam, kws in FAMILY_KEYWORDS.items():
        n = sum(text.count(kw) for kw in kws)
        if n:
            hits[fam] = n
    return hits


# 测试专属族：违规只存在于测试文件（审核单11-05 裁定，核验员维持）
TEST_ONLY_FAMILIES = frozenset({"断言父类假绿"})


def _family_allows(family: str, path: Path) -> bool:
    """族定向排除面（单源；family_grep 与 diff_scan 共用，审核单12-05/06）：
    - .tools/.git 依赖面一律排除；
    - TK-sharpautocode-0016：非生产代码面排除——tmp/（运行产物）、
      vendor/（第三方依赖树）、.governance/（治理配置 + 引擎只读部署
      副本，pack 分发产物会携带同模式字面量）。中央库自身生产位
      engines/ 不受影响； SharpAutoCode 实测 14 命中 = tmp×7+vendor×4
      +.governance/pack×3、src/ 为 0 ⇒ 不排除则同族清零恒 fail。
    - 测试文件归属判定走 cmg.is_test_path 结构判定单源（FV11-01：
      foo_test.py 等 _test 后缀形态不再漏排）；
    - 测试专属族只扫测试文件；生产族排除测试文件。"""
    rel = Path(path).as_posix()
    if ("/.tools/" in f"/{rel}" or "/.git/" in f"/{rel}"
            or "/.worktrees/" in f"/{rel}"):
        return False
    if ("/tmp/" in f"/{rel}" or "/vendor/" in f"/{rel}"
            or "/.governance/" in f"/{rel}"):
        return False
    is_test = cmg.is_test_path(str(path))
    if family in TEST_ONLY_FAMILIES:
        return is_test
    return not is_test


def family_grep(family: str, code_root: Path) -> list[str]:
    """缺陷类模式 grep：返回 "相对路径:行号: 行文本" 位置列表。
    无机械模式的类返回 []（由调用方标注人工面）。"""
    pattern = FAMILY_PATTERNS.get(family)
    if not pattern:
        return []
    rx = re.compile(pattern)
    root = Path(code_root)
    if not root.is_dir():
        raise gc.ContractError(f"扫描根不存在或非目录：{root}")
    hits = []
    for p in sorted(root.rglob("*.py")):
        if not _family_allows(family, p):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise gc.ContractError(f"扫描目标非 UTF-8：{p}") from None
        except OSError as e:
            # P1-1（wt-G8 合流审核）：悬空软链等不可读目标此前裸 traceback
            # exit 1（被误读为实质裁定）——归 ContractError，main() 统一归 2
            # （对齐 0044④「一切异常归 2」口径）
            raise gc.ContractError(f"扫描目标不可读：{p}（{e}）") from None
        for no, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{p.relative_to(root)}:{no}: {line.strip()}")
    return hits


def family_residue(families: dict[str, int], code_root: Path) -> dict:
    """同族清零（B5）：被引用的每个缺陷类执行模式 grep。
    计数 > 0 即违例（不论该类是否已全部关闭——已关闭类残留 = 清债不实）。
    返回 {hits: {family: [位置]}, mechanical: {family: bool}}。"""
    hits: dict[str, list[str]] = {}
    mechanical: dict[str, bool] = {}
    for fam in families:
        pos = family_grep(fam, code_root)
        mechanical[fam] = fam in FAMILY_PATTERNS
        if pos:
            hits[fam] = pos
    return {"hits": hits, "mechanical": mechanical}


def _dequote_diff_path(path: str) -> str:
    """WB13-05：git diff 对非 ASCII 路径默认 core.quotepath=true 输出
    带引号转义形态（'"b/docs/\\346.."'）——去引号并解 \\NNN 八进制转义，
    使 endswith('.py') 判定不再漏扫。非引号形态原样返回。"""
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        body = path[1:-1]
        try:
            return body.encode("latin-1").decode("unicode_escape") \
                .encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return body
    return path


def diff_scan_section(diff_text: str, changed_files: list[str]) -> dict:
    """B8：本轮 diff 新引入面扫描（核验必填节）。对修复 diff 本身做
    新洞模式扫描——只看新增行（+ 开头，排除 +++ 文件头）。
    返回 {files, added_lines, new_violations: [{family, location}]}。"""
    new_viol = []
    added = 0  # 口径：仅 .py 新增行（字段名沿用 added_lines，B8 契约注）
    compiled = [(fam, re.compile(pat))
                for fam, pat in FAMILY_PATTERNS.items()]
    current_file = ""
    for no, line in enumerate(diff_text.splitlines(), 1):
        if line.startswith("+++ b/"):
            current_file = line[len("+++ b/"):].strip()
            continue
        if line.startswith('+++ "'):
            # WB13-05：quotepath 引号形态（'+++"b/docs/\\346.."'）同样解析，
            # 非 ASCII 路径新增行不再整文件漏扫
            current_file = _dequote_diff_path(line[4:].strip()) \
                .removeprefix("b/")
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        # 审核单12-05：与 family_residue 口径统一——仅 .py 新增行入扫，
        # 族定向排除面共用 _family_allows（tests/docs 行不计，合法
        # importlib/markdown 示例不再常态红门）
        if not current_file.endswith(".py"):
            continue
        # FV12-01：added_lines 与违规面同口径——tests/*.py 行不计入任何
        # 扫描指标（生产面行数统计）
        if cmg.is_test_path(current_file):
            continue
        added += 1
        # 审核单11-02①：直接对全量 FAMILY_PATTERNS re.search——删关键词
        # 前置门控（classify_families 词面≠违规面，shell=True 曾漏检）
        for fam, rx in compiled:
            if not _family_allows(fam, Path(current_file)):
                continue
            if rx.search(line):
                new_viol.append({"family": fam, "location":
                                 f"{current_file}:+{no}"})
    return {"files": changed_files, "added_lines": added,
            "added_lines_scope": "生产面 .py 新增行（tests/docs 行不计，"
            "FV12-01 口径统一）",
            "new_violations": new_viol}


def run_verification(doc_texts: list[str], subjects: list[str],
                     code_root: Path, tests_dir: Path | None,
                     diff_text: str = "", changed_files: list[str] | None
                     = None, min_self_evidence: int = 2,
                     evidence_roots: list[Path] | None = None,
                     doc_paths: list[Path] | None = None,
                     family_specs: list[Path] | None = None) -> dict:
    """主流水线：解析→自证→义务→同族→diff 节，产出 {report, findings,
    diff_scan} 信封。dims 计数语义：cur > base(0) = fail。

    evidence_roots：自证语料的落文面扩展（目录树全文）——修复单主体的
    落文目标是全仓（回归测试/模块注释/文档），不只审核文档；缺省仅用
    doc_texts 自身。审核单12-02 加固：①实际使用的 roots 逐个存证于
    findings.evidence_roots_used（可复核取证面）；②与 doc_paths 同源
    （同文件/为其所在目录）的 root 或 root 下同源文件不计 external——
    防把裁定期文档换个目录再当"落文面"喂回来。**信任面边界（如实
    声明）**：evidence-root 由调用方注入，其内容可信性属调用方责任，
    引擎只保证取证面可复核与同源排除。"""
    findings = parse_verdict_periods("\n".join(doc_texts))
    known_ids = {f["id"] for f in findings if f["id"]}
    subjects_parsed, dropped_ids = parse_commit_subjects(subjects, known_ids)
    findings += subjects_parsed
    corpus = "\n".join(doc_texts)
    # 审核单11-01：external 只含 doc 之外的落文面——doc 内自满足不再算自证
    # 审核单12-02：roots 存证 + 与裁定期文档同源的 root/文件排除
    doc_resolved = {Path(x).resolve() for x in (doc_paths or [])}
    # WB13-03：同源排除补内容指纹维——路径比对对硬链接/普通副本失效
    doc_fps = {_content_fingerprint(x) for x in doc_texts}
    used_roots: list[str] = []
    chunks: list[str] = []
    for r in (evidence_roots or []):
        rr = Path(r).resolve()
        if rr in doc_resolved or any(
                dr.is_relative_to(rr) or rr.is_relative_to(dr)
                for dr in doc_resolved):
            continue  # 与裁定期文档同源：不算落文面
        used_roots.append(str(rr))
        chunks.append("\n" + _read_corpus_tree(rr, exclude=doc_resolved,
                                                exclude_fps=doc_fps))
    external = "".join(chunks)
    gaps = self_evidence_gaps(findings, corpus, external=external,
                              min_count=min_self_evidence)
    obl_names = obligation_names(findings)
    missing = obligation_gaps(findings, tests_dir)
    fams = classify_families(corpus + "\n" + "\n".join(subjects))
    residue = family_residue(fams, code_root) if fams else {
        "hits": {}, "mechanical": {}}
    scan = diff_scan_section(diff_text, changed_files or [])
    # TK-central-governance-0056：修复后「同族扇出」——family_specs 每条给出
    # 已修 pattern（defect/fixed 正则 + 豁免声明），全仓扇出后三态表判定；
    # 未清零（待修/过期豁免）即 fail，未清零不得进审核轮。
    fanout_results: list[dict] = []
    fanout_bad = 0
    for spec_path in (family_specs or []):
        spec = ff.load_spec(Path(spec_path))
        res = ff.fanout(code_root, spec)
        fanout_issues = ff.issues_from(res)
        fanout_bad += len(fanout_issues)
        fanout_results.append({
            "spec": str(spec_path), "family": res["family"],
            "defect": res["defect"], "fixed": res["fixed"],
            "counts": res["counts"], "rows": res["rows"],
            "waivers_expired": res["waivers_expired"],
            "waivers_stale": res["waivers_stale"],
            "issues": fanout_issues,
        })
    # FV10-02 降级告警面：无锚散文"已修"声明（不可机械自证，弱键依赖
    # 文本头命中）——如实列出不充当证据
    prose_claims = [f for f in findings if f["closed"] and not f["id"]]

    dims = [
        _count_dim("self_evidence", len(gaps)),
        _count_dim("family_residue",
                   sum(len(v) for v in residue["hits"].values())),
        # 审核单11-02②：diff 新引入面计入聚合——非零即非 pass
        _count_dim("diff_scan", len(scan["new_violations"])),
    ]
    # I-100：测试义务对账**未执行**（无 tests_dir）时不加该维——原实现无条件
    # 追加使 current=0 被计成 pass，聚合 verdict 对「未跑」假绿。未执行改为
    # 信封 skipped_dims 如实标注（与下方 family_fanout 同法：未接入不虚报 0
    # 通过）。注意：dim 层是闭合四键且 aggregate_verdict 不接受 skip，故「未
    # 跑」只能在信封层表达。
    skipped_dims: list[dict] = []
    if tests_dir is None:
        skipped_dims.append({
            "name": "test_obligations",
            "reason": "未提供 tests_dir（--tests-dir）——测试义务对账未执行，"
                      "本维不计入聚合",
            "unverified_obligations": len(obl_names),
        })
    else:
        dims.insert(1, _count_dim("test_obligations", len(missing)))
    if fanout_results:
        # 只在给了族规格时加维（无规格 = 该面未接入，不虚报 0 通过）
        dims.append(_count_dim("family_fanout", fanout_bad))
    ts = now_ts()
    report = gc.make_report(
        gate="verdict_verify", probe="engine", dims=dims,
        verdict=gc.aggregate_verdict([d["verdict"] for d in dims]),
        baseline_ref=gc.content_hash(corpus), ts=ts)
    # findings/diff_scan 是报告级扩展节：标准九字段 schema 封闭（要件③），
    # 扩展信息以信封同层输出，validate_report 仍可对 report 键独立校验
    envelope = {
        "report": report,
        "findings": {
            "total": len(findings),
            "closed": sum(1 for f in findings if f["closed"]),
            "self_evidence_gaps": gaps,
            "test_obligation_gaps": missing,
            "families": fams,
            "family_hits": residue["hits"],
            "family_mechanical": residue["mechanical"],
            "subject_ids_dropped": dropped_ids,
            "evidence_roots_used": used_roots,
            "prose_closed_claims": [f["desc"][:40] for f in prose_claims],
        },
        "diff_scan": scan,
        "family_fanout": fanout_results,
        # I-100：未执行的维度如实标注在此（信封层；dim 层是闭合四键且
        # aggregate_verdict 不接受 skip）。空列表 = 无未执行维度。
        "skipped_dims": skipped_dims,
    }
    return envelope


def _count_dim(name: str, count: int) -> dict:
    """计数维（基线 0）：cur > 0 = fail。走 ratchet_core.compare_dim
    单源，不经手比较语义。"""
    return rc.compare_dim(name, "count", count, 0)


def main(argv: list[str] | None = None) -> int:
    """CLI：--doc / --subjects-file 可多次；单点 except ContractError 归 2。"""
    ap = argparse.ArgumentParser(description="裁定期核验引擎（DOC-031 3a）")
    ap.add_argument("--doc", action="append", default=[],
                    help="裁定期语料文档（可多次）")
    ap.add_argument("--subjects-file", action="append", default=[],
                    help="修复单主体清单文件（每行一条 git 主题；可多次）")
    ap.add_argument("--code-root", default=".",
                    help="同族清零模式 grep 的扫描根")
    ap.add_argument("--tests-dir", default=None,
                    help="测试义务对账目录（缺省跳过该项对账）")
    ap.add_argument("--diff-file", default=None,
                    help="本轮 diff 文件（B8 新引入面扫描；缺省空 diff）")
    ap.add_argument("--evidence-root", action="append", default=[],
                    help="自证语料落文面扩展目录（可多次；修复单主体对全仓落文对账）")
    ap.add_argument("--family-spec", action="append", default=[],
                    help="缺陷族扇出规格 JSON（可多次，0056）：修复后同族清零核查，"
                         "待修/过期豁免 >0 即 fail")
    args = ap.parse_args(argv)
    try:
        try:
            docs = [Path(p).read_text(encoding="utf-8") for p in args.doc]
        except (OSError, UnicodeDecodeError) as exc:
            # 输入文件不可读（含非 UTF-8 解码失败）= 配置错误，归契约
            # 异常后统一 error 语义（双审 R1 P2-1：UnicodeDecodeError 是
            # ValueError 非 OSError，不并入即裸 traceback）
            raise gc.ContractError(f"输入文档不可读：{exc}") from exc
        try:
            subjects = []
            for p in args.subjects_file:
                subjects += [ln.strip() for ln in
                             Path(p).read_text(encoding="utf-8").splitlines()
                             if ln.strip()]
            # 0044④：--subjects-file/--diff-file 与 --doc 同口径——文件
            # 缺失/不可读归 ContractError（exit 2），不裸 FileNotFoundError
            # （exit 1 违反要件①「一切异常归 2」）
            diff_text = (Path(args.diff_file).read_text(encoding="utf-8")
                         if args.diff_file else "")
        except (OSError, UnicodeDecodeError) as exc:
            # 双审 R1 P2-1：与 --doc 同型——非 UTF-8 解码失败同归契约异常
            raise gc.ContractError(f"输入文件不可读：{exc}") from exc
        envelope = run_verification(
            docs, subjects, Path(args.code_root),
            Path(args.tests_dir) if args.tests_dir else None,
            diff_text=diff_text,
            evidence_roots=[Path(p) for p in args.evidence_root],
            doc_paths=[Path(p) for p in args.doc],
            family_specs=[Path(p) for p in args.family_spec])
    except gc.ContractError as exc:
        # 0044⑤：错误行走 stderr（不合 §2.2 schema 的三键 JSON 不占
        # stdout——与 ratchet.engine 口径一致，stdout 只出一行合法报告）
        print(f"verdict_verify exit 2：{exc}", file=sys.stderr)
        return gc.EXIT_ERROR
    # I-100：未执行维度向 stderr 打印可见告警行（不占 stdout——stdout 仍只
    # 出一行合法 JSON）。告警置于 stdout 打印之前，只走 stderr。
    for sk in envelope.get("skipped_dims", []):
        print(f"verdict_verify 告警：维度 {sk['name']} 未执行——"
              f"{sk['reason']}", file=sys.stderr)
    print(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
    return EXIT_CODE_FOR_VERDICT[envelope["report"]["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
