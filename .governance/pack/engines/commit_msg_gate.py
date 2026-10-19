"""commit_msg_gate — commit-msg 链门禁逻辑（DOC-031 §7 第 3b 步 + 增补 B3）。

两个职责（E6 联动 + B3 回归声称闸）：
①skip-log ↔ 台账对账（要件⑤时序的读侧）：读 skip-log 节逐条比对
  review-ledger 节——某 gate 被跳过但台账中无该 gate 的任何事件 = 孤儿
  豁免（跳过了门却没在审核台账留任何对应记录），逐条列出供阻断/追责。
②回归声称闸：message 含回归修复声称（fix/修复/修正）而暂存 diff 无
  tests/ 或 *test* 文件改动 → 拒绝提交并提示"回归声称必须附测试"；
  HOOKS_SKIP 可豁免但由 hook-runner 写 skip-log（豁免留痕在时序上游）。

依赖纪律：engines.lib（gate_contract/ledger）；一切契约违反 raise
gc.ContractError，接线层（本模块 main + bash 包装脚本）单点归 exit 2。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.lib import ledger
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[1])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.lib import ledger

# 回归修复声称词（首行匹配；审核单11-03：IGNORECASE 封 "Fix:" 大小写
# 绕过；覆盖 fix/fixed/fixes/fixing 词形；词边界防 fixture/prefix 误伤）
FIX_CLAIM_RE = re.compile(r"\bfix(?:ed|es|ing)?\b|修复|修正", re.IGNORECASE)


def first_line(message: str) -> str:
    """消息首行（跳过注释行与空行——与 commit-msg-check.sh 同口径）。"""
    for ln in message.splitlines():
        s = ln.strip()
        if s and not s.startswith("#"):
            return s
    return ""


def has_regression_claim(line: str) -> bool:
    """是否含回归修复声称。Merge/Revert 自动提交不算声称。"""
    if re.match(r"^(Merge|Revert)\b", line):
        return False
    return bool(FIX_CLAIM_RE.search(line))


_TEST_BASENAME_RE = re.compile(r"(^test[_.]|[_.]test(\.|$)|\.test\.)",
                               re.IGNORECASE)


def is_test_path(path: str) -> bool:
    """结构判定（审核单11-07）：首段为 tests/ 目录，或 basename 命中
    test 命名形态（test_x.py / x.test.ts / foo_test.py）——封
    attest.py / fastest.py 这类子串误配。"""
    p = path.replace("\\", "/")
    if p.lower().startswith("tests/") or p.lower() == "tests":
        return True
    return bool(_TEST_BASENAME_RE.search(Path(p).name))


def staged_paths(repo_root: Path) -> list[str]:
    """暂存文件清单（git diff --cached --name-only；非 git 仓 = 契约异常
    ——门禁对"无法取证"不许静默放行）。"""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--cached", "--name-only"],
            capture_output=True, text=True, check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise gc.ContractError(
            f"git diff --cached 失败：{exc.stderr.strip()}") from exc
    except OSError as exc:
        raise gc.ContractError(f"git 不可执行：{exc}") from exc
    return [ln for ln in out.splitlines() if ln.strip()]


def check_fix_claim(line: str, staged: list[str]) -> dict:
    """回归声称闸：声称而暂存无测试改动 → ContractError（阻断提交）。
    返回 {claim, test_files} 供报告。"""
    claim = has_regression_claim(line)
    test_files = [p for p in staged if is_test_path(p)]
    if claim and not test_files:
        raise gc.ContractError(
            "回归声称必须附测试：message 含修复声称（fix/修复/修正）但"
            "暂存 diff 无 tests/ 或 *test* 文件改动。补测试后重新提交，"
            "或 HOOKS_SKIP=commit-msg-claims 豁免（会写 skip-log 留痕）")
    return {"claim": claim, "test_files": test_files}


def reconcile_skiplog(skiplog_entries: list[dict],
                      review_entries: list[dict]) -> list[dict]:
    """孤儿豁免对账：skip-log 每条 gate 在 review-ledger 无精确同名事件
    （filter_by_gate 全词精确匹配口径）→ 孤儿，返回 [{gate, ts, reason}]。

    P1-6（DOC-091 批 3）：`profile:` 前缀 gate 是**机制性短路**——由
    hook-runner 的 docs 子集自动写入（`gate=profile:<name>`），对应的
    review-ledger 事件集里不存在同名门禁（它是"这步没跑"的留痕，不是
    检查器），故不参与孤儿对账；否则每次 docs-only 提交都会被 commit-msg
    拦下。`engines/lib/ledger.py` 不改（对账判据留在本模块）。
    """
    orphans = []
    for e in skiplog_entries:
        gate = e.get("gate")
        if not isinstance(gate, str) or not gate.strip():
            raise gc.ContractError(
                f"skip-log 条目 gate 字段缺失/非法：{e!r}")
        if gate.startswith("profile:"):
            continue
        if not ledger.filter_by_gate(review_entries, gate):
            orphans.append({"gate": gate, "ts": e.get("ts"),
                            "reason": e.get("reason")})
    return orphans


def runtime_fallback_note(repo_root: Path) -> list[str]:
    """运行时台账中**确实回退了主检出**的节清单（ENV-INHERENT 可见化）。

    回退是设计行为（gitignored 账本不随 worktree checkout 携带），但不得静默：
    返回节名清单供上层打印一行 `ℹ️ [ENV-INHERENT]` 说明。
    """
    notes: list[str] = []
    for section in (ledger.SECTION_SKIP_LOG, ledger.SECTION_REVIEW_LEDGER):
        _, used = ledger.read_runtime_section(repo_root, section)
        if ledger.fallback_used(repo_root, section, used):
            notes.append(section)
    return notes


def run_checks(repo_root: Path, message: str, skip_reconcile: bool = False
               ) -> dict:
    """完整 commit-msg 门禁：声称闸 +（可选）孤儿豁免对账。
    返回 {first_line, claim, test_files, orphan_skips, ledger_fallbacks}。

    台账读取走 `ledger.read_runtime_section`（读侧回退主检出，
    TK-central-governance-0052）：linked worktree 内 gitignored 的
    review-ledger 缺失不再被误读成「空账」。
    """
    line = first_line(message)
    claim_info = check_fix_claim(line, staged_paths(repo_root))
    orphans: list[dict] = []
    fallbacks: list[str] = []
    if not skip_reconcile:
        skiplog, _ = ledger.read_runtime_section(
            repo_root, ledger.SECTION_SKIP_LOG)
        if skiplog:
            review, _ = ledger.read_runtime_section(
                repo_root, ledger.SECTION_REVIEW_LEDGER)
            orphans = reconcile_skiplog(skiplog, review)
            fallbacks = runtime_fallback_note(repo_root)
    return {"first_line": line, **claim_info, "orphan_skips": orphans,
            "ledger_fallbacks": fallbacks}


def main(argv: list[str] | None = None) -> int:
    """CLI（bash 包装脚本调用）：exit 0 过 / 1 实红 / 2 契约错误。"""
    ap = argparse.ArgumentParser(description="commit-msg 门禁（3b/B3）")
    ap.add_argument("--repo", required=True, help="仓库根")
    ap.add_argument("--msg-file", required=True, help="commit 消息文件")
    ap.add_argument("--skip-reconcile", action="store_true",
                    help="跳过孤儿豁免对账（无台账项目显式声明用）")
    args = ap.parse_args(argv)
    try:
        try:
            message = Path(args.msg_file).read_text(encoding="utf-8")
            staged = staged_paths(Path(args.repo))
        except OSError as exc:
            raise gc.ContractError(f"输入不可读：{exc}") from exc
    except gc.ContractError as exc:
        # 取证失败/输入不可读 = 配置错误 → error 语义
        print(f"❌ commit-msg-claims: {exc}", flush=True)
        return gc.EXIT_ERROR
    try:
        claim_info = check_fix_claim(first_line(message), staged)
    except gc.ContractError as exc:
        # 声称违规 = 实红（可由操作者补测试修复），非引擎错误
        print(f"❌ commit-msg-claims: {exc}", flush=True)
        return gc.EXIT_FAIL
    orphans: list[dict] = []
    fallbacks: list[str] = []
    if not args.skip_reconcile:
        repo = Path(args.repo)
        try:
            skiplog, _ = ledger.read_runtime_section(
                repo, ledger.SECTION_SKIP_LOG)
            if skiplog:
                review, _ = ledger.read_runtime_section(
                    repo, ledger.SECTION_REVIEW_LEDGER)
                orphans = reconcile_skiplog(skiplog, review)
                fallbacks = runtime_fallback_note(repo)
        except gc.ContractError as exc:
            print(f"❌ commit-msg-claims: {exc}", flush=True)
            return gc.EXIT_ERROR
    if fallbacks:
        # 回退是设计行为（gitignored 账本不随 worktree checkout 携带），但必须
        # 可见——否则审核员会把它当成"台账被改了"的真实回归（TK-0052）。
        print(f"ℹ️ [ENV-INHERENT] .governance 运行时台账在 linked worktree 内不完整，"
              f"已回退主检出读取：{', '.join(fallbacks)}", flush=True)
    if orphans:
        print("❌ commit-msg-claims: 孤儿豁免（skip-log 有跳过、审核台账无对应事件）：")
        for o in orphans:
            print(f"   gate={o['gate']} ts={o['ts']} reason={o['reason']}")
        print("   处置：在审核台账补记该次豁免的裁定，或撤销该 skip 条目")
        return gc.EXIT_FAIL
    print(json.dumps({"first_line": first_line(message), **claim_info,
                      "orphan_skips": [], "ledger_fallbacks": fallbacks},
                     ensure_ascii=False, sort_keys=True))
    return gc.EXIT_PASS


if __name__ == "__main__":
    sys.exit(main())
