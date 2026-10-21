#!/usr/bin/env python3
"""通用文档一致性检查器（从 ox consistency_checker 抽象）

检查项目文档的一致性，不绑定特定项目结构。
配置：项目根 .doc-consistency.json（可选，无配置则只做基础检查）

配置格式：
{
  "doc_dir": "docs",                    // 文档根目录（默认 docs）
  "required_docs": ["INDEX.md"],        // 必备文档列表
  "terms": {"Word": ["word", "WORD"]},  // 术语规范（标准词→允许的变体列表）
  "ref_prefixes": ["ADR", "T"],         // 引用编号前缀（如 ADR-001, T-001）
  "index_file": "INDEX.md"              // 主索引文件（检查 ADR/文档一致性用）
}

用法：
  python3 doc-consistency-checker.py                    # 检查当前项目
  python3 doc-consistency-checker.py --fix              # 检查并自动修复（术语/链接格式）
  python3 doc-consistency-checker.py --fix --dry-run    # 预览修复
  python3 doc-consistency-checker.py --config path.json # 指定配置文件
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CheckIssue:
    severity: str  # ERROR / WARNING / INFO
    file: str
    line: int
    message: str
    auto_fixable: bool = False


class DocConsistencyChecker:
    def __init__(self, root: Path, config: dict):
        self.root = root
        self.doc_dir = root / config.get("doc_dir", "docs")
        self.config = config
        self.issues: list[CheckIssue] = []
        self.all_docs: list[Path] = []
        self._scan_docs()

    def _scan_docs(self):
        if self.doc_dir.exists():
            self.all_docs = sorted(self.doc_dir.rglob("*.md"))

    def check_doc_existence(self):
        for doc in self.config.get("required_docs", []):
            path = self.doc_dir / doc
            if not path.exists():
                self.issues.append(CheckIssue("ERROR", str(path), 0,
                    f"必备文档不存在: {doc}"))

    def check_section_refs(self):
        pattern = re.compile(r'§(\d+\.\d+)')
        for doc in self.all_docs:
            text = doc.read_text(encoding="utf-8")
            for m in pattern.finditer(text):
                ref = m.group(1)
                found = any(
                    other != doc and re.search(rf'^#+\s.*{ref}', other.read_text(encoding="utf-8"), re.MULTILINE)  # noqa: E501 —— f-string 不可安全拆分
                    for other in self.all_docs
                )
                if not found:
                    line = text[:m.start()].count('\n') + 1
                    self.issues.append(CheckIssue("WARNING", str(doc.relative_to(self.root)),
                        line, f"章节引用 §{ref} 未找到定义"))

    def check_terms(self):
        terms = self.config.get("terms", {})
        if not terms:
            return
        for canonical, variants in terms.items():
            for variant in variants:
                for doc in self.all_docs:
                    text = doc.read_text(encoding="utf-8")
                    for m in re.finditer(re.escape(variant), text):
                        line = text[:m.start()].count('\n') + 1
                        self.issues.append(CheckIssue("INFO", str(doc.relative_to(self.root)),
                            line, f"术语变体 '{variant}' 建议统一为 '{canonical}'",
                            auto_fixable=True))

    def check_link_format(self):
        for doc in self.all_docs:
            text = doc.read_text(encoding="utf-8")
            for i, line in enumerate(text.split('\n'), 1):
                if re.search(r'§\S', line):
                    self.issues.append(CheckIssue("INFO", str(doc.relative_to(self.root)),
                        i, "§ 后建议加空格", auto_fixable=True))

    def check_field_consistency(self):
        required_fields = {"id", "title", "status"}
        for doc in self.all_docs:
            text = doc.read_text(encoding="utf-8")
            m = re.match(r'^---\s*\n(.*?)\n---', text, re.DOTALL)
            if not m:
                continue
            fields = {line.split(':')[0].strip() for line in m.group(1).split('\n') if ':' in line}
            missing = required_fields - fields
            if missing:
                self.issues.append(CheckIssue("WARNING", str(doc.relative_to(self.root)),
                    1, f"frontmatter 缺少字段: {missing}"))

    def check_adr_consistency(self):
        index_file = self.doc_dir / self.config.get("index_file", "INDEX.md")
        if not index_file.exists():
            return
        index_text = index_file.read_text(encoding="utf-8")
        for adr in self.doc_dir.rglob("ADR-*.md"):
            if adr.name not in index_text and adr.stem not in index_text:
                self.issues.append(CheckIssue("WARNING", str(adr.relative_to(self.root)),
                    0, f"ADR 文件存在但主索引未引用: {adr.name}"))

    def run_all(self):
        self.issues = []
        self.check_doc_existence()
        self.check_section_refs()
        self.check_terms()
        self.check_link_format()
        self.check_field_consistency()
        self.check_adr_consistency()
        return self.issues

    def apply_fixes(self, dry_run=False):
        fixed = 0
        for doc in self.all_docs:
            text = doc.read_text(encoding="utf-8")
            original = text
            for canonical, variants in self.config.get("terms", {}).items():
                for variant in variants:
                    text = text.replace(variant, canonical)
            text = re.sub(r'§(\S)', r'§ \1', text)
            if text != original:
                fixed += 1
                if not dry_run:
                    doc.write_text(text, encoding="utf-8")
                print(f"  {'[DRY-RUN] ' if dry_run else ''}修复: {doc.relative_to(self.root)}")
        return fixed


def load_config(root: Path) -> dict:
    for name in [".doc-consistency.json", ".governance/doc-consistency.json"]:
        path = root / name
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    return {}


def main():
    parser = argparse.ArgumentParser(description="通用文档一致性检查器")
    parser.add_argument("--config", help="配置文件路径")
    parser.add_argument("--fix", action="store_true", help="检查并自动修复")
    parser.add_argument("--dry-run", action="store_true", help="预览修复不写入")
    args = parser.parse_args()

    root = Path.cwd()
    config = json.loads(
        Path(args.config).read_text(encoding="utf-8")
    ) if args.config else load_config(root)

    checker = DocConsistencyChecker(root, config)
    issues = checker.run_all()

    if not issues:
        print("✅ 文档一致性检查通过")
        return 0

    by_severity = {"ERROR": [], "WARNING": [], "INFO": []}
    for issue in issues:
        by_severity.get(issue.severity, by_severity["INFO"]).append(issue)

    for sev in ["ERROR", "WARNING", "INFO"]:
        items = by_severity[sev]
        if not items:
            continue
        icon = {"ERROR": "❌", "WARNING": "⚠️", "INFO": "ℹ️"}[sev]
        print(f"\n{icon} {sev} ({len(items)})")
        for issue in items[:20]:
            tag = " [可自动修复]" if issue.auto_fixable else ""
            print(f"  {issue.file}:{issue.line} {issue.message}{tag}")
        if len(items) > 20:
            print(f"  ... 还有 {len(items) - 20}")

    if args.fix:
        print("\n🔧 自动修复...")
        fixed = checker.apply_fixes(dry_run=args.dry_run)
        print(f"   修复了 {fixed} 个文件")

    return 1 if by_severity["ERROR"] else 0


if __name__ == "__main__":
    sys.exit(main())
