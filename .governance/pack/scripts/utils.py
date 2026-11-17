#!/usr/bin/env python3
# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""中央治理库共享工具库"""

import errno as _errno
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# ── 扫描面豁免（P0-2 / DOC-090 / TK-central-governance-0094）──────────
# gitignored 运行时产物与「记录面」不得进入检查器扫描面：否则
# `outputs/` 里临时探针会改变 id-refs/link-integrity/apply-contract 判定
# （2026-10-17 实测：审计报告写入 outputs/ 使裸引用计数 41→63），
# 且证据 log/记录文件会被当成正文（造成"闸自己弄红自己"）。
RUNTIME_SCAN_EXCLUDE_DIRS = frozenset({
    "outputs", "logs", "build", "dist", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".worktrees", ".eggs", "site-packages",
})
RECORD_FACE_PREFIXES = ("governance/inbox/evidence/",)


def git_ignored_set(root, rel_paths) -> set[str]:
    """批量求 `git check-ignore` 命中集（相对 root 的 posix 路径）。

    检查器扫描面必须与 .gitignore 同步：`scripts/_*.py`（临时审计脚本）、
    `scripts/distill-progress.json`（运行游标）这类**单文件** gitignored 产物
    无法用目录名排除，否则临时文件会改变判定（非 hermetic）。
    一次 `check-ignore --stdin -z` 批调，避免逐文件 spawn。
    """
    rels = []
    for p in rel_paths:
        r = str(p).replace("\\", "/")
        rels.append(r[2:] if r.startswith("./") else r)
    if not rels:
        return set()
    import subprocess
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin", "-z"],
            input="\0".join(rels), capture_output=True, text=True)
    except OSError:
        return set()
    if proc.returncode not in (0, 1):
        return set()
    return {p for p in proc.stdout.split("\0") if p}


def is_runtime_or_record_face(rel_path) -> bool:
    """相对仓根路径是否属运行时产物/记录面（检查器扫描面统一豁免）。"""
    rel = str(rel_path).replace("\\", "/").strip("/")
    parts = rel.split("/")
    if any(part in RUNTIME_SCAN_EXCLUDE_DIRS or part.startswith(".")
           for part in parts):
        return True
    return any(rel == p.rstrip("/") or rel.startswith(p)
               for p in RECORD_FACE_PREFIXES)

# ── 路径常量 ──────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = ROOT / "rules" / "common"
CANDIDATES_DIR = ROOT / "candidates"
ARCHIVE_DIR = ROOT / "archive"
# 候选号已消费判定源（TK-cognitive-tree-csharp-0012）：归档候选 stem + 归档正式规则
# promoted_from——活池与 LANG_DIRS 之外的另两源；均可 patch（测试隔离纪律，plan 隔离声明）
ARCHIVE_CANDIDATES_DIR = ARCHIVE_DIR / "candidates"
ARCHIVE_RULES_DIR = ARCHIVE_DIR / "rules"
GOVERNANCE_DIR = ROOT / "governance"
FEEDBACK_DIR = GOVERNANCE_DIR / "feedback"
ACTIVE_PROJECTS_FILE = GOVERNANCE_DIR / "active-projects.json"

# 语言 → 规则目录映射（单一真相源）。
# common/ 已有规则；语言目录预留（暂空），由 bootstrap-project 创建。
LANG_DIRS = {
    "common": RULES_DIR,
    "dotnet": ROOT / "rules" / "dotnet",
    "python": ROOT / "rules" / "python",
    "ts-js": ROOT / "rules" / "ts-js",
    "go": ROOT / "rules" / "go",
}

# 语言 → 规则 ID 前缀映射（与 skill-matrix.json 的 rules_prefix 一致）
# common=R, dotnet=D, python=P, ts-js=T, go=G
LANG_PREFIXES = {
    "common": "R",
    "dotnet": "D",
    "python": "P",
    "ts-js": "T",
    "go": "G",
}

# 时区
TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
NOW = datetime.now(TZ)


