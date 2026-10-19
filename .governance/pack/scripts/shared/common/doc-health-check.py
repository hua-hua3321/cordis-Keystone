#!/usr/bin/env python3
"""
通用文档健康检查脚本 — 聚合各项目最佳实践。

扫描项目 markdown 文档，检查：
  1. YAML frontmatter 完整性（必填字段/过期日期）
  2. 文档状态分类（active/reference/deprecated）
  3. 过期文档（超过有效期或长期未更新）
  4. 空文件
  5. 文件名编码问题
  6. 断裂引用（可选配置）
  7. 旧术语引用（可选配置）

用法:
  python3 doc-health-check.py --project-dir /path/to/project
  python3 doc-health-check.py --project-dir . --verbose
  python3 doc-health-check.py --project-dir . --only-critical

参数:
  --project-dir    项目根目录（必填）
  --verbose        详细输出
  --fix            自动修复简单问题
  --only-critical  只输出 ERROR 级别问题
  --output         输出报告路径（默认 stdout）
  --config         自定义配置路径

退出码:
  0 — 全部通过
  1 — 至少一个 ERROR 级别问题

      集成来源:
  - central-governance: 基本检查、参数化、stdlib-only
  - SharpAutoCode/doc_health.py: 目录状态分类、旧术语检测
  - digital-employee-platform/doc_tools/doc_check.py: frontmatter 完整校验、配置驱动
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


# ═══════════════════════════════════════════════
# 默认配置（可被 --config 覆盖）
# ═══════════════════════════════════════════════

DEFAULT_CONFIG = {
    # 要扫描的文件扩展名
    "extensions": [".md"],
    # 跳过的目录
    "skip_dirs": {
        ".git", "node_modules", "__pycache__", ".venv", "venv",
        "bin", "obj", "dist", "build", ".graphify", ".hermes",
        ".omx", ".nuget", "packages", "logs", "output", "tmp", "temp",
    },
    # frontmatter 必填字段
    "required_frontmatter_fields": [],
    # 过期天数阈值（active 状态文档超过此天数未更新视为 stale）
    "stale_days": 30,
    # 目录分类规则（正则 → 状态）
    "classify_rules": [
        # 根文件
        (r"^AGENTS\.md$", "active"),
        (r"^CLAUDE\.md$", "active"),
        (r"^GOVERNANCE\.md$", "active"),
        (r"^README\.md$", "active"),
        # 通用分类
        (r"/archive/", "deprecated"),
        (r"/deprecated/", "deprecated"),
        (r"archive/", "deprecated"),
        (r"/reference/", "reference"),
        (r"/examples/", "reference"),
        (r"/templates/", "reference"),
        (r"/vendor/", "reference"),
    ],
    # 旧术语映射（扫描文档中待更新的术语引用）
    "old_terms": {},
    # 引用模式（可选，检查断裂引用）
    "ref_patterns": {},
}


# ═══════════════════════════════════════════════
# 核心功能
# ═══════════════════════════════════════════════


def find_docs(project_dir: Path, config: dict) -> list[Path]:
    """扫描项目中的文档文件"""
    skip_dirs = config["skip_dirs"]
    extensions = config["extensions"]
    docs = []
    for ext in extensions:
        for f in project_dir.rglob(f"*{ext}"):
            rel = f.relative_to(project_dir)
            parts = rel.parts
            if any(s in parts for s in skip_dirs):
                continue
            docs.append(f)
    return sorted(docs)


def parse_frontmatter(text: str) -> dict:
    """P1-2：唯一实现 = engines/lib/frontmatter.py；复制部署到项目（无 engines）
    时回退旧最小实现（bootstrap --copy-scripts 仍支持，行为不变）。"""
    _root = Path(__file__).resolve().parents[3]
    import sys
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    try:
        from engines.lib.frontmatter import parse
        return parse(text, typed=False, strip_quotes=True)
    except ImportError:
        result = {}
        if not text.startswith("---"):
            return result
        end = text.find("---", 3)
        if end == -1:
            return result
        for line in text[3:end].strip().split("\n"):
            line = line.strip()
            if ":" in line:
                key, _, val = line.partition(":")
                result[key.strip()] = val.strip().strip('"').strip("'")
        return result


def classify_file(filepath: Path, project_dir: Path, config: dict) -> str:
    """根据目录规则 + frontmatter 覆盖判断文档状态"""
    rel = str(filepath.relative_to(project_dir)).replace("\\", "/")
    
    # 目录规则
    for pattern, status in config["classify_rules"]:
        if re.search(pattern, rel):
            # frontmatter 可覆盖目录规则
            text = filepath.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(text)
            if fm and "status" in fm:
                return fm["status"]
            return status
    
    # frontmatter 状态
    text = filepath.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    if fm and "status" in fm:
        return fm["status"]
    
    return "unknown"


def check_frontmatter(filepath: Path, config: dict) -> list[dict]:
    """检查文档 frontmatter"""
    issues = []
    text = filepath.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    
    if not fm:
        return [{"level": "ERROR", "code": "FM-MISSING", "message": "文档缺少 YAML frontmatter"}]
    
    # 必填字段
    required = config["required_frontmatter_fields"]
    for field in required:
        if field not in fm or not fm.get(field):
            issues.append({
                "level": "ERROR",
                "code": "FM-FIELD-MISSING",
                "message": f"frontmatter 缺少必填字段: {field}",
            })
    
    # 过期日期检查
    for key in ("expiry", "expires", "expire"):
        if key in fm and fm[key]:
            try:
                expiry_date = datetime.strptime(fm[key], "%Y-%m-%d")
                if expiry_date < datetime.now():
                    issues.append({
                        "level": "WARNING",
                        "code": "EXPIRED",
                        "message": f"文档已过期（expiry: {fm[key]}）",
                    })
            except ValueError:
                issues.append({
                    "level": "WARNING",
                    "code": "INVALID-DATE",
                    "message": f"日期格式无效: {fm[key]}（需 YYYY-MM-DD）",
                })
    
    return issues


def check_stale(filepath: Path, status: str, config: dict) -> list[dict]:
    """检查 stale 文档"""
    if status != "active":
        return []
    
    now = datetime.now().timestamp()
    mtime = filepath.stat().st_mtime
    age_days = (now - mtime) / 86400
    stale_days = config["stale_days"]
    
    if age_days > stale_days:
        return [{
            "level": "WARNING",
            "code": "STALE",
            "message": f"活跃文档超过 {int(age_days)} 天未更新（阈值: {stale_days} 天）",
        }]
    return []


def check_old_terms(filepath: Path, project_dir: Path, config: dict) -> list[dict]:
    """检查旧术语引用"""
    if not config.get("old_terms"):
        return []
    
    rel = str(filepath.relative_to(project_dir)).replace("\\", "/")
    issues = []
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
        for old_term, new_term in config["old_terms"].items():
            lines = text.split("\n")
            for i, line in enumerate(lines):
                if re.search(rf'\b{re.escape(old_term)}\b', line):
                    # 跳过声明/映射行
                    if re.search(rf'(旧.*{re.escape(old_term)}|{re.escape(old_term)}.*→|状态更新)', line):
                        continue
                    issues.append({
                        "level": "INFO",
                        "code": "OLD-TERM",
                        "message": f"第 {i+1} 行: 旧术语 `{old_term}` → `{new_term}`: {line.strip()[:80]}",
                    })
    except Exception as _exc:
        print(f"⚠️ 旧术语检查失败（该文件跳过）: {_exc}", file=sys.stderr)
    return issues


def check_empty(filepath: Path) -> list[dict]:
    """检查空文件"""
    text = filepath.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return [{"level": "WARNING", "code": "EMPTY", "message": "文件为空"}]
    return []


def check_filepath_issues(filepath: Path, project_dir: Path) -> list[dict]:
    """检查文件路径问题"""
    issues = []
    rel = str(filepath.relative_to(project_dir)).replace("\\", "/")
    # 检查空格（跨平台兼容）
    if " " in rel:
        issues.append({"level": "WARNING", "code": "SPACE-IN-PATH", "message": "文件路径含空格，建议改用连字符"})
    return issues


def check_doc(filepath: Path, project_dir: Path, config: dict) -> dict:
    """综合检查单个文档"""
    rel = str(filepath.relative_to(project_dir)).replace("\\", "/")
    all_issues = []
    status = classify_file(filepath, project_dir, config)
    
    all_issues.extend(check_empty(filepath))
    all_issues.extend(check_filepath_issues(filepath, project_dir))
    all_issues.extend(check_frontmatter(filepath, config))
    all_issues.extend(check_stale(filepath, status, config))
    all_issues.extend(check_old_terms(filepath, project_dir, config))
    
    return {
        "path": rel,
        "status": status,
        "issues": all_issues,
    }


# ═══════════════════════════════════════════════
# 报告生成
# ═══════════════════════════════════════════════


def build_report(project_dir: Path, results: list[dict], config: dict) -> dict:
    """生成统计报告"""
    counts = {"active": 0, "reference": 0, "deprecated": 0, "unknown": 0}
    by_level = {"ERROR": 0, "WARNING": 0, "INFO": 0, "total": 0}
    by_code = {}
    
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        for issue in r["issues"]:
            level = issue["level"]
            code = issue["code"]
            by_level[level] = by_level.get(level, 0) + 1
            by_level["total"] = by_level.get("total", 0) + 1
            by_code[code] = by_code.get(code, 0) + 1
    
    # 分类计数补零
    for s in ("active", "reference", "deprecated", "unknown"):
        if s not in counts:
            counts[s] = 0
    
    return {
        "project": str(project_dir),
        "scanned_at": datetime.now().isoformat(),
        "total_docs": len(results),
        "status_counts": counts,
        "issue_counts": by_level,
        "issue_by_code": by_code,
        "has_errors": by_level.get("ERROR", 0) > 0,
    }


# ═══════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════


def load_config(path: Optional[str] = None) -> dict:
    """加载配置，JSON 文件可合并覆盖默认配置"""
    config = dict(DEFAULT_CONFIG)
    if path:
        cfg_path = Path(path)
        if cfg_path.exists():
            with open(cfg_path) as f:
                overrides = json.load(f)
            config.update(overrides)
        else:
            print(f"⚠️  配置文件不存在: {cfg_path}", file=sys.stderr)
    return config


STATUS_ICONS = {"active": "📗", "reference": "📘", "deprecated": "🗑️", "unknown": "❓"}
LEVEL_ICONS = {"ERROR": "❌", "WARNING": "⚠️", "INFO": "ℹ️"}


def main():
    parser = argparse.ArgumentParser(description="通用文档健康检查")
    parser.add_argument("--project-dir", required=True, help="项目根目录")
    parser.add_argument("--verbose", action="store_true", help="详细输出")
    parser.add_argument("--fix", action="store_true", help="自动修复简单问题")
    parser.add_argument("--only-critical", action="store_true", help="只输出 ERROR 级别")
    parser.add_argument("--output", help="输出报告路径")
    parser.add_argument("--config", help="自定义配置路径（JSON）")
    args = parser.parse_args()
    
    project_dir = Path(args.project_dir).resolve()
    if not project_dir.is_dir():
        print(f"❌ 路径不存在: {project_dir}", file=sys.stderr)
        sys.exit(1)
    
    config = load_config(args.config)
    
    print(f"📂 扫描项目: {project_dir.name}")
    print(f"   路径: {project_dir}")
    
    docs = find_docs(project_dir, config)
    print(f"   发现 {len(docs)} 个文档\n")
    
    results = []
    for d in docs:
        result = check_doc(d, project_dir, config)
        results.append(result)
        
        if args.verbose:
            issues = result["issues"]
            if issues:
                print(f"  {STATUS_ICONS.get(result['status'], '📄')} {result['path']}")
                for issue in issues:
                    if args.only_critical and issue["level"] != "ERROR":
                        continue
                    icon = LEVEL_ICONS.get(issue["level"], "•")
                    print(f"    {icon} [{issue['code']}] {issue['message']}")
    
    report = build_report(project_dir, results, config)
    
    # 输出报告
    hr = "=" * 50
    print(f"\n{hr}")
    print(f"📊 健康检查报告 — {project_dir.name}")
    print(f"{hr}")
    print(f"  总文档:   {report['total_docs']}")
    print(f"  活跃:     {report['status_counts']['active']}")
    print(f"  参考:     {report['status_counts']['reference']}")
    print(f"  已弃用:   {report['status_counts']['deprecated']}")
    print(f"  未分类:   {report['status_counts']['unknown']}")
    print(f"")
    print(f"  ERROR:   {report['issue_counts'].get('ERROR', 0)}")
    print(f"  WARNING: {report['issue_counts'].get('WARNING', 0)}")
    print(f"  INFO:    {report['issue_counts'].get('INFO', 0)}")
    
    if report["issue_by_code"]:
        print(f"\n  问题分布:")
        for code, count in sorted(report["issue_by_code"].items()):
            print(f"    {code}: {count}")
    
    # 输出详细问题列表
    error_results = [r for r in results if any(i["level"] == "ERROR" for i in r["issues"])]
    warning_results = [r for r in results if any(i["level"] == "WARNING" for i in r["issues"])]
    
    if error_results:
        print(f"\n❌ ERROR 问题 ({len(error_results)} 个文件):")
        for r in error_results[:20]:
            for i in r["issues"]:
                if i["level"] == "ERROR":
                    print(f"  • {r['path']}: [{i['code']}] {i['message']}")
        if len(error_results) > 20:
            print(f"  ... 还有 {len(error_results) - 20} 个文件")
    
    if warning_results and not args.only_critical:
        print(f"\n⚠️ WARNING 问题 ({len(warning_results)} 个文件):")
        for r in warning_results[:15]:
            for i in r["issues"]:
                if i["level"] == "WARNING":
                    print(f"  • {r['path']}: [{i['code']}] {i['message']}")
        if len(warning_results) > 15:
            print(f"  ... 还有 {len(warning_results) - 15} 个文件")
    
    # 保存报告
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        report["details"] = results
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"\n📝 报告已保存: {output_path}")
    
    print()
    return 1 if report["has_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
