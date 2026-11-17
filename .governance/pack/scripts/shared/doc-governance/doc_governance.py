#!/usr/bin/env python3
"""
doc_governance.py — 通用文档治理工具（完整版）。

统一的项目文档治理入口，聚合以下项目的最佳实践：
  - digital-employee-platform: ID/type/status 校验、依赖验证、链接/锚点检查、写回/备份
  - ox/consistency_checker: 引用解析、术语一致性、auto-fix
  - SharpAutoCode/doc_health: 目录分类、stale 检测、旧术语检查

设计原则:
  1. 配置驱动：所有项目特有规则通过 JSON 配置注入
  2. 模块化：每个检查项可以独立启用/禁用
  3. 可写回：支持 --fix 自动修复 + 修改前备份
  4. 零外部依赖：纯 Python stdlib
  5. 多输出格式：Human/JSON/pre-commit 友好

用法:
  python3 doc_governance.py --project-dir /path/to/project
  python3 doc_governance.py --project-dir . --config project-config.json
  python3 doc_governance.py --project-dir . --fix
  python3 doc_governance.py --project-dir . --scope M4
  python3 doc_governance.py --project-dir . --json --only ERROR
  python3 doc_governance.py --project-dir . --hook    # pre-commit 友好模式
  python3 doc_governance.py --project-dir . --check plan_doc_structure
                               # 只跑指定检查（可重复；无视配置 enabled 开关）

参数:
  --project-dir    项目根目录（必填）
  --config         自定义配置路径
  --verbose        详细输出
  --fix            自动修复可修复项
  --scope          只检查特定 ID 及相关文档
  --only           只输出某级别（ERROR/WARNING/INFO）
  --json           JSON 输出
  --hook           pre-commit 模式（静默通过，失败则输出简短错误+退出码1）
  --check          只运行指定检查名（可重复；无视 enabled 开关）
  --output         输出报告路径

退出码:
  0 — 全部通过（或仅 WARNING/INFO）
  1 — 有 ERROR
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Optional
from urllib.parse import unquote

from doc_governance_lib import (
    FENCE_RE,
    MD_LINK_RE,
    DocIndex,
    Document,
    Finding,
    build_index,
    extract_anchors,
    extract_heading_anchors,
    extract_links,
    extract_references,
    extract_tbds,
    git_last_commit_days_ago,
    git_last_commit_days_ago_many,
    level_icon,
    load_config,
    parse_document,
    resolve_link,
    scan_docs,
    write_document,
)

# ═══════════════════════════════════════════════════════════
# I-147：项目配置解析统一入口（engines/doc_gate/config_resolve.py）
# ═══════════════════════════════════════════════════════════
# 本脚本可能被单文件拷贝进项目（hooks 回退形态），不能在模块级硬依赖
# engines 包；按路径向上找真源文件独立载入。找不到时用下方等价降级实现
# （同优先级 config/ → 根），并由 tests/test_i147_config_resolve.py 锁两实现一致。
_CONFIG_RESOLVER = None
_CONFIG_RESOLVER_TRIED = False


def _config_resolver():
    global _CONFIG_RESOLVER, _CONFIG_RESOLVER_TRIED
    if _CONFIG_RESOLVER_TRIED:
        return _CONFIG_RESOLVER
    _CONFIG_RESOLVER_TRIED = True
    import importlib.util
    here = Path(__file__).resolve()
    for base in [here.parent, *here.parents]:
        cand = base / "engines" / "doc_gate" / "config_resolve.py"
        if not cand.is_file():
            continue
        try:
            spec = importlib.util.spec_from_file_location(
                "_dsh_config_resolve", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except (OSError, ImportError, AttributeError):
            continue
        _CONFIG_RESOLVER = mod
        return mod
    return None


def resolve_project_config(project_dir: Path, *,
                           consumer: str = "") -> Optional[Path]:
    """读侧配置单点解析：config/doc-governance.json → doc-governance.json。

    I-147：真源 = engines/doc_gate/config_resolve.py（与 hooks / engines
    共用同一优先级；双份并存向 stderr 发明确警告）。engines 不可用（脚本被
    单文件拷贝到未部署 engines 的项目）时退回同序本地实现，行为不变。
    """
    resolver = _config_resolver()
    if resolver is not None:
        return resolver.resolve_project_config(project_dir, consumer=consumer)
    existing = [c for c in (project_dir / "config" / "doc-governance.json",
                            project_dir / "doc-governance.json") if c.is_file()]
    if not existing:
        return None
    if len(existing) > 1:
        print(f"⚠️ [config] 双份 doc-governance.json 并存：生效 {existing[0]}；"
              f"被忽略 {existing[1]}（消费者：{consumer}）——I-147 统一优先级 "
              f"config/ 优先，请删除其中一份", file=sys.stderr)
    return existing[0]

# ═══════════════════════════════════════════════════════════
# 审计日志
# ═══════════════════════════════════════════════════════════


def _audit_log(project_dir: Path, action: str, scope: str,
               detail: dict[str, Any]):
    """写入审计日志到 .governance-audit.log。"""
    log_path = project_dir / ".governance-audit.log"
    entry = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "action": action,
        "scope": scope,
        "detail": detail,
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ═══════════════════════════════════════════════════════════
# 写盘安全（DOC-102 P2-11）：原子写 + 项目级 flock
# ═══════════════════════════════════════════════════════════

def _apply_contract():
    """延迟导入仓库写盘契约（原子写/文件锁）；单一实现 = engines/lib。

    引擎可能被独立部署（`scripts/doc-governance/` 副本）——按
    `parse_frontmatter` 同款方式自注入仓根，保证 `engines.*` 可解析。
    """
    _root = str(Path(__file__).resolve().parents[3])
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from engines.lib import apply_contract
    return apply_contract


def _atomic_write_text(path: Path, text: str) -> None:
    """原子写文本（temp+fsync+os.replace，见 engines/lib/apply_contract）。

    EOL 由调用方在 text 内显式拼好：POSIX 文本模式不做换行翻译，故 CRLF/
    混合换行按原样落盘（R1 P1-1 字节锁）。
    """
    _apply_contract().atomic_write_text(Path(path), text)


def _ensure_dir(path: Path) -> None:
    """建目录（契约单点，替代裸 `Path.mkdir`）。"""
    _apply_contract().ensure_dir(Path(path))


# ── fenced code block（DOC-102 P1-2）：解析/写盘前剥离围栏 ──────────
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def _fence_scan(lines: list[str]) -> tuple[set[int], list[bool]]:
    """扫描围栏代码块 → (围栏内 0-based 行号集, 每行处理后围栏是否仍开启)。

    围栏 = ≤3 空格缩进 + ≥3 个反引号或波浪号（可带 info string）；闭合围栏
    须同字符且长度不短于开启围栏。未闭合围栏按「延伸到文末」处理
    （fail-closed：宁可不写，也不把索引行写进代码块）。
    """
    inside: set[int] = set()
    open_after: list[bool] = []
    fence: tuple[str, int] | None = None
    for i, line in enumerate(lines):
        m = _FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = (m.group(1)[0], len(m.group(1)))
                inside.add(i)
        else:
            inside.add(i)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1]:
                fence = None
        open_after.append(fence is not None)
    return inside, open_after


def _fenced_lines(lines: list[str]) -> set[int]:
    """围栏代码块内的 0-based 行号集（含开/闭围栏行）。"""
    return _fence_scan(lines)[0]


def _insert_point_in_fence(insert_at: int, open_after: list[bool]) -> bool:
    """插入点（0-based，插在 insert_at 之前）是否落在未闭合围栏内。"""
    return 0 < insert_at <= len(open_after) and open_after[insert_at - 1]


def _mask_code(text: str) -> str:
    """把围栏代码块与行内 code 替换为等长空白（保留换行）——位置/行号不变。"""
    lines = text.split("\n")
    fenced = _fenced_lines(lines)
    masked: list[str] = []
    for i, line in enumerate(lines):
        if i in fenced:
            masked.append(" " * len(line))
            continue
        masked.append(re.sub(r"`[^`\n]*`",
                             lambda m: " " * len(m.group(0)), line))
    return "\n".join(masked)


# ═══════════════════════════════════════════════════════════
# 检查项
# ═══════════════════════════════════════════════════════════


def check_frontmatter_present(index: DocIndex, config: dict) -> list[Finding]:
    findings = []
    allow_missing = set(config["frontmatter"].get("allow_missing_frontmatter_in", []))
    for doc in index.docs:
        if doc.frontmatter:
            continue
        if any(seg in doc.rel_path.split("/") for seg in allow_missing):
            continue
        findings.append(Finding(
            level="ERROR", code="FM-MISSING",
            doc_rel=doc.rel_path, line=1,
            message="文档缺少 YAML frontmatter",
            fix_hint="在文件头部添加 --- id/type/status 等字段 ---",
            auto_fixable=False,
        ))
    return findings


def check_frontmatter_fields(index: DocIndex, config: dict) -> list[Finding]:
    findings = []
    fm_cfg = config["frontmatter"]
    required_common = fm_cfg.get("required_common", [])
    required_by_type = fm_cfg.get("required_by_type", {})

    for doc in index.docs:
        if not doc.frontmatter:
            continue
        fm = doc.frontmatter

        for field in required_common:
            if field not in fm or fm.get(field) in (None, "", []):
                findings.append(Finding(
                    level="ERROR", code="FM-FIELD-MISSING",
                    doc_rel=doc.rel_path, line=1,
                    message=f"frontmatter 缺少必填字段: {field}",
                    auto_fixable=False,
                ))

        doc_type = doc.doc_type
        if doc_type and doc_type in required_by_type:
            for field in required_by_type[doc_type]:
                if field not in fm or fm.get(field) in (None, "", []):
                    findings.append(Finding(
                        level="ERROR", code="FM-FIELD-MISSING",
                        doc_rel=doc.rel_path, line=1,
                        message=f"type={doc_type} 缺少必填字段: {field}",
                        auto_fixable=False,
                    ))
    return findings


def check_id_uniqueness(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("id_uniqueness", {}).get("enabled", False):
        return []
    findings = []
    seen: dict[str, list[Document]] = {}
    for doc in index.docs:
        if doc.doc_id:
            seen.setdefault(doc.doc_id, []).append(doc)
    for doc_id, docs in seen.items():
        if len(docs) > 1:
            for d in docs:
                others = [x.rel_path for x in docs if x is not d]
                findings.append(Finding(
                    level="ERROR", code="ID-DUPLICATE",
                    doc_rel=d.rel_path, line=1,
                    message=f"ID 重复: {doc_id}（其他: {', '.join(others)}）",
                ))
    return findings


def check_id_pattern(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("id_pattern", {}).get("enabled", False):
        return []
    findings = []
    patterns = config["frontmatter"].get("id_patterns", {})
    for doc in index.docs:
        if not doc.doc_id or not doc.doc_type:
            continue
        pattern = patterns.get(doc.doc_type)
        if pattern and not re.match(pattern, doc.doc_id):
            findings.append(Finding(
                level="ERROR", code="ID-PATTERN",
                doc_rel=doc.rel_path, line=1,
                message=f"ID '{doc.doc_id}' 不符合 type={doc.doc_type} 模式: {pattern}",
            ))
    return findings


def check_id_filename_match(index: DocIndex, config: dict) -> list[Finding]:
    """检查文档 ID 是否能从文件名推断（来自 DEP）。"""
    if not config["checks"].get("id_filename_match", {}).get("enabled", False):
        return []
    findings = []
    for doc in index.docs:
        if not doc.doc_id:
            continue
        # 跳过 README/META 类型
        if doc.doc_type in ("IDX", "META"):
            continue
        filename = Path(doc.rel_path).stem
        if doc.doc_id not in filename and filename not in doc.doc_id:
            findings.append(Finding(
                level="WARNING", code="ID-FILENAME-MISMATCH",
                doc_rel=doc.rel_path, line=1,
                message=f"ID '{doc.doc_id}' 与文件名 '{filename}' 不匹配",
            ))
    return findings


def check_type_enum(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("type_enum", {}).get("enabled", False):
        return []
    findings = []
    valid_types = set(config["frontmatter"].get("type_enum", []))
    if not valid_types:
        return findings
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        t = doc.doc_type
        if t and t not in valid_types:
            findings.append(Finding(
                level="ERROR", code="TYPE-INVALID",
                doc_rel=doc.rel_path, line=1,
                message=f"type='{t}' 不在允许列表: {sorted(valid_types)}",
            ))
    return findings


def check_diataxis(index: DocIndex, config: dict) -> list[Finding]:
    """检查 diataxis 枚举值合法性（来自 DEP）。"""
    if not config["checks"].get("diataxis", {}).get("enabled", False):
        return []
    findings = []
    valid = set(config["frontmatter"].get("diataxis_enum", []))
    if not valid:
        return findings
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        d = doc.frontmatter.get("diataxis")
        if not d:
            continue
        if d not in valid:
            findings.append(Finding(
                level="ERROR", code="DIATAXIS-INVALID",
                doc_rel=doc.rel_path, line=1,
                message=f"diataxis='{d}' 不在允许值 {sorted(valid)}",
                fix_hint=f"选 {', '.join(valid)} 之一",
            ))
    return findings


def check_status_enum(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("status_enum", {}).get("enabled", False):
        return []
    findings = []
    sm = config["frontmatter"].get("status_machine")
    if not sm:
        return findings
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        s = doc.frontmatter.get("status", "")
        if not s:
            continue
        doc_type = doc.doc_type
        if doc_type and doc_type in sm:
            valid = set(sm[doc_type])
            if s not in valid:
                findings.append(Finding(
                    level="ERROR", code="STATUS-INVALID",
                    doc_rel=doc.rel_path, line=1,
                    message=f"status='{s}' 不在 {doc_type} 的允许值: {valid}",
                ))
    return findings


def check_depends_on(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("depends_on", {}).get("enabled", False):
        return []
    findings = []
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        deps = doc.frontmatter.get("depends_on", []) or []
        if isinstance(deps, str):
            deps = [deps]
        for dep_id in deps:
            if not index.find(dep_id):
                findings.append(Finding(
                    level="ERROR", code="DEP-NOT-FOUND",
                    doc_rel=doc.rel_path, line=1,
                    message=f"depends_on 引用了不存在的文档 ID: {dep_id}",
                ))
    return findings


def resolve_doc_ref(index: DocIndex, ref: str, source_doc: Document,
                    project_dir: Optional[Path] = None,
                    config: Optional[dict] = None) -> Optional[Document]:
    """按 doc_id 或相对路径解析文档引用（R10 双表达兼容：`superseded_by: ADR-002`
    与 `superseded_by: new.md` 等价；路径相对源文档目录或项目根）。"""
    hit = index.find(ref)
    if hit:
        return hit
    if project_dir is None and config:
        project_dir = config.get("_project_dir")
    if not project_dir:
        return None
    project_dir = Path(project_dir).resolve()
    for base in (source_doc.path.parent, project_dir):
        cand = (base / ref).resolve()
        try:
            rel = cand.relative_to(project_dir).as_posix()
        except ValueError:
            continue
        hit = index.find_by_path(rel)
        if hit:
            return hit
    return None


def check_supersedes(index: DocIndex, config: dict,
                     fix: bool = False, project_dir: Optional[Path] = None) -> list[Finding]:
    if not config["checks"].get("supersedes", {}).get("enabled", False):
        return []
    findings = []
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        sb = doc.frontmatter.get("superseded_by")
        if sb:
            target = resolve_doc_ref(index, str(sb), doc, project_dir=project_dir)
            if not target:
                findings.append(Finding(
                    level="ERROR", code="SUPERSEDED-BY-NOT-FOUND",
                    doc_rel=doc.rel_path, line=1,
                    message=f"superseded_by={sb} 但目标文档不存在",
                ))
            else:
                target_sup = target.frontmatter.get("supersedes", []) or []
                if isinstance(target_sup, str):
                    target_sup = [target_sup]
                # 反向引用同样双表达兼容：id、相对路径、纯文件名任一命中即可
                acceptable = {doc.doc_id, doc.rel_path, doc.path.name}
                if not acceptable.intersection({str(x) for x in target_sup}):
                    if fix and project_dir:
                        # Auto-fix: 补上缺失的 supersedes
                        updated = list(target_sup) + [doc.doc_id]
                        target.frontmatter["supersedes"] = updated
                        changed = write_document(target, project_dir, dry_run=False, backup=True)
                        if changed:
                            findings.append(Finding(
                                level="INFO", code="SUPERSEDES-FIXED",
                                doc_rel=target.rel_path, line=1,
                                message=f"已自动补 supersedes: 添加 {doc.doc_id}",
                                auto_fixable=True,
                            ))
                            _audit_log(project_dir, "fix-supersedes", doc.doc_id,
                                       {"target": target.rel_path, "added": doc.doc_id})
                            continue
                    findings.append(Finding(
                        level="ERROR", code="SUPERSEDES-NOT-BIDIRECTIONAL",
                        doc_rel=doc.rel_path, line=1,
                        message=f"superseded_by={sb}，但 {sb} 的 supersedes 不含 {doc.doc_id}",
                        fix_hint="运行 --fix 自动补全",
                        auto_fixable=True,
                    ))
        # P1-3（DOC-090 / TK-0097）：plans 退役通道——已收口必须 status=superseded
        # 且迁 docs/archive/；反之声明 superseded_by 者必须同步 status。
        _status = str(doc.frontmatter.get("status", ""))
        if _status == "superseded" and doc.rel_path.startswith("docs/plans/"):
            findings.append(Finding(
                level="ERROR", code="PLAN-RETIRED-LOCATION",
                doc_rel=doc.rel_path, line=1,
                message="status=superseded 的计划仍在 docs/plans/——应迁 docs/archive/",
            ))
        if sb and _status != "superseded" and doc.rel_path.startswith("docs/plans/"):
            findings.append(Finding(
                level="ERROR", code="PLAN-RETIRED-STATUS",
                doc_rel=doc.rel_path, line=1,
                message=f"声明 superseded_by={sb} 但 status={_status!r}（应为 superseded）",
            ))
    return findings


def check_links(index: DocIndex, config: dict, project_dir: Path) -> list[Finding]:
    if not config["checks"].get("links", {}).get("enabled", False):
        return []
    findings = []
    for doc in index.docs:
        for text, url, line in extract_links(doc):
            target_path, anchor = resolve_link(doc, url, project_dir)
            # I-099：断链判定。`resolve_link` 仅在目标不可解析时返 None——
            # `extract_links` 上游已穷尽排除谓词（lib:427-455）：任意 `scheme:`
            # 前缀（http/https/mailto/ftp/tel/file/data…）与模板占位（含 {{/}}）
            # 均被滤除，markdown title 已由 `link_target` 剥离；纯锚点 `#x` 走
            # `if not path_part: return source_doc.path, anchor` **不返 None**
            # ⇒ 到达此处的 `target_path is None` 等价于「相对路径不可解析」= 断链。
            # 原实现把 None 与「目标缺失」两条都写成 `continue`（`:371` 的
            # `url.startswith("#")` 为死分支），`:374` 的 LINK-BROKEN 恒不可达
            # ⇒ 断链恒不报（假绿）。
            #
            # 审核轮 P2-6：`resolve_link` 只在 `target.exists()` 为真时返回非 None
            # 路径，故 `or not target_path.exists()` 是恒 False 的残留死条件，
            # 已删（避免读者误以为 None 与「缺失」是两类情形）。
            if target_path is None:
                findings.append(Finding(
                    level="ERROR", code="LINK-BROKEN",
                    doc_rel=doc.rel_path, line=line,
                    message=f"链接断裂: [{text}]({url})",
                    fix_hint="修正路径或移除链接",
                ))
    return findings


def check_anchors(index: DocIndex, config: dict,
                  project_dir: Path) -> list[Finding]:
    """检查锚点引用是否在目标文档中存在（来自 DEP）。

    I-106：此前只把含显式 `<a id="...">` 的文档放入 `anchor_map`（markdown
    标题锚不识别）⇒ `target_rel in anchor_map` 近乎恒 False、`#anchor` 校验
    静默跳过；且基准用了 CWD（`Path(".")`）与 `doc.path.parents[1]`（≠ 项目
    根）。现并入 ATX 标题锚、以 `project_dir` 为基准，并把「目标可解析、落在
    项目内却未入索引」显式记为 `ANCHOR-TARGET-UNINDEXED`（不静默跳过）。
    """
    if not config["checks"].get("anchors", {}).get("enabled", False):
        return []
    findings = []
    # 构建所有文档的锚点索引（显式锚 + ATX 标题锚）
    anchor_map: dict[str, set[str]] = {}
    for doc in index.docs:
        anchors = [a for a, _ in extract_anchors(doc)]
        anchors += [a for a, _ in extract_heading_anchors(doc)]
        if anchors:
            anchor_map[doc.rel_path] = set(anchors)
    indexed = {doc.rel_path for doc in index.docs}
    root = project_dir.resolve()

    for doc in index.docs:
        for text, url, line in extract_links(doc):
            if "#" not in url:
                continue
            path_part, anchor = url.rsplit("#", 1)
            if not anchor:
                continue
            # 找目标文档
            if not path_part:
                target_rel = doc.rel_path
            else:
                target_path, _ = resolve_link(doc, url, project_dir)
                target_rel = None
                if target_path is not None and target_path.exists():
                    try:
                        target_rel = str(target_path.relative_to(root))
                    except ValueError:
                        # 目标落在项目外：非本索引面，跳过
                        target_rel = None
            if target_rel is not None:
                if target_rel in indexed:
                    # TK-hypit-0004 P1-2：锚点比较前 unquote——编码锚点
                    # （#%E6%9E%B6…）须与解码后的标题锚/显式 id 比对
                    if unquote(anchor) not in anchor_map.get(target_rel, set()):
                        findings.append(Finding(
                            level="WARNING", code="ANCHOR-NOT-FOUND",
                            doc_rel=doc.rel_path, line=line,
                            message=f"锚点 #{anchor} 在 {target_rel} 中不存在",
                            fix_hint=f"在目标文档中插入 <a id='{unquote(anchor)}'></a>",
                        ))
                else:
                    # 目标可解析且落在项目内，却未入索引 ⇒ 显式告警（不静默跳过）
                    findings.append(Finding(
                        level="WARNING", code="ANCHOR-TARGET-UNINDEXED",
                        doc_rel=doc.rel_path, line=line,
                        message=(f"锚点目标 {target_rel} 未入文档索引，"
                                 f"无法校验 #{anchor}"),
                        fix_hint="将目标文档纳入扫描面，或改用已索引文档",
                    ))
    return findings


def check_anchor_format(index: DocIndex, config: dict) -> list[Finding]:
    """检查锚点 ID 格式是否符合配置的 pattern（来自 DEP）。"""
    if not config["checks"].get("anchor_format", {}).get("enabled", False):
        return []
    pattern_str = config["frontmatter"].get("anchor_pattern", "")
    if not pattern_str:
        return []
    try:
        pattern = re.compile(pattern_str)
    except re.error:
        return [Finding(level="ERROR", code="ANCHOR-PATTERN-INVALID",
                        doc_rel="", line=0,
                        message=f"anchor_pattern 正则无效: {pattern_str}")]
    findings = []
    for doc in index.docs:
        for anchor_id, line in extract_anchors(doc):
            if not pattern.match(anchor_id):
                findings.append(Finding(
                    level="WARNING", code="ANCHOR-FORMAT",
                    doc_rel=doc.rel_path, line=line,
                    message=f"锚点 id='{anchor_id}' 不符合模式 {pattern_str}",
                ))
    return findings


def check_stale_docs(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("stale_docs", {}).get("enabled", False):
        return []
    stale_days = config["health"]["stale_days"]

    stale_source = config["health"].get("stale_source", "mtime")
    findings = []
    _batch = {}
    if stale_source == "git":
        _batch = git_last_commit_days_ago_many(
            [doc.path for doc in index.docs if doc.status == "active"])
    for doc in index.docs:
        if doc.status != "active":
            continue
        if stale_source == "git":
            days = _batch.get(str(doc.path))
            if days is None:
                days = git_last_commit_days_ago(doc.path)
            if days is None:
                days = doc.modified_days_ago()
        else:
            days = doc.modified_days_ago()
        if days > stale_days:
            findings.append(Finding(
                level="WARNING", code="STALE",
                doc_rel=doc.rel_path, line=0,
                message=f"活跃文档 {days} 天未更新（阈值: {stale_days} 天，来源: {stale_source}）",
                fix_hint="复审内容并更新, 或改为 reference/deprecated",
            ))
    return findings


def check_doc_size(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("doc_size", {}).get("enabled", False):
        return []
    max_lines = config["health"]["max_doc_lines"]
    findings = []
    for doc in index.docs:
        line_count = len(doc.raw.split("\n"))
        if line_count > max_lines:
            findings.append(Finding(
                level="WARNING", code="DOC-OVERSIZE",
                doc_rel=doc.rel_path, line=0,
                message=f"文档 {line_count} 行，超过阈值 {max_lines}",
                fix_hint="考虑拆分文档",
            ))
    return findings


def check_tbd_todos(index: DocIndex, config: dict,
                    fix: bool = False, project_dir: Optional[Path] = None) -> list[Finding]:
    if not config["checks"].get("tbd_todos", {}).get("enabled", False):
        return []
    findings = []
    for doc in index.docs:
        if not doc.frontmatter:
            continue
        tbds = extract_tbds(doc)
        open_count = sum(1 for t in tbds if t[0] in ("TODO", "TBD", "FIXME"))
        fm_count = doc.frontmatter.get("tbd_count")
        if fm_count is not None and fm_count != open_count:
            if fix and project_dir:
                doc.frontmatter["tbd_count"] = open_count
                changed = write_document(doc, project_dir, dry_run=False, backup=True)
                if changed:
                    findings.append(Finding(
                        level="INFO", code="TBD-COUNT-FIXED",
                        doc_rel=doc.rel_path, line=0,
                        message=f"tbd_count 已自动同步: {fm_count} → {open_count}",
                        auto_fixable=True,
                    ))
                    _audit_log(project_dir, "fix-tbd-count", doc.doc_id or "?",
                               {"doc": doc.rel_path, "old": fm_count, "new": open_count})
                    continue
            findings.append(Finding(
                level="WARNING" if open_count > 0 else "INFO",
                code="TBD-COUNT-STALE",
                doc_rel=doc.rel_path, line=0,
                message=f"tbd_count={fm_count}，实际={open_count}",
                fix_hint="运行 --fix 自动同步",
                auto_fixable=True,
            ))
        elif fm_count is None and open_count > 0:
            findings.append(Finding(
                level="INFO", code="TBD-TODO",
                doc_rel=doc.rel_path, line=0,
                message=f"存在 {open_count} 个 TBD/TODO 标记（frontmatter 无 tbd_count）",
            ))
    return findings


def check_references(index: DocIndex, config: dict,
                     fix: bool = False, project_dir: Optional[Path] = None) -> list[Finding]:
    if not config["checks"].get("references", {}).get("enabled", False):
        return []
    patterns = config["references"].get("patterns", {})
    if not patterns:
        return []
    findings = []

    # Build definition set from frontmatter defined_refs field (explicit declaration)
    defined: dict[str, set[str]] = {}
    for doc in index.docs:
        fm_refs = doc.frontmatter.get("defined_refs", []) or []
        if isinstance(fm_refs, str):
            fm_refs = [fm_refs]
        for pat_name, _ in patterns.items():
            for r in fm_refs:
                defined.setdefault(pat_name, set()).add(r)

    # Check: body text matches that are NOT in any defined_refs = undefined references
    for doc in index.docs:
        refs = extract_references(doc.body, patterns)
        for pat_name, matches in refs.items():
            all_defined = defined.get(pat_name, set())
            undefined = sorted(set(matches) - all_defined)
            for ref in undefined:
                if fix and project_dir:
                    current_refs = doc.frontmatter.get("defined_refs", []) or []
                    if isinstance(current_refs, str):
                        current_refs = [current_refs]
                    if ref not in current_refs:
                        updated = list(current_refs) + [ref]
                        doc.frontmatter["defined_refs"] = updated
                        changed = write_document(doc, project_dir, dry_run=False, backup=True)
                        if changed:
                            findings.append(Finding(
                                level="INFO", code="REF-FIXED",
                                doc_rel=doc.rel_path, line=0,
                                message=f"已自动添加 defined_refs: {ref}",
                                auto_fixable=True,
                            ))
                            _audit_log(project_dir, "fix-ref", doc.doc_id or "?",
                                       {"doc": doc.rel_path, "added_ref": ref})
                            continue
                findings.append(Finding(
                    level="WARNING", code="REF-UNDEFINED",
                    doc_rel=doc.rel_path, line=0,
                    message=f"引用 {pat_name}:{ref} 未找到对应的定义",
                    fix_hint="运行 --fix 自动添加 defined_refs 或手动补充定义",
                    auto_fixable=True,
                ))
    return findings


# ═══════════════════════════════════════════════════════════
# 索引一致性（R10「主索引」维度实现，来自 envoytask 实战反馈）
# ═══════════════════════════════════════════════════════════

INDEX_VERSION_TOKEN_RE = re.compile(r"^(\d+(?:\.\d+)*)")
INDEX_TITLE_TOKEN_RE = re.compile(r"^([^|]+?)\s*$")

# DOC-102 批A：html 旁路 glob 默认（index_sync.html_sources；[]=显式关闭）
DEFAULT_HTML_SOURCES = ["docs/**/*.html"]
BASELINE_SCHEMA = "doc-index-baseline/v1"
REPORT_SCHEMA = "index-sync-report/v1"
# baseline checks 白名单（R1 P2-5：非法扩宽检测；集合真源与 ALL_CHECKS 注册名对齐）
_BASELINE_KNOWN_CHECKS = frozenset({"index_sync", "doc_placement"})
# baseline 不得吸收的码：配置错误/写盘失败属运行态故障，吸收即掩盖真问题。
_BASELINE_NON_ABSORBABLE = frozenset({"INDEX-HTML-SOURCES", "INDEX-WRITE-FAILED"})
# 版本列占位 token：空串 / 破折号 / N/A 等——计划批A-3「空/`—` 时不得静默跳过」
_VERSION_PLACEHOLDER_RE = re.compile(
    r"^(?:[—–‐\-_]+|n/?a|none|null|tbd|todo|无|待定|待填)?\s*$",
    re.IGNORECASE,
)


def _is_readonly_mirror(doc) -> bool:
    """镜像派生真源：frontmatter `derived-readonly: true|1`（非文件名约定）。"""
    v = str(doc.frontmatter.get("derived-readonly", "") or "").strip().lower()
    return v in ("true", "1")


def _version_cell_is_placeholder(cell: str) -> bool:
    """版本单元格是否为「占位 token」：空 / `—` / `N/A` / TBD / 待定 / `-`。

    非占位文本（`v1.0` / `见附录` / `1.0 (draft)`）不算占位——R2 N3：旧判据
    「无 `^\\d+` 前缀即占位」会把 `v1.0` 误报成 EMPTY-VERSION。
    """
    s = (cell or "").strip()
    if not s:
        return True
    if INDEX_VERSION_TOKEN_RE.match(s):
        return False
    return bool(_VERSION_PLACEHOLDER_RE.match(s))


def _norm_finding_fingerprint(f: Finding) -> str:
    """baseline 稳定键：code+doc_rel+消息模板（去数字/引号空白），不含 line。"""
    import hashlib
    msg = re.sub(r"\d+", "N", f.message)
    msg = re.sub(r"[\s\"']+|…", "", msg)[:160]
    raw = f"{f.code}|{f.doc_rel}|{msg}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _load_index_baseline(config: dict, project_dir: Path) -> dict:
    cfg = config.get("index_sync", {})
    rel = cfg.get("baseline_path", ".governance/baselines/doc-index-sync.json")
    path = Path(project_dir) / rel
    if not path.is_file():
        return {"schema": BASELINE_SCHEMA, "checks": ["index_sync"], "entries": [],
                "recorded_with": "record-baseline"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SystemExit(f"❌ baseline 损坏：{path}（{e}）") from e
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise SystemExit(f"❌ baseline schema 非法：{path}")
    # 非法 checks 扩宽 fail-loud（R1 P2-5：防手工塞未知检查名稀释过滤）
    # I-149⑤：写侧会写出 `checks: []`（record 后无条目），读侧必须**原样**
    # 认空集——旧 `or ["index_sync"]` 把空列表回落成 index_sync，形成
    # 「写 []、读 [index_sync]」的读写语义分叉。仅**缺键**（旧 schema）回落默认。
    checks_raw = data.get("checks")
    if checks_raw is None:
        checks_raw = ["index_sync"]
    if not isinstance(checks_raw, list):
        raise SystemExit(f"❌ baseline checks 须为 list：{path}")
    unknown = set(map(str, checks_raw)) - _BASELINE_KNOWN_CHECKS
    if unknown:
        raise SystemExit(
            f"❌ baseline checks 含未注册名 {sorted(unknown)}（允许集 "
            f"{sorted(_BASELINE_KNOWN_CHECKS)}）：{path}——请 --record-baseline 重录")
    return data


def _baseline_check_prefix(check_name: str) -> str:
    """检查名 → 该 check 消费的 finding 码前缀。"""
    return "PLACEMENT-" if check_name == "doc_placement" else "INDEX-"


def _baseline_eligible_entries(baseline: dict, check_name: str) -> list[dict]:
    """baseline 中「本 check 有资格消费」的 entries（P1-1 跨 check 隔离）。

    两个条件同时成立才算：① `baseline["checks"]` 含本 check；② entry 的 code
    前缀归本 check。`check_placement` 不得把 INDEX 条目算成「未命中」，
    反之亦然。
    """
    # I-149⑤：空列表 = 无任何 check 登记（写侧真实形态），不得回落 index_sync
    checks_raw = baseline.get("checks")
    checks = set(map(str, ["index_sync"] if checks_raw is None else checks_raw))
    if check_name not in checks:
        return []
    prefix = _baseline_check_prefix(check_name)
    return [e for e in baseline.get("entries", [])
            if isinstance(e, dict) and str(e.get("code", "")).startswith(prefix)]


def _apply_index_baseline(findings: list[Finding], baseline: dict,
                          project_dir: Path, *,
                          check_name: str = "index_sync",
                          owns_baseline: bool = False) -> list[Finding]:
    """命中 baseline → INFO suppress（默认）；手扩 baseline 多余项 → WARNING 只降不升。

    R1 P2-5：
      ① checks 字段生效——仅 suppress 清单内检查码（批A 仅 index_sync）；
      ② 无 recorded_with 元数据且有 entries → 手工扩宽可疑，发一次性 WARNING；
      ③ 非法 checks 名在 _load_index_baseline fail-loud。

    P1-1（收敛闸 R1）：stale/used 按**本 check 消费面**过滤——`check_placement`
    只对 PLACEMENT 条目求差、`check_index_sync` 只对 INDEX 条目求差；另一个
    check 的条目不再被误报「未命中」。
    `owns_baseline`：只有 baseline 文件的属主 check（index_sync）发文件级
    HAND-EXPAND，避免两 check 各报一次。
    """
    eligible = _baseline_eligible_entries(baseline, check_name)
    allowed = {e.get("fingerprint") for e in eligible}
    recorded = str(baseline.get("recorded_with") or "") == "record-baseline"
    prefix = _baseline_check_prefix(check_name)
    out: list[Finding] = []
    used: set[str] = set()
    for f in findings:
        if f.code.startswith("INDEX-FIXED") or f.code.startswith("CHECK-CRASH"):
            out.append(f)
            continue
        if f.code in _BASELINE_NON_ABSORBABLE:
            out.append(f)  # 配置错误/写盘失败不入 baseline（吸收=掩盖故障）
            continue
        if f.level == "INFO" and (f.code.startswith("INDEX-")
                                  or f.code.startswith("PLACEMENT-")):
            out.append(f)
            continue
        if not (f.code.startswith("INDEX-") or f.code.startswith("PLACEMENT-")):
            out.append(f)
            continue
        # 本 check 消费面过滤：不属于本 check 前缀的 findings 原样保留
        if not f.code.startswith(prefix):
            out.append(f)
            continue
        fp = _norm_finding_fingerprint(f)
        if fp in allowed and f.level in ("ERROR", "WARNING"):
            used.add(fp)
            out.append(Finding(
                level="INFO", code="INDEX-BASELINE-SUPPRESSED",
                doc_rel=f.doc_rel, line=f.line,
                message=f"baseline 吸收：{f.code} {f.message[:80]}",
                auto_fixable=False,
            ))
            continue
        out.append(f)
    stale = allowed - used
    if stale:
        out.append(Finding(
            level="WARNING", code="INDEX-BASELINE-STALE",
            doc_rel=".governance/baselines/doc-index-sync.json", line=1,
            message=(f"baseline 有 {len(stale)} 条本检查项（{check_name}）条目未命中"
                     "（只降不升）——请 --record-baseline 重录收缩"),
            fix_hint="python3 scripts/shared/doc-governance/doc_governance.py --project-dir . --check index_sync --record-baseline",  # noqa: E501
            auto_fixable=False,
        ))
    if owns_baseline and allowed and not recorded:
        out.append(Finding(
            level="WARNING", code="INDEX-BASELINE-HAND-EXPAND",
            doc_rel=".governance/baselines/doc-index-sync.json", line=1,
            message=(f"baseline 有 {len(allowed)} 条 entries 但无 recorded_with"
                     "元数据——疑似手工扩宽；请 PR 评审或 --record-baseline 重录"),
            fix_hint="python3 scripts/shared/doc-governance/doc_governance.py --project-dir . --check index_sync --record-baseline",  # noqa: E501
            auto_fixable=False,
        ))
    return out


def _collect_html_bypass_docs(project_dir: Path, config: dict,
                              errors: list[str] | None = None) -> list:
    """IDX/PLC 专用 html 清单：不入全局 DocIndex.docs（N2 爆炸半径 0）。

    html_sources 缺键/null=DEFAULT；[]=显式关闭；非空 list=按 glob 采集。
    复用 scan.skip_prefixes + hard-floor + gitignore 过滤（N13/O2；R1 P2-1）。

    P2-10 配置健壮性：非 list（如字符串）不再静默关闭旁路，绝对 glob 不再
    裸抛 `NotImplementedError`——两者都向 `errors` 追加可读错误串，由调用方
    落成 `INDEX-HTML-SOURCES` ERROR finding（fail-loud 且不中断其余检查）。
    """
    from doc_governance_lib import (
        _HARD_FLOOR_DIRS,
        Document,
        _gitignored_filter,
    )

    def _err(msg: str) -> None:
        if errors is not None:
            errors.append(msg)

    cfg = config.get("index_sync", {})
    sources = cfg.get("html_sources", DEFAULT_HTML_SOURCES)
    if sources is None:
        sources = DEFAULT_HTML_SOURCES
    if not isinstance(sources, list):
        _err(f"index_sync.html_sources 须为 glob 字符串 list（当前 "
             f"{type(sources).__name__}）——显式关闭请写 []，缺省请删除该键")
        return []
    if not sources:
        return []
    skip = set(config.get("scan", {}).get("skip_prefixes", []))
    # D-7/BL015：html 旁路必须尊重 `html_doc.exclude_dirs`（check-html-doc 的
    # 显式排除面）——同一项目两套作用域会让「零治理目录」里的生成物仍被
    # IDX 计/报，用户显式排除失效。
    html_cfg = config.get("html_doc", {}) or {}
    raw_exclude = html_cfg.get("exclude_dirs", [])
    if raw_exclude is None:
        raw_exclude = []
    if not isinstance(raw_exclude, list):
        _err(f"html_doc.exclude_dirs 须为字符串 list（当前 "
             f"{type(raw_exclude).__name__}）——显式不排除请写 []")
        raw_exclude = []
    exclude_dirs = [str(x).strip().strip("/") for x in raw_exclude if str(x).strip()]
    candidates: list[Path] = []
    for pattern in sources:
        pat = str(pattern).strip()
        if not pat:
            continue
        # pathlib glob 语义：docs/**/*.html 含子树；docs/*.html 仅直接子级
        try:
            matched = list(project_dir.glob(pat))
        except NotImplementedError:
            _err(f"index_sync.html_sources 含绝对 glob {pat!r}——pathlib 只支持"
                 "相对 pattern，请改为项目内相对 glob（如 docs/**/*.html）")
            continue
        except (ValueError, OSError) as e:
            _err(f"index_sync.html_sources 条目 {pat!r} 无法解析（{e}）")
            continue
        for f in matched:
            if not f.is_file() or f.suffix.lower() != ".html":
                continue
            rel = str(f.relative_to(project_dir)).replace("\\", "/")
            parts = rel.split("/")
            if any(s in parts for s in skip):
                continue
            if any(rel.startswith(p) for p in skip):
                continue
            if any(seg in _HARD_FLOOR_DIRS for seg in parts):
                continue
            if any(rel == ex or rel.startswith(ex + "/") for ex in exclude_dirs):
                continue  # html_doc.exclude_dirs（零治理目录）：IDX 同口径排除
            candidates.append(f)
    # 与 scan_docs 同款 gitignore 过滤（R1 P2-1：gitignored 生成物不入分母）
    candidates = _gitignored_filter(project_dir, candidates)
    out = []
    for f in sorted(set(candidates)):
        text = f.read_text(encoding="utf-8", errors="replace")
        meta = parse_html_doc_meta(text)
        if meta is None:
            continue  # 无 doc-meta → 不入账（不 WARN 刷屏；批A-4 验收）
        rel = str(f.relative_to(project_dir)).replace("\\", "/")
        doc = Document(path=f, rel_path=rel, frontmatter=meta, body="", raw=text,
                       status=str(meta.get("status", "unknown")), id_field="id")
        if str(meta.get("derived-readonly", "")).lower() in ("true", "1"):
            continue  # 镜像派生不入 IDX
        out.append(doc)
    return out


def _docs_for_index(index: DocIndex, config: dict, project_dir: Path,
                    errors: list[str] | None = None) -> list:
    """IDX / PLC 共用的文档清单：md 全局索引 + html 旁路，按 rel_path 去重。

    BL015 / D-6：PLC 曾只遍历 `index.docs` → structured-html 完全逃过
    C1/C2/C6/C7（新格式漏报），而 `_collect_html_bypass_docs` docstring 却写
    「IDX/PLC 专用」。现两检查共用本清单：同作用域（含 `html_doc.exclude_dirs`
    与 hard-floor/gitignore 过滤链），rel_path 去重防止同文档双份 findings。
    """
    out = list(index.docs)
    seen = {d.rel_path for d in out}
    for doc in _collect_html_bypass_docs(project_dir, config, errors=errors):
        if doc.rel_path in seen:
            continue
        seen.add(doc.rel_path)
        out.append(doc)
    return out


_HTML_DOC_META_RE = re.compile(
    r"<doc-meta\b([^>]*)>", re.IGNORECASE | re.DOTALL)
_HTML_ATTR_RE = re.compile(r'([A-Za-z_][\w:-]*)\s*=\s*"([^"]*)"')


def parse_html_doc_meta(text: str) -> dict | None:
    """structured-html-v1 的 <doc-meta> → frontmatter 等价 dict；无标签返回 None。

    P1-3：真实生成器（`engines/doc_gate/md_to_html.py`）同时写 DOM
    `id="doc"` 与 `doc-id=<真ID>`——**显式优先 doc-id/doc_id**，`id` 只在
    二者都缺失时作兼容兜底。否则每篇真实 html 的 doc_id 都会是 `"doc"`。
    """
    m = _HTML_DOC_META_RE.search(text)
    if not m:
        return None
    attrs = dict(_HTML_ATTR_RE.findall(m.group(1)))
    # 属性名归一：doc-id / doc_id → id（优先级：doc-id > doc_id > 原生 id）
    explicit = attrs.pop("doc-id", None)
    if explicit is None:
        explicit = attrs.pop("doc_id", None)
    else:
        attrs.pop("doc_id", None)  # 两写时丢弃低优先级别名，避免残留脏键
    if explicit is not None:
        attrs["id"] = explicit
    return attrs


# 表头列名 → 规范列槽（TK-0006：hypit 40_架构设计 域 INDEX 列序不同引发
# 100 条 STATUS-MISMATCH 误报与 --fix 误写风险；按表头自动映射优先于全局 columns）
_HEADER_COL_ALIASES = {
    "doc_id": ("doc_id", "编号", "id", "#", "文档编号"),
    "link": ("文档", "链接", "文件"),
    "status": ("状态",),
    "version": ("版本",),
    "title": ("标题", "title", "名称"),
}


def _header_column_mapping(header_cells: list[str] | None) -> dict | None:
    """表头 → 列槽映射；**四核心列不齐即 None**（不做全局兜底）。

    R2 N1：旧 `_columns_for` 表头映射失败会回退全局 `columns`，导致
    「任意 pipe 表都像文档索引表」；选表判据必须能区分「可直接映射」与
    「靠兜底凑齐」。
    """
    if not header_cells:
        return None
    names = [re.sub(r"\*", "", c).strip() for c in header_cells]
    lowered = [c.lower() for c in names]
    mapping: dict = {}
    for slot, aliases in _HEADER_COL_ALIASES.items():
        for alias in aliases:
            if alias in names:
                mapping[slot] = names.index(alias)
                break
            if alias.lower() in lowered:
                mapping[slot] = lowered.index(alias.lower())
                break
    if all(k in mapping for k in ("doc_id", "link", "status", "version")):
        return mapping
    return None


def _columns_override_for(readme: Path, cfg: dict) -> dict | None:
    """`columns_overrides` 按路径（全路径或 `/后缀`）匹配 → 列序；无匹配 None。"""
    overrides = cfg.get("columns_overrides", {})
    if not isinstance(overrides, dict):
        return None
    for key, cols in overrides.items():
        key_s = str(key)
        if (str(readme) == key_s
                or str(readme).endswith("/" + key_s)) and isinstance(cols, dict):
            return dict(cols)
    return None


def _columns_for(readme: Path, cfg: dict, header_cells: list[str] | None) -> dict:
    """决定一份索引的列序：per-index 覆写 > 表头自动映射 > 全局 columns。

    选表（`_find_doc_index_table_anchor`）不走这里的全局兜底——它要求表头
    可直接映射四核心列，或 columns_overrides 显式指定。
    """
    override = _columns_override_for(readme, cfg)
    if override is not None:
        return override
    mapping = _header_column_mapping(header_cells)
    if mapping is not None:
        return mapping
    base_cols = dict(cfg.get("columns", {"doc_id": 0, "link": 1, "status": 2, "version": 3}))
    return base_cols


def _parse_index_rows(readme: Path, cfg: dict) -> tuple[list[dict], list[dict]]:
    """解析一份 README 索引表，返回 (行 dict 列表, 可疑行列表)。

    可疑行（TK-0005，hypit 反馈）：含 md 链接、像文档索引行，但 id 列词法
    不匹配 id_cell_pattern/collective_pattern —— 旧版直接 continue 静默跳过，
    导致文档明明已登记却报 INDEX-MISSING（fail-silent）。现交由调用方产
    WARNING（INDEX-ID-SUSPECT），不再无声吞行。

    DOC-102 批A：链接后缀放行 .html；title 列可选映射进 cols。
    DOC-102 P1-2：先剥离 fenced code block（含 info string），围栏内的示例表
    不参与解析；列序**逐表**重算（同文件多表各用自己表头，图例表不再污染
    文档表解析）。
    D-1（BL017）：**空行打断索引表**——表被空行切成两张后，空行之后的 pipe
    行原被当新表「表头」静默吞掉（video 40_08 由已识别变 INDEX-MISSING）。
    **显式裁定（I-149③）**：空行后、无分隔行、首格匹配 id 词法且长度满足
    上一表列序的 pipe 行组，一律按**上一表数据行（按列序兼容）**解析——
    包括单行与多行续行；不再尝试「把它当新表表头」。理由：无分隔行的 pipe
    表在 Markdown 里本就不是合法表（GFM 要求分隔行），把它猜成新表会在
    真实索引里制造「表头行被当文档行/文档行被当表头」的双向误判；兼容
    解析 + 不静默（下方短行/无法兼容发 ID-SUSPECT）是唯一可判定且可回归的
    口径。夹具：tests.test_doc102_index_batch_a::TestD1BlankLineSplitTable
    与 tests.test_i149_acceptance_residuals::TestD1NoSeparatorNewTable——
    「`| R-01 | … |` 形态的无分隔行组」按列序**逐行**并入上一表（首格是
    合法 id → 作为数据行发出），行为已锁定；若它本意是新表表头，用户会
    在索引一致性检查里看到对应 INDEX-* 信号，而非静默吞掉。
    无法兼容但含本地文档链接时发 ID-SUSPECT WARNING，绝不静默吞行
    （TK-0005 原则）。短行（列数不足）与首格非 id 行同规则：**含本地文档
    链接**才发 suspect；不含链接的短行按纯文本行处理（不参与索引）。
    残余（P3-2）：无链接短行仍不进 rows——它们不构成文档条目，故不报。
    """
    id_re = re.compile(cfg.get("id_cell_pattern", r"^[A-Z][A-Z0-9]*-\d+$"))
    collective_re = re.compile(cfg.get("collective_pattern", r"^[A-Z][A-Z0-9]*-\d+~\d+$"))
    rows: list[dict] = []
    suspects: list[dict] = []
    try:
        text = readme.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows, suspects
    lines = text.split("\n")
    fenced = _fenced_lines(lines)
    table: dict | None = None  # {"header": cells, "cols": cols|None, "start_line": n}
    prev_cols: dict | None = None  # 最近一张已解析出列序的表（D-1 续行依据）

    def _is_id_cell(cell: str) -> bool:
        return bool(id_re.match(cell) or collective_re.match(cell))

    def _is_index_table(header: list[str]) -> bool:
        """该 pipe 表是否为文档索引表。

        三级判据（与 `_find_doc_index_table_anchor` 的选表口径对齐）：
          ① `columns_overrides` 对该文件显式指定 → 是；
          ② 表头可直接映射四核心列 → 是；
          ③ 表头不可映射但**列数足以容纳四核心列**（`len(header) > max(cols)`）
             → 仍按全局 `columns` 解析。这一条是必需的兼容：本项目索引表头
             写作 `doc_id | 标题 | 状态 | 版本`——用「标题」列承载链接，表头
             没有「链接」字样，②必然失败，只有兜底列序能与实际列位对上。

        **反例（本判据要挡的）**：README 的「项 / 值」速览表（2 列）、
        「域 / 说明 / 入口」导航表（3 列）。列数不足，兜底列序会把每一行都
        判成"列数不足的文档行"，凡含本地 .md 链接即发 INDEX-ID-SUSPECT，
        把导航表整表误报成可疑索引行。
        """
        if _columns_override_for(readme, cfg) is not None:
            return True
        if _header_column_mapping(header) is not None:
            return True
        base_cols = cfg.get("columns", {"doc_id": 0, "link": 1, "status": 2, "version": 3})
        return len(header) > max(base_cols.values())

    def _local_links(cells: list[str]) -> list:
        # P1-2（复审）：只认本地 .md/.html 相对链接——外链/锚点属导航行
        ok_sfx = (".md", ".markdown", ".html")
        return [
            m for m in MD_LINK_RE.finditer("".join(cells))
            if (t := m.group(2))
            and not t.startswith(("#", "http://", "https://"))
            and t.split("#")[0].rstrip("/").lower().endswith(ok_sfx)
        ]

    def _emit(line_no: int, cells: list[str], cols: dict,
              is_index: bool = True) -> None:
        # R2 N1 补完：表头无法映射四核心列且无 columns_overrides 的 pipe 表
        # （README 的「项/值」速览表、「域/说明/入口」导航表等）不是文档索引表，
        # 整表跳过——既不产出 rows，也不发 INDEX-ID-SUSPECT。此前靠全局
        # `columns` 兜底解析，2-3 列的导航行一律被判"列数不足的文档行"，
        # 凡含本地 .md 链接即报可疑，把导航表全部误报成可疑索引行。
        if not is_index:
            return
        if len(cells) <= max(cols.values()):
            # I-149③：列数不足的「像文档行」不得静默丢弃（含本地链接 → 报可疑）
            if _local_links(cells):
                suspects.append({
                    "readme": readme, "line_no": line_no,
                    "id_cell": cells[0] if cells else "", "cells": cells,
                })
            return
        id_cell = cells[cols["doc_id"]]
        if not _is_id_cell(id_cell):
            if _local_links(cells):
                suspects.append({
                    "readme": readme, "line_no": line_no, "id_cell": id_cell,
                    "cells": cells,
                })
            return  # 纯导航行（无链接）仍按非文档行跳过
        link_m = MD_LINK_RE.search(cells[cols["link"]]) if cells[cols["link"]] else None
        title_cell = ""
        if "title" in cols and cols["title"] < len(cells):
            title_cell = cells[cols["title"]]
        rows.append({
            "readme": readme,
            "line_no": line_no,
            "doc_id": id_cell,
            "is_collective": bool(collective_re.match(id_cell)),
            "link": link_m.group(2) if link_m else "",
            "status_cell": cells[cols["status"]],
            "version_cell": cells[cols["version"]],
            "title_cell": title_cell,
            "cells": cells,
            "cols": dict(cols),  # O-1（复审）：--fix 写回必须用本行实际列序，不得回全局 columns
        })

    def _close_table() -> None:
        """收表：记住列序；D-1 兼容「空行后单行 pipe 行」为上一表数据行。"""
        nonlocal table, prev_cols
        if table is None:
            return
        if table["cols"] is not None:
            # 只有文档索引表的列序才可作 D-1 续行依据；导航表的兜底列序
            # （4 列口径）若被记入 prev_cols，会让紧随其后的无分隔行组被误判
            if table.get("is_index"):
                prev_cols = dict(table["cols"])
        else:
            hdr = table["header"]
            cols = prev_cols
            if (cols is not None and len(hdr) > max(cols.values())
                    and _is_id_cell(hdr[cols["doc_id"]])):
                _emit(table["start_line"], hdr, cols)  # 兼容：上一表数据行
            elif _local_links(hdr):
                suspects.append({
                    "readme": readme, "line_no": table["start_line"],
                    "id_cell": hdr[0] if hdr else "", "cells": hdr,
                })
        table = None

    for i, line in enumerate(lines, 1):
        if (i - 1) in fenced:
            _close_table()
            continue
        s = line.strip()
        if not s.startswith("|"):
            _close_table()
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        is_sep = bool(cells[0]) and set(cells[0]) <= {"-", ":", " "}
        if table is None:
            if is_sep:
                continue
            table = {"header": cells, "cols": None, "is_index": None,
                     "start_line": i}
            continue
        if table["cols"] is None:
            if is_sep:
                table["cols"] = _columns_for(readme, cfg, table["header"])
                table["is_index"] = _is_index_table(table["header"])
                continue
            # 无分隔行：D-1 续行（「表头」本身是上一表的数据行）或普通无分隔表
            if (prev_cols is not None
                    and len(table["header"]) > max(prev_cols.values())
                    and _is_id_cell(table["header"][prev_cols["doc_id"]])):
                table["cols"] = dict(prev_cols)
                table["is_index"] = True  # 并入上一张文档索引表
                _emit(table["start_line"], table["header"], prev_cols)
            else:
                table["cols"] = _columns_for(readme, cfg, table["header"])
                table["is_index"] = _is_index_table(table["header"])
        cols = table["cols"]
        if is_sep:
            continue
        _emit(i, cells, cols, table.get("is_index") is not False)
    _close_table()
    return rows, suspects


def _find_doc_index_table_anchor(
        lines: list[str], cfg: dict, readme: Path) -> tuple[int, dict] | None:
    """多表 README：定位可插入文档索引行的表与锚点（R1 P1-2 / R2 N1）。

    选表规则（R2 N1 收口）：
      - 先剥离 fenced code block（含 info string）——围栏内示例表不参与；
      - **候选资格**：表头可直接映射四核心列（doc_id/link/status/version），
        或 `columns_overrides` 对该文件显式指定列序；**不得**用全局 columns
        兜底把任意 pipe 表当文档表；
      - 多张候选时取已含 id 词法匹配数据行最多者；并列时优先「表头可直接
        映射」的表，再并列取最先出现者。
    返回 (插入点 0-based 行号=选中表最后一行之后, cols)；无候选表 → None。
    """
    id_re = re.compile(cfg.get("id_cell_pattern", r"^[A-Z][A-Z0-9]*-\d+$"))
    fenced = _fenced_lines(lines)
    override = _columns_override_for(readme, cfg)
    tables: list[tuple[int, int, list[str] | None]] = []
    i = 0
    n = len(lines)
    while i < n:
        if i in fenced or not lines[i].strip().startswith("|"):
            i += 1
            continue
        start = i
        header: list[str] | None = None
        while i < n and i not in fenced and lines[i].strip().startswith("|"):
            if header is None:
                s = lines[i].strip()
                header = [c.strip() for c in s.strip("|").split("|")]
            i += 1
        tables.append((start, i - 1, header))
    best: tuple[int, dict] | None = None
    best_score: tuple[int, int, int] | None = None
    for ti, (start, end, header) in enumerate(tables):
        mapping = _header_column_mapping(header)
        if mapping is not None:
            cols, mappable = mapping, 1
        elif override is not None:
            cols, mappable = dict(override), 0
        else:
            continue
        id_rows = 0
        for j in range(start + 1, end + 1):
            if j in fenced:
                continue
            s = lines[j].strip()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and cells[0] and set(cells[0]) <= {"-", ":", " "}:
                continue  # 分隔行
            if cols["doc_id"] < len(cells) and id_re.match(cells[cols["doc_id"]]):
                id_rows += 1
        score = (id_rows, mappable, -ti)
        if best_score is None or score > best_score:
            best_score = score
            best = (end + 1, cols)  # 插入点=表最后一行之后
    return best


# ── auto-index / --fix 写盘（P2-11：flock + 原子写 + 围栏 fail-closed） ──
_LOCK_BUSY = object()


def _locked_write(project_dir: Path, name: str, fn):
    """项目级 flock 内执行 fn() → fn 的返回值；锁被占 → `_LOCK_BUSY`。"""
    out = _apply_contract().with_lock(Path(project_dir), name, lambda: (fn(),))
    if out is None:
        return _LOCK_BUSY
    return out[0]


def _insert_index_row(project_dir: Path, readme: Path, cfg: dict, doc,
                      fallback_rows: list[dict]) -> tuple[dict | None, Finding | None]:
    """auto-index：向选中表插入一行（读-改-写全程持项目写盘锁）。

    P1-2：选表前剥离 fenced code block；插入点落在围栏内 → fail-closed 不写。
    P2-11：原子写（temp+os.replace）+ EOL 逐字节保留 + flock 串行。
    返回 (插入后的索引行 dict, 失败 finding)；成功且解析不到时行位 None。
    """
    def _do():
        try:
            # read_bytes+decode：`read_text` 的 universal-newlines 会把 CRLF
            # 归一成 LF，nl 检测失效 → 整文件 LF 化（R1 P1-1 字节锁）
            text = readme.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            return None, Finding(
                level="ERROR", code="INDEX-WRITE-FAILED",
                doc_rel=doc.rel_path, line=1,
                message=f"auto-index 读盘失败（README 不可读）: {e}")
        nl = "\r\n" if "\r\n" in text else "\n"
        raw_lines = text.split(nl)
        anchor = _find_doc_index_table_anchor(raw_lines, cfg, readme)
        if anchor is not None:
            insert_at, cols = anchor
        elif fallback_rows:
            insert_at = fallback_rows[-1]["line_no"]  # 1-based 行号 = 其后的插入点
            cols = dict(fallback_rows[-1]["cols"])
        else:
            # D-3（BL017）：没有任何可识别文档索引表 → fail-closed，不写盘。
            # 旧行为退化为「围栏外最后一条 pipe 行之后 / EOF」追加裸行——只有
            # 围栏示例表时写出的行无表头归属，仍报 INDEX-MISSING（无意义写盘）。
            return None, Finding(
                level="ERROR", code="INDEX-WRITE-FAILED",
                doc_rel=doc.rel_path, line=1,
                message=("auto-index 找不到可插入的文档索引表"
                         "（fail-closed，未写盘）——请先建表头 "
                         "`| doc_id | 文档 | 状态 | 版本 |` 或配置 columns_overrides"))
        _inside, open_after = _fence_scan(raw_lines)
        if _insert_point_in_fence(insert_at, open_after):
            return None, Finding(
                level="ERROR", code="INDEX-WRITE-FAILED",
                doc_rel=doc.rel_path, line=1,
                message=("auto-index 插入点落在 fenced code block 内"
                         "（fail-closed，未写盘）——请把示例表移出索引区"))
        ncells = max(cols.values()) + 1
        cells = [""] * ncells
        cells[cols["doc_id"]] = doc.doc_id
        try:
            rel_link = doc.path.relative_to(readme.parent).as_posix()
        except ValueError:
            rel_link = doc.rel_path
        cells[cols["link"]] = f"[{doc.doc_id}]({rel_link})"
        cells[cols["status"]] = str(doc.frontmatter.get("status", "unknown"))
        cells[cols["version"]] = str(doc.frontmatter.get("version", ""))
        if "title" in cols and cols["title"] < ncells:
            cells[cols["title"]] = str(doc.frontmatter.get("title", doc.doc_id))
        line_txt = "| " + " | ".join(cells) + " |"
        raw_lines = raw_lines[:insert_at] + [line_txt] + raw_lines[insert_at:]
        try:
            _atomic_write_text(readme, nl.join(raw_lines))
        except OSError as e:
            return None, Finding(
                level="ERROR", code="INDEX-WRITE-FAILED",
                doc_rel=doc.rel_path, line=1,
                message=f"auto-index 写盘失败: {e}")
        rows, _s = _parse_index_rows(readme, cfg)
        return next((r for r in rows if r["doc_id"] == doc.doc_id), None), None

    res = _locked_write(project_dir, "doc-index-sync", _do)
    if res is _LOCK_BUSY:
        return None, Finding(
            level="ERROR", code="INDEX-WRITE-FAILED",
            doc_rel=doc.rel_path, line=1,
            message="auto-index 未取得项目写盘锁（并发写者持锁）——请重试",
        )
    return res


def _apply_row_fixes(readme: Path, fix_rows: list[dict]) -> None:
    """--fix：按本行实际列序重写单元格（EOL 保留 + 原子写）。"""
    text = readme.read_bytes().decode("utf-8")  # 勿用 read_text：会 CRLF→LF
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    for row in fix_rows:
        if 0 < row["line_no"] <= len(lines):
            lines[row["line_no"] - 1] = "| " + " | ".join(row["cells"]) + " |"
    _atomic_write_text(readme, nl.join(lines))


def _write_index_baseline(path: Path, data: dict) -> None:
    """baseline JSON 原子写（temp+os.replace；目录按需创建）。"""
    _ensure_dir(path.parent)
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _baseline_entry_check(code: str) -> Optional[str]:
    """entry/code → 所属 check 名（baseline checks 白名单内）；非基线码 → None。"""
    if code.startswith("INDEX-"):
        return "index_sync"
    if code.startswith("PLACEMENT-"):
        return "doc_placement"
    return None


def _record_baseline(findings: list[Finding], config: dict,
                     project_dir: Path,
                     checks: Optional[set[str]] = None) -> list[Finding]:
    """把 findings 中 ERROR/WARNING 的 INDEX-/PLACEMENT- 码写入 baseline（唯一入口）。

    D-4（BL017）：record 从 `check_index_sync` 内联提取为**公共步骤**——
    `--check doc_placement --record-baseline` 也能落盘；旧实现 record 逻辑只
    在 IDX 入口，PLC-only 组合下「静默不生效」（记录与 check 组合不一致即
    无效）。

    P1-B（D2 二轮）：record 必须**幂等且不串面**——
      ① 调用方传入的 findings 必须是**未被旧 baseline 抑制的原始 findings**
         （record 模式由 `_record_top_level`/`_record_merge` 关闭抑制）；
      ② 读入既有 baseline，只替换 `checks`（本次运行的 check 面）的条目，
         其它 check 的条目原样保留（PLC-only record 不得抹掉 IDX 条目）；
      ③ 按 (code, doc_rel, fingerprint) 去重合并；
      ④ 写盘的 `checks` 由**合并后条目**推导（不再硬编码回落 index_sync）。
    `checks=None` 时从 findings 反推本次面（仅向后兼容直接调用；CLI/IDX 入口
    显式传入，clean run 才能正确收缩本面旧条目）。
    当次被吸收的违例降级为 INFO——record 是显式放宽，当次不得因「被自己
    吸收的旧账」exit 1（P1-4）。
    """
    cfg = config.get("index_sync", {})
    path = project_dir / cfg.get("baseline_path", ".governance/baselines/doc-index-sync.json")

    run_checks: set[str] = set()
    if checks is not None:
        run_checks = {c for c in checks if c in _BASELINE_KNOWN_CHECKS}
    else:
        for f in findings:
            if f.level in ("ERROR", "WARNING"):
                _c = _baseline_entry_check(f.code)
                if _c:
                    run_checks.add(_c)

    # 既有 baseline：损坏/非法 checks 由 loader fail-loud（与读取侧同口径）
    existing = _load_index_baseline(config, project_dir)
    entries: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    def _add_entry(code: object, doc_rel: object, fp: object) -> None:
        key = (str(code), str(doc_rel), str(fp))
        if key in seen:
            return
        seen.add(key)
        entries.append({"code": str(code), "doc_rel": str(doc_rel),
                        "fingerprint": str(fp)})

    for e in existing.get("entries", []):
        if not isinstance(e, dict):
            continue
        if _baseline_entry_check(str(e.get("code", ""))) in run_checks:
            continue  # 本次运行面 → 用本次原始 findings 重录，旧条目丢弃
        _add_entry(e.get("code", ""), e.get("doc_rel", ""), e.get("fingerprint", ""))

    entry_fps: set[str] = set()
    for f in findings:
        if f.level not in ("ERROR", "WARNING"):
            continue
        if f.code in _BASELINE_NON_ABSORBABLE:
            continue  # 配置错误/写盘失败不入 baseline
        if _baseline_entry_check(f.code) is None:
            continue
        fp = _norm_finding_fingerprint(f)
        entry_fps.add(fp)
        _add_entry(f.code, f.doc_rel, fp)

    checks_present = {_baseline_entry_check(e["code"]) for e in entries}
    checks_present.discard(None)
    data = {"schema": BASELINE_SCHEMA,
            "checks": sorted(checks_present),
            "recorded_with": "record-baseline",
            "entries": entries}
    try:
        wrote = _locked_write(
            project_dir, "doc-index-sync-baseline",
            lambda p=path, d=data: _write_index_baseline(p, d))
    except OSError as e:
        findings.append(Finding(
            level="ERROR", code="INDEX-WRITE-FAILED",
            doc_rel=path.relative_to(project_dir).as_posix(), line=1,
            message=f"baseline 写盘失败: {e}",
        ))
        return findings
    if wrote is _LOCK_BUSY:
        findings.append(Finding(
            level="ERROR", code="INDEX-WRITE-FAILED",
            doc_rel=path.relative_to(project_dir).as_posix(), line=1,
            message="baseline 写盘未取得项目锁（并发写者持锁）——请重试",
        ))
        return findings
    # P1-4：本次记录已吸收的违规降级为 INFO（record 是显式放宽，当次不得
    # 因「被自己吸收的旧账」exit 1；未被吸收/非 INDEX/PLACEMENT 码照旧）。
    absorbed: list[Finding] = []
    for f in findings:
        if (f.level in ("ERROR", "WARNING")
                and (f.code.startswith("INDEX-") or f.code.startswith("PLACEMENT-"))
                and _norm_finding_fingerprint(f) in entry_fps):
            absorbed.append(Finding(
                level="INFO", code="INDEX-BASELINE-SUPPRESSED",
                doc_rel=f.doc_rel, line=f.line,
                message=f"本次记录吸收：{f.code} {f.message[:80]}",
                auto_fixable=False,
            ))
        else:
            absorbed.append(f)
    findings = absorbed
    findings.append(Finding(
        level="INFO", code="INDEX-FIXED",
        doc_rel=path.relative_to(project_dir).as_posix(), line=1,
        message=f"baseline 已记录 {len(entries)} 条 → {path.name}",
        auto_fixable=True,
    ))
    return findings


def check_index_sync(index: DocIndex, config: dict,
                     fix: bool = False, project_dir: Optional[Path] = None) -> list[Finding]:
    """README 索引 ↔ frontmatter 一致性（R10 主索引维度，DOC-102 批A 扩展）。

    检查：
      INDEX-MISSING / VERSION-MISMATCH / STATUS-MISMATCH / ROW-DEAD / FIXED（既有）
      INDEX-ROW-ADDED     （auto-index 插入后 INFO）
      INDEX-COUNT-MISMATCH（INDEX.md frontmatter doc_count vs 实测）
      INDEX-TITLE-MISMATCH（title 列与 frontmatter.title 失配）
      INDEX-EMPTY-VERSION （版本列无 token 但 frontmatter 有 version）
      INDEX-BASELINE-SUPPRESSED / INDEX-BASELINE-STALE

    配置 index_sync 扩展：
      html_sources   默认 ["docs/**/*.html"]；[]=显式关闭旁路
      baseline_path  默认 ".governance/baselines/doc-index-sync.json"
      title_column   可选；默认经表头「标题」映射

    行为约束（DOC-102）：
      - hook（config 无 _auto_index/_fix）只报不写
      - --auto-index（config["_auto_index"]=True）与 fix=True 互斥
      - 旁路 html 不进入全局 DocIndex（N2）
    """
    if not config["checks"].get("index_sync", {}).get("enabled", False):
        return []
    cfg = config.get("index_sync", {})
    readme_name = cfg.get("readme_name", "README.md")
    exempt = set(cfg.get("exempt", []))
    project_dir = Path(project_dir or config.get("_project_dir", "."))
    auto_index = bool(config.get("_auto_index", False))
    record_baseline = bool(config.get("_record_baseline", False))
    if auto_index and fix:
        raise SystemExit("❌ --auto-index 与 --fix 互斥（DOC-102 批A-1）："
                         "先 auto-index 插行，重跑后再 --fix 单元格")

    findings: list[Finding] = []
    readme_rows: dict[Path, list[dict]] = {}
    index_suspects: list[dict] = []
    # 采集面：全局 md docs + IDX 旁路 html（不扩 DocIndex）；BL015：与 PLC 共用
    html_errors: list[str] = []
    docs_for_index = _docs_for_index(index, config, project_dir, errors=html_errors)
    # P2-10：配置错误（非 list / 绝对 glob）→ 可读 ERROR，不静默关、不裸崩
    for _msg in html_errors:
        findings.append(Finding(
            level="ERROR", code="INDEX-HTML-SOURCES",
            doc_rel="", line=0, message=_msg,
            fix_hint=("index_sync.html_sources 写相对 glob list，"
                      "如 [\"docs/**/*.html\"]；显式关闭写 []"),
            auto_fixable=False,
        ))

    for doc in docs_for_index:
        d = doc.path.parent
        while d != project_dir.parent:
            readme = d / readme_name
            if readme.exists() and readme not in readme_rows:
                readme_rows[readme], suspects = _parse_index_rows(readme, cfg)
                index_suspects.extend(suspects)
            if d == project_dir:
                break
            d = d.parent
    for s in index_suspects:
        findings.append(Finding(
            level="WARNING", code="INDEX-ID-SUSPECT",
            doc_rel=str(s["readme"].relative_to(project_dir)),
            line=s["line_no"],
            message=(f"索引行含文档链接但 id 列「{s['id_cell']}」不匹配 id_cell_pattern"
                     "——若它确是文档登记行，请修正 id 词法或调整 id_cell_pattern/"
                     "columns_overrides（旧行为=静默跳过，会造成 INDEX-MISSING 误报）"),
            auto_fixable=False,
        ))

    def nearest_readmes(doc) -> list[Path]:
        out, d = [], doc.path.parent
        while True:
            r = d / readme_name
            if r.exists():
                out.append(r)
            if d == project_dir:
                break
            d = d.parent
        return out

    pending_fixes: dict[int, dict] = {}

    for doc in docs_for_index:
        if doc.path.name == readme_name:
            continue
        if doc.rel_path in exempt or doc.path.name in exempt:
            continue
        if _is_readonly_mirror(doc):
            continue  # 镜像派生不入 IDX（真源=derived-readonly frontmatter，R1 P2-6）
        if not doc.doc_id:
            # 旁路 html 无 id 已在 parse 过滤；此处仅全局 md
            if doc.path.suffix.lower() == ".html":
                continue
            findings.append(Finding(
                level="ERROR", code="INDEX-MISSING",
                doc_rel=doc.rel_path, line=1,
                message="文档无 doc_id，无法入索引",
            ))
            continue

        hit = None
        just_inserted = False
        for readme in nearest_readmes(doc):
            for row in readme_rows.get(readme, []):
                target = Path(readme.parent / row["link"]).resolve() if row["link"] else None
                if row["doc_id"] == doc.doc_id or (target == doc.path.resolve()):
                    hit = row
                    break
            if hit:
                break
        if hit is None:
            for readme in nearest_readmes(doc):
                for row in readme_rows.get(readme, []):
                    if not row["is_collective"] or not row["link"]:
                        continue
                    target_dir = Path(readme.parent / row["link"])
                    if target_dir.is_dir():
                        try:
                            if doc.path.resolve().is_relative_to(target_dir.resolve()):
                                hit = row
                                break
                        except (OSError, ValueError):
                            continue
                if hit:
                    break
        if hit is None and auto_index:
            readmes = nearest_readmes(doc)
            target_readme = readmes[0] if readmes else (project_dir / readme_name)
            new_row, write_err = _insert_index_row(
                project_dir, target_readme, cfg, doc,
                readme_rows.get(target_readme, []))
            if write_err is not None:
                findings.append(write_err)
            elif new_row is not None:
                readme_rows[target_readme], _s = _parse_index_rows(target_readme, cfg)
                index_suspects.extend(_s)
                hit = new_row
                just_inserted = True
        if hit is None:
            findings.append(Finding(
                level="ERROR", code="INDEX-MISSING",
                doc_rel=doc.rel_path, line=1,
                message=f"{doc.doc_id} 未出现在任何最近 {readme_name} 索引表",
                fix_hint="运行 --auto-index 插入行（写后须 git add），或手工补索引行",
            ))
            continue
        if just_inserted:
            findings.append(Finding(
                level="INFO", code="INDEX-ROW-ADDED",
                doc_rel=doc.rel_path, line=hit["line_no"],
                message=f"{doc.doc_id} 已 auto-index 插入",
                auto_fixable=True,
            ))
        if hit["is_collective"]:
            continue  # 集合行只验覆盖

        # 版本（批A-3：空/`—`/N/A 等占位 token 不得静默跳过，R1 P1-3；
        # R2 N3/P2-14：只按占位 token 判 EMPTY-VERSION——`v1.0` 等合法写法不报）
        fm_version = str(doc.frontmatter.get("version", ""))
        version_cell = hit["version_cell"].strip()
        vm = INDEX_VERSION_TOKEN_RE.match(version_cell)
        if _version_cell_is_placeholder(version_cell) and fm_version:
            cell_disp = version_cell or "空"
            findings.append(Finding(
                level="ERROR", code="INDEX-EMPTY-VERSION",
                doc_rel=hit["readme"].relative_to(project_dir).as_posix(), line=hit["line_no"],
                message=(f"{doc.doc_id} 索引版本列为占位 token（当前「{cell_disp}」）"
                         f"但 frontmatter version={fm_version!r}（不静默跳过）"),
                fix_hint="运行 --fix 填入版本，或手工补版本 token",
                auto_fixable=True,
            ))
            if fix and project_dir:
                hit["cells"][hit["cols"]["version"]] = fm_version
                pending_fixes[id(hit)] = hit
        elif vm and fm_version and vm.group(1) != fm_version:
            if fix and project_dir:
                hit["cells"][hit["cols"]["version"]] = \
                    INDEX_VERSION_TOKEN_RE.sub(fm_version, hit["version_cell"], count=1)
                pending_fixes[id(hit)] = hit
                findings.append(Finding(
                    level="INFO", code="INDEX-FIXED",
                    doc_rel=doc.rel_path, line=hit["line_no"],
                    message=f"索引版本 {vm.group(1)} → {fm_version}（{hit['readme'].name} 第 {hit['line_no']} 行）",  # noqa: E501
                    auto_fixable=True,
                ))
            else:
                findings.append(Finding(
                    level="ERROR", code="INDEX-VERSION-MISMATCH",
                    doc_rel=hit["readme"].relative_to(project_dir).as_posix(), line=hit["line_no"],
                    message=f"{doc.doc_id} 索引版本 {vm.group(1)} ≠ frontmatter {fm_version}（第 {hit['line_no']} 行）",  # noqa: E501
                    fix_hint="运行 --fix 以 frontmatter 为真源重写",
                    auto_fixable=True,
                ))

        # 状态
        fm_status = str(doc.frontmatter.get("status", ""))
        if fm_status and fm_status not in hit["status_cell"]:
            if fix and project_dir:
                sc = hit["cols"]["status"]
                new_cell = re.sub(
                    r"\b[a-z]+\b",
                    fm_status,
                    hit["status_cell"],
                    count=1
                ) or fm_status
                hit["cells"][sc] = new_cell
                pending_fixes[id(hit)] = hit
                findings.append(Finding(
                    level="INFO", code="INDEX-FIXED",
                    doc_rel=doc.rel_path, line=hit["line_no"],
                    message=f"索引状态「{hit['status_cell']}」→「{fm_status}」（{hit['readme'].name} 第 {hit['line_no']} 行）",  # noqa: E501
                    auto_fixable=True,
                ))
            else:
                findings.append(Finding(
                    level="ERROR", code="INDEX-STATUS-MISMATCH",
                    doc_rel=hit["readme"].relative_to(project_dir).as_posix(), line=hit["line_no"],
                    message=f"{doc.doc_id} 索引状态「{hit['status_cell']}」≠ frontmatter「{fm_status}」（第 {hit['line_no']} 行）",  # noqa: E501
                    fix_hint="运行 --fix 以 frontmatter 为真源重写",
                    auto_fixable=True,
                ))

        # 标题（DOC-102 批A-3）
        fm_title = str(doc.frontmatter.get("title", "")).strip()
        if fm_title and "title" in hit.get("cols", {}) and hit.get("title_cell") is not None:
            tc = hit.get("title_cell", "").strip()
            if tc and tc != fm_title:
                if fix and project_dir:
                    hit["cells"][hit["cols"]["title"]] = fm_title
                    pending_fixes[id(hit)] = hit
                    findings.append(Finding(
                        level="INFO", code="INDEX-FIXED",
                        doc_rel=doc.rel_path, line=hit["line_no"],
                        message=f"索引标题 →「{fm_title}」（第 {hit['line_no']} 行）",
                        auto_fixable=True,
                    ))
                else:
                    findings.append(Finding(
                        level="ERROR", code="INDEX-TITLE-MISMATCH",
                        doc_rel=hit["readme"].relative_to(project_dir).as_posix(),
                        line=hit["line_no"],
                        message=f"{doc.doc_id} 索引标题「{tc}」≠ frontmatter title「{fm_title}」",
                        fix_hint="运行 --fix 以 frontmatter 为真源重写标题列",
                        auto_fixable=True,
                    ))

    # 死链
    for readme, rows in readme_rows.items():
        for row in rows:
            if not row["link"]:
                continue
            target = readme.parent / row["link"]
            if not target.exists():
                findings.append(Finding(
                    level="ERROR", code="INDEX-ROW-DEAD",
                    doc_rel=readme.relative_to(project_dir).as_posix(), line=row["line_no"],
                    message=f"索引行链接目标不存在: {row['link']}（{row['doc_id']}）",
                ))

    # COUNT-MISMATCH：INDEX.md frontmatter doc_count vs 实测（批A-2）
    for readme in list(readme_rows.keys()):
        if readme.name != "INDEX.md":
            continue
        try:
            text = readme.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        from doc_governance_lib import parse_frontmatter
        fm = parse_frontmatter(text)
        declared = fm.get("doc_count")
        if declared is None:
            continue
        # 分母：该 INDEX 目录树下非 exempt、非镜像、非 README 的 md + 旁路 html
        root = readme.parent
        actual = 0
        for doc in docs_for_index:
            if doc.path.name == readme_name:
                continue
            if doc.rel_path in exempt or doc.path.name in exempt:
                continue
            if _is_readonly_mirror(doc):
                continue  # 分母排除 derived-readonly 镜像（R1 P2-6）
            try:
                if doc.path.resolve().is_relative_to(root.resolve()):
                    actual += 1
            except (OSError, ValueError):
                continue
        try:
            declared_i = int(declared)
        except (TypeError, ValueError):
            continue
        if declared_i != actual:
            findings.append(Finding(
                level="ERROR", code="INDEX-COUNT-MISMATCH",
                doc_rel=readme.relative_to(project_dir).as_posix(), line=1,
                message=f"doc_count 声明 {declared_i} ≠ 实测 {actual}（闭合式：{declared_i}={actual}+{declared_i - actual}）",  # noqa: E501
                fix_hint="更新 INDEX.md frontmatter doc_count，或调整文档/豁免",
            ))

    # --fix 写盘（bytes/CRLF 安全 + 原子写 + 项目级 flock）
    if pending_fixes and fix and not auto_index:
        by_readme: dict[Path, list[dict]] = {}
        for row in pending_fixes.values():
            by_readme.setdefault(row["readme"], []).append(row)
        for readme, fix_rows in by_readme.items():
            try:
                wrote = _locked_write(
                    project_dir, "doc-index-sync",
                    lambda r=readme, rs=fix_rows: _apply_row_fixes(r, rs))
            except OSError as e:
                findings.append(Finding(
                    level="ERROR", code="INDEX-WRITE-FAILED",
                    doc_rel=readme.relative_to(project_dir).as_posix(), line=1,
                    message=f"--fix 写盘失败: {e}",
                ))
                continue
            if wrote is _LOCK_BUSY:
                findings.append(Finding(
                    level="ERROR", code="INDEX-WRITE-FAILED",
                    doc_rel=readme.relative_to(project_dir).as_posix(), line=1,
                    message="--fix 未取得项目写盘锁（并发写者持锁）——请重试",
                ))

    # baseline（批A-6 / 批B 扩 PLC；D-4：record 公共入口）
    if record_baseline and project_dir:
        # 批B：record 时并入 PLC findings（checks 扩含 doc_placement）。
        # 同一 run 若同时跑了 doc_placement（--check index_sync --check
        # doc_placement）会并出重复 findings——`_record_baseline` 按指纹去重。
        merged = list(findings)
        record_checks = {"index_sync"}
        if config["checks"].get("doc_placement", {}).get("enabled", False):
            # `_record_merge`：本次仅为「并入记录」调用 PLC——抑制/吸收统一由
            # 公共 entry 在 baseline 落盘后做，避免内部调用套用旧 baseline 漏记。
            merge_cfg = dict(config)
            merge_cfg["_record_merge"] = True
            merged += list(check_placement(index, merge_cfg, project_dir))
            record_checks.add("doc_placement")
        # P1-B：显式声明本次记录的 check 面——只替换这两面，其它面条目保留
        return _record_baseline(merged, config, project_dir,
                                checks=record_checks)

    elif not auto_index and not fix:
        # baseline 缺省为空；损坏由 _load_index_baseline fail-loud（SystemExit）
        baseline = _load_index_baseline(config, project_dir)
        findings = _apply_index_baseline(findings, baseline, project_dir,
                                         check_name="index_sync",
                                         owns_baseline=True)

    return findings


# ═══════════════════════════════════════════════════════════
# 归类机检 PLC（DOC-102 批B：C1/C2/C5/C6/C7；C3/C4→check-html-doc）
# ═══════════════════════════════════════════════════════════

# C2「首屏」扫描行数（P1-5：退役横幅只认块级/位置级，不认正文任意子串）
_BANNER_HEAD_LINES = 20


def _banner_phrase_anchored(text: str, phrase: str) -> bool:
    """短语是否以「本文档退役宣告」的**句首/标签位**出现（P1-5 收窄判据）。

    接受形态（对 blockquote/标题行内容）：
      ① 去掉引用/强调/emoji 等前缀后**以短语开头**：`> 已废弃：见 xxx`；
      ② 短标签前缀 + 冒号：`状态：已废弃`、`> **状态：已废弃**`；
      ③ 文档主语直属：`本文档已废弃`、`本文件不再维护`。
        D-5（BL017）主语族扩含 **本方案/本设计/本稿/本计划/本规范**——
        `> 本方案已废弃，不再维护` 是真实退役横幅形态，旧锚定表只认
        本文档/本文件/此文档/此文件/该文档 → 漏报（C2 false negative）。
    排除「正文提及」：`删除已废弃的 x402 通道`、`本文取代已废弃的 X 范式`、
    `修订「已废弃」的假原因` 等——短语在句中/作定语，不是宣告。
    """
    s = re.sub(r"^[\s>*#\-–—•·_]+", "", text).replace("**", "").strip()
    s = re.sub(r"^[^\w\u4e00-\u9fff]+", "", s).strip()
    if not s:
        return False
    if s.startswith(phrase):
        # 短语后紧跟「的」= 作定语修饰名词（"已废弃的 x402 通道"），不是横幅
        return not s[len(phrase):].lstrip().startswith("的")
    m = re.match(r"^(.{1,10}?)[：:]\s*", s)
    if m and s[m.end():].lstrip().startswith(phrase):
        return True
    return bool(re.search(
        r"(本文档?|本文件|此文档|此文件|该文档|本方案|本设计|本稿|本计划|本规范)"
        r"\s*(已\s*)?" + re.escape(phrase), s))


def _retired_banner_hit(text: str, frontmatter: dict, fm_end: int,
                        banners: list[str]) -> tuple[str, int] | None:
    """块级退役横幅判定（P1-5）——只认首屏 blockquote / 标题行 + 显式标记。

    真实仓/消费仓的误报根因是「全文任意子串命中」：STATUS/ISSUES/评审/ADR
    里讨论「已废弃」必然出现。现收窄为：
      ① frontmatter 显式 `retired_banner: true`（显式标记，最高优先）；
      ② 正文首屏（前 `_BANNER_HEAD_LINES` 个非空行、frontmatter 之后）里的
         **blockquote 行**或**标题行**，且短语出现在句首/标签位/本文档主语位
         （见 `_banner_phrase_anchored`）；
      ③ fenced code block 整体不判，行内 code 内容剥除后再匹配。
    返回 (命中的词, 1-based 行号)；无 → None。
    """
    fm = frontmatter or {}
    if str(fm.get("retired_banner", "")).strip().lower() in ("true", "1", "yes"):
        return ("frontmatter retired_banner: true", 1)
    lines = text.split("\n")
    fenced = _fenced_lines(lines)
    seen = 0
    for i, line in enumerate(lines):
        if i < max(fm_end, 0) or i in fenced:
            continue
        s = line.strip()
        if not s:
            continue
        seen += 1
        if seen > _BANNER_HEAD_LINES:
            break
        if s.startswith(">"):
            cand = s.lstrip(">").strip()
        elif re.match(r"^#{1,6}\s", s):
            cand = re.sub(r"^#{1,6}\s+", "", s)
        else:
            continue
        cand = re.sub(r"`[^`\n]*`", "", cand)  # 行内 code 不判
        for b in banners:
            if b and b in cand and _banner_phrase_anchored(cand, b):
                return (b, i + 1)
    return None


def _md_link_targets(masked_text: str) -> list[tuple[str, int]]:
    """正文（已 mask 代码）里的 markdown 链接目标 + 1-based 行号。"""
    out = []
    for m in MD_LINK_RE.finditer(masked_text):
        line_no = masked_text.count("\n", 0, m.start()) + 1
        out.append((m.group(2).strip(), line_no))
    return out


def check_placement(index: DocIndex, config: dict, project_dir: Path) -> list[Finding]:
    """doc_placement（代号 PLC，签名 project）：票B 机械判据五条。

    C1 PLACEMENT-C1  域归属冲突（domain_rules.forbid/allow_id_prefixes）
    C2 PLACEMENT-C2  frontmatter status=active 且**首屏块级**退役横幅（P1-5：
                     只认 frontmatter 显式标记 / 首屏 blockquote · 标题行，
                     正文提及不算，fenced/行内 code 不判）
    C5 PLACEMENT-C5  域内编号（domain_rules.id_pattern；全库唯一与文件名
                     匹配仍归既有 id_uniqueness/id_filename_match，不双码）
    C6 PLACEMENT-C6  跨机伪链/绝对路径（P2-3：**只判 markdown 链接目标**与
                     `file://` URI；代码块/行内 code 不判，正文记录文本不判）
                     ——索引死链 ROW-DEAD 归 IDX，不重复报同码
    C7 PLACEMENT-C7  归档区不得 active（archive_dirs 下 status:active）

    **不实现** C3（superseded 须同名 html）/ C4（热目录形态棘轮）——单侧
    check-html-doc（D-4）。语义裁定归票B AI 流程，本检查只产机检 ERROR。

    配置 config["doc_placement"]：
      archive_dirs             归档目录名列表，默认 ["90_归档", "archive"]
      retired_banner_patterns  C2 正文横幅词表
      domain_rules             {域名: {forbid_id_prefixes, allow_id_prefixes, id_pattern}}
      file_uri_patterns        C6 file URI 正则列表
      absolute_path_patterns   C6 他人机器绝对路径正则列表
    """
    if not config["checks"].get("doc_placement", {}).get("enabled", False):
        return []
    cfg = config.get("doc_placement", {})
    archive_dirs = set(cfg.get("archive_dirs", ["90_归档", "archive"]))
    banners = [str(p) for p in cfg.get(
        "retired_banner_patterns",
        ["不再作为当前产品方向入口", "已废弃", "不再维护"])]
    domain_rules = cfg.get("domain_rules", {}) or {}
    file_uri_res = [re.compile(p) for p in cfg.get(
        "file_uri_patterns", [r"file:///", r"file://[A-Za-z]:"])]
    abs_path_res = [re.compile(p) for p in cfg.get(
        "absolute_path_patterns", [r"/Users/[^/\s]+/", r"/home/[^/\s]+/"])]

    findings: list[Finding] = []
    body_cache: dict[str, str] = {}

    def _body(doc) -> str:
        key = doc.rel_path
        if key not in body_cache:
            try:
                text = doc.path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            body_cache[key] = text
        return body_cache[key]

    # BL015 / D-6：PLC 与 IDX 共用文档清单（md + html 旁路，rel_path 去重）——
    # structured-html 不再逃过 C1/C2/C6/C7；html 的 doc-meta 已由旁路解析为
    # frontmatter 等价 dict（status/id 可用），正文由 doc.path 读原文判定。
    for doc in _docs_for_index(index, config, project_dir):
        if doc.path.name in ("README.md", "INDEX.md"):
            continue
        if doc.path.name.endswith(".render.md"):
            continue
        parts = doc.rel_path.split("/")
        status = str(doc.frontmatter.get("status", "")).lower()
        # C7 归档
        if any(p in archive_dirs for p in parts):
            if status == "active":
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C7",
                    doc_rel=doc.rel_path, line=1,
                    message=(
                        f"{doc.doc_id or doc.path.name} 位于归档区"
                        f"（{'/'.join(sorted(archive_dirs))}）但 status=active"
                        "——归档不得新增 active 文档"),
                    fix_hint="改为 deprecated/superseded/archived，或移出归档区",
                ))
        # C1/C5 domain_rules
        for domain, rules in domain_rules.items():
            if domain not in parts:
                continue
            if not isinstance(rules, dict):
                continue
            did = str(doc.frontmatter.get(
                config.get("frontmatter", {}).get("id_field", "id"), ""))
            forbid = [str(x) for x in rules.get("forbid_id_prefixes", [])]
            allow = [str(x) for x in rules.get("allow_id_prefixes", [])]
            if forbid and any(did.startswith(p) for p in forbid):
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C1",
                    doc_rel=doc.rel_path, line=1,
                    message=(
                        f"{did or doc.path.name} 域归属冲突：位于「{domain}」"
                        f"但 id 前缀命中禁止集 {forbid}"),
                    fix_hint=f"移出「{domain}」或改用该域允许前缀；语义归类由 AI 裁定",
                ))
            elif allow and did and not any(did.startswith(p) for p in allow):
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C1",
                    doc_rel=doc.rel_path, line=1,
                    message=(
                        f"{did} 域归属冲突：位于「{domain}」但 id 前缀不在"
                        f"允许集 {allow}"),
                    fix_hint=f"移出「{domain}」或改用允许前缀；语义归类由 AI 裁定",
                ))
            id_pat = rules.get("id_pattern")
            if id_pat and did and not re.match(str(id_pat), did):
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C5",
                    doc_rel=doc.rel_path, line=1,
                    message=f"{did} 域内编号不符「{domain}」模式 {id_pat}",
                    fix_hint="按域前缀规范重编 doc_id（全库唯一）",
                ))
            break
        # C2 退役横幅 vs active（P1-5：块级/位置级，不认正文任意子串）
        text = _body(doc)
        if status == "active":
            banner = _retired_banner_hit(text, doc.frontmatter, doc.fm_end or 0,
                                         banners)
            if banner is not None:
                hit, hit_line = banner
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C2",
                    doc_rel=doc.rel_path, line=hit_line,
                    message=(
                        f"{doc.doc_id or doc.path.name} frontmatter status=active"
                        f" 与首屏退役横幅「{hit}」矛盾（第 {hit_line} 行）"),
                    fix_hint="将 status 改为 deprecated/superseded，或删除/改写横幅",
                ))
        # C6 跨机伪链/绝对路径（P2-3：只判 file:// URI 与 markdown 链接目标）
        masked = _mask_code(text)
        for rx in file_uri_res:
            m = rx.search(masked)
            if m:
                line_no = masked[:m.start()].count("\n") + 1
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C6",
                    doc_rel=doc.rel_path, line=line_no,
                    message=f"跨机伪链禁入：{m.group(0)!r}（第 {line_no} 行）",
                    fix_hint="改为仓内相对链接",
                ))
                break
        else:
            hit = None
            for target, line_no in _md_link_targets(masked):
                for rx in abs_path_res:
                    m = rx.search(target)
                    if m:
                        hit = (m, line_no)
                        break
                if hit:
                    break
            if hit:
                m, line_no = hit
                findings.append(Finding(
                    level="ERROR", code="PLACEMENT-C6",
                    doc_rel=doc.rel_path, line=line_no,
                    message=(f"跨机绝对路径禁入（markdown 链接目标）："
                             f"{m.group(0)!r}（第 {line_no} 行）"),
                    fix_hint="改为仓内相对链接",
                ))
    # baseline suppress（与 IDX 共读；record 由 check_index_sync --record-baseline 入口）
    # P1-B：record 运行面必须拿**原始** findings 落盘——`_record_top_level`
    # （CLI 顶层将记录）与 `_record_merge`（IDX 入口并入 PLC 记录）两种 record
    # 模式都跳过抑制，否则旧 baseline 会把 findings 先吸收成 INFO，重录即自蚀。
    if not bool(config.get("_record_merge", False)) \
            and not bool(config.get("_record_top_level", False)):
        # record 模式下 index_sync 已把 PLC 条目写入 baseline（ALL_CHECKS 顺序在
        # 前）——本 check 独立跑时套用刚落盘的 baseline 吸收自身 findings，
        # 否则同一 run 里已记录的 PLC 违例会以原 ERROR 重复出现（P1-4）。
        baseline = _load_index_baseline(config, project_dir)
        findings = _apply_index_baseline(findings, baseline, project_dir,
                                         check_name="doc_placement",
                                         owns_baseline=False)
    return findings


def check_terminology(index: DocIndex, config: dict) -> list[Finding]:
    if not config["checks"].get("terminology", {}).get("enabled", False):
        return []
    findings = []
    old_terms = config["terminology"].get("old_terms", {})
    glossary = config["terminology"].get("glossary", {})

    for doc in index.docs:
        if doc.status == "deprecated":
            continue

        # 1. Old→new 映射检查
        for old_term, new_term in old_terms.items():
            for i, line in enumerate(doc.raw.split("\n"), 1):
                if re.search(rf'\b{re.escape(old_term)}\b', line):
                    if re.search(rf'(旧.*{re.escape(old_term)}|{re.escape(old_term)}.*→)', line):
                        continue
                    findings.append(Finding(
                        level="INFO", code="OLD-TERM",
                        doc_rel=doc.rel_path, line=i,
                        message=f"旧术语 `{old_term}` → `{new_term}`",
                        fix_hint=f"将 {old_term} 替换为 {new_term}",
                    ))
                    break

        # 2. 术语表一致性检查（检查是否使用了词汇表的规范名称）
        if glossary:
            text = doc.raw
            for term, definition in glossary.items():
                # 查找非标准变体（大小写不一致、少空格错别字等）
                for i, line in enumerate(text.split("\n"), 1):
                    # 跳过 frontmatter
                    if i <= (doc.fm_end or 0):
                        continue
                    lower_line = line.lower()
                    lower_term = term.lower()
                    if lower_term in lower_line and term not in line:
                        findings.append(Finding(
                            level="INFO", code="TERM-CASE",
                            doc_rel=doc.rel_path, line=i,
                            message=f"术语 `{term}` 大小写不一致: {line.strip()[:60]}",
                            fix_hint=f"统一使用 `{term}`",
                        ))
                        break

    return findings


# ═══════════════════════════════════════════════════════════
# R39 机器判据（BL022）：验收标准强制承载（ACCEPT）
# ═══════════════════════════════════════════════════════════

_ACCEPT_DEFAULT_TYPES = ("proposal", "plan", "spec")
_ACCEPT_DEFAULT_DIRS = ("docs/plans",)
_ACCEPT_DEFAULT_SECTIONS = ("验收标准", "DoD")
_ACCEPT_DEFAULT_MARKER = "R39 豁免"
# I-149①：ACCEPT 作用域硬排除——归档区（存量规划文档已退役）与 .render 镜像
# （由 .md 派生，缺节不代表真源缺节）。默认覆盖中央库 docs/archive 与项目侧
# 90_归档 两种约定；项目可经 acceptance.exclude_dirs / exclude_suffixes 扩。
_ACCEPT_DEFAULT_EXCLUDE_DIRS = ("docs/archive", "docs/90_归档", "90_归档")
_ACCEPT_DEFAULT_EXCLUDE_SUFFIXES = (".render.md", ".render.html")
# I-149②：DoD 引用的测试存在判据（R39 落地纪律「引用的测试不存在 = 挂账」）
# P1-1（2026-10-22 二轮）：引用提取改为三级——文件路径（可嵌套/包内/跨仓）
#   → `文件::函数` → 裸函数/模块；旧正则的 lookbehind `(?<![\w/.-])` 把
#   `tests/unit/test_a.py` 的**路径**形态整体挡掉，该 token 随后被函数正则当成
#   函数名（`test_a`）→ 合规引用误报「测试函数不存在」。根因三处：文件正则挡
#   嵌套路径、把 stem 当函数名、围栏行被并入引用扫描。
_ACCEPT_DEFAULT_TEST_ROOT = "tests"
_ACCEPT_DEFAULT_TEST_GLOB = "test_*.py"
_PATH_SEG = r"[A-Za-z0-9_.@+-]+"
_TEST_PATH_PREFIX = r"((?:/)?" + r"(?:" + _PATH_SEG + r"/)*)"
# 文件引用：绝对/`../`/多级相对/裸文件名一律成 token（存在性由解析器判）
_TEST_FILE_REF_RE = re.compile(
    r"(?<![\w/.-])" + _TEST_PATH_PREFIX + r"(test_[A-Za-z0-9_]+\.py)")
# I-156①：`文件::类::方法`（pytest 类式 nodeid，包外文件同样适用）。
# 类名可选——`文件::方法` 仍由同一正则覆盖（group(3) 恒为方法名）。
_TEST_PAIR_REF_RE = re.compile(
    r"(?<![\w/.-])" + _TEST_PATH_PREFIX + r"(test_[A-Za-z0-9_]+\.py)"
    r"::(?:[A-Za-z_][A-Za-z0-9_]*::)?(test_[A-Za-z0-9_]+)")
_TEST_MODULE_REF_RE = re.compile(r"\btests\.(test_[A-Za-z0-9_]+)\b")
# 四轮 P2-4：**元变量文件 + nodeid** 模板（`tests/<test_file>.py::test_ok`、
# `<test_file.py>::TestCls::test_ok`）。文件段是 `<...>` 元变量（括号内无 `/`）
# 时整条 nodeid 是模板——④ 裸函数腿不得把尾部 method 名当真实函数引用，否则
# 模板写法在真仓误报「未找到 def test_ok」（实测假阳性，line 14）。
# 含 `/` 的路径形态（`<tests/test_ghost.py>::test_ok`）不匹配本正则：② 文件腿
# 仍按其真实路径判缺失（ERROR 不被吞）。整段抹空后按 1 token 计（不误触 ④ 的
# 零 token advisory）。
_TEST_METAVAR_NODEID_RE = re.compile(
    r"<[^<>\n/]+>(?:\.py)?::[A-Za-z0-9_]+(?:::[A-Za-z0-9_]+)*")
_TEST_FUNC_REF_RE = re.compile(r"\b(test_[A-Za-z0-9_]{2,})\b")
_TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_[A-Za-z0-9_]+)\s*\(",
                          re.MULTILINE)
# I-156④：零 token 形态识别——验收节出现这些词却解析不出任何引用时给 advisory。
_TEST_HINT_RE = re.compile(
    r"\bpytest\b|\bunittest\b|\bdoctest\b|\btox\b|\bnox\b|\btest\b(?![-_])|"
    r"测试|单测|用例|回归", re.IGNORECASE)
# I-156②（2026-10-22 二轮 P1-1）：占位判定降为**段级等值**。旧实现对整条 ref
# 做无锚 `search`（`placeholder|example|sample|dummy|todo|myproject|…` 命中任意
# 子串），把 `tests/test_sample_data.py`、`examples/test_api.py`、裸
# `test_sample_data` 等**合法引用**静默成占位（文件真缺失也不判 = 新假阴性）。
# 现行只认三类显式信号，且一律**整段等值**、不做子串匹配：
#   ① 占位词作完整段：path 段 `placeholder`/`tbd`；stem **去掉 `test_` 前缀后
#      整名等值**（`test_placeholder`/`test_tbd` 算占位，`test_placeholder_validation`
#      不算 = 真名，缺失必须 ERROR——三轮 P2-E 收紧）；纯 x stem（`test_x`/
#      `test_xx`/`test_xxx`…，`^test_x+$`）——注意 `test_xxxx_heavy` 不是纯 x；
#   ② 占位路径前缀：`path/to/`、`some/repo/`、`your_*` 段（`your_project/`）；
#   ③ 省略号：`…` 或 `...`。
# `sample`/`todo`/`dummy`/`example`/`myproject` **不是**占位词——它们是合法测试名
# 的常见组成部分（`test_sample_data.py` 缺失必须 ERROR）。
# `<...>`（三轮 P1-1 / 四轮 P2-3 订正）分两类，判别信号**只有一条**：括号内
# token 是否含路径分隔符 `/`（是否带 `.py` 后缀不影响判别）——
#   · **无 `/`** → 元变量（`tests/<test_file>.py` 里的 `<test_file>`、散文
#     `<test>`/`<test_file>`/`<test_file.py>`）→ 占位忽略；**已知边界**：无 `/`
#     的具体文件名（`<test_ghost.py>`）同样落此类而被忽略——形状上与元变量不可
#     区分，按保守方向取「不误报真模板」；要判具体文件请带路径写
#     `<tests/test_ghost.py>` 或裸 `tests/test_ghost.py`（四轮 P2-3，见
#     `tests/test_i156_acceptance_refinements.py` 边界锁）。
#   · **含 `/`** → 路径形态（`<tests/test_ghost.py>`）→ 剥括号按真实路径判
#     存在性（缺失 ERROR，I-156② 二轮负例锁）。
# ①②两条腿由 `_is_placeholder_span` 统一判，④裸函数腿另补同守卫（token 落在
# `<...>` 内即占位，否则 `tests/<test_file>.py` 里的 `test_file` 会被当裸函数
# 引用误报「未找到 def test_file」）；元变量文件 + nodeid（`<test_file>.py::test_ok`）
# 由 ⓪ 腿整段抹空（四轮 P2-4）。
_PURE_X_STEM_RE = re.compile(r"^test_x+$")
# stem 去 `test_` 前缀后整名等值即占位（P2-E：不再按 `_`/`-` 切分词匹配——
# 那样 `test_placeholder_validation` 这种真名会被静默吞掉）
_PLACEHOLDER_STEMS = frozenset({"placeholder", "tbd"})
# stem 的 `_`/`-` 切分词里只有 `your*` 仍是占位信号（模板示例名 `test_your_name`）；
# path 段另加 `x{2,}`（`xxx/` 是占位目录，stem 里的 `xxxx` 可能只是名字组成部分）
_PLACEHOLDER_SEG_RE = re.compile(r"^(?:your(?:[-_].*)?)$", re.IGNORECASE)
_PLACEHOLDER_PATH_SEG_RE = re.compile(r"^(?:placeholder|tbd|x{2,}|your(?:[-_].*)?)$",
                                      re.IGNORECASE)
# 显式占位路径前缀（多段；旧实现把它们按单段比较，永不命中 = 死条目）
_PLACEHOLDER_PATH_PREFIXES = ("path/to/", "some/repo/", "your/repo/")
_ELLIPSIS_MARKERS = ("…", "...")
_ABS_TEST_PATH_RE = re.compile(r"^(?:/|~[/\\]|[A-Za-z]:[/\\])")
# rglob 兜底时跳过的重目录（避免大仓全树扫描）
_TEST_SCAN_PRUNE_DIRS = frozenset({
    ".git", ".governance", ".venv", "venv", "node_modules", "__pycache__",
    ".tox", ".mypy_cache", ".pytest_cache", ".cache", "dist", "build",
})
_DEBUG_ENV = "DOC_GOVERNANCE_DEBUG"
# 每 (项目根, 测试根) 一次：已定义测试函数名集合（扫描多个 DoD 节不重复 IO）
_TEST_NAME_CACHE: dict[tuple[str, str], set[str]] = {}
# 每 (项目根, glob) 一次：basename → 相对路径列表（嵌套/包内/裸名兜底解析）
_TEST_FILE_INDEX_CACHE: dict[tuple[str, str], dict[str, list[str]]] = {}
# 每个测试文件一次：文件内 def 的 test_* 名集合（`文件::函数` 精确绑定）
_TEST_FILE_DEFS_CACHE: dict[str, set[str]] = {}


def _accept_section_bounds(lines: list[str], fenced: set[int],
                           sections: list[str]) -> tuple[int, int, int]:
    """验收节边界：返回 (0-based 标题行, 节结束行 exclusive, 标题层级)。

    节范围 = 标题行之后直到下一个**同级或更高级**标题（子标题留在节内）；
    围栏内的 `#` 行不算标题。未找到 → (-1, -1, 0)。
    """
    heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
    for i, line in enumerate(lines):
        if i in fenced:
            continue
        hm = heading_re.match(line.strip())
        if not hm:
            continue
        if not any(hm.group(2).strip().startswith(s) for s in sections):
            continue
        level = len(hm.group(1))
        for j in range(i + 1, len(lines)):
            if j in fenced:
                continue
            nx = heading_re.match(lines[j].strip())
            if nx and len(nx.group(1)) <= level:
                return i, j, level
        return i, len(lines), level
    return -1, -1, 0


def _accept_section_slice(lines: list[str], fenced: set[int],
                          sections: list[str]) -> tuple[int, list[str], int]:
    """定位第一个验收节：返回 (0-based 标题行, 节内行文本, 标题层级)。

    围栏行以空串占位保留（P1-1：围栏内容不参与引用扫描，但**行号不得位移**）。
    未找到 → (-1, [], 0)。
    """
    start, end, level = _accept_section_bounds(lines, fenced, sections)
    if start < 0:
        return -1, [], 0
    body = [("" if j in fenced else lines[j]) for j in range(start + 1, end)]
    return start, body, level


def _accept_test_debug(msg: str) -> None:
    """引用解析的 debug 记录（`DOC_GOVERNANCE_DEBUG=1` 时写 stderr）。"""
    if os.environ.get(_DEBUG_ENV):
        print(f"[doc_governance][accept-test-ref] {msg}", file=sys.stderr)


def _defined_test_names(project_root: Path, test_root: str,
                        test_glob: str) -> Optional[set[str]]:
    """`<project>/<test_root>/**/<test_glob>` 内 def 的 test_* 函数名集合。

    测试根不存在 → None（判据不适用，不误报）。
    """
    key = (str(project_root), test_root)
    cached = _TEST_NAME_CACHE.get(key)
    if cached is not None:
        return cached
    base = Path(project_root) / test_root
    if not base.is_dir():
        return None
    names: set[str] = set()
    for f in base.rglob(test_glob):
        names.update(_test_file_defs(f))
    _TEST_NAME_CACHE[key] = names
    return names


def _is_placeholder_test_ref(ref: str) -> bool:
    """真占位示例才算占位（I-156② 二轮：段级等值，非子串；三轮 P2-E 收紧 stem）。

    只认显式占位信号（详见 `_PURE_X_STEM_RE` 上方的常量注释）：
    `…`/`...`、去 `test_` 前缀后整名等值的 `placeholder`/`tbd`、纯 x stem
    （`test_x`/`test_xxx`）、`your_*` 段、`path/to|some/repo` 前缀。普通名字
    （`test_file.py`、`test_name.py`、`test_sample_data.py`、
    `test_placeholder_validation.py`、`test_example_runner.py`、
    `examples/test_api.py`）不再静默——缺失按 ERROR 报。
    """
    r = ref.replace("\\", "/").strip()
    if not r:
        return False
    if any(m in r for m in _ELLIPSIS_MARKERS):
        return True
    low = r.lower()
    if low.startswith(_PLACEHOLDER_PATH_PREFIXES):
        return True
    parts = [p for p in low.split("/") if p]
    if not parts:
        return False
    if any(_PLACEHOLDER_PATH_SEG_RE.match(p) for p in parts[:-1]):
        return True
    stem = Path(parts[-1]).stem
    if _PURE_X_STEM_RE.match(stem):
        return True
    # P2-E：`placeholder`/`tbd` 只认**整名等值**（去 `test_`/`test-` 前缀后），
    # 不再按 `_`/`-` 切分词匹配——否则 `test_placeholder_validation.py` 这类
    # 真名被静默（文件名含占位词 ≠ 文件本身是占位模板）。
    name = re.sub(r"^test[-_]", "", stem, count=1)
    if name.lower() in _PLACEHOLDER_STEMS:
        return True
    return any(_PLACEHOLDER_SEG_RE.match(t) for t in re.split(r"[-_]+", stem) if t)


def _is_placeholder_span(text: str, span: tuple[int, int], ref: str) -> bool:
    """行内 `<...>` 包裹的 **metavariable** 也算占位（正则只吃括号内的 token）。

    两类（三轮 P1-1 定稿，四轮 P2-3 订正表述；判别信号**只有一条** = 括号内
    token 是否含路径分隔符 `/`，`.py` 后缀不影响判别）：
      · **无 `/`** → 元变量（`<test_file>`、`tests/<test_file>.py` 的
        `<test_file>`、`<test_file.py>`、散文 `<test>`）→ 占位，忽略。
        **已知边界**：`<test_ghost.py>` 这类无 `/` 的具体文件名同样被忽略——
        形状上与元变量不可区分，取「不误报真模板」方向；要判具体文件请写
        `<tests/test_ghost.py>` 或裸路径（四轮 P2-3 边界锁）。
      · **含 `/`** → 路径形态（`<tests/test_ghost.py>`）→ 具体路径声明，不按
        占位剔除，仍按真实路径判存在性（缺失 ERROR，I-156② 二轮负例锁）。
    """
    a, b = span
    if a > 0 and b < len(text) and text[a - 1] == "<" and text[b] == ">" \
            and "/" not in ref:
        return True
    return _is_placeholder_test_ref(ref)


# I-156③：跨仓前缀只认**显式标记**。除 `../`/绝对路径外，本仓可经
# `acceptance.cross_repo_prefixes` 声明外部仓前缀；中央库额外读取
# `governance/active-projects.json` 的注册项目名（大小写不敏感）作为显式来源。
# 首段在项目内不存在但**未**命中以上标记（如 `tets/test_x.py` 笔误）不再跳过，
# 按本仓路径缺失报 ERROR——旧「首段不存在即外部」规则会吞掉真缺失。
_CROSS_REPO_PREFIX_CACHE: dict[str, frozenset[str]] = {}


def _registered_project_prefixes(project_root: Path) -> frozenset[str]:
    """中央库注册表里的项目名（仅当 `<root>/governance/active-projects.json` 存在）。"""
    key = str(project_root)
    cached = _CROSS_REPO_PREFIX_CACHE.get(key)
    if cached is not None:
        return cached
    names: set[str] = set()
    registry = Path(project_root) / "governance" / "active-projects.json"
    if registry.is_file():
        try:
            data = json.loads(registry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = []
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, dict) and entry.get("name"):
                    names.add(str(entry["name"]).strip().lower())
    cached = frozenset(names)
    _CROSS_REPO_PREFIX_CACHE[key] = cached
    return cached


def _cross_repo_prefixes(project_root: Path, acfg: dict) -> frozenset[str]:
    """显式跨仓前缀 = 配置声明 ∪ 注册项目名（仅用于跳过存在性判定）。"""
    explicit = acfg.get("cross_repo_prefixes") or ()
    if isinstance(explicit, str):
        explicit = (explicit,)
    names = {str(x).strip().lower() for x in explicit if str(x).strip()}
    return frozenset(names) | _registered_project_prefixes(project_root)


def _foreign_test_ref_reason(ref: str,
                             cross_repo_prefixes: frozenset[str] = frozenset()
                             ) -> str:
    """跨仓/绝对路径 → 非本仓存在性判定（返回理由，空串 = 本仓引用）。"""
    r = ref.replace("\\", "/")
    if _ABS_TEST_PATH_RE.match(r):
        return "绝对路径"
    if ".." in r.split("/"):
        return "跨仓相对路径"
    first = r.split("/")[0].lower()
    if first and first in cross_repo_prefixes:
        return "跨仓前缀"
    return ""


def _test_file_index(project_root: Path, test_glob: str) -> dict[str, list[str]]:
    """项目内 `<test_glob>` 的 basename → 相对路径列表（一次扫描，缓存）。"""
    key = (str(project_root), test_glob)
    cached = _TEST_FILE_INDEX_CACHE.get(key)
    if cached is not None:
        return cached
    root = Path(project_root)
    mapping: dict[str, list[str]] = {}
    try:
        for f in root.rglob(test_glob):
            try:
                rel = f.relative_to(root).as_posix()
            except ValueError:
                continue
            if set(rel.split("/")[:-1]) & _TEST_SCAN_PRUNE_DIRS:
                continue
            mapping.setdefault(f.name, []).append(rel)
    except OSError:
        pass
    for hits in mapping.values():
        hits.sort()
    _TEST_FILE_INDEX_CACHE[key] = mapping
    return mapping


def _test_file_defs(path: Path) -> set[str]:
    """单个测试文件内 def 的 test_* 名集合（`文件::函数` 精确绑定，缓存）。"""
    key = str(path)
    cached = _TEST_FILE_DEFS_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        names = set(_TEST_DEF_RE.findall(
            Path(path).read_text(encoding="utf-8", errors="replace")))
    except OSError:
        names = set()
    _TEST_FILE_DEFS_CACHE[key] = names
    return names


def _resolve_test_file(ref: str, project_root: Path, test_root: str,
                       test_glob: str) -> tuple[str, str]:
    """解析一条测试文件引用 → (state, detail)，state ∈ {ok, missing}。

    一级：项目根相对直解（`tests/unit/test_a.py` / `engines/**/test_a.py`）；
    二级：basename 兜底（`test_a.py` 或路径写歪但同名测试存在）；
    外部引用（`../`/绝对路径/显式跨仓前缀）在调用方 `_foreign_test_ref_reason`
    先跳过；**首段在项目内不存在但未命中外部标记 = 本仓缺失**
    （I-156③：旧「首段不存在即外部」会吞掉 `tets/test_x.py` 这类真缺失）。
    """
    r = ref.replace("\\", "/").strip()
    while r.startswith("./"):
        r = r[2:]
    if (Path(project_root) / r).is_file():
        return "ok", r
    index = _test_file_index(project_root, test_glob)
    if "/" not in r:
        hits = index.get(r, [])
        if hits:
            return "ok", hits[0]
        return "missing", f"{test_root}/{r}"
    base = r.rsplit("/", 1)[-1]
    hits = index.get(base, [])
    if hits:
        for h in hits:
            if h == r or h.endswith("/" + r):
                return "ok", h
        return "ok", hits[0]
    return "missing", r


def _blank_ref_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """把已消费的 token 段替换为等长空白（避免同段被下一级正则重复解释）。"""
    if not spans:
        return text
    chars = list(text)
    for a, b in spans:
        for k in range(a, min(b, len(chars))):
            chars[k] = " "
    return "".join(chars)


# I-156④（2026-10-22 二轮 P2-2）：advisory 触发前先剔除两类「看起来像测试但
# 不是可核对引用」的噪音——尖括号 metavariable（`<test>`）与「无回归」类
# 表述（`无回归`/`无新增回归`/「不引入回归」是结论语，不是运行判据）。
_HINT_ANGLE_SPAN_RE = re.compile(r"<[^<>]*>")
_NO_REGRESSION_RE = re.compile(
    r"(?:无|没有|不引入|不产生|零|不存在)(?:新增)?回归(?:风险|问题)?")


def _hint_text(raw_lines: list[str]) -> str:
    """advisory 用的提示文本：去尖括号 metavariable、去「无回归」结论语。"""
    text = "\n".join(raw_lines)
    text = _HINT_ANGLE_SPAN_RE.sub("", text)
    return _NO_REGRESSION_RE.sub("", text)


def _resolvable_ref_in_raw(raw_lines: list[str], project_root: Path,
                           test_root: str, test_glob: str,
                           cross_repo: frozenset[str]) -> bool:
    """围栏原文里是否已有可核对的测试引用（P2-2：围栏内有效 nodeid 不提示）。

    引用提取跳过围栏（避免示例误报），但「解析不出引用」的 advisory 若对围栏内
    真 nodeid 也报，就与事实不符（提示语自称「解析不出」）。此函数只做
    「有没有一个能解析到的引用」判定，不做缺失上报。
    """
    for text in raw_lines:
        if not text.strip():
            continue
        for m in _TEST_PAIR_REF_RE.finditer(text):
            ref = m.group(1) + m.group(2)
            if _is_placeholder_span(text, m.span(), ref) \
                    or _is_placeholder_test_ref(m.group(3)):
                continue
            if _foreign_test_ref_reason(ref, cross_repo):
                continue
            state, detail = _resolve_test_file(ref, project_root, test_root,
                                               test_glob)
            if state == "ok" and m.group(3) in _test_file_defs(
                    Path(project_root) / detail):
                return True
        for m in _TEST_FILE_REF_RE.finditer(text):
            ref = m.group(1) + m.group(2)
            if _is_placeholder_span(text, m.span(), ref):
                continue
            if _foreign_test_ref_reason(ref, cross_repo):
                continue
            state, _detail = _resolve_test_file(ref, project_root, test_root,
                                                test_glob)
            if state == "ok":
                return True
    return False


def _accept_test_ref_findings(doc, section_lines: list[str],
                              section_start: int, project_root: Path,
                              acfg: dict,
                              raw_section_lines: Optional[list[str]] = None,
                              ) -> list[Finding]:
    """DoD 节引用的测试文件/测试函数必须存在（I-149②，I-156 收窄）。

    引用形态（配置 `acceptance.test_root` / `test_file_glob`）：
      · 文件：`tests/unit/test_x.py` / `engines/pkg/test_x.py` / `test_x.py`
        → 项目根相对直解，未命中再按 basename 兜底（嵌套/包内/裸名）；
      · nodeid：`文件::函数` **或** `文件::类::方法`（I-156①，pytest 类式
        nodeid；文件存在且文件内有该 def → 不报，缺 def → ERROR）；
      · 模块：`tests.test_x` → `<test_root>/test_x.py`；
      · 裸函数：`test_xxx` → 必须在 `<project>/<test_root>/**/<glob>` 中有 def。
    围栏代码块不参与引用提取（`_accept_section_slice` 置空）；但零 token 提示
    （④）会扫含围栏原文——围栏里的 `pytest -q` 同样是不可解析判据。行内 code
    里的真占位示例按**段级等值**剔除（`…`/`...`、去 `test_` 前缀后整名等值的
    placeholder/tbd、纯 x stem、`your_*` 段、`path/to`/`some/repo` 前缀；
    I-156②二轮 + 三轮 P2-E）；`test_file`/`test_name`/`test_sample_data`/
    `test_placeholder_validation` 等普通名字与 `sample`/`todo`/`dummy`/
    `example`/`myproject` 不再是占位词（缺失即 ERROR）。`<...>` 分两类（三轮
    P1-1 / 四轮 P2-3 订正）：括号内是无 `/` 的元变量（`tests/<test_file>.py`、
    散文 `<test_file>`、`<test_file.py>`）→ 占位忽略（①②两条腿与 ④ 裸函数腿
    同判据；**已知边界**：无 `/` 的 `<test_ghost.py>` 同样忽略，要判具体文件请
    带路径）；括号内是路径形态（`<tests/test_ghost.py>`）→ 剥括号按真实路径判
    存在性（缺失 ERROR）。**元变量文件 + nodeid**（`<test_file>.py::test_ok`）
    整条按模板抹空（四轮 P2-4：不把尾部 method 名当裸函数引用；路径形态不吞）。
    跨仓只在 `../`/绝对路径/显式跨仓前缀时跳过（I-156③）。
    找不到 → ERROR `ACCEPT-TEST-MISSING`（R39 `enforceable: yes`，缺测试即挂账）。
    零 token 形态（节内出现 pytest/unittest/测试等词但解析不出任何引用）→
    WARNING `ACCEPT-TEST-UNRESOLVED`（advisory，不阻断；I-156④，禁止静默）。
    """
    test_root = str(acfg.get("test_root", _ACCEPT_DEFAULT_TEST_ROOT))
    test_glob = str(acfg.get("test_file_glob", _ACCEPT_DEFAULT_TEST_GLOB))
    cross_repo = _cross_repo_prefixes(project_root, acfg)
    findings: list[Finding] = []
    reported_files: set[str] = set()
    pair_seen: set[tuple[str, str]] = set()
    module_seen: set[str] = set()
    func_line: dict[str, int] = {}
    ref_tokens = 0

    def _missing_file(ref: str, detail: str, line_no: int) -> None:
        if ref in reported_files:
            return
        reported_files.add(ref)
        findings.append(Finding(
            level="ERROR", code="ACCEPT-TEST-MISSING",
            doc_rel=doc.rel_path, line=line_no,
            message=(f"R39：DoD 引用的测试文件不存在（{detail}）——"
                     f"「引用的测试不存在 = 挂账」（R39 落地纪律）"),
            fix_hint=("补建该测试文件，或把引用改成实际存在的测试/探针；"
                      "若确属外部仓，先在该仓 acceptance.cross_repo_prefixes "
                      "声明跨仓前缀（否则按本仓缺失报，I-156③）"),
            auto_fixable=False))

    for off, text in enumerate(section_lines):
        if not text.strip():
            continue
        line_no = section_start + 2 + off  # 1-based：标题下一行起
        work = text
        # ⓪ 元变量 nodeid 模板（四轮 P2-4）：`tests/<test_file>.py::test_ok` /
        # `<test_file.py>::TestCls::test_ok`——文件段是 `<...>` 元变量时整条是
        # 模板，整段抹空并计 1 token（否则 ④ 把尾部 method 名当裸函数引用，
        # 在真仓误报「未找到 def test_ok」）。含 `/` 的路径形态不匹配本正则，
        # 缺失仍由 ② 文件腿报（不吞真缺失）。
        metavar_spans = [m.span() for m in _TEST_METAVAR_NODEID_RE.finditer(work)]
        if metavar_spans:
            ref_tokens += 1
            _accept_test_debug(
                f"元变量 nodeid 模板跳过: {len(metavar_spans)} 处 (line {line_no})")
            work = _blank_ref_spans(work, metavar_spans)
        # ① nodeid `文件::函数` / `文件::类::方法`（精确绑定：def 须在该文件内）
        spans: list[tuple[int, int]] = []
        for m in _TEST_PAIR_REF_RE.finditer(work):
            ref = m.group(1) + m.group(2)
            func = m.group(3)
            spans.append(m.span())
            ref_tokens += 1
            if _is_placeholder_span(work, m.span(), ref) \
                    or _is_placeholder_test_ref(func):
                _accept_test_debug(f"占位示例跳过: {ref}::{func} (line {line_no})")
                continue
            reason = _foreign_test_ref_reason(ref, cross_repo)
            if reason:
                _accept_test_debug(f"跨仓/绝对路径跳过: {ref}（{reason}, line {line_no}）")
                continue
            if (ref, func) in pair_seen:
                continue
            pair_seen.add((ref, func))
            state, detail = _resolve_test_file(ref, project_root, test_root,
                                               test_glob)
            if state == "missing":
                _missing_file(ref, detail, line_no)
                continue
            if func not in _test_file_defs(Path(project_root) / detail):
                findings.append(Finding(
                    level="ERROR", code="ACCEPT-TEST-MISSING",
                    doc_rel=doc.rel_path, line=line_no,
                    message=(f"R39：DoD 引用的测试函数不存在（{func}）——"
                             f"{detail} 中未找到 def {func}"),
                    fix_hint="补建该测试函数，或把引用改成实际存在的测试",
                    auto_fixable=False))
        work = _blank_ref_spans(work, spans)
        # ② 文件路径（可嵌套/包内/裸名）
        spans = []
        for m in _TEST_FILE_REF_RE.finditer(work):
            ref = m.group(1) + m.group(2)
            spans.append(m.span())
            ref_tokens += 1
            if _is_placeholder_span(work, m.span(), ref):
                _accept_test_debug(f"占位示例跳过: {ref} (line {line_no})")
                continue
            reason = _foreign_test_ref_reason(ref, cross_repo)
            if reason:
                _accept_test_debug(f"跨仓/绝对路径跳过: {ref}（{reason}, line {line_no}）")
                continue
            state, detail = _resolve_test_file(ref, project_root, test_root,
                                               test_glob)
            if state == "missing":
                _missing_file(ref, detail, line_no)
        work = _blank_ref_spans(work, spans)
        # ③ 模块 `tests.test_x`
        spans = []
        for m in _TEST_MODULE_REF_RE.finditer(work):
            name = m.group(1)
            spans.append(m.span())
            ref_tokens += 1
            if _is_placeholder_test_ref(name):
                continue
            if name in module_seen:
                continue
            module_seen.add(name)
            target = (Path(project_root) / test_root / f"{name}.py").is_file()
            if target:
                continue
            findings.append(Finding(
                level="ERROR", code="ACCEPT-TEST-MISSING",
                doc_rel=doc.rel_path, line=line_no,
                message=(f"R39：DoD 引用的测试模块不存在（{test_root}.{name}）"),
                fix_hint=f"补建 {test_root}/{name}.py，或改引用",
                auto_fixable=False))
        work = _blank_ref_spans(work, spans)
        # ④ 裸函数 `test_xxx`（文件/模块名 token 已在上游抹空）
        # 三轮 P1-1：token 落在 `<...>` 内（`tests/<test_file>.py`、散文
        # `<test_file>`）时是元变量，不是函数引用——文件腿对 `test_file>.py`
        # 不产 token，若这里不设同守卫就会误报「未找到 def test_file」。
        # `<tests/test_ghost.py>` 的 `test_ghost` 已被 ② 文件腿整段抹空，故
        # 本守卫不会吞掉 r1 要求的路径缺失 ERROR。
        for m in _TEST_FUNC_REF_RE.finditer(work):
            name = m.group(1)
            ref_tokens += 1
            if name.endswith("_") or _is_placeholder_span(work, m.span(), name):
                continue
            func_line.setdefault(name, line_no)

    if func_line:
        defined = _defined_test_names(project_root, test_root, test_glob)
        if defined is not None:
            for name in sorted(func_line):
                if name in defined:
                    continue
                findings.append(Finding(
                    level="ERROR", code="ACCEPT-TEST-MISSING",
                    doc_rel=doc.rel_path, line=func_line[name],
                    message=(f"R39：DoD 引用的测试函数不存在（{name}）——"
                             f"在 {test_root}/ 下未找到 def {name}"),
                    fix_hint="补建该测试函数，或把引用改成实际存在的测试",
                    auto_fixable=False))
    # I-156④：零 token 形态不得静默——出现测试相关词却一条引用都解析不出时
    # 给 advisory（WARNING，不阻断），提示把「pytest -q」改写成可核对的 nodeid。
    # 提示扫描用含围栏原文；围栏内的运行命令同样是「不可解析」的证据。
    # P2-2（二轮）：围栏里已写出**可解析**的 nodeid/文件时不再提示（提示语自称
    # 「解析不出」与事实不符）；`<test>` 这类尖括号元变量与「无回归」结论语
    # 不算测试线索（`_hint_text` 先剔除）。
    hint_lines = raw_section_lines if raw_section_lines is not None \
        else section_lines
    if ref_tokens == 0 and _TEST_HINT_RE.search(_hint_text(hint_lines)) \
            and not _resolvable_ref_in_raw(hint_lines, project_root, test_root,
                                           test_glob, cross_repo):
        findings.append(Finding(
            level="WARNING", code="ACCEPT-TEST-UNRESOLVED",
            doc_rel=doc.rel_path, line=section_start + 2,
            message=("R39：验收节提到测试但解析不出任何可核对的测试引用"
                     "（文件/nodeid/模块/函数）——存在性判据无法生效"),
            fix_hint=("把运行命令改写成可解析引用（如 "
                      "`tests/test_x.py::TestClass::test_method`），"
                      "或确认为人工判据并写明"),
            auto_fixable=False))
    return findings


def check_acceptance(index: DocIndex, config: dict,
                     project_dir: Optional[Path] = None) -> list[Finding]:
    """R39 机器判据：proposal/plan/spec 类文档必须带可判定的验收标准节。

    作用域（仅三类文档，避免把 reference/report 卷进来）：
      ① frontmatter `type` ∈ `acceptance.type_values`（默认 proposal/plan/spec）；
      ② 或路径位于 `acceptance.plan_dirs`（默认 `docs/plans`）之下；
      ③ 或（I-154）位于 `acceptance.marker_globs`（默认 `docs/*.md`，顶层
         非递归）且**已带**验收节——顶层战略/总纲类文档一旦自declared DoD，
         其 DoD 引用面进机检（缺节判定仍由 type/目录承担，不由「有节」定义）。
    通过判据：正文含 `## 验收标准`（或 `## DoD`）节——标题层级 1-6 均可，
    标题文本以所需节名开头（容忍「验收标准（可判定）」这类后缀）。
    硬排除（I-149①）：`acceptance.exclude_dirs`（默认 docs/archive、
    docs/90_归档、90_归档）与 `acceptance.exclude_suffixes`（默认 .render.md /
    .render.html 派生镜像）——归档规划文档与渲染副本缺节不报。
    引用判据（I-149② / I-156 收窄）：验收节内引用的 `test_*.py` 文件 /
    `文件::类::方法` nodeid / `tests.test_x` 模块 / `test_xxx` 函数必须存在，
    否则 ERROR `ACCEPT-TEST-MISSING`（R39 `enforceable: yes`；
    `acceptance.check_test_refs=false` 可关）。占位只认段级等值的显式信号
    （`<...>` 内无 `/` 的元变量如 `tests/<test_file>.py`/`<test_file>` 一律按占位
    忽略，含 `/` 的路径形态 `<tests/test_ghost.py>` 仍判存在性；三轮 P1-1。
    无 `/` 的具体文件名 `<test_ghost.py>` 亦按元变量忽略 = 已知边界，四轮 P2-3；
    元变量文件 + nodeid `<test_file>.py::test_ok` 整条按模板，四轮 P2-4），
    跨仓只在 `../`/绝对路径/显式跨仓前缀时跳过，零 token 形态给 WARNING
    `ACCEPT-TEST-UNRESOLVED`（advisory；详见 `_accept_test_ref_findings`）。
    豁免：**正文标记** `> R39 豁免：<非空理由>`（机检只认 blockquote + 非空
    理由；空理由 = 无理由豁免，仍报 ERROR）。
      —— 与 R39 规则正文的偏离：规则写「frontmatter `acceptance: none` +
      理由」，但 `validate_frontmatter` 不接受 docs 未知字段 `acceptance`
      （不得改 SCHEMA/规则正文，T3），故豁免形态改为正文标记；偏离已写入
      `governance/inbox/evidence/TK-doc102-residual-D2-2026-10-22.md`。
    """
    if not config["checks"].get("acceptance", {}).get("enabled", False):
        return []
    acfg = config.get("acceptance", {}) or {}
    root = Path(project_dir or config.get("_project_dir") or Path.cwd())
    type_values = {str(t).strip().lower()
                   for t in acfg.get("type_values", _ACCEPT_DEFAULT_TYPES)}
    plan_dirs = [str(d).strip().strip("/") for d in
                 acfg.get("plan_dirs", _ACCEPT_DEFAULT_DIRS) if str(d).strip()]
    sections = [str(s).strip() for s in
                acfg.get("required_sections", _ACCEPT_DEFAULT_SECTIONS)
                if str(s).strip()]
    marker = str(acfg.get("exempt_marker", _ACCEPT_DEFAULT_MARKER)).strip()
    marker_re = re.compile(
        r"^\s*>\s*" + re.escape(marker) + r"\s*[:：]\s*(\S.*)$")
    exclude_dirs = [str(d).strip().strip("/") for d in
                    acfg.get("exclude_dirs", _ACCEPT_DEFAULT_EXCLUDE_DIRS)
                    if str(d).strip()]
    exclude_suffixes = tuple(
        str(s).strip() for s in
        acfg.get("exclude_suffixes", _ACCEPT_DEFAULT_EXCLUDE_SUFFIXES)
        if str(s).strip())
    marker_globs = [str(g).strip() for g in
                    acfg.get("marker_globs", ("docs/*.md",)) if str(g).strip()]
    check_test_refs = bool(acfg.get("check_test_refs", True))

    findings: list[Finding] = []
    for doc in index.docs:
        rel = doc.rel_path.replace("\\", "/")
        if any(rel == d or rel.startswith(d + "/") for d in exclude_dirs):
            continue
        if exclude_suffixes and rel.endswith(exclude_suffixes):
            continue
        doc_type = str(doc.frontmatter.get("type", "")).strip().lower()
        in_scope = doc_type in type_values or any(
            rel == d or rel.startswith(d + "/") for d in plan_dirs)
        lines = doc.raw.split("\n")
        fenced = _fenced_lines(lines)
        # marker_globs：先算「是否自declared验收节」再纳入（③）
        sec_start, sec_lines, _sec_level = _accept_section_slice(
            lines, fenced, sections)
        if not in_scope and sec_start >= 0:
            # Path.match：`*` 不跨 `/`（fnmatch 会跨，docs/sub/x.md 会误纳）
            in_scope = any(Path(rel).match(g) for g in marker_globs)
        if not in_scope:
            continue
        has_section = sec_start >= 0
        exempt_reason = ""
        for i, line in enumerate(lines):
            if i < (doc.fm_end or 0) or i in fenced:
                continue
            m = marker_re.match(line)
            if m and m.group(1).strip():
                exempt_reason = m.group(1).strip()
                continue
        if not has_section and not exempt_reason:
            findings.append(Finding(
                level="ERROR", code="ACCEPT-MISSING",
                doc_rel=doc.rel_path, line=1,
                message=(f"R39：规划/规格类文档缺少可判定验收标准节"
                         f"（需 `## 验收标准` 或 `## DoD`；当前 type="
                         f"{doc_type or '未声明'}）"),
                fix_hint=("补 `## 验收标准` 节（每条含可实跑命令/阈值/边界样本），"
                          f"或写正文豁免标记 `> {marker}：<非空理由>`"),
                auto_fixable=False,
            ))
            continue
        if has_section and check_test_refs and not exempt_reason:
            # I-156④：零 token 提示需看含围栏的原文（围栏里的 `pytest -q` 同样是
            # 不可解析的判据），引用提取仍只用 sec_lines（围栏已置空）。
            _, raw_end, _ = _accept_section_bounds(lines, fenced, sections)
            raw_sec_lines = lines[sec_start + 1:raw_end]
            findings.extend(_accept_test_ref_findings(
                doc, sec_lines, sec_start, root, acfg,
                raw_section_lines=raw_sec_lines))
    return findings


# ═══════════════════════════════════════════════════════════
# Scope 过滤
# ═══════════════════════════════════════════════════════════


def filter_by_scope(index: DocIndex, scope: str) -> DocIndex:
    """只保留指定 ID 及其依赖/反向依赖文档。"""
    target = index.find(scope)
    if not target:
        print(f"⚠️ scope ID '{scope}' 未找到，回退到全量", file=sys.stderr)
        return index

    related_ids = {scope}
    deps = target.frontmatter.get("depends_on", []) or []
    if isinstance(deps, str):
        deps = [deps]
    related_ids.update(deps)
    for d in index.docs:
        dd = d.frontmatter.get("depends_on", []) or []
        if isinstance(dd, str):
            dd = [dd]
        if scope in dd:
            related_ids.add(d.doc_id)

    new_index = DocIndex()
    for d in index.docs:
        if d.doc_id in related_ids or not d.doc_id:
            new_index.add(d)
    return new_index


# ═══════════════════════════════════════════════════════════
# 检查调度
# ═══════════════════════════════════════════════════════════


def check_issues_registry(index: DocIndex, config: dict,
                          project_dir: Optional[Path] = None) -> list[Finding]:
    """问题台账统一登记检查（R26）。

    项目在 config 启用后，校验 docs/ISSUES.md 问题台账：
      1. 台账文件必须存在且带 frontmatter（启用即承诺登记）；
      2. 🔴阻塞/🟡待办 两区每行必须含证据指针（file:line / 数据文件）；
      3. ✅已解决区每行必须含验证证据列；
      4. 状态枚举：blocked/open/doing（done 进已解决区）。
    设计原则：机器管结构校验，问题本身的语义处置归 AI/人（R26 §分工）。"""
    cfg = config["checks"].get("issues_registry", {})
    rel = str(cfg.get("path") or "docs/ISSUES.md")
    base = Path(project_dir or config.get("_project_dir") or Path.cwd())
    f = base / rel
    findings: list[Finding] = []
    if not f.exists():
        findings.append(Finding(level="ERROR", code="REG-MISSING", doc_rel=rel,
                                line=0,
                                message=f"问题台账不存在：{rel}（启用 issues_registry 即承诺建立）"))  # noqa: E501 —— f-string 不可安全拆分
        return findings
    try:
        text = f.read_text(encoding="utf-8")
    except OSError as e:
        findings.append(Finding(level="ERROR", code="REG-READ", doc_rel=rel, line=0,
                                message=f"台账不可读：{e}"))
        return findings
    # 围栏存在性（DOC-097 批A″）：BOM 容忍的本地判定——本文件零外部依赖契约
    # （设计原则 4），不 import engines；语义对齐 lstrip().startswith("---")
    # （连续多个 BOM 一并剥——DOC-097 P2 与 engines/lib.frontmatter._strip_bom 对齐）
    _probe = text.lstrip()
    while _probe.startswith("﻿"):
        _probe = _probe[1:]
    if not _probe.startswith("---"):
        findings.append(Finding(level="ERROR", code="REG-FM", doc_rel=rel, line=0,
                                message="台账缺少 frontmatter"))
    lines = text.splitlines()
    section = ""
    # 证据指针扩展名：语言源码文件也是合法证据（dotnet/ts/go 项目 issue 的 file:line 天然是源码，
    # 只认 md/py/json 会让 C#/TS 项目的真实证据全部判缺——cognitive-tree-csharp 实测 5 条误报）
    ev_re = re.compile(
        r"[\w./-]+\.(?:md|py|json|jsonl|cs|ts|tsx|js|jsx|go|rs|java|yaml|yml|sh|ps1)(?::\d+)?"
    )
    re.compile(r"^\|\s*([A-Z]{1,3}-?[A-Za-z0-9]*)\s*\|")
    for i, line in enumerate(lines, 1):
        if line.startswith("## "):
            if "阻塞" in line:
                section = "blocked"
            elif "待办" in line:
                section = "open"
            elif "已解决" in line:
                section = "done"
            else:
                section = ""
            continue
        if not line.startswith("|") or set(line) <= {"|", "-", " ", ":"}:
            continue
        if "问题" in line and "来源" in line:
            continue  # 表头
        if section in ("blocked", "open"):
            if not ev_re.search(line):
                findings.append(Finding(
                    level="ERROR", code="REG-EVIDENCE", doc_rel=rel, line=i,
                    message=f"{section} 区条目缺证据指针（file:line / 数据文件）：{line[:60]}"))
        elif section == "done":
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            verification = cells[-2] if len(cells) >= 4 else ""
            if not verification or verification == "—":
                findings.append(Finding(
                    level="ERROR", code="REG-VERIFICATION", doc_rel=rel, line=i,
                    message=f"已解决条目缺验证证据（验证列须填复跑命令/对比结果）：{line[:60]}"))
    return findings


def check_status_issues_division(index: DocIndex, config: dict,
                                 project_dir: Optional[Path] = None) -> list[Finding]:
    """STATUS/ISSUES 一致性与分工检查（R27）。

    分工：STATUS=状态面（现状唯一真源，待办只放摘要+指针）；
    ISSUES=问题/待办面（条目唯一事实源，结构化登记）。校验：
      1. 状态面「还需要/阻塞」段出现表格行＝复制台账条目（双源，SIS-001）；
      2. 状态面待办段有实质内容却无指向台账的指针（SIS-002）；
      3. 状态面/台账文件缺失——启用即承诺成对存在（SIS-003）；
      4. 状态面声明「共 N 条」与台账 🟡+🔴 实际条数不一致（SIS-004）；
      5. 台账内条目编号重复（SIS-005）。
    设计原则：机器管形态/指针/计数/编号，问题语义与优先级归 AI/人（R27 §分工边界）。"""
    cfg = config["checks"].get("status_issues_division", {})
    if not cfg.get("enabled", False):
        return []
    status_rel = str(cfg.get("status_path") or "docs/STATUS.md")
    issues_rel = str(cfg.get("issues_path") or "docs/ISSUES.md")
    base = Path(project_dir or config.get("_project_dir") or Path.cwd())
    findings: list[Finding] = []
    sf, inf = base / status_rel, base / issues_rel

    # SIS-003 成对存在性
    if not inf.exists():
        findings.append(Finding(
            level="ERROR", code="SIS-003", doc_rel=issues_rel, line=0,
            message=f"台账不存在：{issues_rel}（启用 status_issues_division 即承诺建立）"))
    if not sf.exists():
        findings.append(Finding(
            level="ERROR", code="SIS-003", doc_rel=status_rel, line=0,
            message=f"状态面不存在：{status_rel}（两份文档须成对，否则分工无从校验）"))
        return findings

    # ---- 状态面：扫描「还需要 / 阻塞」段
    try:
        stext = sf.read_text(encoding="utf-8")
    except OSError as e:
        findings.append(Finding(level="ERROR", code="SIS-READ", doc_rel=status_rel, line=0,
                                message=f"状态面不可读：{e}"))
        return findings
    iss_name = Path(issues_rel).name
    section, pend_lines, has_link, declared = "", [], False, None
    for i, line in enumerate(stext.splitlines(), 1):
        if line.startswith("## "):
            section = "pending" if ("还需要" in line or "阻塞" in line) else ""
            continue
        if section != "pending":
            continue
        pend_lines.append((i, line))
        s = line.strip()
        # SIS-001：表格行＝把台账条目明细搬进了状态面
        if s.startswith("|") and set(s) > {"|", "-", " ", ":"}:
            findings.append(Finding(
                level="ERROR", code="SIS-001", doc_rel=status_rel, line=i,
                message="状态面待办段出现表格行＝复制台账条目明细（R27：只放摘要+指针，明细归台账）"))
        if iss_name in line:
            has_link = True
        m = re.search(r"共\s*\**\s*(\d+)\s*条", line)
        if m:
            declared = int(m.group(1))
    substance = [ln for _, ln in pend_lines
                 if ln.strip() and ln.strip().lstrip("- ").strip() not in
                 ("无", "无。", "N/A", "—", "-")]
    if substance and not has_link and inf.exists():
        findings.append(Finding(
            level="ERROR", code="SIS-002", doc_rel=status_rel, line=0,
            message=(f"状态面待办段有 {len(substance)} 行实质内容，但未出现指向 {iss_name} 的指针"
                     f"（R27：摘要之后必须指向台账）")))

    # ---- 台账：待办条目计数 + 编号唯一
    counts, ids = 0, []
    if inf.exists():
        try:
            itext = inf.read_text(encoding="utf-8")
        except OSError as e:
            itext = ""
            findings.append(Finding(level="ERROR", code="SIS-READ", doc_rel=issues_rel, line=0,
                                    message=f"台账不可读：{e}"))
        isec = ""
        for i, line in enumerate(itext.splitlines(), 1):
            if line.startswith("## "):
                isec = "open" if ("阻塞" in line or "待办" in line) else ""
                continue
            if not line.startswith("|") or set(line) <= {"|", "-", " ", ":"}:
                continue
            if "问题" in line and "来源" in line:
                continue  # 表头
            m = re.match(r"^\|\s*([A-Za-z]{1,3}-?\d+)\s*\|", line)
            if m:
                ids.append((m.group(1), i))
            if isec == "open":
                counts += 1
        seen: dict[str, int] = {}
        for _id, i in ids:
            if _id in seen:
                findings.append(Finding(
                    level="ERROR", code="SIS-005", doc_rel=issues_rel, line=i,
                    message=f"台账条目编号重复：{_id}（另见第 {seen[_id]} 行）"))
            else:
                seen[_id] = i

    # SIS-004 计数一致（台账变动后须回刷状态面摘要数字）
    if declared is not None and inf.exists() and declared != counts:
        findings.append(Finding(
            level="WARNING", code="SIS-004", doc_rel=status_rel, line=0,
            message=(f"状态面声明「共 {declared} 条」与台账 🟡+🔴 实际 {counts} 条不一致"
                     f"（R27：台账变动后须回刷状态面摘要数字）")))
    return findings


# ═══════════════════════════════════════════════════════════
# 计划文档结构闸（W2，plan_doc_structure / category PLAN）
# ═══════════════════════════════════════════════════════════


def _script_side_wiring_constants() -> Optional[Path]:
    """常量定位第②顺位：从本脚本位置向上找 templates/review-gate/wiring-constants.json。

    独立成函数便于测试 patch（fail-closed 用例需屏蔽仓库真源兜底）。
    """
    d = Path(__file__).resolve().parent
    while True:
        cand = d / "templates" / "review-gate" / "wiring-constants.json"
        if cand.is_file():
            return cand
        parent = d.parent
        if parent == d:
            return None
        d = parent


def load_plan_doc_constants(project_dir: Optional[Path]) -> tuple[Optional[dict], str]:
    """读取 plan_doc 常量（单一真源 wiring-constants.json，脚本内不硬编码同名常量）。

    定位顺序：① <project_dir>/.governance/wiring-constants.json
              ② 从本脚本位置向上 templates/review-gate/wiring-constants.json
    返回 (plan_doc, "") = 成功；(None, 原因) = fail-closed：
    两处都无 plan_doc 节 / JSON 解析异常一律报红，禁静默跳过。
    """
    candidates: list[Path] = []
    if project_dir is not None:
        candidates.append(Path(project_dir) / ".governance" / "wiring-constants.json")
    fallback = _script_side_wiring_constants()
    if fallback is not None:
        candidates.append(fallback)
    tried = " → ".join(str(c) for c in candidates) or "（无候选）"
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            return None, f"wiring-constants.json 解析异常（fail-closed）：{cand}（{e}）"
        if isinstance(data, dict) and isinstance(data.get("plan_doc"), dict) \
                and data["plan_doc"]:
            return data["plan_doc"], ""
        # 文件存在但无 plan_doc 节 → 继续尝试下一顺位
    return None, ("两处 wiring-constants.json 均缺失或无 plan_doc 节（fail-closed）："
                  + tried)


def _compile_plan_doc_constants(plan: dict) -> tuple[Optional[dict], str]:
    """校验 plan_doc 常量契约并编译正则；结构/类型/正则异常 → fail-closed。"""
    try:
        markers = plan["marker_sections"]
        q_range = plan["q_range"]
        q_pat = plan["q_item_regex"]
        verdict_pat = plan["verdict_regex"]
        evidence_pat = plan["evidence_regex"]
        forbidden = plan["forbidden_literal"]
        review_field = plan["review_field"]
        if (not isinstance(markers, list) or not markers
                or not all(isinstance(m, str) and m for m in markers)):
            raise ValueError(f"marker_sections 须为非空字符串列表: {markers!r}")
        if (not isinstance(q_range, list) or len(q_range) != 2
                or not all(isinstance(x, int) for x in q_range)
                or q_range[0] > q_range[1]):
            raise ValueError(f"q_range 须为 [lo, hi] 整数对: {q_range!r}")
        if not isinstance(forbidden, str) or not forbidden:
            raise ValueError(f"forbidden_literal 须为非空字符串: {forbidden!r}")
        if (not isinstance(review_field, dict)
                or not isinstance(review_field.get("key"), str)
                or not isinstance(review_field.get("values"), list)
                or not review_field.get("key")
                or not all(isinstance(v, str) for v in review_field["values"])):
            raise ValueError(f"review_field 须为 {{key: str, values: [str]}}: {review_field!r}")
        compiled = {
            "q_item": re.compile(q_pat),
            "verdict": re.compile(verdict_pat),
            "evidence": re.compile(evidence_pat),
        }
    except (KeyError, TypeError, ValueError, re.error) as e:
        return None, f"plan_doc 常量契约非法（fail-closed）：{e}"
    legacy = plan.get("legacy_exempt", [])
    if not isinstance(legacy, list) or not all(isinstance(x, str) for x in legacy):
        return None, f"legacy_exempt 须为字符串列表（可选键）: {legacy!r}"
    ep = plan.get("execution_plan")
    ep_compiled = None
    if ep is not None:
        try:
            if (not isinstance(ep, dict)
                    or not isinstance(ep.get("plan_kind_key"), str)
                    or not isinstance(ep.get("plan_kind_value"), str)
                    or not isinstance(ep.get("facet_markers"), list)
                    or not ep["facet_markers"]
                    or not all(isinstance(m, str) and m for m in ep["facet_markers"])
                    or not isinstance(ep.get("test_classes"), list)
                    or not ep["test_classes"]
                    or not all(isinstance(t, str) and t for t in ep["test_classes"])
                    or not isinstance(ep.get("impact_questions"), list)
                    or not ep["impact_questions"]
                    or not all(isinstance(t, str) and t for t in ep["impact_questions"])
                    or not isinstance(ep.get("tdd_anchor"), str)
                    or not ep["tdd_anchor"]):
                raise ValueError(f"execution_plan 结构非法: {ep!r}")
            v2_markers = ep.get("v2_facet_markers", [])
            if (not isinstance(v2_markers, list)
                    or not all(isinstance(m, str) and m for m in v2_markers)):
                raise ValueError(f"v2_facet_markers 须为字符串列表（可选键）: {v2_markers!r}")
            ep_compiled = {
                "plan_kind_key": ep["plan_kind_key"],
                "plan_kind_value": ep["plan_kind_value"],
                "facet_markers": list(ep["facet_markers"]),
                "test_classes": list(ep["test_classes"]),
                "impact_questions": list(ep["impact_questions"]),
                "tdd_anchor": ep["tdd_anchor"],
                "v2_facet_markers": list(v2_markers),
                "evidence": re.compile(ep.get(
                    "evidence_regex", r"(依据|指针)：[^\n]*:\d{1,4}")),
            }
        except (TypeError, ValueError, re.error) as e:
            return None, f"execution_plan 常量契约非法（fail-closed）：{e}"
    return {
        "markers": markers,
        "q_range": (int(q_range[0]), int(q_range[1])),
        "forbidden": forbidden,
        "review_key": review_field["key"],
        "review_values": review_field["values"],
        "re": compiled,
        "legacy_exempt": legacy,
        "execution_plan": ep_compiled,
    }, ""


def _script_side_plan_suite_constants() -> Optional[Path]:
    """suite 常量定位第②顺位：从本脚本位置向上找
    templates/review-gate/plan-suite.constants.json。

    独立成函数便于测试 patch（fail-closed 用例需屏蔽仓库真源兜底）。
    """
    d = Path(__file__).resolve().parent
    while True:
        cand = d / "templates" / "review-gate" / "plan-suite.constants.json"
        if cand.is_file():
            return cand
        parent = d.parent
        if parent == d:
            return None
        d = parent


def load_plan_suite_constants(project_dir: Optional[Path]) -> tuple[Optional[dict], str]:
    """读取大规划分层 suite 常量（plan-suite.constants.json，W4）。

    与 wiring-constants.json **刻意分离**（plan-suite.constants.json 独立文件 =
    不改已同步真源，避免维度3 跨仓漂移；W6 项目侧推广时再并入 plan_doc 节）。

    定位顺序：① <project_dir>/.governance/plan-suite.constants.json
              ② 从本脚本位置向上 templates/review-gate/plan-suite.constants.json
    返回 (suite, "") = 成功；(None, 原因) = fail-closed：文件缺失 / JSON 损坏 /
    关键节缺失一律报红，禁静默跳过。
    """
    candidates: list[Path] = []
    if project_dir is not None:
        candidates.append(Path(project_dir) / ".governance" / "plan-suite.constants.json")
    fallback = _script_side_plan_suite_constants()
    if fallback is not None:
        candidates.append(fallback)
    tried = " → ".join(str(c) for c in candidates) or "（无候选）"
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            return None, f"plan-suite.constants.json 解析异常（fail-closed）：{cand}（{e}）"
        if isinstance(data, dict) and isinstance(data.get("sections"), dict) \
                and isinstance(data.get("task_types"), dict) and data["task_types"]:
            return data, ""
        # 文件存在但关键节缺失 → 继续尝试下一顺位
    return None, ("两处 plan-suite.constants.json 均缺失或缺 sections/task_types 节"
                  "（fail-closed）：" + tried)


def _compile_plan_suite_constants(suite: dict) -> tuple[Optional[dict], str]:
    """校验 suite 常量契约并编译正则；结构/类型/正则异常 → fail-closed。"""
    try:
        sections = suite["sections"]
        task_types = suite["task_types"]
        if (not isinstance(sections, dict)
                or not all(isinstance(sections.get(k), str) and sections.get(k)
                           for k in ("decisions", "merge", "inherit"))):
            raise ValueError(f"sections 须含 decisions/merge/inherit 非空字符串: {sections!r}")
        if not isinstance(task_types, dict) or "default" not in task_types:
            raise ValueError(f"task_types 须为含 default 键的对象: {task_types!r}")
        for key, vals in task_types.items():
            if (not isinstance(key, str) or not isinstance(vals, list) or not vals
                    or not all(isinstance(x, int) and not isinstance(x, bool) for x in vals)):
                raise ValueError(f"task_types[{key!r}] 须为非空整数列表: {vals!r}")
        compiled = {
            "decision_row": re.compile(suite["decision_row_regex"]),
            "inherit_ref": re.compile(suite["inherit_ref_regex"]),
        }
    except (KeyError, TypeError, ValueError, re.error) as e:
        return None, f"plan-suite 常量契约非法（fail-closed）：{e}"
    return {"sections": sections, "task_types": task_types, "re": compiled}, ""


def _load_suite(project_dir: Optional[Path]) -> tuple[Optional[dict], str]:
    """suite 常量一步加载（读取 + 契约编译），结构闸与层级闸共用。"""
    data, err = load_plan_suite_constants(project_dir)
    if data is None:
        return None, err
    return _compile_plan_suite_constants(data)


def _section_body(lines: list[str], heading: str) -> Optional[tuple[int, list[str]]]:
    """取节体：标题行（startswith，允许标题带后缀）至下一个同级 `## ` 标题前。

    返回 (标题行号, 节体行列表)；无此节返回 None。
    """
    start = None
    for i, ln in enumerate(lines):
        if ln.strip().startswith(heading):
            start = i
            break
    if start is None:
        return None
    body: list[str] = []
    for j in range(start + 1, len(lines)):
        if lines[j].strip().startswith("## "):
            break
        body.append(lines[j])
    return start + 1, body


def _is_suite_member(doc, inherit_heading: Optional[str]) -> bool:
    """批次成员判定（结构闸与层级闸共用，W4 契约 §2）：
    frontmatter 有 `task_type` 键，**或**正文含继承节标题。"""
    if doc.frontmatter and "task_type" in doc.frontmatter:
        return True
    if not inherit_heading:
        return False
    return any(ln.strip().startswith(inherit_heading)
               for ln in doc.raw.split("\n"))


_MD_LINK_TARGET_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_MD_BARE_PATH_RE = re.compile(r"[A-Za-z0-9_.\-/]+\.md")


def _merge_md_refs(body: list[str]) -> list[tuple[int, str]]:
    """合流节内引用的 .md 相对路径：markdown 链接目标 + 裸路径 token。

    返回 [(节体内行号偏移, 目标)]；跳过 URL / 绝对路径 / 带 fragment 的锚段。
    """
    refs: list[tuple[int, str]] = []
    for off, ln in enumerate(body):
        seen: set[str] = set()
        targets = [m.group(1) for m in _MD_LINK_TARGET_RE.finditer(ln)]
        rest = _MD_LINK_TARGET_RE.sub(" ", ln)
        targets.extend(m.group(0) for m in _MD_BARE_PATH_RE.finditer(rest))
        for t in targets:
            t = t.split("#", 1)[0].strip().strip("`").rstrip(".,;，。")
            if not t or t in seen:
                continue
            if "://" in t or t.startswith(("mailto:", "/", "#")):
                continue
            if not t.endswith(".md"):
                continue
            seen.add(t)
            refs.append((off, t))
    return refs


def _merge_ref_exists(doc, ref: str, project_dir: Optional[Path]) -> bool:
    """合流引用存在性：相对**文档所在目录**或**项目根**解析（两种书写习惯都认）。"""
    if (Path(doc.path).parent / ref).exists():
        return True
    if project_dir is not None and (Path(project_dir) / ref).exists():
        return True
    return False


def check_plan_doc_hierarchy(index: DocIndex, config: dict,
                             project_dir: Optional[Path] = None) -> list[Finding]:
    """大规划分层机检（W4 plan_doc_hierarchy / category PLAN）。

    常量读自 plan-suite.constants.json（定位顺序见 load_plan_suite_constants），
    缺失/坏 JSON/契约非法 → fail-closed 报 PLAN-HIER-CONSTANTS ERROR。
    规则（违规全 ERROR）：
      1. 决策定义行（decision_row_regex 于 decisions 节内）批次内 ID 唯一
         → 重复 PLAN-HIER-DUP；
      2. 继承引用（inherit_ref_regex）必须有对应定义 → 断链 PLAN-HIER-B5；
      3. 含 decisions 节的文档必须含 merge 节 → PLAN-HIER-MERGE；
         merge 节内 .md 相对路径必须存在 → PLAN-HIER-MERGE-REF；
      4. 批次成员 frontmatter 必须有 task_type 且 ∈ task_types 键集
         → PLAN-HIER-TTYPE。
    """
    suite, err = _load_suite(project_dir)
    if suite is None:
        return [Finding(
            level="ERROR", code="PLAN-HIER-CONSTANTS", doc_rel="", line=0, message=err,
            fix_hint="补齐 <project_dir>/.governance/plan-suite.constants.json"
                     "（真源 templates/review-gate/plan-suite.constants.json）")]

    findings: list[Finding] = []
    sec_decisions = suite["sections"]["decisions"]
    sec_merge = suite["sections"]["merge"]
    row_re = suite["re"]["decision_row"]
    inherit_re = suite["re"]["inherit_ref"]

    # ① 决策定义收集 + 批次内唯一性
    defined: dict[str, tuple[str, int]] = {}
    has_decisions: set[str] = set()
    merge_bodies: dict[str, tuple[int, list[str]]] = {}
    for doc in index.docs:
        lines = doc.raw.split("\n")
        dec = _section_body(lines, sec_decisions)
        if dec is not None:
            has_decisions.add(doc.rel_path)
            hline, body = dec
            for off, ln in enumerate(body):
                m = row_re.match(ln)
                if not m:
                    continue
                did = m.group(1)
                line_no = hline + 1 + off
                if did in defined:
                    first_rel, first_line = defined[did]
                    findings.append(Finding(
                        level="ERROR", code="PLAN-HIER-DUP", doc_rel=doc.rel_path,
                        line=line_no,
                        message=(f"规划层决策 {did} 定义重复（另见 {first_rel}:{first_line}）"
                                 f"——批次内决策 ID 必须唯一")))
                else:
                    defined[did] = (doc.rel_path, line_no)
        merge = _section_body(lines, sec_merge)
        if merge is not None:
            merge_bodies[doc.rel_path] = merge

    # ② 继承引用断链（B5 指标）
    for doc in index.docs:
        for i, ln in enumerate(doc.raw.split("\n"), 1):
            for m in inherit_re.finditer(ln):
                did = m.group(1)
                if did not in defined:
                    findings.append(Finding(
                        level="ERROR", code="PLAN-HIER-B5", doc_rel=doc.rel_path, line=i,
                        message=(f"继承引用 {did} 无对应规划层决策定义（B5 继承断链）"
                                 f"——批次内已定义：{sorted(defined) or '（无）'}")))

    # ③ 合流节存在性 + 节内 .md 相对路径存在性
    for doc in index.docs:
        if doc.rel_path not in has_decisions:
            continue
        if doc.rel_path not in merge_bodies:
            findings.append(Finding(
                level="ERROR", code="PLAN-HIER-MERGE", doc_rel=doc.rel_path, line=1,
                message=(f"含「{sec_decisions}」的文档必须含「{sec_merge}」节"
                         f"——合流对账缺失")))
            continue
        hline, body = merge_bodies[doc.rel_path]
        for off, ref in _merge_md_refs(body):
            if not _merge_ref_exists(doc, ref, project_dir):
                findings.append(Finding(
                    level="ERROR", code="PLAN-HIER-MERGE-REF", doc_rel=doc.rel_path,
                    line=hline + 1 + off,
                    message=f"合流对账引用的相对路径不存在：{ref}"))

    # ④ 批次成员 task_type 必须存在且在键集内
    for doc in index.docs:
        if not _is_suite_member(doc, suite["sections"]["inherit"]):
            continue
        tt = (doc.frontmatter or {}).get("task_type")
        if not isinstance(tt, str) or tt not in suite["task_types"]:
            findings.append(Finding(
                level="ERROR", code="PLAN-HIER-TTYPE", doc_rel=doc.rel_path,
                line=doc.fm_start or 1,
                message=(f"批次成员缺/非法 task_type：{tt!r}"
                         f"（须 ∈ {sorted(suite['task_types'])}）")))
    return findings


def _marker_match(line: str, marker: str) -> bool:
    """节标题匹配：精确前缀，或带编号前缀（如「## 5. 拷问摘要（…）」）。"""
    s = line.strip()
    if s.startswith(marker):
        return True
    body = marker.lstrip("#").strip()
    return bool(re.match(rf"^##\s*\d+[\.、]\s*{re.escape(body)}", s))


