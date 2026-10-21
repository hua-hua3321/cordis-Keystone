#!/usr/bin/env python3
# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
# ============================================================
# 来源：提取自 envoytask（2026-08-22）—— 归属：套 A 通用规则配套脚本
# 用途：ts-js 项目 pre-commit 任务规划校验（五要素 + 拷问摘要 + 证据指针）
# 真源：本文件是 central-governance 唯一真源，项目侧 scripts/check-task-plan.py 是副本
# 常量：从 .governance/wiring-constants.json 读取（单一事实源，勿在脚本硬编码）
# 同步：bootstrap --copy-scripts 部署；check-sync.py 检查副本一致
# ============================================================
"""任务规划强制校验（单元五要素 + wiring-audit v2 拷问摘要 + 证据指针 + 状态转换）。

校验 TASK_DIR/wt-*.md 中【未完成】（状态头含 🚧 计划 / 进行中 / 执行中）的任务文件：
  单元五要素（结构层）——任何未完成任务都要有：
    1. 目标（- **目标**）
    2. 范围（- **范围**）
    3. 实现方案（- **实现方案**——多候选对比 + 选优）
    4. 验证标准（- **验证标准**）
    5. 接线对账表（- **接线对账表** + '## 接线对账表'）
  拷问摘要（wiring-audit v2，承接 Q6-Q17）——含接线关键词的任务才强制：
    - 「## 拷问摘要」小节存在
    - required_audit_summary 全部 Q 锚点存在（当前 Q6/Q12/Q13/Q14/Q15/Q16/Q17）（即使不适用也必须显式声明）
    - 证据指针：required_audit_summary 全部 Q 锚点的"依据"行必须含至少一个文件路径模式
      ——逼 agent 真去看代码，防止"从后置项倒推填"
  状态转换检查（规划期拷问时机）：
    - 状态切到"执行中"时，若含接线关键词，拷问摘要必填项必须已带证据指针

已完成（✅）文件为历史记录，不强制（避免回改 churn）。

常量来源：本文件所有校验常量从 .governance/wiring-constants.json 读取
（单一事实源 = central-governance/templates/review-gate/wiring-constants.json）。
禁止在本文件硬编码同名常量——改了 json 才算改了规则。

用法：
  python3 scripts/check-task-plan.py                # 校验全部 wt-*.md
  python3 scripts/check-task-plan.py <file>...      # 仅校验指定文件（钩子用）

退出码：0 = 通过；1 = 有未完成文件缺要素（阻断提交）。
"""
import json
import re
import sys
from pathlib import Path

# ── 常量加载（单一事实源：项目仓 .governance/wiring-constants.json）──
# 2026-09-18 起脚本经**软链**部署到项目（bootstrap --copy-scripts），脚本真实位置
# 在中央库 ⇒ `__file__` 锚点会指错仓（曾实测：经软链执行时去中央库找常量文件）。
# 故项目根改从**运行时 cwd 的 git 根**解析（git hooks 的 cwd＝被提交的仓）；
# 无 git 根时回落中央仓根（scripts/shared/ts-js/ 上溯 3 级；复核 N6 订正层级）。
# 找不到 = 未部署，给出清晰错误（不静默 fallback，避免双份定义）。


def _detect_repo_root() -> Path:
    import subprocess
    try:
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True,
        ).stdout.strip()
        if root:
            return Path(root)
    # Arm-K 刻意降级：无 git/非仓环境，回落脚本锚点（正常提交流程走不到此分支）
    except (OSError, subprocess.SubprocessError) as _exc:
        print(f"[task-plan-check] ⚠️ git 根解析失败（{_exc}），回落脚本位置推导", file=sys.stderr)
    # 兜底：本真源位于 <central>/scripts/shared/ts-js/ ⇒ 上溯 3 级到中央仓根
    # （复核 N6：原 .parent.parent 只到 shared/，必然找不到常量文件）
    return Path(__file__).resolve().parents[3]


REPO_ROOT = _detect_repo_root()
CONSTANTS_PATH = REPO_ROOT / ".governance" / "wiring-constants.json"