# ── 已知缺失声明（check-link-integrity / check-doc-consistency 共用单一真源）──
#
# 文档引用一个**确实不存在**的路径，未必是漂移。三类合法缺席：
#   ① 计划中 / 项目侧 —— 靠引用所在行的文字标记识别，判据在 check-link-integrity
#      的 PLANNED_MARKERS / PROJECT_QUALIFIERS；
#   ② **已登记缺失** —— 路径确实不该存在，且已作为缺陷登记在台账（`docs/ISSUES.md`）。
#      这是"记录缺陷"与"错字引用"的分水岭：台账必须能指名幽灵路径，否则一登记
#      就把自己标红（2026-09-18 `docs/ISSUES.md` 首建即撞上，promote-check.py）。
#
# 用**声明式**而非行内标记：一条声明覆盖整篇文档的若干路径，且可反向校验
# ——声明里若出现**实际存在**的路径，说明缺陷已修而声明未撤，属陈旧声明，报红。
# 形如：<!-- known-missing: scripts/a.py, crone/b.sh | 见 ISSUES.md I-007 -->
KNOWN_MISSING_DECL = re.compile(r"<!--\s*known-missing:(.*?)-->", re.S)


def norm_ref_path(p: str) -> str:
    """引用路径归一：去空白、去反引号、去 `./` 前缀。两个检查器共用同一口径。"""
    return p.strip().strip("`").lstrip("./").strip()


def is_declared_missing(ref: str, declared: set[str]) -> bool:
    """`ref` 是否落在 known-missing 声明内。

    匹配宽容度：归一后**相等**，或一方是另一方的**路径后缀**（限定 `"/"` 边界，
    避免 `check-a.py` 命中 `check-ab.py`）。**方向必须双向**：两个检查器拿到的
    引用形态不同——check-link-integrity 的 `REF_TARGETS` 捕完整相对路径
    （`scripts/x.py`），check-doc-consistency 的正则只捕文件名（`x.py`，
    `scripts/` 是字面量）。只写一个方向就会出现"清了一边、另一边还红"。
    """
    r = norm_ref_path(ref)
    if not r:
        return False
    for d in declared:
        dn = norm_ref_path(d)
        if not dn:
            continue
        if r == dn or r.endswith("/" + dn) or dn.endswith("/" + r):
            return True
    return False


# ── 声明抽取的公共前置：排除「讲机制的示例」 ──────────────────
#
# 声明是**注释形态**（形如 `<!-- 名称: 值 -->`，本文件与各检查器共 5 种）。但文档在
# **讲这套机制**时，会把声明形态**逐字写出来**当例子。抽取前若不排除，示例会被当成
# 真声明读走 —— 2026-09-18 实测活实例：`CHANGELOG.md` 与
# `dsh-harness/skills/central-governance-bootstrap/SKILL.md` 的机制说明段，各自凭空
# 获得了一份本地编号豁免声明（后者还在受检面内，见 docs/ISSUES.md 的对应条目）。
#
# 判定沿用本仓既有的「示例」约定（`scan_text` 一直这么判围栏）：
#   ① 围栏代码块内（``` … ```）；
#   ② 行内代码内（一对反引号之间）—— 讲机制时逐字写声明，标准写法就是行内代码。
# ⚠️ 只判**声明注释整体**是否落在示例区，**不**判注释内部是否带反引号：
#    `known-missing` 的路径允许写成 ``scripts/x.py``（见 norm_ref_path 的去反引号口径），
#    把内部反引号也当示例会毁掉该合法用法。

FENCED_BLOCK = re.compile(r"```.*?```", re.S)


def mask_fenced_blocks(text: str) -> str:
    """把围栏代码块的内容替换为**等长空白**（保留换行）。

    与长度保持一致，是为了让掩码后文本里的匹配位置能直接对回原文。
    """
    return FENCED_BLOCK.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def is_example_span(text: str, pos: int) -> bool:
    """`pos` 处是否落在**行内代码**内。

    判据：该行内 `pos` 之前有**奇数个**反引号 ⇒ 处在某一对反引号之间。
    """
    line_start = text.rfind("\n", 0, pos) + 1
    return text.count("`", line_start, pos) % 2 == 1