def _section_lines(lines: list[str], marker: str, *,
                   include_heading: bool = True) -> list[str]:
    """取 marker 节内容（自标题行至下一 ## 节）；找不到返回空列表。

    include_heading=False 时剥离标题行——锚点若嵌在节名（如「测试设计（TDD）」）
    不得被正文校验误命中（DOC-056 P1-2）。
    """
    for i, ln in enumerate(lines):
        if _marker_match(ln, marker):
            body = [] if not include_heading else [ln]
            for ln2 in lines[i + 1:]:
                if ln2.startswith("## "):
                    break
                body.append(ln2)
            return body
    return []


def _plan_kind_value(fm: dict, ep: Optional[dict]) -> Optional[str]:
    """归一读取 plan_kind 声明（plan_kind / plan-kind 双拼写，P1-1 防 fail-open）。"""
    keys = ["plan_kind", "plan-kind"]
    if ep and isinstance(ep.get("plan_kind_key"), str):
        keys = [ep["plan_kind_key"], *keys]
    for k in keys:
        v = fm.get(k)
        if v is not None:
            return v
    return None


def _impact_topic(line: str, all_qs: list[str]) -> Optional[int]:
    """该行作为影响锚点归属的问下标；非锚点 / 多问共享标题 → None。

    统一独占语义（四审 P1-α/β 同族）：
    - 标题：**恰好**命中一问才是锚（多问共享标题不是任一问的锚）；
    - 正文：行首主题以某问词开头才是锚（句中否定/顺带「不影响上游」不算；
      同行其他问词只算内容，不杀锚）。复合词（上下游连写）不认。
    """
    s = line.strip()
    found = [qi for qi, q in enumerate(all_qs) if q in s]
    if s.startswith("#"):
        return found[0] if len(found) == 1 else None
    body = re.sub(r"^[\s*\-•\d.、)]+", "", s)
    for qi, q in enumerate(all_qs):
        if not body.startswith(q):
            continue
        rest = body[len(q):].lstrip("、,，和与及/")
        if any(rest.startswith(oq) for oq in all_qs if oq != q):
            continue  # 上下游连写 / 上游、下游、波及 共享导语
        return qi
    return None


