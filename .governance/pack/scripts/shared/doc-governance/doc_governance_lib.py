#!/usr/bin/env python3
"""
doc_governance_lib.py — 文档治理共享库。

提供 Document/Finding/DocIndex 核心类型，
以及 frontmatter 解析/序列化、链接/锚点/TBD 提取、
文档写回/备份等通用功能。纯 Python stdlib，无外部依赖。

设计目标:
  - 配置驱动：所有项目级规则通过 JSON 配置注入
  - 模块化：每个检查项是独立函数，可在配置中启停
  - 跨项目：不包含任何项目特有逻辑
  - 可写回：支持 --fix 自动修复 + 修改前备份

整合来源:
  - digital-employee-platform/doc_tools/doc_lib.py: Document/Finding/DocIndex 结构 + 写回/备份
  - ox/consistency_checker.py: 引用解析、术语检查、auto-fix 能力
  - SharpAutoCode/doc_health.py: 目录分类、旧术语检测
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

# ═══════════════════════════════════════════════════════════
# 核心类型
# ═══════════════════════════════════════════════════════════


@dataclass
class Finding:
    """检查发现的一个问题。"""
    level: str           # ERROR / WARNING / INFO
    code: str            # 问题代码
    doc_rel: str         # 文档相对路径
    line: int            # 行号（0 = 无）
    message: str         # 问题描述
    fix_hint: str = ""   # 修复建议
    auto_fixable: bool = False  # 是否能自动修复

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "code": self.code,
            "file": self.doc_rel,
            "line": self.line,
            "message": self.message,
            "fix_hint": self.fix_hint,
            "auto_fixable": self.auto_fixable,
        }


@dataclass
class Document:
    """解析后的文档对象。"""
    path: Path                # 绝对路径
    rel_path: str             # 相对项目根目录的路径
    frontmatter: dict[str, Any] = field(default_factory=dict)
    body: str = ""            # frontmatter 之后的内容
    raw: str = ""             # 完整原始内容
    status: str = "unknown"   # 分类状态
    fm_start: int = 0         # frontmatter 起始行（0=无）
    fm_end: int = 0           # frontmatter 结束行（0=无）
    body_line_offset: int = 0  # 正文行号基准：最后一行「正文之前」物理行（I-110）
    id_field: str = "id"      # doc_id 取自哪个 frontmatter 字段（config frontmatter.id_field 覆盖）

    @property
    def doc_id(self) -> str:
        return str(self.frontmatter.get(self.id_field, ""))

    @property
    def doc_type(self) -> str:
        return str(self.frontmatter.get("type", ""))

    @property
    def ext(self) -> str:
        return self.path.suffix.lower()

    def modified_days_ago(self) -> int:
        now = datetime.now().timestamp()
        mtime = self.path.stat().st_mtime
        return int((now - mtime) / 86400)

    def to_text(self) -> str:
        """重新序列化文档（frontmatter + body）。"""
        if not self.frontmatter and not self.body:
            return self.raw
        if not self.frontmatter:
            return self.body
        fm_lines = ["---"]
        for k, v in self.frontmatter.items():
            if isinstance(v, list):
                fm_lines.append(f"{k}:")
                for item in v:
                    fm_lines.append(f"  - {item}")
            elif isinstance(v, bool):
                fm_lines.append(f"{k}: {'true' if v else 'false'}")
            elif isinstance(v, int):
                fm_lines.append(f"{k}: {v}")
            elif v is None or v == "":
                fm_lines.append(f"{k}:")
            else:
                fm_lines.append(f"{k}: {v}")
        fm_lines.append("---")
        if self.body:
            fm_lines.append("")
            fm_lines.append(self.body)
        return "\n".join(fm_lines)


class DocIndex:
    """文档索引，支持按 ID/路径查找。"""

    def __init__(self):
        self.docs: list[Document] = []
        self.by_id: dict[str, Document] = {}
        self.by_path: dict[str, Document] = {}

    def add(self, doc: Document):
        self.docs.append(doc)
        self.by_path[doc.rel_path] = doc
        if doc.doc_id:
            self.by_id[doc.doc_id] = doc

    def find(self, doc_id: str) -> Optional[Document]:
        return self.by_id.get(doc_id)

    def find_by_path(self, rel_path: str) -> Optional[Document]:
        return self.by_path.get(rel_path)


# ═══════════════════════════════════════════════════════════
# 配置加载
# ═══════════════════════════════════════════════════════════

DEFAULT_CONFIG_PATH = (Path(__file__).resolve().parents[3]
                       / "engines" / "doc_gate" / "default-config.json")


def load_config(path: Optional[Path] = None) -> dict:
    """加载配置；override 文件损坏时 fail-loud（中文上下文），绝不静默回退默认。

    TK-0004 复审 P1-1：自动发现放大了损坏配置的爆炸面——项目里存在写坏的
    doc-governance.json 会让调用直接 Traceback；现报出具体文件与解析错误。
    """
    config = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    if path and path.exists():
        try:
            overrides = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise SystemExit(f"❌ 配置文件解析失败：{path}（{e}）——请修复该 JSON 或显式传"
                             " --config 指向其他配置；拒绝静默回退默认配置（会掩盖项目差异）") from e  # noqa: E501 —— 长表达式/字符串不可安全折行
        if not isinstance(overrides, dict):
            raise SystemExit(f"❌ 配置文件顶层必须是 JSON 对象：{path}")
        _deep_merge(config, overrides)
    return config


def _deep_merge(base: dict, override: dict) -> None:
    for key, val in override.items():
        if key in base and isinstance(base[key], dict) and isinstance(val, dict):
            _deep_merge(base[key], val)
        else:
            base[key] = val


# ═══════════════════════════════════════════════════════════
# 文件扫描
# ═══════════════════════════════════════════════════════════


# 硬地板（config 不可绕过）：临时区/缓存/并存检出——扫入会造成假红
# （W4 收口：.worktrees 双定义；TK-hypit-0001：.pytest_cache/__pycache__
# 与 gitignored 文件令 FM-MISSING 随临时区膨胀 84→290）。
# 循 check_report_numbers._IGNORED_DIRS 先例。
_HARD_FLOOR_DIRS = {".worktrees", ".pytest_cache", "__pycache__", ".git"}


def _gitignored_filter(project_dir: Path, candidates: list[Path]) -> list[Path]:
    """过滤 gitignored 文件；非 git 仓 / git 不可用时原样返回（降级不炸）。

    批量走 `git check-ignore --stdin`（一次子进程判完，循
    sync_agents_clauses._git_dirty 的 git 调用先例）。
    """
    if not candidates:
        return candidates
    try:
        rels = [str(p.relative_to(project_dir)).replace("\\", "/")
                for p in candidates]
        proc = subprocess.run(
            ["git", "-C", str(project_dir), "check-ignore", "--stdin"],
            input="\n".join(rels) + "\n",
            capture_output=True, text=True, timeout=30)
        # 0=有忽略；1=无忽略；其他=git 异常（非仓/致命错）→ 降级原样返回
        if proc.returncode not in (0, 1):
            return candidates
        ignored = set(proc.stdout.splitlines())
        return [p for p, r in zip(candidates, rels) if r not in ignored]
    except (OSError, subprocess.SubprocessError):
        return candidates


def scan_docs(project_dir: Path, config: dict) -> list[Path]:
    scan_cfg = config["scan"]
    extensions = scan_cfg["extensions"]
    skip_prefixes = scan_cfg["skip_prefixes"]

    docs = []
    include_dirs = scan_cfg.get("include_dirs", ["docs", "."])

    for include_dir in include_dirs:
        base = project_dir / include_dir
        if not base.exists():
            continue
        base_str = str(base.resolve())
        for ext in extensions:
            for f in Path(base_str).rglob(f"*{ext}"):
                rel = str(f.relative_to(project_dir)).replace("\\", "/")
                parts = rel.split("/")
                if any(s in parts for s in skip_prefixes):
                    continue
                if any(rel.startswith(p) for p in skip_prefixes):
                    continue
                # 硬地板：临时区/缓存/并存检出恒不入扫描面
                if any(seg in _HARD_FLOOR_DIRS for seg in parts):
                    continue
                docs.append(f)

    return sorted(set(_gitignored_filter(project_dir, docs)))


def classify_doc(doc: Document, config: dict, project_dir: Path) -> str:
    rel = doc.rel_path
    rules = config["scan"].get("classify_rules", [])
    for pattern, status in rules:
        if re.search(pattern, rel):
            if doc.frontmatter and "status" in doc.frontmatter:
                return doc.frontmatter["status"]
            return status
    if doc.frontmatter and "status" in doc.frontmatter:
        return doc.frontmatter["status"]
    return "unknown"


# ═══════════════════════════════════════════════════════════
# Frontmatter 解析/序列化
# ═══════════════════════════════════════════════════════════

FRONT_MATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)


def parse_frontmatter(text: str) -> dict:
    """兼容包装：唯一实现 = engines/lib/frontmatter.py（typed 模式，P1-2）。"""
    import sys
    _root = str(Path(__file__).resolve().parents[3])
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from engines.lib.frontmatter import parse as _parse
    return _parse(text, typed=True, profile="dgl")


def parse_document(filepath: Path, project_dir: Path) -> Document:
    text = filepath.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    body = ""
    fm_start = fm_end = 0
    body_line_offset = 0
    if fm:
        m = FRONT_MATTER_RE.match(text)
        if m:
            body_raw = m.group(2)
            # lstrip 吃掉的前导空行须计入行号基准（I-110：此前 start=fm_end+1
            # 把正文首行恒标成物理行-1）
            stripped_nl = len(body_raw) - len(body_raw.lstrip("\n"))
            body = body_raw.lstrip("\n")
            raw_lines = text.split("\n")
            for i, ln in enumerate(raw_lines[1:], start=2):
                if ln.strip() == "---":
                    fm_end = i
                    break
            fm_start = 1
            # 正文首行（lstrip 后）物理行 = fm_end + 1 + stripped_nl
            # ⇒ 基准取「正文前最后一行」= fm_end + stripped_nl，enumerate start=+1
            body_line_offset = fm_end + stripped_nl
    rel = str(filepath.relative_to(project_dir)).replace("\\", "/")
    return Document(
        path=filepath, rel_path=rel,
        frontmatter=fm, body=body, raw=text,
        fm_start=fm_start, fm_end=fm_end,
        body_line_offset=body_line_offset,
    )


# ═══════════════════════════════════════════════════════════
# 写回与备份
# ═══════════════════════════════════════════════════════════


def backup_doc(doc: Document, project_dir: Path) -> Optional[Path]:
    """修改前备份文档到 .backup/ 目录。"""
    backup_dir = project_dir / ".backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_name = doc.rel_path.replace("/", "_")
    backup_path = backup_dir / f"{ts}_{safe_name}"
    backup_path.write_text(doc.raw, encoding="utf-8")
    return backup_path


def write_document(doc: Document, project_dir: Path, dry_run: bool = True,
                   backup: bool = True) -> bool:
    """写回文档。dry_run=True 时不真改。返回是否有变更。"""
    new_text = doc.to_text()
    if new_text == doc.raw:
        return False
    if not dry_run:
        if backup:
            backup_doc(doc, project_dir)
        doc.path.write_text(new_text, encoding="utf-8")
        doc.raw = new_text
    return True


# ═══════════════════════════════════════════════════════════
# 内容提取（改进版：跳过代码块）
# ═══════════════════════════════════════════════════════════

MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*```")
INLINE_CODE_RE = re.compile(r"`[^`]*`")


def extract_body_lines(doc: Document) -> list[str]:
    """获取正文行（不含 frontmatter）。"""
    return doc.body.split("\n") if doc.body else []


def extract_anchors(doc: Document) -> list[tuple[str, int]]:
    """提取文档中的显式锚点 <a id=\"...\">。"""
    anchors = []
    lines = extract_body_lines(doc) if doc.fm_end else doc.raw.split("\n")
    offset = doc.body_line_offset
    for i, line in enumerate(lines, start=offset + 1):
        for m in re.finditer(r'<a\s+id=["\']([^"\']+)["\']', line):
            anchors.append((m.group(1), i))
    return anchors