def declaration_spans(text: str, pattern: "re.Pattern[str]"):
    """枚举声明匹配，**跳过示例区**（围栏代码块内 / 行内代码内）。

    各检查器的声明抽取一律经此入口，避免"同一语义、两套口径"（围栏判了、行内没判）。
    """
    masked = mask_fenced_blocks(text)
    for m in pattern.finditer(masked):
        if is_example_span(masked, m.start()):
            continue
        yield m


def parse_known_missing(text: str) -> set[str]:
    """解析文档里的 `<!-- known-missing: 路径[, 路径…] | 理由 -->`，返回路径集合。

    分隔符 `|` 之后是理由（自由文本，不参与解析）。可写多条声明，取并集。
    示例区（围栏 / 行内代码）里的声明形态**不算声明**，见 declaration_spans。
    """
    paths: set[str] = set()
    for m in declaration_spans(text, KNOWN_MISSING_DECL):
        body = m.group(1).split("|", 1)[0]
        for item in body.split(","):
            item = item.strip().strip("`")
            if item:
                paths.add(item)
    return paths


# ── 语言工具 ──────────────────────────────────────────────

def detect_project_language(projects: list[dict], project_name: str) -> str:
    """从项目列表查项目语言，默认 common"""
    for p in projects:
        if p["name"] == project_name:
            return p.get("language", "common")
    return "common"

def prefix_from_lang(lang: str) -> str:
    return LANG_PREFIXES.get(lang, "R")


# ── 规则 ID 管理 ──────────────────────────────────────────

def next_rule_id(language: str = "common") -> str:
    """生成下一个正式规则 ID（language 决定前缀和目录）

    兼容两种文件名：`R00-name.md`（前缀式）和 `00-name.md`（纯数字式）。
    """
    prefix = prefix_from_lang(language)
    lang_dir = LANG_DIRS.get(language, RULES_DIR / "common")
    nums = []
    for p in lang_dir.glob("*.md"):
        # 前缀式：R00-name
        m = re.match(rf"^{prefix}(\d+)-", p.stem)
        if m:
            nums.append(int(m.group(1)))
            continue
        # 纯数字式：00-name
        m = re.match(r"^(\d+)-", p.stem)
        if m:
            nums.append(int(m.group(1)))
    return f"{prefix}{max(nums) + 1:02d}" if nums else f"{prefix}{1:02d}"

_CANDIDATE_NUM_FROM_STEM = re.compile(r"^C(\d+)")
_PROMOTED_FROM_C = re.compile(r"^C\d{2,}")  # 与 governance.py promoted_from 校验同口径（前缀匹配，无 $）