def _check_execution_plan_facets(doc, ep: dict) -> list[Finding]:
    """DOC-056 七面执行计划节校验（仅 plan_kind: execution-plan 文档）。

    1. facet_markers 各节均存在（PLAN-EP-FACET）；
    2. 测试设计节含 test_classes 各词（PLAN-EP-TEST-CLASS）与
       tdd_anchor（标题行除外，PLAN-EP-TDD）；
    3. 影响调查节含 impact_questions 各词（PLAN-EP-IMPACT）且
       **逐问**至少一条 evidence_regex 指针（PLAN-EP-IMPACT-EVIDENCE）。
    """
    findings: list[Finding] = []
    lines = doc.raw.split("\n")
    fm = doc.frontmatter or {}
    if _plan_kind_value(fm, ep) != ep["plan_kind_value"]:
        return findings
    # v2 分代（R53 任务边界契约 + 流程与状态，2026-11-16）：仅 plan-doc: v2 锚
    # 文档叠加 v2 新节校验；v1/无锚存量「在途不追溯」（DOC-041 §4#2）。
    # 常量未配 v2_facet_markers 的 v2 文档 fail-closed（防静默逃闸，同三审 P1-1）。
    v2_markers = ep.get("v2_facet_markers") or []
    markers: list[str] = list(ep["facet_markers"])
    if _PLAN_DOC_ANCHOR_V2_RE.search(doc.raw):
        if not v2_markers:
            findings.append(Finding(
                level="ERROR", code="PLAN-CONSTANTS", doc_rel=doc.rel_path, line=1,
                message="文档带 plan-doc: v2 锚但 plan_doc.execution_plan.v2_facet_markers 常量缺失（fail-closed）",  # noqa: E501
                fix_hint="在 wiring-constants.json plan_doc.execution_plan "+
                         "补 v2_facet_markers（任务边界契约/流程与状态）"))
            return findings
        markers += v2_markers
    sections: dict[str, list[str]] = {}
    for marker in markers:
        body = _section_lines(lines, marker)
        if not body:
            findings.append(Finding(
                level="ERROR", code="PLAN-EP-FACET", doc_rel=doc.rel_path, line=1,
                message=f"execution-plan 缺七面节「{marker}」"))
        else:
            sections[marker] = body
            # 空节（仅标题）不算作答（P2：抽象/接缝空心绿）
            content = _section_lines(lines, marker, include_heading=False)
            if not any(ln.strip() for ln in content):
                findings.append(Finding(
                    level="ERROR", code="PLAN-EP-FACET", doc_rel=doc.rel_path, line=1,
                    message=f"execution-plan 节「{marker}」仅有标题无内容"))
    test_markers = [m for m in ep["facet_markers"] if "测试设计" in m]
    for tm in test_markers:
        # 标题剥除：节名里的 TDD 不算正文锚（P1-2）
        body = "\n".join(_section_lines(lines, tm, include_heading=False))
        for cls in ep["test_classes"]:
            if cls not in body:
                findings.append(Finding(
                    level="ERROR", code="PLAN-EP-TEST-CLASS", doc_rel=doc.rel_path, line=1,
                    message=f"测试设计节缺「{cls}」类用例（正常/边界/异常三类齐全）"))
        if ep["tdd_anchor"] not in body:
            findings.append(Finding(
                level="ERROR", code="PLAN-EP-TDD", doc_rel=doc.rel_path, line=1,
                message=f"测试设计节正文缺「{ep['tdd_anchor']}」锚（标题不算；须给出红→绿步骤序）"))
    impact_markers = [m for m in ep["facet_markers"] if "影响" in m]
    for im in impact_markers:
        body_lines = _section_lines(lines, im, include_heading=False)
        all_qs = ep["impact_questions"]
        # 锚点窗口只看边界行主题；节内他问词不截断（P1-α）；多问标题不是锚（P1-β）
        anchors: list[tuple[int, int]] = []
        for j, ln in enumerate(body_lines):
            qi = _impact_topic(ln, all_qs)
            if qi is not None:
                anchors.append((j, qi))
        anchors.sort()
        for qi, q in enumerate(all_qs):
            starts = [j for j, qj in anchors if qj == qi]
            if not starts:
                findings.append(Finding(
                    level="ERROR", code="PLAN-EP-IMPACT", doc_rel=doc.rel_path, line=1,
                    message=f"影响调查节缺「{q}」问锚点（标题恰一问或行首主题；共享标题/导语不算）"))
                continue
            j0 = starts[0]
            later = [j for j, qj in anchors if j > j0 and qj != qi]
            nxt = min(later, default=len(body_lines))
            window = "\n".join(body_lines[j0:nxt])
            if not ep["evidence"].search(window):
                findings.append(Finding(
                    level="ERROR", code="PLAN-EP-IMPACT-EVIDENCE", doc_rel=doc.rel_path, line=1,
                    message=f"影响调查「{q}」问缺 file:line 依据指针（无依据=未调查）"))
    return findings


