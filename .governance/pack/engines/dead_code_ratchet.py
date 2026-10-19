#!/usr/bin/env python3
"""死代码棘轮臂（dead code ratchet）——通用引擎：零引用定义只许减不许增。

解决 general 问题：重构/换实现后，旧函数没人调用了（生产不可达、仅测试或
注释提及），代码越积越多却没人敢删。本引擎用零依赖 AST 扫描找出"零引用
定义"，配合项目基线文件做**双向棘轮**：
- 新增死代码（不在基线登记内）= 红；
- 基线登记项转活/已删（棘轮可收紧却没收紧）= 红。

设计原则：**引擎与项目零耦合**。全部项目细节（生产语料 glob、基线文件
位置、语料规模下限）由 --config 指向的 YAML/JSON 声明；新项目=一份配置，
不改引擎代码。

棘轮语义（与 video 项目 Arm-B 同款，用户裁定"零依赖 AST 方案"）：
- 零引用定义集合只许减不许增——不在基线登记内的零引用定义 = FAIL；
- 基线新鲜度：基线登记项若已转活（有引用了）= 基线过期 = FAIL；
- 动态消费识别：带装饰器的定义视为注册/变换消费（如 @register 装饰器
  注册表），不进死代码候选；
- 显式豁免只走基线文件单源（键 "文件:名字"，值必须写理由），不允许默默存在。

已知宽松度（少报死方向，不破坏棘轮地板）：同名定义互算引用（跨类同名方法）、
注释/文档串提及计为引用、变量/属性级死活不在本臂范围。

性能（2026-09-18 改造，**判定语义零变更**）：语料读盘与"名字→含该名的行数"
索引各只做一次（`_corpus_lines` / `_line_hits`），单次 `dead_definitions()` 从
`O(定义数 × 语料字节)` 降到 `O(语料字节 + 定义数)`。改造前的朴素实现保留为
`_reference_hits_reference()`（deprecated，仅供测试对拍）。
**实例内语料视为不变**——与改造前语义一致（旧实现每次调用读的也是同一批文件）；
复用同一实例且语料可能已变时，须先调 `invalidate_cache()`。

配置 schema（两种形态，路径均相对"根"）：

A) 平铺配置（引擎专属配置文件，根=配置文件所在目录，可用 "root" 改指）：
{
  "root": "..",                    // 扫描根（相对配置文件；省略=配置文件目录）
  "prod_globs": ["src/*.py"],      // 生产语料 glob（相对 root）
  "baseline": "tests/dead_code_baseline.json",  // 基线（相对 root）
  "corpus_min": 100                // 语料规模下限（防空跑；省略=0 不查）
}

B) 项目注册表形态（如项目 .governance/arms.yaml，根=注册表上级目录=项目根）：
arms:
  dead-code-ratchet:
    enabled: true
    config:
      root: skills/xxx
      prod_globs: ["scripts/*.py"]
      baseline: tests/fixtures/dead_code_baseline.json
      corpus_min: 200
用法：--config <arms.yaml> --arm dead-code-ratchet

用法：
    dead_code_ratchet.py --config <cfg> --report   # 打印零引用定义清单
    dead_code_ratchet.py --config <cfg> --check    # 退出码 0=棘轮通过；1=违例

基线文件由项目人工 curated（每条必须写理由），引擎不提供 --update 自动写入
——自动写基线=把豁免变成默默存在，违反豁免唯一通道纪律。
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path


def _load_config(config_path: Path) -> dict:
    """读 YAML/JSON 配置：YAML 需要 PyYAML（不可用时报错指向 JSON 替代）。"""
    text = config_path.read_text()
    if config_path.suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError:
            raise SystemExit(
                "[dead-code-ratchet] YAML 配置需要 PyYAML；"
                "或改用 JSON 配置文件（schema 相同）")
        return yaml.safe_load(text) or {}
    return json.loads(text)


class DeadCodeRatchet:
    """零依赖 AST 死代码棘轮。用法见模块 docstring。"""

    def __init__(self, config_path: Path, arm: str | None = None):
        self.config_path = config_path.resolve()
        doc = _load_config(self.config_path)
        if arm is not None:
            # 注册表形态：项目根 = 注册表所在目录（.governance/）的上级
            entry = (doc.get("arms") or {}).get(arm)
            if entry is None:
                raise SystemExit(f"[dead-code-ratchet] 注册表中无臂 {arm!r}")
            if not entry.get("enabled"):
                raise SystemExit(f"[dead-code-ratchet] 臂 {arm!r} 未注册启用"
                                 "（enabled: false）——先在注册表登记")
            cfg = entry.get("config") or {}
            base = self.config_path.parent.parent
        else:
            cfg = doc
            base = self.config_path.parent
        self.root = (base / cfg.get("root", ".")).resolve()
        self.prod_globs = list(cfg.get("prod_globs") or [])
        self.baseline_path = self.root / cfg["baseline"]
        self.corpus_min = int(cfg.get("corpus_min", 0))
        # 性能缓存（lazy）：语料行 + 命中索引。见 _corpus_lines / _line_hits。
        # 不变量：实例生命周期内语料视为不变（改造前每次调用读的也是同一批
        # 文件；基线更新由项目人工 curated，不经引擎写盘）。
        self._corpus_cache: list[tuple[str, int, str]] | None = None
        self._hits_index: (tuple[dict[str, int],
                                 dict[tuple[str, int, str], int]] | None) = None

    def invalidate_cache(self) -> None:
        """显式丢弃语料行缓存与命中索引。

        只在"实例复用 + 语料可能已变"的用法下需要（常驻进程反复扫描同一项目）。
        CLI 与测试都是一次性实例，无需调用。
        """
        self._corpus_cache = None
        self._hits_index = None

    # ---------------------------------------------------------------- 语料
    def prod_files(self) -> list[Path]:
        files: list[Path] = []
        for g in self.prod_globs:
            files += sorted(self.root.glob(g))
        return files  # 含 __init__.py：re-export 引用行都在这里

    def _corpus_lines(self) -> list[tuple[str, int, str]]:
        """语料行缓存：(文件名, 行号, 行文本)。首次调用读盘，之后复用。

        改造前 `_reference_hits` 对**每个候选定义**都重读全部生产语料
        （`O(定义数 × 语料字节)`，实测 95% 的时间花在这里）；本缓存把读盘收敛
        为一次。同一批文件、同一顺序、同一内容，只是不再重读。

        键用 `f.name`（basename）——这是**既有 quirk**：不同目录下的同名文件被
        视作同一文件。**不要"修"成绝对路径**，那会改变判定结果（方案 §3.2）。
        """
        if self._corpus_cache is None:
            lines: list[tuple[str, int, str]] = []
            for f in self.prod_files():
                for i, line in enumerate(f.read_text().split("\n"), 1):
                    lines.append((f.name, i, line))
            self._corpus_cache = lines
        return self._corpus_cache

    # ---------------------------------------------------------------- 扫描
    def collect_defs(self) -> list[tuple[str, str, int, bool]]:
        """返回 (名字, 文件名, 行号, 带装饰器)。函数+类，跳过 dunder。"""
        out = []
        for f in self.prod_files():
            tree = ast.parse(f.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef)):
                    if node.name.startswith("__"):
                        continue
                    out.append((node.name, f.name, node.lineno,
                                bool(node.decorator_list)))
        return out

    def _line_hits(self) -> tuple[dict[str, int], dict[tuple[str, int, str], int]]:
        """行级命中索引：(名字 → 含该名整词的行数, (文件名,行号,名字) → 重复行数)。

        在 `_corpus_lines` 的同一趟遍历里一次建成，把每次查询降成 O(1) 查表。

        正则与 `_reference_hits_reference` **同源**（`\\b(?:名1|名2|…)\\b`，
        逐个 `re.escape`，按名字长度降序）⇒ 词边界语义逐字一致，包括 `\\b` 与
        CJK / 下划线 / 数字相邻时不命中的行为；**不引入自定义 token 化的语义
        漂移**。名字只取非装饰器候选（与 `dead_definitions` 的过滤一致）。

        为什么第二张表是**重复计数**而不是命中集合（`set`）而不是简单"减 1"：
        旧实现跳过自身行用的是 `if f.name == own_file and i == own_line`——
        按 **(basename, 行号) 的取值**跳过，因此**所有**落在该取值的行都被跳过，
        不只是当前这个文件的那一行。当两个不同目录下的同名文件（如多个
        `__init__.py`）在同一行号上**都**出现该名字时，旧实现会扣 2 次；索引式
        若只扣 1 次就**比旧实现多算一次引用**，判定结果会分叉（死代码被错判为
        活代码）。故此处按 (文件名,行号,名字) 记重复数，扣减值与旧实现逐字对齐
        ——quirk 原样保留，不"修好"（方案 §3.2）。
        """
        if self._hits_index is None:
            # 长者优先避免前缀吞并；同长按字典序，保证正则串跨进程可复现
            names = sorted({n for n, _, _, dec in self.collect_defs() if not dec},
                           key=lambda n: (-len(n), n))
            counts: dict[str, int] = dict.fromkeys(names, 0)
            line_mult: dict[tuple[str, int, str], int] = {}
            if names:
                pat = re.compile(r"\b(?:" + "|".join(map(re.escape, names))
                                 + r")\b")
                for fname, i, line in self._corpus_lines():
                    found = set(pat.findall(line))  # 每行每名只计一次
                    if not found:
                        continue
                    for n in found:
                        counts[n] += 1
                        key = (fname, i, n)
                        line_mult[key] = line_mult.get(key, 0) + 1
            self._hits_index = (counts, line_mult)
        return self._hits_index

    def _reference_hits(self, name: str, own_file: str, own_line: int) -> int:
        """名字在全生产语料的裸词引用行数，跳过自身 def/class 行（同名定义互算
        引用，少报死方向，见模块 docstring 宽松度声明）。

        索引式实现；与 `_reference_hits_reference` **逐字等价**（对任意 `name`
        成立，含不在候选集合里的名字与含正则元字符的名字——这类走参照兜底），
        由 `tests/test_dead_code_ratchet_engine.py` 的「新旧等价锁」强制。
        已知 quirk 保留：own_file 比较用 basename，且按 (basename, 行号) 取值
        整体跳过（扣减重复数而非固定 1）——见 `_line_hits`。
        """
        counts, line_mult = self._line_hits()
        if name not in counts:
            # 索引只覆盖非装饰器候选名；非候选名 / 含正则元字符的名走参照实现，
            # 保证本函数的语义不因"建了索引"而收窄（生产路径不会走到这里）。
            return self._reference_hits_reference(name, own_file, own_line)
        return counts[name] - line_mult.get((own_file, own_line, name), 0)

    def _reference_hits_reference(self, name: str, own_file: str,
                                  own_line: int) -> int:
        """【deprecated · 仅供对拍】改造前的朴素实现：每个名字重扫全文一遍。

        复杂度 `O(定义数 × 语料字节)`——video 语料（72 文件 / 26,797 行 /
        931 定义）实测单次 `dead_definitions()` ≈ 2.3 min，正是本轮改造对象。

        保留原因：tests 的「新旧等价锁」拿它当慢侧基准（方案 §4/§5）。
        **生产路径一律走 `_reference_hits`（索引式）**，本函数不参与判定，
        也刻意不消费语料缓存（否则就不是独立基准了）。
        """
        pat = re.compile(rf"\b{re.escape(name)}\b")
        hits = 0
        for f in self.prod_files():
            for i, line in enumerate(f.read_text().split("\n"), 1):
                if f.name == own_file and i == own_line:
                    continue
                if pat.search(line):
                    hits += 1
        return hits

    def dead_definitions(self) -> list[str]:
        dead = []
        for name, fname, lineno, decorated in self.collect_defs():
            if decorated:  # 装饰器=注册/变换消费（@register_xxx 等）
                continue
            if self._reference_hits(name, fname, lineno) == 0:
                dead.append(f"{fname}:{name}")
        return sorted(dead)

    def load_baseline(self) -> dict:
        return json.loads(self.baseline_path.read_text())

    # ---------------------------------------------------------------- 判定
    def check(self) -> tuple[list[str], list[str], int]:
        """返回 (基线外新死代码, 已过期基线项, 语料定义总数)。"""
        dead = self.dead_definitions()
        baseline = self.load_baseline()
        unregistered = [d for d in dead if d not in baseline]
        stale = [k for k in baseline if k not in dead]
        return unregistered, stale, len(self.collect_defs())

    def corpus_floor_violation(self, total: int) -> str | None:
        if self.corpus_min and total < self.corpus_min:
            return (f"生产定义仅 {total} 个（下限 {self.corpus_min}），"
                    "扫描范围疑似失效")
        return None


def main(argv: list[str]) -> int:
    if "--config" not in argv:
        print("usage: dead_code_ratchet.py --config <cfg> [--arm <名>] "
              "[--check|--report]")
        return 2
    cfg = Path(argv[argv.index("--config") + 1])
    arm = argv[argv.index("--arm") + 1] if "--arm" in argv else None
    engine = DeadCodeRatchet(cfg, arm=arm)
    if "--report" in argv:
        dead = engine.dead_definitions()
        for d in dead:
            print(d)
        print(f"\n{len(dead)} 个零引用定义（基线 {engine.baseline_path}）")
        return 0
    unregistered, stale, total = engine.check()
    floor = engine.corpus_floor_violation(total)
    if floor:
        print(f"[dead-code-ratchet] {floor}")
        return 1
    if unregistered or stale:
        if unregistered:
            print(f"[dead-code-ratchet] 基线外零引用定义（新死代码）"
                  f" {len(unregistered)} 处：")
            for d in unregistered:
                print("  + " + d)
        if stale:
            print(f"[dead-code-ratchet] 基线已过期（转活/已退役，须收紧）"
                  f" {len(stale)} 处：")
            for s in stale:
                print("  - " + s)
        return 1
    print(f"[dead-code-ratchet] 棘轮通过：{total} 个定义，"
          f"基线 {len(engine.load_baseline())} 条一致")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