def _promoted_from_candidate_numbers(dirs) -> set[int]:
    """从规则目录集合提取 promoted_from 声明的候选号（仅 ^C\d{2,} 前缀形态；manual 不占号）。

    frontmatter 损坏/缺失的文件跳过不崩（TK-cognitive-tree-csharp-0012 用例 11）。
    """
    nums: set[int] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for p in d.glob("*.md"):
            try:
                fm = parse_frontmatter(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 —— 损坏 frontmatter 跳过不崩（用例 11）
                continue
            pf = str(fm.get("promoted_from") or "")
            m = re.match(r"^C(\d{2,})", pf)
            if m:
                nums.add(int(m.group(1)))
    return nums


def consumed_candidate_ids() -> set[int]:
    """全部已消费候选号（四源并集，TK-cognitive-tree-csharp-0012）。

    ① 活池 candidates/*.md stem；② archive/candidates/*.md stem；
    ③ rules/{LANG_DIRS}/* frontmatter promoted_from（C 开头者）；
    ④ archive/rules/* frontmatter promoted_from（退役正式规则，防御性并入）。
    单调增长：编号只消费不回收；全部源路径为模块常量、可注入（测试隔离纪律）。
    """
    nums: set[int] = set()
    for d in (CANDIDATES_DIR, ARCHIVE_CANDIDATES_DIR):
        if d.is_dir():
            for p in d.glob("*.md"):
                m = _CANDIDATE_NUM_FROM_STEM.match(p.stem)
                if m:
                    nums.add(int(m.group(1)))
    nums |= _promoted_from_candidate_numbers([*LANG_DIRS.values(), ARCHIVE_RULES_DIR])
    return nums


def next_candidate_id(scope: str = "cross-project") -> str:
    """生成下一个候选规则 ID（C01, C02...）

    编号区间策略（2026-10-08 新口径，与 SCHEMA §候选编号区间策略一致）：
    - 编号段已突破 199（现池含三位段跨项目候选）——cross/single 共用
      同一递增序列，取全池 max+1
    - scope 真源在 frontmatter 的 scope 字段，编号段不承载 scope 语义
    - scope 参数保留兼容已忽略（调用方语义标记，不影响编号）

    TK-cognitive-tree-csharp-0012（2026-11-15）：判定源从活池单源扩为
    四源并集（consumed_candidate_ids）——候选晋升/归档离池后编号不再被
    复用（活体实证：C224-C230 晋升后重投被复用 C224/C225 撞号）。编号
    空洞不回填（分配恒 max+1）。
    """
    nums = consumed_candidate_ids()
    next_num = (max(nums) + 1) if nums else 1
    return f"C{next_num:02d}"  # 两位最小宽度（三位段自然扩展）

# ── 候选规则读写 ──────────────────────────────────────────

def list_candidates() -> list[dict]:
    result = []
    for p in sorted(CANDIDATES_DIR.glob("*.md")):
        if p.name == ".gitkeep":
            continue
        text = p.read_text(encoding="utf-8")
        data = parse_frontmatter(text)
        result.append(data | {"file": p.name, "path": p})
    return result

def write_candidate(rule_id: str, data: dict):
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", data.get("name", "").lower()).strip("-")
    filename = f"{rule_id}-{slug}.md"
    filepath = CANDIDATES_DIR / filename
    content = format_candidate_md(rule_id, data)
    filepath.write_text(content, encoding="utf-8")
    return filename


# ── 正式规则读写（递归所有语言目录）──────────────────────

def list_rules(language: Optional[str] = None) -> list[dict]:
    """列出所有正式规则。language=None 则列出全部。"""
    result = []
    dirs_to_scan = [LANG_DIRS[language]] if language else LANG_DIRS.values()
    for d in dirs_to_scan:
        if not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            if p.name == ".gitkeep":
                continue
            text = p.read_text(encoding="utf-8")
            data = parse_frontmatter(text)
            # ID 优先从 frontmatter 读；fallback 到文件名（兼容 R00-name 和 00-name 两种）
            if not data.get("id"):
                m = re.match(r"^([A-Z]\d+)-", p.stem) or re.match(r"^(\d+)-", p.stem)
                if m:
                    data["id"] = m.group(1) if m.group(1)[0].isalpha() else f"R{int(m.group(1)):02d}"
            data["name"] = data.get("name", p.stem)
            # 从 > 来源: 行获取 source_projects
            source_m = re.search(r">\s*来源[：:]\s*(.+)", text)
            if source_m:
                data["source_projects"] = source_m.group(1).strip()
            # 从所属目录判断语言
            parent_lang = {v: k for k, v in LANG_DIRS.items()}.get(p.parent)
            data["language"] = parent_lang or "common"
            result.append(data | {"file": p.name, "path": p})
    return result


# ── 项目扫描 ──────────────────────────────────────────────

def load_active_projects(registry_path=None) -> list[dict]:
    """加载项目注册表（TK-central-governance-0019：fail-loud 校验）。
    registry_path 可注入（测试/多根形态）。

    校验（坏行点名 SystemExit 拒收，消除 notice 漏投/崩账/check-sync 失配
    三环节静默吞掉）：name 必填 str；path 必填 str（不存在仅告警不拒——
    注册先行目录后建的合法形态）；language ∈ LANG_DIRS∪{common}；
    agents_file/type 如存在须为 str。
    submit/notice/check-sync/bootstrap 全部经本入口加载。
    """
    reg = Path(registry_path) if registry_path else ACTIVE_PROJECTS_FILE
    if not reg.exists():
        # R9-P1-2：缺注册表 → SystemExit（原 [] 返回被 notice 广播吞成
        # 「静默零目标假成功」——fail-loud）
        raise SystemExit(f"❌ 项目注册表不存在：{reg}——请先修复/注册")
    try:
        data = json.loads(reg.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(
            f"❌ 注册表 {reg} 解析失败（{e}）——请先修复")
    if not isinstance(data, (list, dict)):
        raise SystemExit(
            f"❌ 注册表 {reg} 顶层须为 list/dict，实际 "
            f"{type(data).__name__}，拒收")
    items = data.get("projects", data) if isinstance(data, dict) else data
    valid_langs = set(LANG_DIRS) | {"common"}
    out = []
    seen_names = set()
    if isinstance(items, list) and not items:
        raise SystemExit(
            f"❌ 注册表 {reg} 为空表（零项目）——广播/投递将静默零目标，"
            "拒收（TK-central-governance-0019 R9-P2-3）")
    for i, item in enumerate(items, 1):
        where = f"注册表第 {i} 条"
        name = item.get("name") if isinstance(item, dict) else None
        if name:
            where += f"（{name}）"
        if not isinstance(item, dict):
            raise SystemExit(f"❌ {where}：非对象行，拒收")
        if not isinstance(name, str) or not name.strip():
            raise SystemExit(f"❌ {where}：name 必填（非空字符串），拒收")
        if name in seen_names:
            raise SystemExit(f"❌ {where}：name 重复（{name!r}），拒收")
        seen_names.add(name)
        path = item.get("path")
        if not isinstance(path, str) or not path.strip():
            raise SystemExit(
                f"❌ {where}：path 必填（非空字符串），拒收")
        if not (Path(path).is_symlink() or Path(path).exists()):
            print(f"⚠️ {where}：path 指向不存在目录 {path}（保留——"
                  "注册先行目录后建的合法形态，投递时会进 failed）")
        elif Path(path).is_symlink():
            print(f"ℹ️ {where}：path 为符号链接 {path}（跟随目标判定）")
        lang = item.get("language", "common")
        if lang not in valid_langs:
            raise SystemExit(
                f"❌ {where}：language {lang!r} 不在白名单 "
                f"{sorted(valid_langs)}，拒收（拼错=notice 漏投/check-sync "
                "语言定位失配）")
        # R9-P1：归一化回写——缺 language 静默默认 common 但不回写会使
        # 校验层（common 合法）与投递层（p.get 读 None）口径分裂=静默漏投
        item["language"] = lang
        for opt in ("agents_file", "type"):
            if opt in item and not isinstance(item[opt], str):
                raise SystemExit(f"❌ {where}：{opt} 须为字符串，拒收")
        out.append(item)
    return out

def save_active_projects(projects: list[dict]):
    ACTIVE_PROJECTS_FILE.write_text(
        json.dumps(projects, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

def fingerprint(text: str) -> str:
    t = re.sub(r"[^\w\u4e00-\u9fff]", "", text).lower().strip()
    return t[:60]


# ── markdown 解析 ─────────────────────────────────────────

def fm_safe(value) -> str:
    """frontmatter 单行字段安全化：压平换行/空白序列（2026-09-29 审计）。

    name/source 等字段来自项目 GOVERNANCE.md 的 @publish 标题等外部内容，
    值含换行即可伪造后续 frontmatter 字段，污染 validate_frontmatter 与
    晋升链的解析口径。进 frontmatter 的一律先过这里。
    """
    return re.sub(r"\s+", " ", str(value or "")).strip()


def parse_frontmatter(text: str) -> dict:
    """兼容包装：唯一实现 = `engines/lib/frontmatter.py`（P1-2）。"""
    _root = str(Path(__file__).resolve().parent.parent)
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from engines.lib.frontmatter import parse as _parse
    return _parse(text, typed=False, body=True, strip_body=True,
                   profile="utils")

def format_candidate_md(rule_id: str, data: dict) -> str:
    # 判据真源：governance/PROMOTION.md。数值不在这里硬编码——延迟导入取唯一真源，
    # 避免 utils ←→ promotion_criteria 的模块级循环引用（后者 import 本模块）。
    # 历史文案两处都错：cross-project 写成「跨项目触发 ≥2 项目」（量纲含糊），
    # single-project 写成「单项目触发 ≥3 次 → 自动晋升」，与 USAGE「永不自动晋升」直接矛盾。
    from promotion_criteria import MIN_PROJECTS
    scope = data.get("scope", "cross-project")
    lang_dir = data.get("language", "common")
    promote_condition = (
        "单项目规则永不自动晋升；被第二个项目验证后转 cross-project 再走晋升。"
        if scope == "single-project"
        else f"独立项目数 ≥ {MIN_PROJECTS} → 自动晋升至 rules/{{}}/。"
    )
    return f"""---
id: {rule_id}
name: {fm_safe(data.get('name', ''))}
state: candidate
language: {lang_dir}
scope: {scope}
source_projects: {fm_safe(data.get('source_projects', ''))}
trigger_count: {data.get('trigger_count', 1)}
first_seen: {data.get('first_seen', NOW.strftime('%Y-%m-%d'))}
last_trigger: {NOW.strftime('%Y-%m-%d')}
fingerprint: {fm_safe(data.get('fingerprint', ''))}
trial_feedback: {fm_safe(data.get('trial_feedback', ''))}
---

# {rule_id}: {data.get('name', '')}

> 状态: 候选 | 类型: {scope} | 语言: {lang_dir} | 来源: {data.get('source_projects', '')} | 触发: {data.get('trigger_count', 1)}

## 规则描述

{data.get('_body', data.get('description', ''))}

## 来源

首次发现于 {data.get('source_projects', '')} 的项目规则中。

## trigger_count 自检（创建时必过，TK-central-governance-0041①）

> 口径真源：governance/SCHEMA.md §三（trigger_count=独立实证项目数，宿主不计）。

- [ ] **计算式**：`trigger_count = len(set(非宿主 source_projects))`——宿主/
  引擎载体项目（`central-governance`）不计独立实证源（R33-R38 统一口径）
- [ ] **创建时照抄账本**：有运行证据的候选举证
  `python3 -c "from scripts.trigger_evidence import distinct_projects; print(distinct_projects('<ID>', exclude_host=True))"`
  的 distinct_projects 输出，禁手估/声明值（历史上"五项目声明 vs 源表 3 实证"
  两次被抓、三卡口径分裂）
- [ ] **无证据通道时**：`trigger_count = len(set(source_projects))`，且每个
  计入项目在正文有可指认的实证指针（file:line）

## 晋升条件

{promote_condition.format(lang_dir)}"""


# ── 规则关键词（用于引用统计）───────────────────────────

def get_rule_search_terms(rule: dict) -> list:
    terms = []
    name = rule.get("name", "")
    body = rule.get("_body", "")
    m = re.search(r"^#\s+(.+?)(?:\s*(?:集成规范|规范|基本规范|标准)|$)", body)
    if m:
        terms.append(m.group(1).strip())
    for t in ["子任务约束", "安全基线", "提交规范", "TDD", "代码风格", "命名规范", "跨 Session 工作流"]:
        if t in body or t in name:
            terms.append(t)
    return terms


# ── 日志 ──────────────────────────────────────────────────

def log(msg: str, level: str = "INFO"):
    print(f"[{level}] {NOW.strftime('%H:%M:%S')} {msg}")


# ── 跨脚本共享业务逻辑（从 staleness/stats/promote 下沉）──

def days_since(text_date: str) -> int:
    """计算从文本日期(YYYY-MM-DD)至今的天数；解析失败返回 999"""
    try:
        d = datetime.strptime(text_date.strip(), "%Y-%m-%d").replace(tzinfo=TZ)
        return (NOW - d).days
    except (ValueError, AttributeError):
        return 999


def has_recent_references(rule_id: str) -> bool:
    """检查规则 ID 是否在各项目治理文件中出现（曾经出现即可，不区分时间窗口）"""
    projects = load_active_projects()
    for proj in projects:
        for fname in [proj.get("agents_file", "AGENTS.md"), "GOVERNANCE.md"]:
            fpath = Path(proj["path"]) / fname
            if fpath.exists():
                text = fpath.read_text(encoding="utf-8")
                if rule_id in text:
                    return True
    return False


def count_feedback(candidate_id: str) -> dict:
    """统计候选规则的试用反馈：positive/negative 计数 + 涉及项目集"""
    positive = 0
    negative = 0
    projects: set[str] = set()
    if FEEDBACK_DIR.exists():
        for f in FEEDBACK_DIR.glob("*.md"):
            text = f.read_text(encoding="utf-8")
            if candidate_id in text:
                if "positive" in text or "✅" in text or "通过" in text:
                    positive += 1
                    m = re.search(r"project:\s*(\S+)", text)
                    if m:
                        projects.add(m.group(1))
                elif "negative" in text or "❌" in text or "不通过" in text:
                    negative += 1
    return {"positive": positive, "negative": negative, "projects": projects}


# ── 语言列表（单一真相源）──────────────────────────────────

LANGUAGE_LABELS: dict[str, str] = {
    "common": "🌐 通用",
    "dotnet": "🔷 .NET/C#",
    "python": "🐍 Python",
    "ts-js": "📘 TypeScript/JS",
    "go": "🔵 Go",
}

LANGUAGE_ICONS: dict[str, str] = {
    "common": "🌐",
    "dotnet": "🔷",
    "python": "🐍",
    "ts-js": "📘",
    "go": "🔵",
}

# ── jsonl 锁/追加共享层（TK-central-governance-0014 收敛）──────────
# 蓝本 = notice.py（中央锁 + 原子重写 + _flock_at 最完备实现）。
# 五份并存实现（notice/submit_task/trigger_evidence/harvest-feedback/
# card-sync+memory-sync）逐机制迁入；迁移后旧内联删除。

import fcntl as _fcntl  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
from contextlib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    contextmanager as _contextmanager,
)


@_contextmanager
def flock_at(lock_path, blocking: bool = True):
    """在指定锁文件上取排它锁（notice._flock_at 同款）。

    blocking=False：LOCK_NB 非阻塞形态——拿不到锁 yield None（调用方
    自行跳过）；blocking=True（默认）：阻塞等待，不抛「拿不到锁」类
    OSError（其他 OSError 照常上抛）。
    豁免记录（TK-central-governance-0022③）：card-sync/memory-sync/
    memory-extract-scan/harvest-feedback 四站点迁移另立任务（TK-0018
    裁定仍有效——三级降级链族不强制迁移，本单只提供 blocking=False
    能力形态）。

    R9-P1-4 订正：本 CM 返回**已持 EX 锁句柄**；「复用已持锁句柄不二次
    flock」语义由 locked_append(lock=句柄) 承担（本 CM 无该参数）。
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lf = open(lock_path, "a+")
    try:
        mode = _fcntl.LOCK_EX if blocking else _fcntl.LOCK_EX | _fcntl.LOCK_NB
        while True:
            try:
                _fcntl.flock(lf, mode)
                break
            except OSError as e:
                # R9-P2-1：EINTR 重试；仅非阻塞 EAGAIN/EWOULDBLOCK 走
                # 跳过/上抛分支（其他 OSError 照常上抛）
                if e.errno == _errno.EINTR:
                    continue
                if not blocking and e.errno in (
                        _errno.EAGAIN, _errno.EWOULDBLOCK):
                    yield None
                    return
                raise
        yield lf
    finally:
        _fcntl.flock(lf, _fcntl.LOCK_UN)
        lf.close()


def locked_append(path, entry: dict, lock_path=None, lock=None) -> None:
    """锁内追加一行 json（notice._append 同款：flock + 'a' 追加）。

    path/lock_path 接受 str 或 Path；lock_path 缺省 = path 旁 .lock。
    lock=已持锁句柄时直接写（调用方管理锁生命周期；勿二次 flock 同一
    锁文件 → 自锁——notice.py:380 同款语义）。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if lock is not None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return
    lp = Path(lock_path) if lock_path else path.parent / ".lock"
    with flock_at(lp):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def atomic_rewrite_text(path, text: str) -> None:
    """纯文本原子重写（TK-central-governance-0020/0022 R6-P0：紧凑日志等
    非 jsonl 内容——jsonl 契约 atomic_rewrite 会 json.dumps 引号污染纯行）。
    temp 写 + os.replace 原子替换；text 末尾保证单换行。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if text and not text.endswith("\n"):
        text += "\n"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def archive_jsonl_paths(inbox_path) -> list:
    """收件箱归档面路径清单（`<inbox.parent>/archive/tasks-archive-*.jsonl`，排序稳定）。

    收件箱归档（TK-0043 `archive-done` 产物）是**终态任务真源**：编号分配、任务
    ID 授权集、工单存在性、升级去重四处消费者都必须读同一份面孔（见 I-076）。
    """
    inbox = Path(inbox_path)
    return sorted((inbox.parent / "archive").glob("tasks-archive-*.jsonl"))


def read_jsonl_tolerant(paths) -> list:
    """宽容读取多个 JSONL 文件——收件箱（含归档面）统一读取口径。

    契约（四处消费者共用单源，防口径分裂——I-076 实测四腿各写各的曾致：
    编号腿漏 list 行 → 重号；非字符串 id → AttributeError；归档不可读 → 裸崩）：
      · 单 dict 行与**整表 list 行**都收（后者是历史合法形态，见
        `check-id-references` 的 R9-P1-1 实测盲点）；
      · 行内 `id` 一律 `str()` 归一（非字符串 id 不得让消费者崩）；
      · 坏 JSON 行与**不可读文件**宽容跳过（归档是终态真源：读不到 ≠ 不存在，
        但也不得阻断写侧；调用方若需 fail-loud 应自行校验覆盖率）；
      · **非 UTF-8 / 二进制文件**同样宽容跳过（TK-central-governance-0070②
        边界七件套实测：`UnicodeDecodeError` 不在旧 `except OSError` 覆盖内，
        归档面被二进制垃圾污染时会裸崩）。
    """
    out: list[dict] = []
    for raw in paths:
        p = Path(raw)
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            items = row if isinstance(row, list) else [row]
            for it in items:
                if isinstance(it, dict):
                    # I-078①：null/空 id **跳过而非归一**——str(None)="None"、
                    # str("")="" 会让下游 `is not None` 守卫对 null 失效
                    # （ID 集合实测多出 "None"/空串）。无 id 键的行保持既有
                    # 行为（消费者按需取用其它字段，不在此越权丢弃）。
                    if "id" in it:
                        rid = it["id"]
                        if rid is None or (isinstance(rid, str)
                                           and not rid.strip()):
                            continue
                        if not isinstance(rid, str):
                            it = {**it, "id": str(rid)}
                    out.append(it)
    return out


def atomic_rewrite(path, rows: list) -> None:
    """原子重写（notice._rewrite 同款：temp + os.replace）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                           for r in rows), encoding="utf-8")
    os.replace(tmp, path)

def _ctrl_pattern():
    """控制字符类（TK-central-governance-0018 R5-P2-5）：C0/DEL/C1/行分隔/
    段分隔/双向控制符（U+202A-202E RLO/LRO、U+2066-2069 隔离符——终端
    视觉重排伪造）。"""
    import re as _re
    return _re.compile(
        "[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def one_line(text) -> str:
    """跨项目文本单行化（TK-central-governance-0017 R3-P1-1）：控制字符
    全谱系转义——防内嵌换行等伪造与 CLI 可信输出同形态的行。
    R5-P2-4：替换标记 "[NL]"（低碰撞——" ⏎ " 可被攻击数据自带伪造）。"""
    return _ctrl_pattern().sub(" [NL] ", str(text))


def sanitize_backticks(text) -> str:
    """围栏防击穿转义（TK-central-governance-0029 R9-P1-1）：3+ 连反引号
    整段归一为单反引号空格序列——replace("```") 对 5+ 连失效（奇数长度
    重组出新围栏终结符）；re.sub 整段归一无此问题。
    契约边界：~~~（波浪线围栏）不治——本转义只封反引号族。"""
    import re as _re
    return _re.sub(r"`{3,}", "` ` `", str(text))


def has_control_chars(text) -> bool:
    """入口拒收判据（与 one_line 同一字符集——双实现漂移消除）。"""
    return bool(_ctrl_pattern().search(str(text)))