def _check_one_plan_doc(doc, c: dict,
                        required_qs: Optional[set[int]] = None) -> list[Finding]:
    """对单个文档执行 plan_doc_structure 五项校验。

    required_qs=None → 必答集 = q_range 全集（非批次成员，行为同 W2）；
    required_qs=set → 必答集 = task_type 预筛子集（W4 批次成员子集拷问）。
    DOC-056：plan-kind=execution-plan 时叠加七面节校验。
    """
    findings: list[Finding] = []
    lines = doc.raw.split("\n")
    q_re = c["re"]["q_item"]

    # ① 标记节：marker_sections 每节都必须存在
    for marker in c["markers"]:
        # 前缀匹配：真实文档节标题常带后缀（如「## 接线对账表（wiring-audit v2…）」）
        if not any(_marker_match(ln, marker) for ln in lines):
            findings.append(Finding(
                level="ERROR", code="PLAN-MARKER", doc_rel=doc.rel_path, line=1,
                message=f"缺少标记节「{marker}」"))

    # ② 判定块切分：Q 行起至下一 Q 行前（同行式与缩进子项式两种依据形态均在块内）
    blocks: dict[int, list[str]] = {}
    start_line: dict[int, int] = {}
    current: Optional[int] = None
    for i, ln in enumerate(lines, 1):
        m = q_re.match(ln)
        if m:
            try:
                current = int(m.group(1))
            except (TypeError, ValueError):
                current = None
                continue
            start_line.setdefault(current, i)
            blocks.setdefault(current, [])
        if current is not None:
            blocks[current].append(ln)

    lo, hi = c["q_range"]
    if required_qs is None:
        qs = list(range(lo, hi + 1))
        scope_desc = f"q_range {lo}-{hi}"
    else:
        qs = sorted(required_qs)
        scope_desc = "task_type 必答子集"
    verdict_re = c["re"]["verdict"]
    evidence_re = c["re"]["evidence"]
    for q in qs:
        block = blocks.get(q)
        if not block:
            prev = [ln for qq, ln in start_line.items() if qq < q]
            findings.append(Finding(
                level="ERROR", code="PLAN-Q-MISSING", doc_rel=doc.rel_path,
                line=max(prev) if prev else 1,
                message=f"缺 Q{q} 条目（{scope_desc} 内每条必填）"))
            continue
        block_text = "\n".join(block)
        if not verdict_re.search(block_text):
            # 块内有「判定」却匹配不上合法词 = 判定词非法；完全无判定 = 缺失
            illegal = "判定" in block_text
            findings.append(Finding(
                level="ERROR", code="PLAN-Q-VERDICT", doc_rel=doc.rel_path,
                line=start_line.get(q, 1),
                message=(f"Q{q} 判定词非法（须匹配「判定：适用/不适用」）" if illegal
                         else f"Q{q} 缺判定（判定块内无「判定：适用/不适用」）")))
        if not evidence_re.search(block_text):
            findings.append(Finding(
                level="ERROR", code="PLAN-Q-EVIDENCE", doc_rel=doc.rel_path,
                line=start_line.get(q, 1),
                message=f"Q{q} 依据缺 file:line（须匹配「依据：<路径>:<行号>」）"))

    # ③ 禁 forbidden_literal —— 仅作用于 marker 节内（对账表/拷问摘要）；
    # 节外元讨论（如 C 条款描述「对账表无待定」本身）不构成违规。
    forbidden = c["forbidden"]
    section_lines: set[int] = set()
    for marker in c["markers"]:
        try:
            start = next(i for i, ln in enumerate(lines, 1)
                         if _marker_match(lines[i - 1], marker))
        except StopIteration:
            continue
        for i in range(start, len(lines) + 1):
            if i > start and lines[i - 1].startswith("## "):
                break
            section_lines.add(i)
    for i, ln in enumerate(lines, 1):
        if i in section_lines and forbidden in ln:
            findings.append(Finding(
                level="ERROR", code="PLAN-FORBIDDEN", doc_rel=doc.rel_path, line=i,
                message=f"marker 节内禁用字面量「{forbidden}」",
                fix_hint="完成该项并给出判定与依据后再提交"))
            break

    # ④ frontmatter 声明了 review 键则值须在枚举内（存在性不强制，未声明由另一路口径管）
    key, allowed = c["review_key"], c["review_values"]
    if doc.frontmatter and key in doc.frontmatter:
        val = doc.frontmatter[key]
        if not isinstance(val, str) or val not in allowed:
            findings.append(Finding(
                level="ERROR", code="PLAN-REVIEW-ENUM", doc_rel=doc.rel_path,
                line=doc.fm_start or 1,
                message=f"frontmatter {key}={val!r} 不在允许值 {allowed}"))
    return findings


