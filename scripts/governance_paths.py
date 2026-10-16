#!/usr/bin/env python3
"""governance_paths — 治理路径取值 + 外部依赖自检（doctor）。

用法：
  python3 scripts/governance_paths.py            # 打印全部已知路径
  python3 scripts/governance_paths.py <key>      # 只打印指定 key 的绝对路径
  python3 scripts/governance_paths.py rel <相对路径>  # 项目根相对 → 绝对
  python3 scripts/governance_paths.py doctor     # 外部依赖失效面自检（TK-envoytask-0002）

已知 key：repo_root / governance / engines_mirror / gates_yaml /
baselines / last_knip / central_root / central_engines。
部署形态：各项目**拷贝一份**（非软链——路径自判定不依赖仓间相对位置），
真源在中央库 scripts/。

doctor（选项 B）：软链形态保留单一事实源，但隔离检出下钩子/技能/17 问
会静默失效——本子命令一眼报出「当前检出下哪些治理能力失效」，退出码非 0
= 存在失效面。前置条件声明见 dsh-harness/FUNCTION-MANUAL.md。
"""
import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path


def _find_repo_root(start: Path) -> Path:
    """仓根自判定（WB 勘误后 robust 版；TK-sharpautocode-0020 修正）：
    从脚本所在位置向上收集全部含 .git 的候选仓根，分层择优——
    ①首选：.git + .governance + AGENTS.md 三标记齐备的**最内层**
      （TK-sharpautocode-0020：linked worktree 的 .git 为**文件**、
      三标记齐备，旧口径取最外层会把 gates 引擎/基线指回主检出；
      取最内层后 worktree 内调用正确返回 worktree 根本身。
      嵌套 vendored 仓通常无三标记组合 ⇒ 取最内层同样免疫）；
    ②兜底：最外层 .git 候选（无三标记场景，语义不变）；
    ③保守回退：旧口径 parent.parent。
    深度无关 + 嵌套仓免疫（vendored 内层仓无治理标记，不会伪装成仓根）。"""
    cands = [c for c in [start] + list(start.parents) if (c / ".git").exists()]
    if not cands:
        return start.parents[1] if len(start.parents) > 1 else start
    full = [c for c in cands
            if (c / ".governance").is_dir() and (c / "AGENTS.md").is_file()]
    if full:
        return full[0]  # 最内层三标记齐备者
    return cands[-1]  # 兜底最外层 .git


def _find_central_root(start: Path, repo: Path | None = None) -> Path | None:
    """central_root 定位（TK-central-governance-0051① + R3 P1 收窄）：
    显式注入 > 标记探测 > 同级目录名探测 > 目录名上溯；皆未命中 → 返回 None。

    优先级：
      ① 环境变量 CENTRAL_GOVERNANCE_ROOT 显式注入（部署/测试最可靠）；
      ② 向上找含 templates/AGENTS-clauses-canonical.md 的仓根（中央库标记）；
      ③ 同级探测 <repo>/../central-governance（真实部署拓扑：兄弟目录，
         R3 P1 兜底——按目录名从项目内上溯永远到不了同级）；
      ④ 目录名 "central-governance" 上溯（兼容旧路径布局）。"""
    import os
    env = os.environ.get("CENTRAL_GOVERNANCE_ROOT")
    if env:
        cand = Path(env).expanduser().resolve()
        if (cand / "templates" / "AGENTS-clauses-canonical.md").is_file():
            return cand
        return None  # 显式注入但标记不符 = 配置错误，交调用方红
    # ② 标记探测
    for c in [start] + list(start.parents):
        if (c / "templates" / "AGENTS-clauses-canonical.md").is_file():
            return c
    # ③ 同级探测（兄弟部署形态兜底）
    if repo is not None:
        sib = repo.parent / "central-governance"
        if sib.is_dir():
            return sib
    # ④ 目录名上溯（旧口径兼容）
    c = start
    while c.name != "central-governance" and c != c.parent:
        c = c.parent
    return c if c.name == "central-governance" else None


def build_paths() -> dict:
    # 仓根自判定（深度无关）
    repo = _find_repo_root(Path(__file__).resolve())
    gov = repo / ".governance"
    central = _find_central_root(Path(__file__).resolve(), repo=repo)
    # R3 P1（0050+0051）：失败只收窄到 central_root/central_engines 两键——
    # 拷贝部署形态（项目侧副本，无中央标记/目录名不同/无环境注入）此前
    # 直接 SystemExit(3)，连 repo_root/governance 都拿不到（fail-loud 打断
    # 全部消费面）。现：central 两键标 unavailable（None），其余照常输出，
    # 退出码 0；central 缺失细节由 main 层 stderr 告警。
    return {
        "repo_root": str(repo),
        "governance": str(gov),
        "engines_mirror": str(gov / "engines"),
        "gates_yaml": str(gov / "gates.yaml"),
        "baselines": str(gov / "baselines"),
        "last_knip": str(gov / "last-knip.json"),
        "central_root": str(central) if central else None,
        "central_engines": str(central / "engines") if central else None,
    }