def _load_constants() -> dict:
    if not CONSTANTS_PATH.exists():
        print(
            f"[task-plan-check] ❌ 找不到常量文件 {CONSTANTS_PATH}。",
            "项目侧应由 bootstrap 软链部署到 .governance/wiring-constants.json"
            "（真源 central-governance/templates/review-gate/wiring-constants.json）。",
            file=sys.stderr,
        )
        sys.exit(1)
    try:
        with open(CONSTANTS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[task-plan-check] ❌ 常量文件解析失败: {e}", file=sys.stderr)
        sys.exit(1)


C = _load_constants()

REQUIRED_ELEMENTS = [(item["name"], item["marker"]) for item in C["required_elements"]]
REQUIRED_AUDIT_SUMMARY = [(item["name"], item["marker"]) for item in C["required_audit_summary"]]
WIRING_KEYWORDS = re.compile(C["wiring_keywords"])
EVIDENCE_POINTER = re.compile(C["evidence_pointer"])
INCOMPLETE = re.compile(C["incomplete"])
EXECUTING = re.compile(C["executing"])

DEFAULT_GLOB = C.get("default_glob", "meta/tasks/wt-*.md")
TASK_DIR = C.get("task_dir", "meta/tasks")


def _extract_audit_section(text: str) -> str:
    """提取拷问摘要小节的文本（从 ## 拷问摘要 到下一个 ## 或文件尾）。"""
    m = re.search(r"## 拷问摘要.*?(?=\n## |\Z)", text, re.DOTALL)
    return m.group(0) if m else ""


def _q_has_evidence(audit_text: str, q_label: str) -> bool:
    """检查某项 Q 的内容里是否含证据指针。按行提取：从 '- **Q6' 行到下一个 '- **Q' 行。"""
    lines = audit_text.split("\n")
    block_lines = []
    capturing = False
    for line in lines:
        if line.lstrip().startswith("- **" + q_label):
            capturing = True
            block_lines.append(line)
            continue
        if capturing:
            # 遇到下一个 '- **Q' 开头就停
            if re.match(r"\s*- \*\*Q\d", line):
                break
            block_lines.append(line)
    block = "\n".join(block_lines)
    if not block:
        return False
    # "依据"行必须含证据指针
    if "依据" not in block:
        return False
    return bool(EVIDENCE_POINTER.search(block))


def check_file(path: Path) -> list[str]:
    """返回缺失要素列表；空 = 通过。已完成文件返回 []（跳过）。"""
    text = path.read_text(encoding="utf-8")
    head = text[:500]
    if not INCOMPLETE.search(head):
        return []  # 已完成/无状态头——不强制
    missing = [name for name, marker in REQUIRED_ELEMENTS if marker not in text]
    is_wiring = bool(WIRING_KEYWORDS.search(text))
    if is_wiring:
        # 第一层：小节 + 必填锚点存在
        # Q 锚点按骨架形态（加粗行）判定——裸子串会被散文提及掩盖（F6 事故）
        missing += [name for name, marker in REQUIRED_AUDIT_SUMMARY
                    if (marker if not marker.startswith("Q") else "- **" + marker) not in text]
        # 第二层：证据指针——required_audit_summary 全部 Q 锚点的"依据"行必须含文件路径/行号
        audit = _extract_audit_section(text)
        if audit:
            is_executing = bool(EXECUTING.search(head))
            # 执行中状态：必填项必须已带证据指针（规划期拷问已完成的物证）
            # 计划状态：只提醒，不阻断（允许边规划边补，但执行前必须齐）
            # 必填 Q 清单单点定义于 wiring-constants.json（required_audit_summary），
            # 此处派生，禁硬编码（十五问升级漏 Q15 的事故：副本领先真源）
            for q in [m for _, m in REQUIRED_AUDIT_SUMMARY if m.startswith("Q")]:
                if q in audit and not _q_has_evidence(audit, q):
                    if is_executing:
                        missing.append(f"{q}缺证据指针（依据行须含file:line/测试名/grep输出，证明真看过代码）")
                    # 计划状态不阻断，避免卡住刚开始规划的任务
    return missing


def main(argv: list[str]) -> int:
    if argv:
        files = [Path(a) for a in argv if Path(a).exists()]
    else:
        files = sorted(Path(TASK_DIR).glob("wt-*.md"))
    if not files:
        print(f"[task-plan-check] 无任务文件（{TASK_DIR}/wt-*.md），跳过")
        return 0

    failures = 0
    for f in files:
        missing = check_file(f)
        if missing:
            failures += 1
            missing_text = ", ".join(missing)
            print(
                f"❌ {f.name}: 未完成状态但缺要素——{missing_text}"
                f"（参考 {TASK_DIR}/TEMPLATE.md + .governance/skills/wiring-audit/SKILL.md）"
            )
    if failures:
        print(f"[task-plan-check] ❌ {failures} 个任务文件缺要素，阻断提交")
        return 1
    print(f"[task-plan-check] ✅ {len(files)} 个任务文件要素齐备")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