# I-154①：plan_doc_structure 候选面显式纳入（不改成扫全部 docs——历史
# 误伤两度实证）。三档身份信号：
#   ① 既有：frontmatter review 键 / `<!-- plan-doc: vN -->` 版本锚；
#   ② 新增：frontmatter type ∈ {proposal, plan, spec}（位置不限，归档/草稿区除外）
#      ——覆盖 docs/ 顶层与 docs/drafts 之外的施工型规划文档；
#   ③ 新增：docs/ 顶层（非递归）且自带 `## 验收标准`/`## DoD` 节——战略/总纲类
#      文档一旦 declared DoD，即视为规划文档纳入闸（DOC-100/101 类）。
#      P2-4：该档只对规划类类型开放，`type` ∈ _PLAN_STRUCT_NON_PLAN_TYPES
#      （report/reference/governance/...）排除——否则顶层报告/规格文档只要写了
#      验收节就被套 14 项施工拷问（误红）。
# 归档（archive/90_归档）与草稿（drafts）是退役/未成稿区，按 DOC-041 §4#2
# 「在途不追溯」不追溯；具名豁免走正文标记 `> PLAN-STRUCT 豁免：<理由>`。
_PLAN_STRUCT_SCOPE_TYPES = ("proposal", "plan", "spec")
# P2-4（2026-10-22 二轮）：`docs/*.md` + 自带验收节这一档只对**规划类**开放。
# 旧实现 type 不限 ⇒ 顶层 `type: report` 的报告/规格文档只要写了 `## DoD`
# 就被套上 14 项施工拷问（误红）。非规划类型在此显式排除；无 type 仍按旧
# 口径纳入（历史文档常缺 type）；显式规划标记（review 键 / plan-doc 版本锚）
# 是独立身份信号，不受本表影响。
_PLAN_STRUCT_NON_PLAN_TYPES = frozenset({
    "report", "reference", "governance", "index", "readme", "changelog",
    "memo", "log", "faq", "howto", "tutorial", "release-note", "notice",
})
_PLAN_STRUCT_SCOPE_EXCLUDE_DIRS = ("archive", "90_归档", "drafts")
_PLAN_STRUCT_TOP_MARKERS = ("验收标准", "DoD")
_PLAN_STRUCT_EXEMPT_MARKER = "PLAN-STRUCT 豁免"
_PLAN_STRUCT_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
# 版本锚必须形如 `<!-- plan-doc: v1 -->`（含数字版本）——旧判据用裸子串
# `"plan-doc:" in raw`，README 里描述锚形态的散文也会把自身变成候选
# （I-154 实测：doc-governance/README 被误纳 → 14 ERROR）。
_PLAN_DOC_ANCHOR_RE = re.compile(r"<!--\s*plan-doc:\s*v\d+")
# v2 分代（2026-11-16）：R53 契约/流程新节仅约束 v2 锚文档
_PLAN_DOC_ANCHOR_V2_RE = re.compile(r"<!--\s*plan-doc:\s*v2\b")
_PLAN_STRUCT_EXEMPT_RE = re.compile(
    r"^\s*>\s*PLAN-STRUCT 豁免\s*[:：]\s*(\S.*)$")