def _doctor_hook_surface(repo: Path, central: Path | None) -> list[str]:
    """钩子外链面：.git/hooks/{pre-commit,commit-msg} 是否可达可执行。

    未安装 = 能力不可用（P1-1：不得假绿为 OK）；central 可发现时记 FAIL MISS。
    """
    fails: list[str] = []
    hooks_dir = repo / ".git" / "hooks"
    for name in ("pre-commit", "commit-msg"):
        hook = hooks_dir / name
        if not (hook.exists() or hook.is_symlink()):
            fails.append(f"FAIL hook:{name} 未接入（.git/hooks/{name} 不存在）"
                         f"——治理钩子能力在当前检出下不可用")
            continue
        if hook.is_symlink():
            try:
                target = hook.resolve(strict=True)
            except OSError:
                fails.append(f"FAIL hook:{name} 软链断链 → {os.readlink(hook)}"
                             f"（central hooks/hook-runner.sh 不可达，钩子失效）")
                continue
            if not os.access(target, os.R_OK):
                fails.append(f"FAIL hook:{name} 目标不可读 → {target}")
                continue
        elif not os.access(hook, os.X_OK):
            fails.append(f"FAIL hook:{name} 实体钩子不可执行 → {hook}")
            continue
    return fails


def _doctor_skill_surface(repo: Path, central: Path | None) -> list[str]:
    """技能软链面：.governance/skills/* 可读性，重点 wiring-audit 17 问。

    实体目录不得逃逸（P1-2，与 TK-0026 同族）：中央分发技能名一律检内容；
    仅非分发名的实体目录可跳过。skills 缺失 = 能力不可用。
    """
    distributed = {"wiring-audit", "doc-review-pipeline"}
    fails: list[str] = []
    skills_dir = repo / ".governance" / "skills"
    if not skills_dir.is_dir():
        fails.append("FAIL skill:.governance/skills 未接入——技能包能力不可用")
        return fails
    names = {p.name for p in skills_dir.iterdir()}
    if "wiring-audit" not in names:
        fails.append("FAIL skill:wiring-audit 未接入——17 问拷问能力不可用")
    for skill in sorted(skills_dir.iterdir()):
        is_dist = skill.name in distributed
        if skill.is_dir() and not skill.is_symlink() and not is_dist:
            continue  # 项目自有技能目录（非中央分发名）不判
        if skill.is_symlink():
            try:
                skill.resolve(strict=True)
            except OSError:
                fails.append(f"FAIL skill:{skill.name} 软链断链 → {os.readlink(skill)}"
                             f"（中央技能包不可达）")
                continue
        # wiring-audit：17 问真源可读性（实体目录同样必检，P1-2）
        if skill.name == "wiring-audit":
            sk = skill / "SKILL.md"
            try:
                text = sk.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                fails.append(f"FAIL wiring-audit:17问不可读（SKILL.md 打开失败：{e}）")
                continue
            qs = set(re.findall(r"\*\*Q(\d{1,2})\b|### Q(\d{1,2})\b", text))
            found = {int(a or b) for a, b in qs}
            need = set(range(6, 18))
            if not need.issubset(found):
                missing = sorted(need - found)
                fails.append(
                    f"FAIL wiring-audit:17问不完整（缺 Q{missing}；"
                    f"真源 templates/review-gate/SKILL.md.tpl 经软链应可读）")
    return fails


def _doctor_engines_surface(repo: Path, central: Path | None) -> list[str]:
    """engines 镜像面：.governance/engines 非空可读。"""
    fails: list[str] = []
    mirror = repo / ".governance" / "engines"
    if not mirror.exists():
        fails.append(f"FAIL engines_mirror 未接入 → {mirror}（引擎镜像能力不可用）")
        return fails
    if not mirror.is_dir():
        fails.append(f"FAIL engines_mirror 非目录 → {mirror}")
        return fails
    entries = [p for p in mirror.iterdir() if not p.name.startswith(".")]
    if not entries:
        fails.append(f"FAIL engines_mirror 空目录 → {mirror}（镜像未落地）")
        return fails
    broken = [p.name for p in entries
              if p.is_symlink() and not p.exists()]
    if broken:
        fails.append(f"FAIL engines_mirror 断链成员 → {broken}")
    return fails