def github_heading_slug(text: str) -> str:
    """GitHub 风格标题 slug（ATX 标题 → 锚点名）。

    口径：去行内代码与链接语法（链接取文本）→ 小写 → 去标点（保留字母数字、
    下划线、连字符与空白，含 CJK）→ 空白转 `-`。与 GitHub 渲染器对齐到
    `extract_heading_anchors` 所需精度（不追求 100% 等价）。
    """
    t = INLINE_CODE_RE.sub("", text)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = t.strip().lower()
    t = re.sub(r"[^\w\s-]", "", t, flags=re.UNICODE)
    return re.sub(r"\s+", "-", t.strip())


def extract_heading_anchors(doc: Document) -> list[tuple[str, int]]:
    """提取 ATX 标题（`#`~`######`）的 GitHub 风格 slug 锚点（含行号）。

    I-106：`extract_anchors` 只认显式 `<a id=...>`，markdown 标题锚此前不入
    索引 ⇒ `check_anchors` 的 `#anchor` 校验近乎恒空转。本函数为**纯函数**，
    独立于 `extract_anchors`——后者被 `check_anchor_format` 同消费，只应校验
    **显式**锚点格式，标题锚不得污染其判据面。重名标题按 GitHub 规则追加
    `-1`/`-2`（与渲染器一致）。
    """
    anchors: list[tuple[str, int]] = []
    lines = extract_body_lines(doc) if doc.fm_end else doc.raw.split("\n")
    offset = doc.body_line_offset
    in_fence = False
    seen: dict[str, int] = {}
    for i, line in enumerate(lines, start=offset + 1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if not m:
            continue
        slug = github_heading_slug(m.group(1))
        if not slug:
            continue
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        anchors.append((slug if n == 0 else f"{slug}-{n}", i))
    return anchors


_LINK_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
# 尾部 title：`"…"` / `'…'` / `(…)`；圆括号形态的**闭括号可缺**——`MD_LINK_RE`
# 的 group(2) 为 `[^)]+`，`(title)` 形态到不了这里（已在第一个 `)` 处截断），
# 故按「`(` 起、可选 `)` 止」匹配，避免该形态被漏剥而误报断链。
_LINK_TITLE_RE = re.compile(
    r"^(?P<url>[^\s]*)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)?))?$")


def link_target(raw: str) -> str:
    """从 markdown 链接的原始目标串剥离 title 与尖括号，只留 URL 本体。

    CommonMark 允许 `[t](url "title")` / `[t](url 'title')` / `[t](url (title))`
    三种 title 形态与 `<url>` 尖括号包裹（**可叠加**：`[t](<url> "title")`）；
    `MD_LINK_RE` 的 group(2) 是 `[^)]+`，会把这些一并吞进来。不剥离则 `url`
    尾部带 title 或整体带尖括号，路径解析必然失败（I-099 复活断链判定后会被
    误报为 LINK-BROKEN）。

    **顺序：先剥 title 再剥尖括号**——反过来则 `<url> "title"` 这类叠加形态
    因整串不以 `>` 结尾而漏剥尖括号（复验轮 N2）。

    无可剥离成分时原样返回——**含空格的文件名不会因含空格被误截**
    （只有「空白 + 引号/圆括号包裹」才判为 title）。
    """
    s = raw.strip()
    m = _LINK_TITLE_RE.match(s)
    if m:
        s = m.group("url")
    if len(s) >= 2 and s.startswith("<") and s.endswith(">"):
        s = s[1:-1].strip()
    return s


def extract_links(doc: Document) -> list[tuple[str, str, int]]:
    """提取文档中的 markdown 链接，跳过代码块和 inline code。"""
    results = []
    lines = extract_body_lines(doc) if doc.fm_end else doc.raw.split("\n")
    offset = doc.body_line_offset
    in_fence = False
    for i, line in enumerate(lines, start=offset + 1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        scrubbed = INLINE_CODE_RE.sub("", line)
        for m in MD_LINK_RE.finditer(scrubbed):
            text, url = m.group(1), link_target(m.group(2))
            # I-099 审核轮 P1-1 补全：断链判定复活后排除谓词必须穷尽，否则
            # 非断链输入会被误报 LINK-BROKEN。此前两类漏网：
            # ① markdown title —— `[t](./a.md "标题")` 的 group(2) 带尾部 title，
            #    路径解析必失败（已由 `link_target` 剥离）；
            # ② 任意 `scheme:` 前缀 —— 原只滤 http/https/mailto，`ftp:`/`tel:`/
            #    `file:`/`data:` 等外链会落到 `resolve_link` 的 None 分支。
            if _LINK_SCHEME_RE.match(url):
                continue
            if "{{" in url or "}}" in url:
                continue
            results.append((text, url, i))
    return results


def extract_tbds(doc: Document) -> list[tuple[str, int]]:
    """提取文档中的 TBD/TODO/FIXME 标记（跳过代码块）。"""
    tbds = []
    lines = extract_body_lines(doc) if doc.fm_end else doc.raw.split("\n")
    offset = doc.body_line_offset
    in_fence = False
    for i, line in enumerate(lines, start=offset + 1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        scrubbed = INLINE_CODE_RE.sub("", line)
        for m in re.finditer(r"\b(TODO|TBD|FIXME|HACK|XXX)\b", scrubbed):
            tbds.append((m.group(1), i))
    return tbds


def extract_references(text: str, patterns: dict[str, str]) -> dict[str, list[str]]:
    refs = {}
    for name, pattern in patterns.items():
        matches = re.findall(pattern, text)
        if matches:
            refs[name] = list(set(matches))
    return refs


# ═══════════════════════════════════════════════════════════
# 链接解析
# ═══════════════════════════════════════════════════════════


def resolve_link(source_doc: Document, url: str,
                 project_dir: Path) -> tuple[Optional[Path], Optional[str]]:
    if url.startswith(("http://", "https://", "mailto:")):
        return None, None
    if "#" in url:
        path_part, anchor = url.rsplit("#", 1)
    else:
        path_part, anchor = url, None
    if not path_part:
        return source_doc.path, anchor
    # TK-hypit-0004①：href 常对非 ASCII 路径做百分号编码。磁盘上的文件名是
    # 解码后的 Unicode 形态；但文件名本身含字面 `%XX` 时（如 `report%20final.md`），
    # 单腿 unquote 会误解码 ⇒ raw 优先、unquote 回退（两腿各试一次）。
    base = source_doc.path.parent
    path_candidates = [path_part]
    decoded = unquote(path_part)
    if decoded != path_part:
        path_candidates.append(decoded)
    target = None
    for cand in path_candidates:
        t = (base / cand).resolve()
        if t.exists():
            target = t
            break
        t2 = (project_dir / cand).resolve()
        if t2.exists():
            target = t2
            break
    if target is not None:
        return target, anchor
    return None, anchor


def build_index(docs: list[Path], project_dir: Path, config: dict) -> DocIndex:
    index = DocIndex()
    id_field = config["frontmatter"].get("id_field", "id")
    for fp in docs:
        doc = parse_document(fp, project_dir)
        doc.id_field = id_field
        doc.status = classify_doc(doc, config, project_dir)
        index.add(doc)
    return index


def git_last_commit_days_ago(filepath: Path) -> Optional[int]:
    """文件最近一次 git 提交距今天数；非 git 仓库 / 无提交记录 / 超时返回 None（调用方回退 mtime）。

    用途：stale_docs 检查在 clone/checkout 重写 mtime 的环境下取真实修改时间
    （config health.stale_source = "git"，默认 "mtime" 保持旧行为）。
    """
    import subprocess
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", str(filepath)],
            cwd=str(filepath.parent), capture_output=True, text=True, timeout=10,
        )
        iso = out.stdout.strip() if out.returncode == 0 else ""
        if not iso:
            return None
        dt = datetime.fromisoformat(iso)
        now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
        return int((now - dt).total_seconds() // 86400)
    except Exception:
        return None


def git_last_commit_days_ago_many(filepaths: list[Path]) -> dict[str, int]:
    """P1-10：一次 git log 批量取多文件最近提交天数（替代逐文档 git log）。

    返回 {文件绝对路径: 天数}；非 git/失败返回空 dict（调用方回退单文件/ mtime）。
    """
    import subprocess
    if not filepaths:
        return {}
    try:
        cwd = str(filepaths[0].parent)
        out = subprocess.run(
            ["git", "log", "--format=%cI", "--name-only"],
            cwd=cwd, capture_output=True, text=True, timeout=30,
        )
    except Exception:
        return {}
    if out.returncode != 0:
        return {}
    latest: dict[str, str] = {}
    current = ""
    for line in out.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if "T" in line and line[:4].isdigit() and ("+" in line or "Z" in line):
            current = line
        elif current:
            latest.setdefault(line, current)
    result = {}
    for fp in filepaths:
        rel = str(fp)
        try:
            rel = str(fp.relative_to(Path(cwd)))
        except ValueError:
            pass
        iso = latest.get(rel)
        if iso:
            try:
                dt = datetime.fromisoformat(iso)
                now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
                result[str(fp)] = int((now - dt).total_seconds() // 86400)
            except ValueError:
                pass
    return result


def status_icon(status: str) -> str:
    return {"active": "📗", "reference": "📘", "deprecated": "🗑️", "unknown": "❓"}.get(status, "📄")


def level_icon(level: str) -> str:
    return {"ERROR": "❌", "WARNING": "⚠️", "INFO": "ℹ️"}.get(level, "  ")