# P2-3（2026-10-22 二轮）：豁免不得是自由文本「免」——理由须成句（≥8 字）且
# 不得是占位词；生效清单在 audit/verbose 下以 INFO `PLAN-STRUCT-EXEMPT` 列出
# （可审计，不再「静默吸收」）。结构性审批面仍缺（见 evidence 残余）。
_PLAN_STRUCT_EXEMPT_MIN_REASON = 8
_PLAN_STRUCT_EXEMPT_PLACEHOLDERS = frozenset({
    "x", "xx", "xxx", "todo", "tbd", "n/a", "na", "-", "--", "无", "略",
    "待补", "待定", "稍后", "同上", "不需要",
})
# I-156⑤：豁免理由须带**可追溯引用**（issue / 决策记录），否则只是自由文本
# 「免」——校验为 WARNING（不阻断豁免本身，也不破坏存量具名理由）。
_PLAN_STRUCT_EXEMPT_REF_RE = re.compile(
    r"\b(?:I|TK|DOC|ADR|DEC|ISSUE)-\d+\b|\bR\d{1,3}\b|"
    r"\bissue\s*#?\d+\b|\bdecision\s*#?\d+\b|"
    r"(?:docs/)?decisions?/[^\s)）]+|决策记录|裁定记录",
    re.IGNORECASE)
# I-156⑤（2026-10-22 二轮 P2-3）：引用校验不止语法——`I-NNN` 还须在本仓台账
# `docs/ISSUES.md` 里登记（`I-999999` 这类明显非法编号要暴露）。TK/DOC/R/ADR
# 分散在收件箱/规则/决策多套台账，仍只做语法校验（不跨台账存在性，避免误报）。
# 台账缺失或不可读 → 不校验（项目侧可能没有该文件，不能一律判非法）。
_ISSUE_LEDGER_REL = "docs/ISSUES.md"
# 值 = (文件 mtime_ns 或 None（不存在）; 编号集合或 None（不可读/不存在））。
# 三轮 P2-D：键含 mtime ⇒ 台账改写后进程内下一轮自动失效（旧实现按 project_root
# 永久缓存，长驻 audit/多轮 fetcher 会读到陈旧台账）。台账不存在时 mtime=None，
# 下次调用照样 stat 一次（不缓存「不存在」这一状态），创建后立即可见。
_ISSUE_LEDGER_CACHE: dict[str, tuple[Optional[int],
                                    Optional[frozenset[str]]]] = {}


def _known_issue_ids(project_root: Path) -> Optional[frozenset[str]]:
    """`docs/ISSUES.md` 内登记的问题编号（`I-NNN`）；台账不可用 → None。

    进程级缓存按文件 mtime 失效（P2-D）；同进程内台账被改写后下次调用即重读。
    """
    key = str(project_root)
    path = Path(project_root) / _ISSUE_LEDGER_REL
    try:
        mtime: Optional[int] = path.stat().st_mtime_ns
    except OSError:
        mtime = None
    cached = _ISSUE_LEDGER_CACHE.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    ids: Optional[frozenset[str]] = None
    if mtime is not None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = None
        if text is not None:
            ids = frozenset(re.findall(r"\bI-\d{1,6}\b", text))
    _ISSUE_LEDGER_CACHE[key] = (mtime, ids)
    return ids


def _is_docs_top_level(rel: str) -> bool:
    """`docs/*.md`（**非递归**；fnmatch 的 `*` 会跨 `/`，不能直接用）。"""
    return rel.startswith("docs/") and rel.count("/") == 1 and rel.endswith(".md")


def _plan_struct_scope_candidate(doc, rel: str) -> bool:
    """I-154① 身份信号扩展：type 显式纳入 / docs 顶层 + 自带验收节。"""
    if any(p in _PLAN_STRUCT_SCOPE_EXCLUDE_DIRS for p in rel.split("/")[:-1]):
        return False
    doc_type = str((doc.frontmatter or {}).get("type", "")).strip().lower()
    if doc_type in _PLAN_STRUCT_SCOPE_TYPES:
        return True
    if doc_type in _PLAN_STRUCT_NON_PLAN_TYPES:
        return False  # P2-4：非规划类型不因「自带验收节」被当规划文档
    if not _is_docs_top_level(rel):
        return False
    lines = doc.raw.split("\n")
    fenced = _fenced_lines(lines)
    for i, line in enumerate(lines):
        if i in fenced:
            continue
        hm = _PLAN_STRUCT_HEADING_RE.match(line.strip())
        if hm and any(hm.group(2).strip().startswith(s)
                      for s in _PLAN_STRUCT_TOP_MARKERS):
            return True
    return False


def _plan_struct_exempt_marker(doc) -> tuple[int, str]:
    """正文具名豁免标记位置：返回 `(1-based 行号, 理由)`；无有效标记 → `(1, "")`。

    理由须成句（去掉首尾空白后 ≥ `_PLAN_STRUCT_EXEMPT_MIN_REASON` 字）且不是
    占位词——否则视为无理由，仍走 14 项结构判据。I-156⑤：理由还应带
    issue/决策引用；缺引用不取消豁免，但由调用方报 WARNING（审批面可追溯）。
    三轮 P2-C：行号返回**实际标记行**（旧实现恒 line=1，BADREF/UNREF 的
    WARNING 指不到豁免标记，评审者要自己全篇找）。
    """
    lines = doc.raw.split("\n")
    fenced = _fenced_lines(lines)
    for i, line in enumerate(lines):
        if i < (doc.fm_end or 0) or i in fenced:
            continue
        m = _PLAN_STRUCT_EXEMPT_RE.match(line)
        if not m:
            continue
        reason = m.group(1).strip().rstrip("。.")
        if len(reason) < _PLAN_STRUCT_EXEMPT_MIN_REASON:
            continue
        if reason.lower() in _PLAN_STRUCT_EXEMPT_PLACEHOLDERS:
            continue
        return i + 1, reason
    return 1, ""


def _plan_struct_exempt_reason(doc) -> str:
    """兼容包装：只取理由（行号由 `_plan_struct_exempt_marker` 提供）。"""
    return _plan_struct_exempt_marker(doc)[1]


def check_plan_doc_structure(index: DocIndex, config: dict,
                             project_dir: Optional[Path] = None) -> list[Finding]:
    """计划文档结构闸（W2 plan_doc_structure；W4 增批次成员子集拷问）。

    常量读自 wiring-constants.json 的 plan_doc 节（定位顺序见
    load_plan_doc_constants），不硬编码。对每个受检 md（扫描命中）校验：
      1. marker_sections 各节均存在；
      2. 必答 Q 存在、判定词合法（适用/不适用）、依据含 file:line
         ——非成员 = q_range 全集；批次成员（W4 契约 §2）= task_types 子集
         （缺 task_type 用 default），子集无法解析 fail-closed 报红；
      3. 全文无 forbidden_literal；
      4. frontmatter 若声明 review 键则值在枚举内；
      5. wiring 常量缺失/解析异常/契约非法一律 fail-closed 报 ERROR。
    违规全部为 ERROR Finding。
    """
    plan, err = load_plan_doc_constants(project_dir)
    if plan is None:
        return [Finding(
            level="ERROR", code="PLAN-CONSTANTS", doc_rel="", line=0, message=err,
            fix_hint="补齐 <project_dir>/.governance/wiring-constants.json 的 plan_doc 节"
                     "（真源 templates/review-gate/wiring-constants.json）")]
    constants, err = _compile_plan_doc_constants(plan)
    if constants is None:
        return [Finding(
            level="ERROR", code="PLAN-CONSTANTS", doc_rel="", line=0, message=err,
            fix_hint="修复 wiring-constants.json 的 plan_doc 节")]
    # suite 常量（W4 子集）：缺失不单独报红（不影响非成员/无 suite 依赖的路径）；
    # 仅当受检文档是批次成员、必答子集无法解析时 fail-closed（下方逐文档判定）。
    suite, suite_err = _load_suite(project_dir)
    findings: list[Finding] = []
    # P2-3：豁免清单可审计——audit/verbose 以 INFO 列出（不静默吸收）
    verbose = bool(config.get("_verbose") or config.get("verbose"))
    exempt_rows: list[tuple[str, str, str]] = []
    known_issue_ids = _known_issue_ids(Path(project_dir)) if project_dir else None
    constants["markers"]
    review_key = constants["review_key"]
    inherit_heading = suite["sections"]["inherit"] if suite else None
    for doc in index.docs:
        # 证据目录不是规划正文：评审/修复证据会引用版本锚与验收标准字样
        # （I-146 已把 governance/inbox/evidence/** 排除出 ID/写盘/链接扫描，
        # 本闸同口径），否则证据文件被 PLAN-MARKER/Q 误判（2026-10-22 集实证）。
        if doc.rel_path.replace("\\", "/").startswith("governance/inbox/evidence/"):
            continue
        # DOC-056：plan_kind 声明**独立触发**七面闸（不依赖 review 键 / plan-doc 锚 /
        # type——否则无档位声明的 execution-plan 可静默逃闸，三审 P1-1）
        fm = doc.frontmatter or {}
        kind = _plan_kind_value(fm, constants.get("execution_plan"))
        if kind is not None:
            ep = constants.get("execution_plan")
            if ep is None:
                # 仅默认声明值 fail-closed；自定义 kind 无常量时不误伤（四审 P2 E1）
                if kind == "execution-plan":
                    findings.append(Finding(
                        level="ERROR", code="PLAN-CONSTANTS", doc_rel=doc.rel_path, line=1,
                        message="文档声明 plan_kind: execution-plan 但 plan_doc.execution_plan 常量缺失（fail-closed）",  # noqa: E501 —— 长表达式/字符串不可安全折行
                        fix_hint="在 wiring-constants.json plan_doc.execution_plan 补齐七面/三类/影响配置"))  # noqa: E501 —— 长表达式/字符串不可安全折行
            elif kind == ep["plan_kind_value"]:
                findings.extend(_check_execution_plan_facets(doc, ep))
        # 候选判定 = 显式身份信号：frontmatter review 档位键，或版本锚
        # <!-- plan-doc: v1 -->。仅含 marker 节但无声明 = 规则生效前的历史
        # 规划文档，按 DOC-041 §4#2「在途不追溯」跳过（W2 集成实测：全仓
        # 扫描 644 误伤 + 历史文档 2026-09-26 老 Q 格式误伤，两度修正后口径）。
        rel = doc.rel_path.replace("\\", "/")
        base_name = rel.rsplit("/", 1)[-1]
        # 规则生效前的存量具名豁免（wiring-constants plan_doc.legacy_exempt）：
        # 对全部 plan_doc_structure 判据生效——否则 I-154① 的 type 纳入会把
        # 这批历史规划文档从「仅免 PLAN-UNDECLARED」变成 14 条 ERROR/篇。
        # 豁免有名有姓（逐文件），新增不授。
        is_candidate = (
            (doc.frontmatter is not None and review_key in doc.frontmatter)
            or _PLAN_DOC_ANCHOR_RE.search(doc.raw) is not None
            or _plan_struct_scope_candidate(doc, rel)  # I-154①
        )
        if base_name in constants.get("legacy_exempt", []):
            # P2-3：只登记「本会被这条闸判到」的豁免，避免把归档/渲染副本噪声
            # 也列成豁免生效。docs/plans 下的 legacy 文档另涉 PLAN-UNDECLARED。
            if is_candidate or rel.startswith("docs/plans/"):
                exempt_rows.append(("legacy_exempt", rel, base_name))
            continue
        # I-154①：具名正文豁免（每篇单独给理由；禁批量授）——豁免仍「可见」
        # （会进入候选判定），只是不参与结构判据。
        exempt_line, exempt_reason = (
            _plan_struct_exempt_marker(doc) if is_candidate else (1, ""))
        if exempt_reason:
            exempt_rows.append(("marker", rel, exempt_reason))
            # I-156⑤：审批面校验——理由须引用 issue/决策记录（可追溯）。
            # 校验不取消豁免（WARNING，不阻断），只把「自由文本免」暴露出来。
            if not _PLAN_STRUCT_EXEMPT_REF_RE.search(exempt_reason):
                findings.append(Finding(
                    level="WARNING", code="PLAN-STRUCT-EXEMPT-UNREF",
                    doc_rel=doc.rel_path, line=exempt_line,
                    message=(f"PLAN-STRUCT 豁免理由缺 issue/决策引用"
                             f"（审批面不可追溯）：{exempt_reason}"),
                    fix_hint=("在理由中引用 issue/决策记录（如 I-156、DOC-041、"
                              "ADR-0001），或在 wiring-constants legacy_exempt "
                              "具名登记来源")))
            elif known_issue_ids is not None:
                # I-156⑤ 二轮：`I-NNN` 还须在台账里存在（明显非法编号暴露，
                # WARNING 不取消豁免）；台账缺失时 known_issue_ids=None 不校验。
                stale = sorted({m for m in re.findall(r"\bI-\d{1,6}\b",
                                                     exempt_reason)
                                if m not in known_issue_ids})
                if stale:
                    findings.append(Finding(
                        level="WARNING", code="PLAN-STRUCT-EXEMPT-BADREF",
                        doc_rel=doc.rel_path, line=exempt_line,
                        message=(f"PLAN-STRUCT 豁免引用的台账编号不存在"
                                 f"（{', '.join(stale)}）：{exempt_reason}；"
                                 f"台账 = {_ISSUE_LEDGER_REL}"),
                        fix_hint=("把引用改成台账内已登记的编号，或先登记该问题；"
                                  "确属外部台账时改用 DOC-/ADR- 等规则/决策引用")))
            continue
        # PLAN-UNDECLARED：docs/plans 下的新规划文档必须显式声明（review
        # 键或 plan-doc 锚）——否则「省略声明」即可逃出闸（2026-10-09 体检
        # #1）。规则生效前的存量文档在 wiring-constants plan_doc.legacy_exempt
        # 具名豁免（豁免有名有姓，新增不授）。
        if rel.startswith("docs/plans/") and rel.endswith(".md"):
            fm_type = (doc.frontmatter or {}).get("type")
            # 仅约束施工依据型（type: proposal）；无 frontmatter 无法分类也纳入；
            # report/analysis 等记录类不属规划队列（体检#1：按类型豁免而非按目录一刀切）
            in_plan_queue = (fm_type == "proposal") or (not fm_type)
            declared = (
                (doc.frontmatter is not None and review_key in doc.frontmatter)
                or _PLAN_DOC_ANCHOR_RE.search(doc.raw) is not None
            )
            base = base_name
            if in_plan_queue and not declared and base not in constants.get("legacy_exempt", []):
                findings.append(Finding(
                    level="ERROR", code="PLAN-UNDECLARED", doc_rel=doc.rel_path,
                    line=1,
                    message="docs/plans 规划文档未声明档位（缺 frontmatter review 键或 plan-doc 版本锚）",  # noqa: E501 —— 长表达式/字符串不可安全折行
                    fix_hint="按 DOC-GOV-001 §十 自判档位并写 review: none|light|full；"
                             "规则前存量文档列入 plan_doc.legacy_exempt"))
                continue  # 未声明即退出后续格子检查（先声明，再谈结构）
        if not is_candidate:
            continue
        # W4 批次成员 → 必答 Q 集 = task_types 子集（无法解析 fail-closed）
        if not _is_suite_member(doc, inherit_heading):
            findings.extend(_check_one_plan_doc(doc, constants))
            continue
        if suite is None:
            findings.append(Finding(
                level="ERROR", code="PLAN-HIER-CONSTANTS", doc_rel=doc.rel_path, line=1,
                message=(f"批次成员必答 Q 子集无法解析（suite 常量 fail-closed）：{suite_err}"),
                fix_hint="补齐 plan-suite.constants.json"
                         "（真源 templates/review-gate/plan-suite.constants.json）"))
            continue
        tt = (doc.frontmatter or {}).get("task_type")
        if tt is None:
            tt = "default"  # 契约 §4：缺 task_type 用 default 子集
        if not isinstance(tt, str) or tt not in suite["task_types"]:
            findings.append(Finding(
                level="ERROR", code="PLAN-HIER-TTYPE", doc_rel=doc.rel_path,
                line=doc.fm_start or 1,
                message=(f"批次成员 task_type={tt!r} 非法，必答子集无法解析"
                         f"（fail-closed，键集 {sorted(suite['task_types'])}）")))
            continue
        findings.extend(_check_one_plan_doc(
            doc, constants, required_qs=set(suite["task_types"][tt])))
    if verbose:
        for kind, rel, detail in exempt_rows:
            findings.append(Finding(
                level="INFO", code="PLAN-STRUCT-EXEMPT",
                doc_rel=rel, line=1,
                message=(f"PLAN-STRUCT 豁免生效（{kind}）：{detail}"),
                fix_hint="豁免须逐篇具名给理由；批量/占位理由不生效（P2-3）"))
    return findings


# ═══════════════════════════════════════════════════════════
# 评审记录首尾裸判定（W5-G2，review_verdict_head_tail / category REVIEW）
# ═══════════════════════════════════════════════════════════

# 裸判定 token：PASS/FAIL 独立成词（两侧不接 ASCII 字母），行内可带「判定：」前缀
_RVHT_TOKEN_RE = re.compile(r"(?<![A-Za-z])(PASS|FAIL)(?![A-Za-z])")


def _rvht_in_scope(rel_path: str) -> bool:
    """scope 选择器（规格真源：templates/review-gate/review-verdict-spec.md）。

    - 相对路径限 `docs/`（规格对象 = 中央库 docs/ 下评审/复核记录类文档）；
    - 文件名白名单：含「独立复核记录」/ 以 `review-` 开头 / 含 `divergent-review`
      ——负例 `docs/archive/2026-10-09-生成与审查重构-独立复核记录.md` 是**后缀**形态，
      故「独立复核记录」按包含判定（glob 前缀式会漏掉该负例）；`review-` 必须是
      开头（否则 `proposal-review-discipline-rules.md` 会被误纳）；
    - 显式排除：文件名含「审核」的规划文档（scope 反例照抄——
      `docs/archive/2026-09-26-审核门禁断言佐证预检与复扫覆盖矩阵.md` 不得纳入）。
    """
    rel = rel_path.replace("\\", "/")
    if not rel.startswith("docs/"):
        return False
    base = rel.rsplit("/", 1)[-1]
    if "审核" in base:
        return False
    if "独立复核记录" in base:
        return True
    if base.startswith("review-"):
        return True
    if "divergent-review" in base:
        return True
    return False


def check_review_verdict_head_tail(index: DocIndex, config: dict) -> list[Finding]:
    """评审记录首尾裸判定（W5-G2 review_verdict_head_tail / category REVIEW）。

    规格真源 templates/review-gate/review-verdict-spec.md：
      ① 正文首个非空行含裸判定 token（PASS/FAIL 独立成词，可带「判定：」前缀）；
      ② 正文末个非空行含裸判定 token；
      ③ 首尾判定一致（同为 PASS 或同为 FAIL）。
    判红三条件（均 ERROR）：缺首 RVHT-HEAD-MISSING / 缺尾 RVHT-TAIL-MISSING /
    首尾不一致 RVHT-MISMATCH。scope = _rvht_in_scope（docs/ + 白名单 + 审核排除）。
    行号直扫 raw（fm_end 之后逐行）：doc.body 经 lstrip 摘掉了 frontmatter 后的
    空行，按 body 下标 + offset 回算会偏移——故不复用 lib 的 body 偏移惯例。
    """
    findings: list[Finding] = []
    for doc in index.docs:
        if not _rvht_in_scope(doc.rel_path):
            continue
        start = doc.fm_end if doc.fm_end else 0  # 1-based：正文自 start+1 起
        raw_lines = doc.raw.split("\n")
        non_empty = [(i, ln) for i, ln in enumerate(raw_lines, start=1)
                     if i > start and ln.strip()]
        if not non_empty:
            # 边界：空/纯空白正文 = 首尾两条判红条件同时成立
            findings.append(Finding(
                level="ERROR", code="RVHT-HEAD-MISSING", doc_rel=doc.rel_path,
                line=start + 1, message="正文为空，首行缺裸判定（PASS/FAIL）",
                fix_hint="正文首行写「判定：PASS」或「判定：FAIL」"))
            findings.append(Finding(
                level="ERROR", code="RVHT-TAIL-MISSING", doc_rel=doc.rel_path,
                line=start + 1, message="正文为空，末行缺裸判定（PASS/FAIL）",
                fix_hint="正文末行输出裸判定（PASS/FAIL）"))
            continue
        head_no, head_text = non_empty[0]
        tail_no, tail_text = non_empty[-1]
        head_m = _RVHT_TOKEN_RE.search(head_text)
        tail_m = _RVHT_TOKEN_RE.search(tail_text)
        if head_m is None:
            findings.append(Finding(
                level="ERROR", code="RVHT-HEAD-MISSING", doc_rel=doc.rel_path,
                line=head_no,
                message=("正文首行缺裸判定 token（PASS/FAIL 独立成词，可带「判定：」前缀）："
                         + head_text.strip()[:60]),
                fix_hint="首行改为「判定：PASS」/「判定：FAIL」"))
        if tail_m is None:
            findings.append(Finding(
                level="ERROR", code="RVHT-TAIL-MISSING", doc_rel=doc.rel_path,
                line=tail_no,
                message="正文末行缺裸判定 token（PASS/FAIL 独立成词）："
                        + tail_text.strip()[:60],
                fix_hint="末行输出裸判定（如「PASS」）"))
        if head_m is not None and tail_m is not None \
                and head_m.group(1) != tail_m.group(1):
            findings.append(Finding(
                level="ERROR", code="RVHT-MISMATCH", doc_rel=doc.rel_path,
                line=head_no,
                message=(f"首尾判定不一致：首行 {head_m.group(1)}（第 {head_no} 行）"
                         f" vs 尾行 {tail_m.group(1)}（第 {tail_no} 行）"),
                fix_hint="首尾统一为同一裸判定"))
    return findings


# ═══════════════════════════════════════════════════════════
# 收件箱完整性闸（TK-0072/TK-0073，inbox_integrity / category INBOX）
# ═══════════════════════════════════════════════════════════
#
# 两条机械判据（读面，不改状态机、不写盘）：
#   D1/D2 重复 ID 与归档复活检测——活跃 `governance/inbox/tasks.jsonl`（含 archive
#         终态面）全体的编号唯一性是 TK-0024「项目隔离序列」的结构性承诺；全仓
#         此前无 inbox 重复 ID 判据（validate_no_duplicate_ids 只管 docs frontmatter），
#         撞号静默存活时活跃与 archive 可各存一条同 ID 且零报红。
#         同判据覆盖「复活」失效面：活跃行命中归档 ID 集合 = 归档终态被重新引入
#         活跃段（stale worktree 携带归档前大账本合并的实测形态）。
#   RG1/RG2 认领态回退检测——HEAD 认领（in-progress + owner）→ 工作树 pending
#         无 owner 即报红。TK-0073 实测：pack 轨合并时 `git stash` 把流水线运行态
#         移出工作树，窗口期账本对外说谎（已认领显示为可认领）。
#
# 处置口径（本检查只报红，不自动改数据）：回退是**运行态丢失事故**——正确出口是
# 恢复认领态（`git log -S` 找回被 stash 的版本或重跑 claim），不是删掉这条发现。
# 归档终态条目不会被误报（它们不在活跃文件内，见 _active_rows 读取口径）。
#
# 轮次修复 P1-1/P1-2：显式释放事件（released_*/escalated_*）豁免；认领回退腿的
# 旧/新态必须同源（同取调用检出），避免同仓两分支跨检出比对造假红。

_INBOX_REL = "governance/inbox/tasks.jsonl"