# 可选依赖包探针表（I-092 / TK-central-governance-0085）：(import 名, pip 名)。
# pyproject [project.optional-dependencies] 分组必须与此表同口径——
# 由 tests/test_governance_doctor.py T13 锁住，缺一边即红。
DOCTOR_PACKAGE_PROBES: tuple[tuple[str, str], ...] = (
    ("lxml", "lxml"),        # doc 管线：xml_lint.py / doc_gate 结构化校验
    ("mistune", "mistune"),  # doc 管线：md_to_html.py
    ("yaml", "pyyaml"),      # 测试面：test_migration_example.py（import yaml）
)


def _doctor_package_surface() -> list[str]:
    """Python 包面探针（I-092）：可选依赖缺件 → FAIL 点名。

    只读 find_spec 不 import（探针只读，不触其他面）；缺件的降级姿态在各
    消费点不变，但 doctor 必须响亮——「未受检≠通过」。
    """
    fails: list[str] = []
    for import_name, pip_name in DOCTOR_PACKAGE_PROBES:
        if importlib.util.find_spec(import_name) is None:
            fails.append(
                f"FAIL python_package:{pip_name}（import {import_name}）缺件 → "
                f"python3 -m pip install {pip_name}（可选依赖，缺失按降级姿态执行；"
                f"清单真源 pyproject.toml [project.optional-dependencies]）")
    return fails


def doctor() -> int:
    """外部依赖失效面自检（TK-envoytask-0002 选项 B）。

    逐面报 OK/FAIL：central 可发现性 / 钩子外链 / 技能软链（含 wiring-audit
    17 问可读性）/ engines 镜像 / Python 包（I-092）。退出码 = 1 若任一面 FAIL。
    """
    paths = build_paths()
    repo = Path(paths["repo_root"])
    central_s = paths.get("central_root")
    central = Path(central_s) if central_s else None
    lines: list[str] = []
    fails: list[str] = []

    if central is None:
        fails.append(
            "FAIL central:central_root 不可发现（拷贝部署/隔离检出）——"
            "以下依赖面可能整体失效；需 central 面请设 "
            "CENTRAL_GOVERNANCE_ROOT=/path/to/central-governance")
    else:
        lines.append(f"OK   central:{central}")

    for surface in (_doctor_hook_surface, _doctor_skill_surface,
                    _doctor_engines_surface):
        sf = surface(repo, central)
        if sf:
            fails.extend(sf)
        else:
            name = surface.__name__.replace("_doctor_", "").replace("_surface", "")
            lines.append(f"OK   {name}")

    pkg_fails = _doctor_package_surface()
    if pkg_fails:
        fails.extend(pkg_fails)
    else:
        lines.append("OK   python_packages")

    for ln in lines:
        print(ln)
    for ln in fails:
        print(ln)
    if fails:
        print(f"[doctor] {len(fails)} 个外部依赖失效/未接入面"
              f"（治理能力在当前检出下不可用；前置条件见 FUNCTION-MANUAL）")
        return 1
    print("[doctor] 外部依赖面全部 OK（治理能力在当前检出下可用）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="治理路径取值 + 外部依赖自检（doctor）")
    ap.add_argument("key", nargs="?",
                    help="路径 key（省略则打印全部）；doctor=外部依赖自检")
    ap.add_argument("rel", nargs="?", help="可选：项目根相对路径 → 绝对路径")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.key == "doctor" and not args.rel:
        return doctor()
    paths = build_paths()
    if paths.get("central_root") is None:
        print("[governance_paths] ⚠️ central_root/central_engines unavailable："
              "无法定位 central-governance 根（拷贝部署形态下属预期）。\n"
              "  需要 central 面：设 CENTRAL_GOVERNANCE_ROOT=/path/to/central-governance。",
              file=sys.stderr)
    if args.rel:
        print(str((Path(paths["repo_root"]) / args.rel).resolve()))
        return 0
    if args.key:
        if args.key not in paths:
            print(f"未知 key：{args.key}（可用：{', '.join(paths)}；"
                  f"或 doctor 做外部依赖自检）", file=sys.stderr)
            return 2
        v = paths[args.key]
        print(v if v is not None else "[unavailable]")
        return 0
    if args.json:
        print(json.dumps(paths, ensure_ascii=False))
        return 0
    for k, v in paths.items():
        print(f"{k:16} {v if v is not None else '[unavailable]'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
