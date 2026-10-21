#!/usr/bin/env python3
"""
项目治理健康检查 — 验证项目是否正确继承了中央治理库。

用法:
  python3 scripts/shared/common/check-governance.py --project-dir .
  python3 scripts/shared/common/check-governance.py --project-dir ../video-wt-x --project-name video

检查项:
  1. AGENTS.md 存在且包含 central-governance 引用
  2. GOVERNANCE.md 存在
  3. .graphifyignore 存在
  4. 项目是否已注册到 active-projects.json
  5. 引用路径 ../central-governance 是否有效

参数:
  --project-dir  项目根目录（必填）
  --project-name 注册名（可选，默认取 --project-dir 的目录名）
  --fix          自动修复简单问题（如补 .graphifyignore）
  --verbose      详细输出
"""

# 注解延迟求值：本文件是**共享脚本**（经软连接分发到各项目执行），而项目的解释器
# 版本不可控（launchd 用的是 macOS 自带 3.9.6，见 I-038）⇒ 一律不用运行期求值的
# `X | None` 注解，交给 __future__ 兜住。
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def check_agents_md(project_dir: Path, central_gov_path: str) -> list[str]:
    issues = []
    agents = project_dir / "AGENTS.md"
    if not agents.exists():
        issues.append("AGENTS.md 不存在")
        claude = project_dir / "CLAUDE.md"
        if claude.exists():
            issues.append("  但 CLAUDE.md 存在（是否使用 Claude 项目？）")
        return issues

    text = agents.read_text(encoding="utf-8", errors="replace")
    if "central-governance" not in text:
        issues.append("AGENTS.md 未引用 central-governance")
    return issues


def check_gov_md(project_dir: Path) -> list[str]:
    issues = []
    gov = project_dir / "GOVERNANCE.md"
    if not gov.exists():
        issues.append("GOVERNANCE.md 不存在")
    return issues


def check_graphifyignore(project_dir: Path) -> list[str]:
    issues = []
    gi = project_dir / ".graphifyignore"
    if not gi.exists():
        issues.append(".graphifyignore 不存在")
    return issues


def check_registration(project_dir: Path, central_gov_path: str,
                       project_name: str | None = None) -> list[str]:
    """核对项目是否已登记在 active-projects.json。

    `project_name` 是**显式传入的注册名**，优先于目录名。为什么需要（I-032）：
    worktree 检出（目录带分支后缀）、临时克隆、改名检出时**目录名 ≠ 注册名**，
    只按目录名判会假报「未注册」，而原先没有参数可覆盖——即"检查器从路径推断
    跨仓身份"。与 `check-doc-consistency.py` 的 basename 歧义（I-023）同族。
    """
    issues = []
    proj_file = Path(central_gov_path) / "governance" / "active-projects.json"
    if not proj_file.exists():
        return ["active-projects.json 不存在（中央库未初始化？）"]

    with open(proj_file) as f:
        projects = json.load(f)

    name = project_name or project_dir.name
    registered = any(p.get("name") == name for p in projects)
    if not registered:
        hint = ("" if project_name else
                f"（按目录名 `{project_dir.name}` 判定；若目录名≠注册名，请用 --project-name 显式指定）")  # noqa: E501 —— f-string 不可安全拆分
        issues.append(f"项目 '{name}' 未注册到 active-projects.json{hint}")
    return issues


def check_ref_path(project_dir: Path, central_gov_path: str) -> list[str]:
    """检查 central-governance 的引用路径是否可解析"""
    issues = []
    # 尝试从项目根目录到中央库的相对路径
    expected = "../central-governance"
    test_path = (project_dir / expected).resolve()
    if not test_path.exists():
        issues.append(f"引用路径 {expected} 不可达（期望位置: {test_path}）")
    return issues


def main():
    parser = argparse.ArgumentParser(description="项目治理健康检查")
    parser.add_argument("--project-dir", required=True, help="项目根目录")
    parser.add_argument("--project-name", default=None,
                        help="注册名（默认取 --project-dir 的目录名）。worktree 检出、临时克隆、"
                             "改名检出等「目录名 ≠ 注册名」时必须显式指定，否则假报「未注册」（I-032）")  # noqa: E501 —— 长表达式/字符串不可安全折行
    parser.add_argument("--fix", action="store_true", help="自动修复")
    parser.add_argument("--verbose", action="store_true", help="详细输出")
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    if not project_dir.is_dir():
        print(f"❌ 路径不存在: {project_dir}", file=sys.stderr)
        sys.exit(1)

    # 找中央治理库（从项目上级目录查找）
    central_gov = None
    for parent in [project_dir.parent, project_dir.parent.parent]:
        candidate = parent / "central-governance"
        if (candidate / "README.md").exists():
            central_gov = candidate
            break

    if not central_gov:
        print("⚠️ 未找到中央治理库（../central-governance/）")
        central_gov = project_dir.parent / "central-governance"

    print(f"📋 治理健康检查: {args.project_name or project_dir.name}")
    if args.project_name and args.project_name != project_dir.name:
        print(f"   （目录名 `{project_dir.name}` 与注册名不同，按 --project-name 判定）")
    print(f"   中央库: {central_gov}\n")

    all_issues = []
    all_issues.extend(check_agents_md(project_dir, str(central_gov)))
    all_issues.extend(check_gov_md(project_dir))
    all_issues.extend(check_graphifyignore(project_dir))
    all_issues.extend(check_registration(project_dir, str(central_gov), args.project_name))
    all_issues.extend(check_ref_path(project_dir, str(central_gov)))

    print(f"{'='*50}")
    if not all_issues:
        print("✅ 全部通过")
        return 0
    else:
        print(f"⚠️ 发现 {len(all_issues)} 个问题:")
        for issue in all_issues:
            print(f"   • {issue}")
        if args.fix:
            print("\n🔧 修复模式未实现——请根据提示手动修复")
        return 1


if __name__ == "__main__":
    sys.exit(main())