def _git_text(project_dir: Path, *args: str) -> str | None:
    """跑 git 取 stdout；非 0/异常/超时 → None（调用方 fail-closed 处置）。"""
    try:
        r = subprocess.run(["git", "-C", str(project_dir), *args],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _git_rows_at(project_dir: Path, spec: str) -> dict[str, dict] | None:
    """`git show <spec>` 的行映射（id 归一）；取不到 → None（fail-closed）。"""
    text = _git_text(project_dir, "show", spec)
    if text is None:
        return None
    return _parse_jsonl_text(text)


def _git_head_rows(project_dir: Path) -> dict[str, dict] | None:
    """旧态（HEAD 全量内容）的活跃收件箱行；不可判定 → None。

    **只取 HEAD 全量内容**（`git show HEAD:governance/inbox/tasks.jsonl`），不比
    diff——diff 行文本解析对 hunk 截断/`---` 头敏感，实测出过「removal 行被
    header 干扰」的假绿。新态由调用方按形态取（缺省 = 调用检出工作树内容，
    `--staged` = 调用检出 index 内容），两者都是「条目按 id 归一后的全量映射」，
    比较语义与 diff 无关。
    """
    return _git_rows_at(project_dir, f"HEAD:{_INBOX_REL}")


def _worktree_inbox_rows(project_dir: Path) -> dict[str, dict]:
    """调用检出**工作树**的活跃收件箱行（宽容解析；文件缺失/不可读 → {}）。"""
    try:
        text = (Path(project_dir) / _INBOX_REL).read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return _parse_jsonl_text(text)


def _staged_inbox_rows(project_dir: Path,
                       head_rows: dict[str, dict]) -> tuple[dict[str, dict] | None, bool]:
    """`--staged` 的新态 = **index 内容**（`git show :<rel>`）。

    轮次修复 P2-2：此前 `--staged` 声称「HEAD ↔ index」却读工作树文件——名不
    符实（工作树可能与 index 背离）。现按名实取 index：

    - `git diff --cached --quiet` 为 0（无暂存差异）→ 新态 = HEAD（直接复用
      `head_rows`），不可能有回退；
    - 有暂存差异 → 解析 `git show :<rel>`；取不到 index 内容 → `(None, True)`
      fail-closed（不静默放行）。

    返回 (新态行映射, 是否不可判定)。
    """
    r = subprocess.run(["git", "-C", str(project_dir), "diff", "--cached",
                        "--quiet", "--", _INBOX_REL],
                       capture_output=True, text=True)
    if r.returncode == 0:
        return head_rows, False
    rows = _git_rows_at(project_dir, f":{_INBOX_REL}")
    if rows is None:
        return None, True
    return rows, False


def _repo_root_of(project_dir: Path) -> Path:
    """从 project_dir 向上找含 `governance/inbox/` 的仓根（找不到回落 project_dir）。

    中央库 worktree 里 `governance/inbox/tasks.jsonl` 是受版本控制的文件，仓根即
    项目根；部署到项目用时该目录不存在 ⇒ 调用方以 `tasks.jsonl` 存在性短路。
    """
    d = Path(project_dir).resolve()
    for cand in (d, *d.parents):
        if (cand / "governance" / "inbox" / "tasks.jsonl").is_file():
            return cand
    return d


def _main_checkout_of(anchor: Path) -> Path | None:
    """兼容包装：单一实现 = engines/lib/repo_locate.py（P1-1）。"""
    try:
        _root = str(Path(__file__).resolve().parents[3])
        import sys as _sys
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        from engines.lib.repo_locate import main_checkout_if_linked
        return main_checkout_if_linked(anchor)
    except ImportError:
        pass
    a = Path(anchor).resolve()
    gd = _git_text(a, "rev-parse", "--git-dir")
    gcd = _git_text(a, "rev-parse", "--git-common-dir")
    if gd is None or gcd is None:
        return None
    try:
        if (a / gd.strip()).resolve() == (a / gcd.strip()).resolve():
            return None
    except OSError:
        return None
    out = _git_text(a, "worktree", "list", "--porcelain")
    if out is None:
        return None
    for line in out.splitlines():
        if line.startswith("worktree "):
            return Path(line.split(" ", 1)[1]).resolve()
    return None



def _load_inbox_utils():
    """按需 import 中央库 `scripts.utils` 的收件箱读取腿（I-076 单源）。

    引擎可能被部署到项目（`.governance/engines/` 镜像）——此时仓内无
    `scripts/utils.py`，返回 None 由调用方降级为「本仓无收件箱面」。
    """
    here = Path(__file__).resolve()
    for cand in (here.parent, *here.parents):
        utils_py = cand / "scripts" / "utils.py"
        if utils_py.is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            try:
                from scripts.utils import archive_jsonl_paths, read_jsonl_tolerant
            except Exception:
                return None
            return archive_jsonl_paths, read_jsonl_tolerant
    return None


def _active_rows(inbox_path: Path, read_tol):
    """活跃 `tasks.jsonl` 行（宽容读取；不可读/坏行 → (rows, 错误描述)）。

    走 `read_jsonl_tolerant` 与归档面**同源同口径**（I-076）：非 UTF-8/二进制
    文件、坏 JSON 行一律跳过，不让闸自身裸崩。

    判据边界（轮次修复 P2-3）：

    - **合法空文件**（`size == 0` 或纯空白）= no-op 绿——归档后新建/首次建仓的
      `tasks.jsonl` 就是 0 字节，把它判 `INBOX-UNREADABLE` 是假红；
    - 只有「**非空但零可解析行**」才 fail-closed（二进制/全损坏/满屏坏 JSON）。

    返回 (rows, err)：err 非空即不可判定。
    """
    try:
        raw = inbox_path.read_bytes()
    except Exception as e:
        return [], f"读取失败：{type(e).__name__}: {e}"
    if not raw.strip():
        return [], ""  # 空/纯空白 = 合法 no-op（P2-3）
    try:
        rows = read_tol([inbox_path])
    except Exception as e:
        return [], f"读取失败：{type(e).__name__}: {e}"
    if not rows:
        # I-078① 配套：共享读取器现在会**跳过** null/空 id 行——「rows==0」
        # 不再等价「文件全坏」（满文件空白 id 行是 b1/b2 认定的合法形态）。
        # fail-closed 真目标收窄为「**没有任何一行**能解析成 JSON」（二进制/
        # 全损坏/满屏坏 JSON）；与读取器的逐行 json.loads 同判据、单方向
        # 只用于本闸的完整性裁定。
        try:
            text = inbox_path.read_text(encoding="utf-8")
        except Exception:
            return [], "文件非空但零可解析行（二进制/全损坏）"
        if not any(_json_line_parsable(ln) for ln in text.splitlines()
                   if ln.strip()):
            return [], "文件非空但零可解析行（二进制/全损坏）"
    return rows, ""


def _json_line_parsable(line: str) -> bool:
    """单行可解析性探针（_active_rows 专用，见其 I-078① 配套注释）。"""
    try:
        json.loads(line.strip())
        return True
    except (json.JSONDecodeError, ValueError):
        return False


def _duplicate_id_findings(rows: list[dict], rel: str) -> list[Finding]:
    """同文件内重复 ID（D1）：`id` 空白跳过，非字符串先归一（I-076 口径）。"""
    findings: list[Finding] = []
    seen: dict[str, int] = {}
    for n, row in enumerate(rows, 1):
        rid = str(row.get("id") or "").strip()
        if not rid:
            continue
        if rid in seen:
            findings.append(Finding(
                level="ERROR", code="INBOX-DUP-ID", doc_rel=rel, line=n,
                message=(f"收件箱重复 ID：{rid}（首次出现于第 {seen[rid]} 行，"
                         f"本条第 {n} 行）——编号唯一性是 TK-0024 的结构性承诺"),
                fix_hint="重编其中一条并同步全文引用（编号只增不改）"))
        else:
            seen[rid] = n
    return findings


def _archived_id_findings(active: list[dict], archived: list[dict],
                          rel: str) -> list[Finding]:
    """归档复活（D2）：活跃行命中归档 ID 集合 = 归档终态被重新引入活跃段。"""
    findings: list[Finding] = []
    arch_ids: dict[str, int] = {}
    for row in archived:
        rid = str(row.get("id") or "").strip()
        if rid and rid not in arch_ids:
            arch_ids[rid] = 1
    for n, row in enumerate(active, 1):
        rid = str(row.get("id") or "").strip()
        if rid and rid in arch_ids:
            findings.append(Finding(
                level="ERROR", code="INBOX-ARCHIVE-REVIVAL", doc_rel=rel, line=n,
                message=(f"归档条目复活：{rid} 同时存在于活跃文件（第 {n} 行）"
                         f"与归档面——归档是终态，不得回到活跃段"),
                fix_hint=("若是 stale worktree 携带的归档前大账本被合并："
                          "按 PIPELINE「归档不可复活」口径移除活跃侧行；"
                          "重做 = 新编号新建")))
    return findings


def _parse_jsonl_text(text: str) -> dict[str, dict]:
    """jsonl 文本 → {id: row}（坏行/空 id 跳过；id 归一 str）。"""
    out: dict[str, dict] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        for it in (row if isinstance(row, list) else [row]):
            if not isinstance(it, dict):
                continue
            rid = str(it.get("id") or "").strip()
            if rid:
                out.setdefault(rid, it)
    return out


_STATUS_AFTER_CLAIM = ("pending", "", "claimed")

# 显式终止/消解事件标记（轮次修复 P1-1 引入；二轮 P1 时序化）：这些字段在场 =
# 认领被**显式**消解，不是运行态丢失。写点见 `scripts/submit_task.py`：
#   - `released_date`/`released_reason`：`reclaim-stale` 合法释放回 pending
#     （`_process_one_claim` :904-911 写点；`claim()` :494-499 成对清除 ⇒
#     pending 行上出现即「释放后未再认领」）；
#   - `escalated_date`/`escalated_reason`：escalated 人工接管（不属可认领态），
#     以及人工清场后改回 pending 的留痕（PIPELINE 孤儿回收节）。
# 判据（二轮 P1 时序化后，I-081①订正；I-095 上界收窄后）：新态行携带
# **时序成立**的消解事件才豁免——事件时间不得早于旧态 `claimed_date`、
# 亦不得晚于当前时刻（判据见 `_has_resolution_event`）；旧态（HEAD）
# 带痕迹而新态丢失才叫回退。
# （原 `_RESOLUTION_MARKERS` 常量已删：时序化后判据改走事件日期字段
# `_RESOLUTION_EVENT_DATES`，字段名罗列再无第二消费方。）

# 事件日期字段（**时序判据**的唯一来源）：说明字段单独在场 = 无时间 = 不可判。
_RESOLUTION_EVENT_DATES = ("released_date", "escalated_date")


def _parse_event_ts(value: object):
    """事件/认领时间字符串 → naive `datetime`；空/不可解析 → None（fail-closed）。"""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        ts = datetime.fromisoformat(text)
    except ValueError:
        return None
    if ts.tzinfo is not None:
        ts = ts.astimezone().replace(tzinfo=None)
    return ts


def _resolution_event_latest(row: dict):
    """新态行携带的消解事件**最晚**时间；无事件/日期缺失或不可解析 → None。"""
    stamps = [_parse_event_ts(row.get(k)) for k in _RESOLUTION_EVENT_DATES]
    stamps = [s for s in stamps if s is not None]
    return max(stamps) if stamps else None


def _has_resolution_event(row: dict, claimed_at: object = None) -> bool:
    """新态行是否携带**时序成立**的显式消解事件（P1 时序化豁免判据）。

    时序化判据（fail-closed）：事件时间必须**不早于**旧态认领时间
    （`released_date`/`escalated_date` >= 旧态 `claimed_date`）**且不晚于
    当前时刻**（<= now()，I-095 上界——无上界时未来日期事件可洗白真回退）
    ——即事件确实落在「旧态认领 → 新态」的转移窗口内且非未来写入。以下任一
    情形**一律不豁免**（报红，宁可假阳不可假阴）：

      · 新态行无任何事件字段；
      · 事件日期字段在场但缺失/不可解析（陈旧事件如 `released_date` 早于
        `claimed_date` 即属此类的时序不成立形态）；
      · 事件日期**晚于当前时刻**（未来日期——上界外，I-095）；
      · 旧态 `claimed_date` 缺失/不可解析（转移窗口不可判）。

    机械依据：`submit_task._process_one_claim` 仅在 `claimed_date` 在场且可解析时
    才写 `released_date`（:823-833 早返回），故合法 reclaim 产物恒满足本判据；
    另 `claim()` 认领时成对清除 `released_*`（:494-499）⇒ 陈旧标记不可能在
    合法转移后被误当成新事件。上界同理不误杀——`submit_task` 以**当前时刻**
    写 `released_*`，合法产物恒 <= now()（now 取 naive 本地时，与
    `_parse_event_ts` 归一口径一致，禁 aware/naive 混比）。
    """
    event_at = _resolution_event_latest(row)
    if event_at is None:
        return False
    claimed = _parse_event_ts(claimed_at)
    if claimed is None:
        return False
    return claimed <= event_at <= datetime.now()


def _claim_regressions(head_rows: dict[str, dict],
                       disk_rows: dict[str, dict]) -> list[tuple[str, str, str]]:
    """RG1：HEAD「认领态」→ 新态「pending/空状态且无 owner」的回退条目。

    只报「旧态确实是认领态（in-progress/claimed + owner）」这一种跃迁：
    新增条目、正常向前跃迁（done/revoked/rejected/escalated）、以及旧态本就
    无 owner 的 pending 归一**都不报**（后者是 `escalated` 等旧形态归一，非回退）。

    轮次修复 P1-1：新态行携带**显式消解事件**（`released_*`/`escalated_*`，
    判据字段 `_RESOLUTION_EVENT_DATES`）时豁免——「in-progress
    + owner → pending 无 owner」正是 `reclaim-stale` 的合法释放形态，旧口径
    把合法 reclaim 误报成 `INBOX-CLAIM-REGRESSION`（确认边界：显式释放事件 =
    合法消解，不算回退）。

    二轮 P1 时序化：豁免必须**事件时间不早于旧态认领时间**（事件落在
    「旧态 `claimed_date` → 新态」窗口内），且新旧时间都必须可解析；否则一律
    报红（fail-closed）。此前只看「新态行是否带字段」会让陈旧 `released_date`
    （早于 `claimed_date`）掩盖真回退（实测红例：claimed 02:00 + released 01:00
    ⇒ 闸返回 `[]`）。
    """
    regressions: list[tuple[str, str, str]] = []
    for rid, old in head_rows.items():
        new = disk_rows.get(rid)
        if new is None:
            continue  # 条目被移出活跃文件（归档/删除）——另由 D2/人工裁定
        old_st = str(old.get("status") or "").strip()
        old_owner = str(old.get("owner") or "").strip()
        if old_st not in ("in-progress", "claimed") or not old_owner:
            continue
        new_st = str(new.get("status") or "").strip()
        new_owner = str(new.get("owner") or "").strip()
        if new_st in _STATUS_AFTER_CLAIM and not new_owner:
            if _has_resolution_event(new, old.get("claimed_date")):
                continue  # 显式释放/接管事件且时序成立（P1-1 + 二轮时序化）
            regressions.append((rid, old_st, old_owner))
    return regressions


def _regression_finding(rid: str, old_st: str, old_owner: str, rel: str,
                        origin: str = "HEAD/暂存 ↔ 新态") -> Finding:
    """认领态回退的 Finding（两条腿共用同一文案契约）。"""
    return Finding(
        level="ERROR", code="INBOX-CLAIM-REGRESSION", doc_rel=rel, line=1,
        message=(f"认领态回退（{origin}）：{rid} 由 {old_st}（owner={old_owner}）"
                 f"变成 pending/无 owner——合并期 stash 运行态的实测事故形态；"
                 f"已认领条目在任何时点都不得显示为可认领"),
        fix_hint=("恢复认领态（先收口当前认领轮再合并；"
                  "禁止为凑干净工作树对 tasks.jsonl 做 git stash，"
                  "见 governance/inbox/PIPELINE.md 运行态与账本分离节）"))


def _rows_at_ref(project_dir: Path, ref: str) -> dict[str, dict] | None:
    """`ref:governance/inbox/tasks.jsonl` 的条目映射；取不到 → None。"""
    return _git_rows_at(project_dir, f"{ref}:{_INBOX_REL}")


def _regression_bases(project_dir: Path,
                      base: Optional[str]) -> list[tuple[str, dict | None]]:
    """待比基线清单 [(ref, rows|None)]。

    - `base` 显式给定：只比它（`HEAD` 或任意 sha/ref）；
    - 否则 `HEAD^@`（HEAD 的全部父提交）：普通提交 1 个、合并提交 2 个。
      HEAD 无父（仓库首提交）→ 空清单（无可比旧态）。
    """
    if base:
        return [(base, _rows_at_ref(project_dir, base))]
    out = _git_text(project_dir, "rev-list", "--parents", "-n", "1", "HEAD")
    if out is None:
        return []
    parts = out.split()
    return [(p, _rows_at_ref(project_dir, p)) for p in parts[1:]]


def check_inbox_integrity(index: DocIndex, config: dict,
                          project_dir: Optional[Path] = None,
                          staged: bool = False,
                          base: Optional[str] = None) -> list[Finding]:
    """收件箱完整性闸（TK-0072/TK-0073）：重复 ID / 归档复活 / 认领态回退。

    非破坏性读面检查，五点契约：

    1. **受检面存在性短路**：`<主检出根>/governance/inbox/tasks.jsonl` 不存在 →
       返回 `[]`（本仓无收件箱面；引擎被部署到项目时不得凭空报红）。
    2. **不可判即报红**：文件**非空但零可解析行** → ERROR（静默绿等于闸空转）；
       合法空文件（0 字节/纯空白）为 no-op；认领态旧态无法判定（git 失败）→
       ERROR（fail-closed）。
    3. **归档面读取单源**：归档 ID 集合走 `utils.archive_jsonl_paths` +
       `read_jsonl_tolerant`（与编号分配/ID 授权集同口径，I-076）。
    4. **两条腿各自同源**（轮次修复 P1-2，TK-0072 单检出真源 + 同源比对不变量）：

       · 重复 ID / 归档复活腿：读**主检出** `tasks.jsonl`（编号分配真源，与
         `submit_task._inbox_paths` 同判据）；
       · 认领态回退腿：旧态与新态**都取调用检出**——旧态 = 调用检出 HEAD，
         新态 = 调用检出工作树（缺省）或 index（`--staged`）。
         此前「旧态取调用检出、新态取主检出」跨源比对，同仓两分支会造出
         **假红**（实测）。运行态回退的判定面是本检出的暂存/工作树形态，
         与编号真源是两回事，不可混用同一锚点。
    5. **认领态回退三腿**（TK-0073，任一命中即报红，全部走 `_claim_regressions`）：
       · 工作树腿：`HEAD` ↔ 工作树文件（stash 窗口形态）；
       · 暂存腿（`--staged`）：`HEAD` ↔ **index**（pre-commit 形态，取
         `git show :<rel>`，不是工作树）；
       · 父提交腿（缺省总是跑；`--base <ref>` 可显式指定基线）：对
         `HEAD` 的**全部父提交**（`HEAD^@`，普通提交一个、合并提交两个）逐一说：
         父里有认领（in-progress + owner）、HEAD 里成 pending 无 owner ⇒ 报红。
         这条腿是「已认领 → 合并 → 恢复」序列的机械判据：合并 commit 的
         父1 带认领而合并结果的该条目成 pending，即合并用另一侧内容覆盖了
         认领态（实测窗口 00:32→00:36 的形态）。
       · 显式消解豁免（P1-1 + 二轮时序化）：新态行携带 `released_*`/`escalated_*`
         事件标记，且事件时间**不早于**旧态 `claimed_date`（落在转移窗口内）时
         不报——那是 `reclaim-stale` 的合法释放或 escalated 人工接管。事件时间
         缺失/不可解析、或旧态 `claimed_date` 缺失/不可解析 ⇒ 不豁免（报红，
         fail-closed；陈旧 `released_date` 早于 `claimed_date` 不得掩盖真回退）。
    """
    findings: list[Finding] = []
    git_root = _repo_root_of(Path(project_dir) if project_dir else Path("."))
    rel = _INBOX_REL
    # 腿 A（编号真源）：重复 ID / 归档复活一律读主检出账本（linked worktree
    # 分支上的副本只是主检出账本的一份快照）。
    inbox_root = _main_checkout_of(git_root) or git_root
    inbox = inbox_root / _INBOX_REL
    if not inbox.is_file():
        return findings
    utils = _load_inbox_utils()
    if utils is None:
        findings.append(Finding(
            level="ERROR", code="INBOX-UNREADABLE", doc_rel=rel, line=1,
            message="收件箱存在但 `scripts/utils.py` 不可定位——无法按单源口径读取（fail-closed）",
            fix_hint="确认中央库 scripts/utils.py 在场（引擎镜像部署需带读取腿）"))
        return findings
    archive_jsonl_paths, read_tol = utils

    active, err = _active_rows(inbox, read_tol)
    if err:
        findings.append(Finding(
            level="ERROR", code="INBOX-UNREADABLE", doc_rel=rel, line=1,
            message=f"活跃收件箱不可判定：{err}",
            fix_hint="修复 tasks.jsonl（二进制/全损坏）后再跑；不得静默通过"))
        return findings
    archived = read_tol(archive_jsonl_paths(inbox))
    findings.extend(_duplicate_id_findings(active, rel))
    findings.extend(_archived_id_findings(active, archived, rel))

    # 腿 B（运行态回退，P1-2 同源）：旧/新态都取**调用检出** git_root。
    head_rows = _git_head_rows(git_root)
    if head_rows is None:
        findings.append(Finding(
            level="ERROR", code="INBOX-REGRESS-UNDECIDABLE", doc_rel=rel, line=1,
            message=("认领态回退判据不可判定（git show 失败或 HEAD 无该文件）"
                     "——fail-closed：不得以「查不出」当「没问题」"),
            fix_hint="确认仓库处于 git 工作树且 HEAD 含 tasks.jsonl；"
                     "或在非 git 上下文显式跳过本检查项"))
        return findings
    if staged:
        # P2-2：新态 = index 内容（名实一致），不是工作树文件
        disk_rows, undecidable = _staged_inbox_rows(git_root, head_rows)
        if undecidable or disk_rows is None:
            findings.append(Finding(
                level="ERROR", code="INBOX-REGRESS-UNDECIDABLE", doc_rel=rel,
                line=1,
                message="认领态回退判据不可判定（`git show :<收件箱>` 取不到 index 内容）"
                        "——fail-closed",
                fix_hint="确认 index 中存在 governance/inbox/tasks.jsonl"))
            return findings
    else:
        disk_rows = _worktree_inbox_rows(git_root)

    # 腿 ①②：HEAD（或 --staged 的 index）↔ 新态
    referenced: set[str] = set()
    for rid, old_st, old_owner in _claim_regressions(head_rows, disk_rows):
        referenced.add(rid)
        findings.append(_regression_finding(rid, old_st, old_owner, rel))

    # 腿 ③：父提交（HEAD 是普通提交则 1 个、合并提交则 2 个，或 --base 显式指定）
    # ——「已认领 → 合并 → 恢复」序列里，认领态在**父1**、合并结果在 HEAD。
    for ref, parent_rows in _regression_bases(git_root, base):
        if parent_rows is None:
            findings.append(Finding(
                level="ERROR", code="INBOX-REGRESS-UNDECIDABLE", doc_rel=rel,
                line=1,
                message=f"认领态回退基线 {ref} 不可判定（git 取内容失败）——fail-closed",
                fix_hint="确认基线 ref 存在且其 tasks.jsonl 可读"))
            continue
        for rid, old_st, old_owner in _claim_regressions(parent_rows, head_rows):
            if rid in referenced:
                continue
            referenced.add(rid)
            findings.append(_regression_finding(
                rid, old_st, old_owner, rel,
                origin=f"合并基线 {ref} 带认领、合并结果回退"))
    return findings


# ══ DOC-108 P1（TK-central-governance-0116）：SSOT 写入协议两检查项 ══
# 枚举/字段契约唯一实现点 = scripts/validate_frontmatter.py（审核确认要点：
# 本文件不复读 lifecycle 枚举，只消费 frontmatter 值）。

# M2 轻量层命名五模式（锚定形态防误伤；checks.creation_gate_naming.patterns 可覆盖）
_DEFAULT_CREATE_GATE_PATTERNS = (
    "^TEMP_",              # TEMP_*
    "(^|[._-])DRAFT([._-]|$)",  # 含 DRAFT 词形（X_DRAFT.md / doc.DRAFT.md）
    "^PLANNING_",          # PLANNING_*
    "^EXPLORATION_",       # EXPLORATION_*
    "_v[0-9]+\\.",         # *_v[0-9]*（api_v2.md 形态；锚定扩展名前防误伤日常词）
)


def _ssot_map(config: dict) -> dict | None:
    """取归一化 ssot 段；段缺失 -> {}（no-op）；形态非法 -> None（fail-closed）。"""
    raw = config.get("ssot")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    out = {}
    for k, v in raw.items():
        if not isinstance(v, str):
            return None
        # posix 归一：去 ./ 与冗余斜杠，SSOT-DUAL 判定前单源形态
        out[str(k)] = str(PurePosixPath(v)) if v else v
    return out


def check_ssot_check(index: DocIndex, config: dict,
                     project_dir: Optional[Path] = None) -> list[Finding]:
    """M1 真源登记表检查（DOC-108 §三 M1；config 门控 checks.ssot_check.enabled，缺省关）。

    ssot 段形态：doc-governance.json 顶层 "ssot": {"<主题>": "<仓相对路径>"}。
    红三条（§六 验收谓词）：
      SSOT-DUAL    同一真源路径被 >=2 个主题键声明——「同主题两处声明」在 JSON
                   map 下键唯一不可复现，机械可判定形态 = 同值多键（真源唯一性
                   破坏）；判定前路径 posix 归一（./docs/a.md ≡ docs/a.md）。
                   大小写策略：按登记串原样比较（macOS/Windows 文件系统大小写
                   不敏感但 git 敏感，不做 casefold——README 同步注记）。
      SSOT-MISSING 登记路径不存在（相对项目根）。
      SSOT-ORPHAN  扫描面内 frontmatter lifecycle:living 的文档未出现在任一登记
                   值中、且未声明 topic_relation: supersedes（孤儿）。
    SSOT-CONFIG   ssot 段形态非法 -> ERROR（fail-closed，静默绿等于闸空转）。
    """
    findings: list[Finding] = []
    ssot = _ssot_map(config)
    if ssot is None:
        findings.append(Finding(
            level="ERROR", code="SSOT-CONFIG", doc_rel="doc-governance.json",
            line=0,
            message="ssot 段形态非法（须为主题->路径字符串的映射；fail-closed）",
            fix_hint='修成 {"architecture": "docs/40_01_架构设计.md"} 形态'))
        return findings
    if not ssot:
        return findings  # 未启用 M1：no-op，不凭空报红
    root = Path(project_dir) if project_dir else Path(".")

    # SSOT-DUAL：归一后同值多键
    by_value: dict[str, list[str]] = {}
    for topic, rel in ssot.items():
        by_value.setdefault(rel, []).append(str(topic))
    for rel, topics in sorted(by_value.items()):
        if len(topics) > 1:
            findings.append(Finding(
                level="ERROR", code="SSOT-DUAL", doc_rel=rel, line=0,
                message=(f"同一路径被 {len(topics)} 个主题声明为真源"
                         f"（{', '.join(topics)}）——真源唯一性破坏"),
                fix_hint="一文档只认领一个主题；确属多主题共源时拆分或合并主题键"))

    # SSOT-MISSING：登记路径不存在
    for topic, rel in sorted(ssot.items()):
        if not (root / rel).exists():
            findings.append(Finding(
                level="ERROR", code="SSOT-MISSING", doc_rel=rel, line=0,
                message=f"主题 {topic!r} 登记的真源路径不存在：{rel}",
                fix_hint="修正路径或先创建真源文档再登记"))

    # SSOT-ORPHAN：living 未登记且无 supersedes 声明
    registered = set(ssot.values())
    for doc in index.docs:
        fm = doc.frontmatter or {}
        if str(fm.get("lifecycle", "")) != "living":
            continue
        rel = doc.rel_path.replace("\\", "/")
        # P2-2 清偿（收口审核）：豁免须查值——仅当 topic_relation 以
        # supersedes 开头才走取代流程豁免；有键无值/值形态不符照判孤儿。
        if rel in registered or str(fm.get("topic_relation", "")).startswith("supersedes"):
            continue
        findings.append(Finding(
            level="ERROR", code="SSOT-ORPHAN", doc_rel=rel,
            line=doc.fm_start or 1,
            message=("lifecycle:living 文档未登记任何 ssot 主题且未声明 "
                     "topic_relation: supersedes（孤儿活真相）"),
            fix_hint=("在 doc-governance.json ssot 段认领主题，或声明 supersedes "
                      "走取代流程（DOC-108 M2 第3层）")))
    return findings


def check_creation_gate_naming(index: DocIndex, config: dict,
                               project_dir: Optional[Path] = None,
                               staged: bool = False,
                               base: Optional[str] = None) -> list[Finding]:
    """M2 轻量层：新文档创建门禁·命名阻断（DOC-108 §三 M2 第1层）。

    只对 **staged 新增**（git diff --cached --diff-filter=A）的 .md 生效——
    「48 小时过期物禁入 git」：工作树草稿与存量不追溯。通道复用 inbox_integrity
    同款 --staged/--base CLI 形态（signature "inbox"），不自造钩子通道。
    patterns 由 checks.creation_gate_naming.patterns 覆盖；缺省五模式锚定正则。
    """
    del index, base  # 命名判据只看暂存增量；base 预留与 inbox 同形
    if not staged:
        return []
    root = _repo_root_of(Path(project_dir) if project_dir else Path("."))
    text = _git_text(root, "diff", "--cached", "--name-only",
                     "--diff-filter=A", "--", "*.md")
    if text is None:
        return []  # 非 git 上下文：无暂存面可判，no-op
    gate_cfg = (config.get("checks", {}).get("creation_gate_naming", {}) or {})
    patterns = gate_cfg.get("patterns")
    pre_findings: list[Finding] = []
    if patterns is not None:
        if not isinstance(patterns, list) or not all(isinstance(x, str) for x in patterns):
            return [Finding(
                level="ERROR", code="CREATE-GATE-CONFIG",
                doc_rel="doc-governance.json", line=0,
                message=(f"creation_gate_naming.patterns 须为正则字符串列表"
                         f"（got {type(patterns).__name__}；fail-closed）"),
                fix_hint="修正 patterns 形态，或删除该键回落内建五模式")]
        if not patterns:
            pre_findings.append(Finding(
                level="WARNING", code="CREATE-GATE-CONFIG",
                doc_rel="doc-governance.json", line=0,
                message=("creation_gate_naming.patterns 为空列表——静默零匹配"
                         "等于闸空转，回落内建五模式（具名提示）"),
                fix_hint="删空列表用内建五模式，或填合法锚定正则"))
    else:
        patterns = list(_DEFAULT_CREATE_GATE_PATTERNS)
    compiled = []
    for pat in patterns:
        try:
            compiled.append(re.compile(pat))
        except re.error:
            return [Finding(
                level="ERROR", code="CREATE-GATE-CONFIG",
                doc_rel="doc-governance.json", line=0,
                message=f"creation_gate_naming.patterns 含非法正则：{pat!r}（fail-closed）",
                fix_hint="修正 patterns 为合法锚定正则列表")]
    findings: list[Finding] = pre_findings
    for line in text.splitlines():
        rel = line.strip().replace("\\", "/")
        if not rel.lower().endswith(".md"):
            continue
        name = rel.rsplit("/", 1)[-1]
        hit = next((pat for pat in compiled if pat.search(name)), None)
        if hit is not None:
            findings.append(Finding(
                level="ERROR", code="CREATE-GATE-NAMING", doc_rel=rel, line=0,
                message=(f"新增文档命名命中草稿模式 {hit.pattern!r}"
                         f"——48 小时过期物禁入 git（DOC-108 M2 轻量层）"),
                fix_hint="决策留 git 历史、草稿不落盘；确需过程稿放本地/会话内消费"))
    return findings


# ═══════════════════════════════════════════════════════════
# DOC-108 P2（TK-central-governance-0118 工单2/3/4）：M4 stale_protocol +
# M5 covers_drift + M4 补源 process_ttl_expired（M6 第三计数上游）
# ═══════════════════════════════════════════════════════════

# stale 声明块（DOC-108 §三 M4 形态）：
#   <!-- stale: 原因一句话 | 指向: #锚点或路径[#锚] | date: YYYY-MM-DD -->
# 解析容错（审核 P2-④）：字段序自由 / 全角竖线｜ / 全角冒号：/ 声明块内多行。
_STALE_DECL_RE = re.compile(r"<!--\s*stale\s*[:：](.*?)-->", re.S)
_STALE_FIELD_RE = re.compile(r"^(stale|指向|date)\s*[:：]", re.I | re.S)
_APPENDIX_HEAD_RE = re.compile(r"^\s*#{1,6}\s*附录\s*[:：]?\s*变更记录")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def _fence_line_set(lines: list) -> set:
    """代码围栏行号集合（1-based）——围栏内的声明块/附录不算实体。"""
    out: set = set()
    in_fence = False
    for i, ln in enumerate(lines, start=1):
        if FENCE_RE.match(ln):
            in_fence = not in_fence
            out.add(i)
            continue
        if in_fence:
            out.add(i)
    return out


def _target_resolves(target: str, root: Path, host_doc: Document) -> bool:
    """指向目标存在性：#锚点（本文档）/ 路径[#锚点]（仓库相对路径）。"""
    t = target.strip()
    if not t:
        return False
    if t.startswith("#"):
        anc = t[1:]
        if not anc:
            return False
        anchors = {a for a, _ in extract_heading_anchors(host_doc)}
        anchors |= {a for a, _ in extract_anchors(host_doc)}
        return anc in anchors
    path_part, _, anc = t.partition("#")
    fp = (root / path_part)
    if not fp.is_file():
        return False
    if anc:
        try:
            target_doc = parse_document(fp, root)
        except Exception:
            return False
        anchors = {a for a, _ in extract_heading_anchors(target_doc)}
        anchors |= {a for a, _ in extract_anchors(target_doc)}
        return anc in anchors
    return True


def check_stale_protocol(index: DocIndex, config: dict,
                         project_dir: Optional[Path] = None) -> list[Finding]:
    """M4 过时标记与回链协议（DOC-108 §三 M4；config 门控缺省关）。

    红两条（§六 验收谓词）：
      STALE-ORPHAN            stale 声明块指向目标（#锚点/路径）不存在——无主过时标记。
      STALE-APPENDIX-OVERFLOW 「## 附录：变更记录」列表项数 > appendix_max
                              （默认 10，FIFO 提示就地改写正文并清附录；检查器只报不改写）。
    边界（宁可少管）：lifecycle=decision 整文豁免——决策翻转走 R10 ADR supersede
    双向链；status=deprecated（归档面）不扫；围栏内文本不算实体。
    附录计数口径 = 附录标题下列表项（-/*/+ 或有序项），非物理行数（审核 P2-③）。
    """
    cfg = (config.get("checks", {}).get("stale_protocol", {}) or {})
    if not cfg.get("enabled", False):
        return []
    appendix_max = int(cfg.get("appendix_max", 10))
    root = Path(project_dir) if project_dir else Path(".")
    findings: list[Finding] = []
    for doc in index.docs:
        if doc.status == "deprecated":
            continue
        fm = doc.frontmatter or {}
        if str(fm.get("lifecycle", "")) == "decision":
            continue
        body = doc.body if doc.body else doc.raw
        offset = doc.body_line_offset if doc.fm_end else 0
        lines = body.split("\n")
        fences = _fence_line_set(lines)
        # ① stale 声明块指向存在性
        for m in _STALE_DECL_RE.finditer(body):
            start_line = body.count("\n", 0, m.start()) + 1
            if start_line in fences:
                continue
            fields: dict = {}
            ok = True
            # 首段 = 裸原因（「stale:」前缀已被 _STALE_DECL_RE 消费），
            # 其余段必须带键（指向/date）；键段序自由。
            segs = [s.strip() for s in re.split(r"[|｜]", m.group(1)) if s.strip()]
            if not segs:
                continue
            fields["stale"] = segs[0]
            for token in segs[1:]:
                fm_ = _STALE_FIELD_RE.match(token)
                if not fm_:
                    ok = False
                    break
                fields[fm_.group(1).lower()] = token[fm_.end():].strip()
            if not ok or "指向" not in fields:
                continue  # 形态不完整：宁少管
            if _target_resolves(fields["指向"], root, doc):
                continue
            findings.append(Finding(
                level="ERROR", code="STALE-ORPHAN",
                doc_rel=doc.rel_path, line=offset + start_line,
                message=(f"stale 声明指向目标不存在：{fields['指向']!r}"
                         "（无主过时标记；DOC-108 M4）"),
                fix_hint="补指向目标（锚点/路径），或更新/删除该 stale 声明块"))
        # ② 附录封顶（FIFO：满则就地改写正文并清附录，历史由 git 承载）
        in_app = False
        count = 0
        appendix_line = 0
        for i, ln in enumerate(lines, start=1):
            if i in fences:
                continue
            if re.match(r"^\s*#{1,6}\s+", ln):
                in_app = bool(_APPENDIX_HEAD_RE.match(ln))
                if in_app:
                    count = 0
                    appendix_line = i
                continue
            if in_app and _LIST_ITEM_RE.match(ln):
                count += 1
        if count > appendix_max:
            findings.append(Finding(
                level="ERROR", code="STALE-APPENDIX-OVERFLOW",
                doc_rel=doc.rel_path, line=offset + appendix_line,
                message=(f"变更附录 {count} 条 > 封顶 {appendix_max}"
                         "（附录是回链缓冲不是第二份历史账本；DOC-108 M4）"),
                fix_hint="就地改写正文并清附录（FIFO）；历史由 git 承载"))
    return findings




# ── M5 covers_drift（DOC-108 §三 M5）────────────────────────────
# 覆盖面漂移：covers 路径末次提交晚于文档末次提交 ⇒ 文档落后（提醒非阻断，
# 审核 P2-②：WARNING 非阻断、任何面可跑；方案分级「轻量=提醒」）。
# 性能选型（本批实测：单次全量 log 63ms vs 逐路径 0.42s/30 路径）＝单次
# git log --name-only 建路径→末次提交秒映射，只对 covers 声明路径查表。
# cap 缺 ts 一律 INFO SKIP 不当极旧假 stale（审核 P2-①；无 cap 全史先例
# doc_governance_lib.git_last_commit_days_ago_many——大仓全史成本不可控故设 cap）。
def _git_last_commit_map(root: Path, cap: int = 4000) -> "tuple[dict | None, bool]":
    """仓库相对路径→末次提交 epoch 秒；(None, False)＝非 git 上下文。"""
    text = _git_text(root, "log", f"--max-count={cap}",
                     "--format=%ct", "--name-only")
    if text is None:
        return None, False
    # 输出形态：每提交 = 「ts 空行 文件若干」块（--format 与 --name-only 以空行
    # 相隔）。ts 判据 = 「全数字行且下一行为空行」——纯全局 isdigit 会把纯数字
    # 文件名（如根目录 "123"）误判成提交时间戳（合流路清偿 A），故带后瞻。
    lines = text.splitlines()
    latest: dict = {}
    n_commits = 0
    current = None
    for i, raw in enumerate(lines):
        ln = raw.strip().replace("\\", "/")
        if not ln:
            continue
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if ln.isdigit() and nxt == "":
            current = int(ln)
            n_commits += 1
        elif current is not None and ln not in latest:
            latest[ln] = current
    return latest, n_commits >= cap


def _covers_items(v) -> list:
    """covers 字段归一：字符串或字符串列表（SCHEMA §二 两形态均合法）。"""
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    return [s] if s else []


def _norm_rel(rel: str) -> str:
    return rel.replace("\\", "/").removeprefix("./")


def check_covers_drift(index: DocIndex, config: dict,
                       project_dir: Optional[Path] = None) -> list[Finding]:
    """M5 代码-文档新鲜度联动（DOC-108 §三 M5；config 门控缺省关，WARNING 提醒）。

      COVERS-STALE   covers 路径末次提交 > 文档末次提交（文档落后，提醒）。
      COVERS-IGNORED covers-ignore 显式登记命中（豁免必须显式可见，禁默默跳过）。
      COVERS-CAP     提交史超 cap、covers 路径无时间戳——INFO 跳过不假报。
      COVERS-SKIP    非 git 上下文——检查整体跳过。
    豁免登记：checks.covers_drift.covers_ignore（配置）或 frontmatter
    covers_ignore（文档级），两形态均须显式登记。
    边界：叠加在 stale_docs（纯 date）之上，不替换（方案 §四）。
    """
    cfg = (config.get("checks", {}).get("covers_drift", {}) or {})
    if not cfg.get("enabled", False):
        return []
    root = Path(project_dir) if project_dir else Path(".")
    repo = _repo_root_of(root)
    gmap, capped = _git_last_commit_map(repo)
    if gmap is None:
        return [Finding(
            level="INFO", code="COVERS-SKIP", doc_rel="covers_drift", line=0,
            message="非 git 上下文：covers_drift 无提交谱系可判，整体跳过")]
    cfg_ignore = {_norm_rel(x) for x in _covers_items(cfg.get("covers_ignore"))}
    findings: list[Finding] = []
    for doc in index.docs:
        if doc.status == "deprecated":
            continue
        fm = doc.frontmatter or {}
        items = _covers_items(fm.get("covers"))
        if not items:
            continue
        fm_ignore = {_norm_rel(x) for x in _covers_items(fm.get("covers_ignore"))}
        doc_ts = gmap.get(_norm_rel(doc.rel_path))
        ignored: list = []
        for raw in items:
            rel = _norm_rel(raw)
            if rel in cfg_ignore or rel in fm_ignore:
                ignored.append(rel)
                continue
            cov_ts = gmap.get(rel)
            if cov_ts is None:
                # 路径无提交史（新增未提交）不构成「代码比文档新」；cap 截断
                # 造成的缺 ts 统一走 COVERS-CAP（宁少管，不当极旧假 stale）。
                if capped:
                    findings.append(Finding(
                        level="INFO", code="COVERS-CAP", doc_rel=doc.rel_path,
                        line=0,
                        message=(f"covers 路径 {rel!r} 在提交史 cap 内无时间戳"
                                 "——跳过不判（防极旧假 stale）")))
                continue
            if doc_ts is None:
                continue  # 文档本身未提交过（新文档视为最新）
            if cov_ts > doc_ts:
                findings.append(Finding(
                    level="WARNING", code="COVERS-STALE", doc_rel=doc.rel_path,
                    line=doc.fm_start or 1,
                    message=(f"covers 路径 {rel!r} 的末次提交晚于本文档——"
                             "文档落后于覆盖面（DOC-108 M5 提醒）"),
                    fix_hint="复审覆盖面并更新本文档，或在 covers_ignore 显式登记豁免"))
        if ignored:
            findings.append(Finding(
                level="INFO", code="COVERS-IGNORED", doc_rel=doc.rel_path,
                line=doc.fm_start or 1,
                message=(f"covers-ignore 显式豁免 {len(ignored)} 路径："
                         f"{', '.join(sorted(ignored))}")))
    return findings


# ── M4 补源：process 过期未归档（M6 第三计数上游；审核 P1-2）────────
def check_process_ttl_expired(index: DocIndex, config: dict) -> list[Finding]:
    """lifecycle=process 且 ttl 已过期且不在归档目录 → WARNING（提醒归档）。

    ttl 语义：日期形态 YYYY-MM-DD（与 SCHEMA §二 process-ttl 伴生键对齐）；
    非日期形态宁少管不判。归档目录 = doc_placement.archive_dirs（缺省
    90_归档/archive）。code=PROCESS-TTL-EXPIRED。
    """
    cfg = (config.get("checks", {}).get("process_ttl_expired", {}) or {})
    if not cfg.get("enabled", False):
        return []
    from datetime import date as _date
    archive_dirs = {d.strip("/") for d in (config.get("doc_placement", {})
                    .get("archive_dirs", ["90_归档", "archive"]))}
    today = _date.today()
    findings: list[Finding] = []
    for doc in index.docs:
        fm = doc.frontmatter or {}
        if str(fm.get("lifecycle", "")) != "process":
            continue
        if any(part in archive_dirs for part in
               _norm_rel(doc.rel_path).split("/")[:-1] or ()):
            continue
        ttl = str(fm.get("ttl", "")).strip()
        try:
            ttl_date = _date.fromisoformat(ttl)
        except ValueError:
            continue  # 非日期形态：宁少管
        if ttl_date < today:
            findings.append(Finding(
                level="WARNING", code="PROCESS-TTL-EXPIRED",
                doc_rel=doc.rel_path, line=doc.fm_start or 1,
                message=(f"process 文档 ttl 已过期（{ttl}）且未归档"
                         "（DOC-108 M2 第2层 / DOC-GOV-001 §四）"),
                fix_hint="完成任务后移入 90_归档，或更新 ttl"))
    return findings


# ── M6 健康度四计数单一事实源（审核 P1-2/P2-⑤：lib 侧单一实现，M4/M5/M6/stats
# 同一实现，禁 stdout 解析）─────────────────────────────────────
def count_doc_health(index: DocIndex, config: dict,
                     project_dir: Optional[Path] = None) -> dict:
    """文档健康度四计数（DOC-108 §三 M6）：

      orphan_living    孤儿 living 真源数（SSOT-ORPHAN；ssot 段未登记全项目=0）
      stale_open       stale 声明未清数（STALE-ORPHAN）
      process_expired  过期未归档 process 文档数（PROCESS-TTL-EXPIRED）
      covers_stale     covers 落后数（COVERS-STALE；非 git=None 不造假数）

    无视 checks.enabled 门控直调各检查器（计数面与闸面分离：月报要的是全量
    现态，不受项目闸配置影响）；返回 dict 供 stats/月报消费。
    """
    root = Path(project_dir) if project_dir else Path(".")
    # 计数面无视 checks.enabled 门控：深拷贝配置强制启用四检查
    # （月报要的是全量现态，不受项目闸配置影响；不改传入 config）
    forced = dict(config)
    forced["checks"] = dict(config.get("checks", {}))
    for name in ("ssot_check", "stale_protocol", "process_ttl_expired",
                 "covers_drift"):
        base = forced["checks"].get(name)
        base = dict(base) if isinstance(base, dict) else {}
        base["enabled"] = True
        forced["checks"][name] = base
    orphan = sum(1 for f in check_ssot_check(index, forced, root)
                 if f.code == "SSOT-ORPHAN")
    stale_open = sum(1 for f in check_stale_protocol(index, forced, root)
                     if f.code == "STALE-ORPHAN")
    process_expired = len(check_process_ttl_expired(index, forced))
    covers_findings = check_covers_drift(index, forced, root)
    covers_stale = (sum(1 for f in covers_findings if f.code == "COVERS-STALE")
                    if covers_findings is not None else None)
    if covers_findings and any(f.code == "COVERS-SKIP" for f in covers_findings):
        covers_stale = None
    return {
        "orphan_living": orphan,
        "stale_open": stale_open,
        "process_expired": process_expired,
        "covers_stale": covers_stale,
    }




ALL_CHECKS: list[tuple[str, str, Any]] = [
    ("frontmatter_present", "FM", check_frontmatter_present),
    ("frontmatter_fields", "FM", check_frontmatter_fields),
    ("id_uniqueness", "ID", check_id_uniqueness),
    ("id_pattern", "ID", check_id_pattern),
    ("id_filename_match", "ID", check_id_filename_match),
    ("type_enum", "TYPE", check_type_enum),
    ("diataxis", "DIA", check_diataxis),
    ("status_enum", "STATUS", check_status_enum),
    ("depends_on", "DEP", check_depends_on),
    ("supersedes", "SUP", check_supersedes),
    ("links", "LINK", check_links),
    ("anchors", "ANC", check_anchors),
    ("anchor_format", "ANC", check_anchor_format),
    ("stale_docs", "STALE", check_stale_docs),
    ("doc_size", "SIZE", check_doc_size),
    ("tbd_todos", "TBD", check_tbd_todos),
    ("references", "REF", check_references),
    ("index_sync", "IDX", check_index_sync),
    ("doc_placement", "PLC", check_placement),
    ("acceptance", "ACCEPT", check_acceptance),
    ("terminology", "TERM", check_terminology),
    ("issues_registry", "REG", check_issues_registry),
    ("status_issues_division", "SIS", check_status_issues_division),
    ("plan_doc_structure", "PLAN", check_plan_doc_structure),
    ("plan_doc_hierarchy", "PLAN", check_plan_doc_hierarchy),
    ("review_verdict_head_tail", "REVIEW", check_review_verdict_head_tail),
    # TK-0072/TK-0073：收件箱完整性（重复 ID / 归档复活 / 认领态回退）。
    # 缺省不 enabled（多数项目无收件箱面）；由 --check inbox_integrity 显式跑
    # （verify 的 plan-structure 步已挂），或项目配置 checks.inbox_integrity.enabled。
    ("inbox_integrity", "INBOX", check_inbox_integrity),
    # DOC-108 P1（TK-central-governance-0116）：SSOT 写入协议两检查项；
    # 缺省不 enabled（config 门控默认关），项目配置显式开启（试点=central-governance）。
    ("ssot_check", "SSOT", check_ssot_check),
    ("creation_gate_naming", "GATE", check_creation_gate_naming),
    # DOC-108 P2（TK-central-governance-0118）：M4/M5 三检查；
    # 缺省不 enabled（config 门控默认关），试点=central-governance。
    ("stale_protocol", "STALE", check_stale_protocol),
    ("covers_drift", "COVERS", check_covers_drift),
    ("process_ttl_expired", "TTL", check_process_ttl_expired),
]

# P1-4（DOC-090 / TK-0097）：检查器签名注册表——分派链从硬编码 if/elif 改为数据。
# 取值：fix_kw（index, config, fix=, project_dir=）/ project（index, config,
# project_dir）/ inbox（project + staged/base）/ plain（index, config）。
CHECK_SIGNATURES: dict[str, str] = {
    "tbd_todos": "fix_kw",
    "supersedes": "fix_kw",
    "references": "fix_kw",
    "index_sync": "fix_kw",
    "doc_placement": "project",
    "acceptance": "plain",
    "links": "project",
    "anchors": "project",
    "issues_registry": "project",
    "status_issues_division": "project",
    "plan_doc_structure": "project",
    "plan_doc_hierarchy": "project",
    "inbox_integrity": "inbox",
    "ssot_check": "project",
    "creation_gate_naming": "inbox",
    "stale_protocol": "project",
    "covers_drift": "project",
    "process_ttl_expired": "plain",
}


# DOC-102 P0-1：severity 覆盖不得改写的「结构性非阻断码」。
# 这些码的级别是协议的一部分（baseline 抑制/只降不升提示、auto-index 成功
# 提示）；出厂配置把 index_sync/doc_placement 的 severity 写死 ERROR，旧覆盖
# 逻辑会把它们全抬成 ERROR ⇒ baseline 机制在 hook 面「抑制即报错」，auto-index
# 成功也 exit 1。两 check 共用同一豁免表（run_checks 是唯一覆盖点）。
_SEVERITY_EXEMPT_CODES = frozenset({
    "INDEX-BASELINE-SUPPRESSED",   # 设计 INFO：baseline 吸收
    "INDEX-BASELINE-STALE",        # 设计 WARNING：只降不升
    "INDEX-BASELINE-HAND-EXPAND",  # 设计 WARNING：手工扩宽可疑
    "INDEX-ROW-ADDED",             # 设计 INFO：auto-index 成功提示
    # P2-3：豁免台账条目是 audit 的 INFO 清单，不得被 check 级 severity 抬成 ERROR
    "PLAN-STRUCT-EXEMPT",
    # I-156⑤：豁免理由审批面校验是 advisory（WARNING），不得被抬成阻断
    "PLAN-STRUCT-EXEMPT-UNREF",
    # I-156⑤ 二轮：引用编号在台账不存在同样是 advisory，不取消豁免
    "PLAN-STRUCT-EXEMPT-BADREF",
    # I-156④：零 token 测试引用是 advisory（WARNING），不得阻断
    "ACCEPT-TEST-UNRESOLVED",
})

# P2-1（2026-10-22 二轮）：R39 新增硬判据的**不可降级码**。
# severity 覆盖是「按 check 全码改写」，I-154② 的 verify 配置把 acceptance
# 整个降 WARNING（清退存量 ACCEPT-MISSING 的 advisory 语义）时，会把
# `ACCEPT-TEST-MISSING`（R39 `enforceable: yes`）一并降级 ⇒ 该硬判据在唯一
# 自动面没有阻断面。此处按 code 豁免：存量 `ACCEPT-MISSING` 仍可 advisory，
# 新码恒 ERROR。新增 enforceable 硬码请登记到本表。
_SEVERITY_HARD_CODES = frozenset({
    "ACCEPT-TEST-MISSING",
})


def run_checks(index: DocIndex, config: dict, fix: bool = False,
               project_dir: Optional[Path] = None,
               only_checks: Optional[set[str]] = None,
               timings: Optional[list] = None) -> list[Finding]:
    """运行所有已启用的检查项。

    only_checks（CLI --check）：显式指定检查名集合时只跑这些、且无视
    checks.<name>.enabled 开关；None = 按 enabled 开关跑全部。

    severity 覆盖：仅改写代码默认级别（`*-FIXED`/`CHECK-CRASH` 与
    `_SEVERITY_EXEMPT_CODES` 除外，见 P0-1）。
    """
    all_findings = []
    config.setdefault("_project_dir", str(project_dir or Path.cwd()))

    # 归一化检查项配置：bool → dict（不注入 severity，保持代码内默认级别——
    # 历史上 bool 简写不覆盖级别，severity 生效后也不应改变该语义）
    checks = config.get("checks", {})
    for name in list(checks.keys()):
        if isinstance(checks[name], bool):
            checks[name] = {"enabled": checks[name]}

    for name, category, fn in ALL_CHECKS:
        check_cfg = config["checks"].get(name, {})
        if only_checks is None:
            if not check_cfg.get("enabled", False):
                continue
        elif name not in only_checks:
            continue
        if only_checks is not None and name in only_checks:
            # CLI --check 显式指定 = 强制运行（不受 enabled 默认关闭影响）
            check_cfg = dict(check_cfg)
            check_cfg["enabled"] = True
            config["checks"][name] = check_cfg
        import time as _time
        _t0 = _time.perf_counter()
        try:
            _sig = CHECK_SIGNATURES.get(name, "plain")
            if _sig == "fix_kw":
                findings = fn(index, config, fix=fix, project_dir=project_dir)
            elif _sig == "project":
                findings = fn(index, config, project_dir or Path("."))
            elif _sig == "inbox":
                # TK-0072/TK-0073：收件箱闸需要仓根（定位 tasks.jsonl）——
                # 与 plan_doc_* 同签名形态；`--staged`/`--base` 语义由 config 注入
                findings = fn(index, config, project_dir or Path("."),
                              staged=bool(config.get("_staged", False)),
                              base=config.get("_base"))
            else:
                findings = fn(index, config)
            # severity 配置生效：显式配置的级别覆盖代码默认
            # （*-FIXED / 崩溃项 / 结构性非阻断码 / 硬判据码除外，
            #  见 _SEVERITY_EXEMPT_CODES、_SEVERITY_HARD_CODES）
            sev = check_cfg.get("severity")
            if sev in ("ERROR", "WARNING", "INFO"):
                for f in findings:
                    if f.code.endswith("-FIXED") or f.code.startswith("CHECK-CRASH"):
                        continue
                    if f.code in _SEVERITY_EXEMPT_CODES:
                        continue
                    if f.code in _SEVERITY_HARD_CODES:
                        continue
                    f.level = sev
            all_findings.extend(findings)
            if timings is not None:
                timings.append({"check": name,
                                "seconds": _time.perf_counter() - _t0})
        except Exception as e:
            all_findings.append(Finding(
                level="ERROR", code=f"CHECK-CRASH-{category}",
                doc_rel="", line=0,
                message=f"检查项 {name} 崩溃: {e}",
            ))
    return all_findings


# ═══════════════════════════════════════════════════════════
# 报告
# ═══════════════════════════════════════════════════════════


def build_report(index: DocIndex, findings: list[Finding]) -> dict:
    errors = sum(1 for f in findings if f.level == "ERROR")
    warnings = sum(1 for f in findings if f.level == "WARNING")
    infos = sum(1 for f in findings if f.level == "INFO")
    fixed = sum(1 for f in findings if f.code.endswith("-FIXED"))
    auto_fixable = sum(1 for f in findings if f.auto_fixable)

    status_counts: dict[str, int] = {}
    for doc in index.docs:
        s = doc.status
        status_counts[s] = status_counts.get(s, 0) + 1

    by_code: dict[str, int] = {}
    for f in findings:
        by_code[f.code] = by_code.get(f.code, 0) + 1

    return {
        "total_docs": len(index.docs),
        "status_counts": status_counts,
        "errors": errors,
        "warnings": warnings,
        "info": infos,
        "fixed": fixed,
        "auto_fixable": auto_fixable,
        "by_code": by_code,
        "has_errors": errors > 0,
    }


def print_human_report(project_name: str, index: DocIndex, findings: list[Finding],
                        report: dict, verbose: bool, only_level: Optional[str]):
    hr = "=" * 56
    print(f"\n{hr}")
    print(f"  文档治理报告 — {project_name}")
    print(f"{hr}")
    print(f"  文档: {report['total_docs']}")
    for s, icon in [("active", "📗"), ("reference", "📘"), ("deprecated", "🗑️")]:
        c = report["status_counts"].get(s, 0)
        if c > 0:
            print(f"    {icon} {s:12s} {c:>4d}")
    unknown = report["status_counts"].get("unknown", 0)
    others = sum(
        v for k,
        v in report["status_counts"].items() if k not in ("active", "reference", "deprecated")
    )
    if unknown > 0:
        print(f"    ❓ unknown       {unknown:>4d}")
    if others > 0:
        print(f"    📄 其他          {others:>4d}")
    print("")
    print(f"  ❌ ERROR:   {report['errors']}")
    print(f"  ⚠️ WARNING: {report['warnings']}")
    print(f"  ℹ️ INFO:    {report['info']}")
    if report.get("fixed", 0) > 0:
        print(f"  🔧 已自动修复: {report['fixed']}")
    if report.get("auto_fixable", 0) > 0:
        print(f"  💡 可自动修复: {report['auto_fixable']}（运行 --fix）")

    if report["by_code"]:
        print("\n  问题分布:")
        for code, count in sorted(report["by_code"].items()):
            print(f"    {code}: {count}")

    if verbose or only_level:
        for f in findings:
            if only_level and f.level != only_level:
                continue
            loc = f" ({f.doc_rel}:{f.line})" if f.doc_rel else ""
            icon = level_icon(f.level)
            fixable = " 🔧" if f.auto_fixable else ""
            print(f"  {icon} [{f.code}]{fixable}{loc} {f.message[:120]}")
            if f.fix_hint:
                print(f"      → {f.fix_hint}")

    print()


def print_json_report(findings: list[Finding], report: dict):
    result = {
        "schema": REPORT_SCHEMA,
        "summary": {
            "total_docs": report["total_docs"],
            "errors": report["errors"],
            "warnings": report["warnings"],
            "info": report["info"],
            "fixed": report.get("fixed", 0),
            "auto_fixable": report.get("auto_fixable", 0),
            "status": report["status_counts"],
            "has_errors": report["has_errors"],
        },
        "findings": [f.to_dict() for f in findings],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def findings_to_annotations(findings: list[Finding]) -> list[dict]:
    """DOC-102：v1 报告 → ANNOTATION_FIELDS 形态转换腿（新命令 --to-annotation）。

    P2-9/D-9（BL019）：`engines` 包不能靠 `parse_frontmatter` 的副作用注入
    sys.path——空扫描项目（0 文档）不经过该副作用，旧实现直接
    `ModuleNotFoundError: engines`。此处按 `_apply_contract` 同款自注入仓根。
    """
    _root = str(Path(__file__).resolve().parents[3])
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from engines.lib.gate_contract import ANNOTATION_FIELDS  # noqa: F401 — 契约对齐校验
    sev_map = {"ERROR": "error", "WARNING": "warn", "INFO": "info"}
    out = []
    for f in findings:
        if f.level == "INFO" and f.code.endswith("-FIXED"):
            continue
        ann = {
            "file": f.doc_rel,
            "line": f.line,
            "col": 0,
            "severity": sev_map.get(f.level, "warn"),
            "rule_id": f.code,
            "message": f.message,
            "remediation": f.fix_hint or "",
        }
        out.append(ann)
    return out


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════


def main() -> int:
    parser = argparse.ArgumentParser(description="通用文档治理工具")
    parser.add_argument("--project-dir", required=True, help="项目根目录")
    parser.add_argument("--config", help="自定义配置路径（JSON）")
    parser.add_argument("--verbose", action="store_true", help="详细输出")
    parser.add_argument("--fix", action="store_true", help="自动修复可修复项")
    parser.add_argument("--auto-index", action="store_true", dest="auto_index",
                        help="（DOC-102）缺失索引行自动插入；与 --fix 互斥；写后须 git add")
    parser.add_argument("--record-baseline", action="store_true", dest="record_baseline",
                        help="（DOC-102）将当前 INDEX ERROR/WARNING 记入 baseline（显式放宽）")
    parser.add_argument("--to-annotation", action="store_true", dest="to_annotation",
                        help="（DOC-102）以 annotation 形态输出（--json 时改写 findings 载荷）")
    parser.add_argument("--scope", help="只检查该 ID 及其依赖文档")
    parser.add_argument("--only", choices=["ERROR", "WARNING", "INFO"], help="只输出某级别")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    parser.add_argument("--hook", action="store_true", help="pre-commit 模式")
    parser.add_argument("--staged", action="store_true",
                        help=("收件箱闸暂存腿（inbox_integrity 的 pre-commit 形态）："
                              "旧态 = HEAD、新态 = **index 内容**（`git show :<rel>`）；"
                              "缺省为 HEAD ↔ 调用检出工作树"))
    parser.add_argument("--base", default=None,
                        help=("收件箱闸的认领态回退基线 ref（inbox_integrity；"
                              "缺省用 HEAD 的全部父提交，合并提交即父1/父2）"))
    parser.add_argument("--output", help="输出报告路径")
    parser.add_argument("--check", action="append", dest="check",
                        choices=[c[0] for c in ALL_CHECKS],
                        help="只运行指定检查（可重复；无视配置 enabled 开关）")
    args = parser.parse_args()

    # D-9（BL019）：--to-annotation 是 JSON 载荷改写腿——无 --json 时旧实现
    # 静默退回 human 报告并 exit 0（机器读通道「看起来成功」实则无效）。
    if args.to_annotation and not args.json:
        print("❌ --to-annotation 必须与 --json 同用（否则 annotation 载荷不会被输出）",
              file=sys.stderr)
        return 2

    project_dir = Path(args.project_dir).resolve()
    if not project_dir.is_dir():
        print(f"❌ 路径不存在: {project_dir}", file=sys.stderr)
        return 2

    config_path = Path(args.config) if args.config else None
    if config_path is None:
        # TK-0004（hypit 反馈）：与 check-html-doc 钩子 read_config 同构——
        # 自动发现项目配置（config/doc-governance.json → doc-governance.json），
        # 找不到才回退内置默认；报告头必须标明实际用的配置，杜绝「默认」静默全量误报。
        # I-147：选择逻辑收敛到单一入口（双份并存 → 明确警告，不静默分叉）。
        config_path = resolve_project_config(project_dir,
                                             consumer="doc_governance")
    config = load_config(config_path)
    # TK-0073：收件箱闸的新态来源（--staged → index；缺省 → 工作树）；旧态恒 HEAD
    config["_staged"] = bool(args.staged)
    config["_base"] = args.base
    config["_auto_index"] = bool(args.auto_index)
    config["_record_baseline"] = bool(args.record_baseline)
    config["_verbose"] = bool(args.verbose)  # P2-3：豁免清单在 verbose 下可见
    if args.auto_index and args.fix:
        print("❌ --auto-index 与 --fix 互斥（DOC-102）", file=sys.stderr)
        return 2

    # pre-commit hook 模式：静默扫描
    if args.hook:
        config.setdefault("verbose", False)

    if not args.hook:
        print(f"📂 扫描项目: {project_dir.name}", file=sys.stderr)
        print(f"   配置: {config_path if config_path else '默认（内置轻量级，项目内未发现 doc-governance.json）'}", file=sys.stderr)  # noqa: E501 —— f-string 不可安全拆分

    # 扫描
    doc_paths = scan_docs(project_dir, config)
    if not args.hook:
        print(f"   发现 {len(doc_paths)} 个文档", file=sys.stderr)

    # 构建索引
    index = build_index(doc_paths, project_dir, config)

    # Scope 过滤
    if args.scope:
        index = filter_by_scope(index, args.scope)
        if not args.hook:
            print(f"   scope={args.scope}: {len(index.docs)} 个文档", file=sys.stderr)

    # 运行检查（--check 显式指定时只跑这些，无视 enabled 开关）
    only_checks = set(args.check) if args.check else None
    # D-4（BL017）：record 公共入口——`check_index_sync` 未参与本次运行（未选
    # 或未启用）时由 CLI 顶层承担记录，否则 `--check doc_placement
    # --record-baseline` 组合「静默不落盘」（旧实现 record 只在 IDX 入口）。
    index_sync_ran = (
        ("index_sync" in only_checks) if only_checks is not None
        else bool(config["checks"].get("index_sync", {}).get("enabled", False)))
    # P1-B：顶层记录必须先关闭 check 内 baseline 抑制——否则拿到的是被旧
    # baseline 吸收后的 INFO，重录即把自身条目清零（自蚀）。
    if args.record_baseline and not index_sync_ran:
        config["_record_top_level"] = True
    _sub_timings: list = []
    findings = run_checks(index, config, fix=args.fix, project_dir=project_dir,
                          only_checks=only_checks, timings=_sub_timings)
    if args.record_baseline and not index_sync_ran:
        # 本次实际运行的 check 面（决定只替换哪些面的条目）
        if only_checks is not None:
            record_checks = set(only_checks) & set(_BASELINE_KNOWN_CHECKS)
        else:
            record_checks = {
                c for c in _BASELINE_KNOWN_CHECKS
                if bool(config["checks"].get(c, {}).get("enabled", False))}
        findings = _record_baseline(findings, config, project_dir,
                                    checks=record_checks)
    if os.environ.get("DOCGOV_TIMINGS") == "1":
        # 不落文件：带标记打到 stderr，verify 侧解析（避免新增写盘站点）
        print("@@DOCGOV_TIMINGS@@" + json.dumps(_sub_timings, ensure_ascii=False),
              file=sys.stderr)
    report = build_report(index, findings)

    # 审计日志
    if args.fix:
        _audit_log(project_dir, "governance-check", args.scope or "all", {
            "errors": report["errors"],
            "fixed": report.get("fixed", 0),
        })

    # Hook 模式：静默通过或简短错误
    if args.hook:
        if report["has_errors"]:
            error_list = [f for f in findings if f.level == "ERROR"]
            print(f"❌ 文档治理: {len(error_list)} 个 ERROR", file=sys.stderr)
            for f in error_list[:10]:
                print(f"   {f.code} {f.doc_rel}: {f.message[:80]}", file=sys.stderr)
            if len(error_list) > 10:
                print(f"   ... 还有 {len(error_list) - 10} 个", file=sys.stderr)
            return 1
        return 0

    # 正常模式：输出报告
    if args.json:
        if args.to_annotation:
            print(json.dumps({
                "schema": "annotation-list/v1",
                "annotations": findings_to_annotations(findings),
            }, ensure_ascii=False, indent=2))
        else:
            print_json_report(findings, report)
    else:
        print_human_report(project_dir.name, index, findings, report,
                           args.verbose, args.only)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        report_data = {
            "project": str(project_dir),
            "scanned_at": datetime.now().isoformat(),
            "summary": {
                "total_docs": report["total_docs"],
                "status": report["status_counts"],
                "errors": report["errors"],
                "warnings": report["warnings"],
                "info": report["info"],
                "fixed": report.get("fixed", 0),
                "auto_fixable": report.get("auto_fixable", 0),
                "by_code": report["by_code"],
            },
            "findings": [f.to_dict() for f in findings],
        }
        output_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2))
        print(f"📝 报告已保存: {output_path}", file=sys.stderr)

    return 1 if report["has_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
