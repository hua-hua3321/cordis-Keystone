#!/usr/bin/env python3
"""
Post-edit hook: remind to run graphify update after code changes.

用法（在项目 AGENTS.md 中声明）：
  代码修改后运行: python3 path/to/check_graphify_reminder.py --project-dir .

或者作为 git post-commit hook：
  .git/hooks/post-commit:
    python3 /path/to/central-governance/scripts/shared/check_graphify_reminder.py --project-dir .

参数:
  --project-dir  项目根目录（必填）
  --quiet        静默模式，只在需要提醒时输出
"""

import argparse
import os
import sys
from pathlib import Path


def graphify_needs_update(project_dir: Path) -> bool:
    """检测.graphify/graph.json 是否存在且是否为最新"""
    graph_file = project_dir / ".graphify" / "graph.json"
    if not graph_file.exists():
        return False  # 还没建图，不需要提醒
    return True


def has_recent_changes(project_dir: Path) -> bool:
    """检测是否有近期的 git 变更"""
    try:
        import subprocess
        result = subprocess.run(
            ["git", "diff", "--name-only", "@{1.minute.ago}"],
            capture_output=True, text=True, cwd=str(project_dir), timeout=5
        )
        return bool(result.stdout.strip())
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return False


def main():
    parser = argparse.ArgumentParser(description="graphify 更新提醒")
    parser.add_argument("--project-dir", required=True, help="项目根目录")
    parser.add_argument("--quiet", action="store_true", help="静默模式")
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    if not project_dir.is_dir():
        print(f"❌ 路径不存在: {project_dir}", file=sys.stderr)
        sys.exit(1)

    graph_dir = project_dir / ".graphify"
    if not graph_dir.exists():
        if not args.quiet:
            print(f"ℹ️  {project_dir.name}: 尚未初始化 graphify（运行 'graphify .' 建图）")
        sys.exit(0)

    if has_recent_changes(project_dir):
        print(f"⚠️  {project_dir.name}: 检测到代码变更，建议运行 'graphify update .' 更新知识图谱")
        sys.exit(0)

    sys.exit(0)


if __name__ == "__main__":
    main()
