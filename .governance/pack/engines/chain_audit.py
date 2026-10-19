#!/usr/bin/env python3
"""业务链登记臂（chain audit）——通用引擎：申报字段 × 管线链节 消费矩阵棘轮。

解决general问题（用户裁定 2026-09-05）：上游（模板/schema）新增字段后，
下游链节（指引/闸门/提示词/翻译器/审片…）是否同步消费，靠人工重查必然漏
（历史事故：多个新字段只进单一提示词路径，提取链滞后）。本引擎把"整条业务
链"固化为配置+快照，机器逐字段逐链节比对，任何漂移精确到链节报红。

设计原则：**引擎与项目零耦合**。全部项目细节（字段发现器、链节作用域、
required 链、快照位置）由 --config 指向的 JSON 声明；新项目/新链节=新配置
条目，不改引擎代码。

配置 schema（路径均相对配置文件所在目录）：
{
  "snapshot": "tests/fixtures/chain_snapshot.json",
  "declaration_sources": [                     // 字段发现器（可扩展类型）
    {"type": "json-properties", "globs": ["schemas/*.json", ...]}
  ],
  "field_filters": {"min_length": 2},          // 字段名最短长度（默认 2，项目可调）
  "stages": [                                  // 链节声明（有序）
    {"name": "gate", "sources": [
      {"file": "scripts/x.py", "scope": "whole"},
      {"file": "scripts/y.py", "scope": "python-functions",
       "functions": ["fn_a", "fn_b"]},
      {"file": "scripts/z.py", "scope": "whole",
       "declares": {"some_field": "在该文件 fn_c 里按 KEY 表遍历后注入"},  // 显式消费申报
       "lexical_waivers": ["other_field"]}]}],                          // 词法豁免
  "required": {"some_field": ["gate", "compose"]}  // 关键字段最小链（人工 curated）
}

检测口径（三种证据，同字段同 source 优先级 declared > lexical > 无）：
1. **显式申报** `source.declares`（{字段: 理由}）：该 source 消费该字段，证据=申报
   本身——**无字面量也登记消费**（治"真消费靠巧合字面量在撑"）。理由非空必填
   （豁免/申报只走显式登记、每条可溯源；空理由 = die）。
2. **词法豁免** `source.lexical_waivers`（[字段…] 或 {字段: 理由}）：该 source 里
   该字段的**字面命中不计为证据**——治纯子串巧合（如 fieldX 命中 enumerate）。
   豁免是 **source 级**：同字段在别的 source 仍按字面判，故不会误删真消费。
3. **字面命中**（默认）：`field in 区域` 纯子串匹配，口径与旧版**逐字不变**。
   **未使用 declares/lexical_waivers 的配置检测结果与旧版完全一致**（对拍锁见
   central-governance tests/test_chain_audit_engine.py::test_default_behavior_unchanged）。

快照格式**未变**（仍是 {"chains": 字段→链节列表}），来源（declared/lexical）只进
`--report --provenance` 的人类可读报告：旧快照可读、diff 语义不漂移、无需迁移。

扩展点（新增一种发现器/作用域 = 在 EXTRACTORS/SCOPES 注册一个函数）：
- 发现器 type："json-properties"（递归收集 JSON properties 键）
- 作用域 scope："whole"（全文）|"python-functions"（AST 按函数名切片）

用法：
    chain_audit.py --config <cfg> --check    # 退出码 0=链一致；1=漂移清单
    chain_audit.py --config <cfg> --update   # 按当前实测重生成快照
    chain_audit.py --config <cfg> --report   # 打印字段×链节矩阵
    chain_audit.py --config <cfg> --report --provenance   # 矩阵+证据来源/豁免账

棘轮语义：chains 快照随 git 提交；字段/链节任何增减 → check 红 → 开发者在
同一改动里 --update 同步（审查者从 diff 直接看到链节变化）。
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

# ---------------------------------------------------------------- 发现器注册表

def _extract_json_properties(node: dict, out: list[str]) -> None:
    """递归收集 JSON 里所有名为 properties 的 dict 的键（schema 族通用：
    顶层 envelope properties 与 $defs 包裹的定义 properties 都命中）。"""
    if not isinstance(node, dict):
        return
    props = node.get("properties")
    if isinstance(props, dict):
        for key, sub in props.items():
            if key.startswith("$") or not isinstance(sub, dict):
                continue
            out.append(key)
            _extract_json_properties(sub, out)
    for v in node.values():          # 无条件继续下钻（$defs/oneOf 等包裹结构）
        _extract_json_properties(v, out)

EXTRACTORS = {
    "json-properties": lambda files: _fields_from_json(files),
}

def _fields_from_json(files: list[Path]) -> set[str]:
    fields: set[str] = set()
    for f in files:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError) as exc:
            # I-108③：声明源文件坏/不可读此前 `except Exception: continue`
            # 静默跳过 ⇒ 产出空字段集（假绿）。改显式报错，与本文件既有配置
            # 错误口径一致（SystemExit）。JSONDecodeError ⊂ ValueError。
            raise SystemExit(
                f"[chain-audit] 声明源不可读/非 JSON：{f}（{exc}）——"
                "拒绝静默产出空字段集") from exc
        out: list[str] = []
        _extract_json_properties(data, out)
        fields.update(out)
    return fields

# ---------------------------------------------------------------- 作用域注册表

def _scope_python_functions(src: str, spec: dict) -> str:
    tree = ast.parse(src)
    lines = src.split("\n")
    wanted = set(spec.get("functions") or [])
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name in wanted:
            out.append("\n".join(lines[node.lineno - 1:node.end_lineno]))
    return "\n".join(out)

SCOPES = {
    "whole": lambda src, spec: src,
    "python-functions": _scope_python_functions,
}

# ---------------------------------------------------------------- 引擎核心

class ChainAudit:
    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self.root = self.config_path.parent
        self.cfg = json.loads(self.config_path.read_text())

    def _resolve(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else (self.root / p)

    def _files(self, globs: list[str]) -> list[Path]:
        out: list[Path] = []
        for g in globs:
            out += sorted(self.root.glob(g))
        return out

    # ── source 级扩展键（declares / lexical_waivers）标准化 ────────────

    def source_declarations(self, spec: dict) -> dict[str, str]:
        """source 级显式消费申报：{字段: 理由}。理由非空必填（可溯源纪律）。"""
        raw = spec.get("declares")
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise SystemExit(
                f"[chain-audit] {spec.get('file')}: declares 必须是 {{字段: 理由}} 对象")
        out: dict[str, str] = {}
        for field, reason in raw.items():
            if not isinstance(field, str) or not field.strip():
                raise SystemExit(f"[chain-audit] {spec.get('file')}: declares 字段名非法")
            if not isinstance(reason, str) or not reason.strip():
                raise SystemExit(
                    f"[chain-audit] {spec.get('file')}: declares[{field!r}] 缺理由——"
                    "显式申报必须可溯源（写清在哪个函数/位置消费该字段）")
            out[field.strip()] = reason.strip()
        return out

    def source_waivers(self, spec: dict) -> dict[str, str]:
        """source 级词法豁免：{字段: 理由}（list 形态理由为空串）。"""
        raw = spec.get("lexical_waivers")
        if raw is None:
            return {}
        out: dict[str, str] = {}
        if isinstance(raw, list):
            for field in raw:
                if not isinstance(field, str) or not field.strip():
                    raise SystemExit(
                        f"[chain-audit] {spec.get('file')}: lexical_waivers 字段名非法")
                out[field.strip()] = ""
            return out
        if isinstance(raw, dict):
            for field, reason in raw.items():
                if not isinstance(field, str) or not field.strip():
                    raise SystemExit(
                        f"[chain-audit] {spec.get('file')}: lexical_waivers 字段名非法")
                out[field.strip()] = (reason or "").strip() if isinstance(reason, str) else ""
            return out
        raise SystemExit(
            f"[chain-audit] {spec.get('file')}: lexical_waivers 必须是列表或 {{字段: 理由}} 对象")

    def declared_fields(self) -> set[str]:
        """全部声明源的字段并集（发现器可插拔）+ 显式申报字段。

        min_length 只过滤自动发现的字段（它是给子串噪声用的）；declares 里显式
        写下的字段不受此限——显式申报即意图明确（拼错字段名会作为新字段进矩阵，
        由 --check 报红逼你看一眼，不会静默消失）。"""
        fields: set[str] = set()
        for src in self.cfg.get("declaration_sources", []):
            extractor = EXTRACTORS.get(src.get("type"))
            if extractor is None:
                raise SystemExit(f"[chain-audit] 未知发现器类型：{src.get('type')!r}")
            fields |= extractor(self._files(src.get("globs") or []))
        min_len = int(self.cfg.get("field_filters", {}).get("min_length", 2))
        return {f for f in fields if len(f) >= min_len} | self.declared_by_source_fields()

    def declared_by_source_fields(self) -> set[str]:
        """全部 source 的 declares 键并集（不受 min_length 过滤）。"""
        out: set[str] = set()
        for stage in self.cfg.get("stages", []):
            for spec in stage.get("sources", []):
                out |= set(self.source_declarations(spec))
        return out

    # ── 链节消费面（区域 / 豁免 / 申报一次算好，供矩阵与报告共用）─────

    def _stage_view(self) -> list[dict]:
        """逐 stage：区域口径与旧版 stage_regions 逐字一致（"\\n".join(各 source)）。"""
        view: list[dict] = []
        for stage in self.cfg.get("stages", []):
            parts: list[str] = []
            waivers: list[dict[str, str]] = []
            declares: list[dict[str, str]] = []
            files: list[str] = []
            for spec in stage.get("sources", []):
                path = self._resolve(spec["file"])
                src = path.read_text() if path.exists() else ""
                scope_fn = SCOPES.get(spec.get("scope", "whole"))
                if scope_fn is None:
                    raise SystemExit(f"[chain-audit] 未知作用域：{spec.get('scope')!r}")
                parts.append(scope_fn(src, spec))
                waivers.append(self.source_waivers(spec))
                declares.append(self.source_declarations(spec))
                files.append(spec["file"])
            view.append({"name": stage["name"], "parts": parts,
                         "region": "\n".join(parts), "waivers": waivers,
                         "declares": declares, "files": files})
        return view

    def stage_regions(self) -> dict[str, str]:
        return {v["name"]: v["region"] for v in self._stage_view()}

    def stage_order(self) -> list[str]:
        return [s["name"] for s in self.cfg.get("stages", [])]

    def consumption_map(self) -> dict[str, dict[str, str]]:
        """字段 → 链节 → 证据来源（"declared" | "lexical"）。

        口径：词法命中（受 source 级豁免削减）先算，declares 后覆盖为 declared
        ——同字段同 source 既申报又命中时，证据记为申报（更强的显式证据）。"""
        names = self.declared_fields()
        out: dict[str, dict[str, str]] = {}
        for v in self._stage_view():
            entry: dict[str, str] = {}
            has_waivers = any(v["waivers"])
            for field in names:
                if has_waivers:
                    hit = any(field in part and field not in waiver
                              for part, waiver in zip(v["parts"], v["waivers"]))
                else:
                    hit = field in v["region"]      # 旧口径逐字保留（默认路径）
                if hit:
                    entry[field] = "lexical"
            for declare in v["declares"]:
                for field in declare:
                    entry[field] = "declared"
            out[v["name"]] = entry
        return out

    def waived_hits(self) -> list[str]:
        """实际被豁免压掉的字面命中（只报真生效的）——豁免账，用于报告可溯源。"""
        out: list[str] = []
        for v in self._stage_view():
            for part, waiver, spec_file in zip(v["parts"], v["waivers"], v["files"]):
                for field in sorted(waiver):
                    if field in part:
                        out.append(f"{field} @ {v['name']}（{spec_file}）")
        return out

    def stale_waivers(self) -> list[str]:
        """空转豁免：该 source 已无此字段字面命中（豁免已无对象）。

        只作报告提示，不进 diff——棘轮只咬证据变化，配置卫生走 --provenance 报告。"""
        out: list[str] = []
        for v in self._stage_view():
            for part, waiver, spec_file in zip(v["parts"], v["waivers"], v["files"]):
                for field in sorted(waiver):
                    if field not in part:
                        out.append(f"{field} @ {v['name']}（{spec_file}）")
        return out

    def declarations(self) -> list[str]:
        """显式申报账：字段 @ 链节（文件）← 理由。"""
        out: list[str] = []
        for v in self._stage_view():
            for declare, spec_file in zip(v["declares"], v["files"]):
                for field in sorted(declare):
                    out.append(f"{field} @ {v['name']}（{spec_file}）：{declare[field]}")
        return out

    def detect_matrix(self) -> dict[str, list[str]]:
        """字段 → 实测消费链节列表。零消费字段不入矩阵（死活归接线守卫管）。"""
        consumed = self.consumption_map()
        order = self.stage_order()
        matrix: dict[str, list[str]] = {}
        for field in sorted(self.declared_fields()):
            hits = [stage for stage in order if field in consumed[stage]]
            if hits:
                matrix[field] = hits
        return matrix

    def snapshot_path(self) -> Path:
        return self._resolve(self.cfg["snapshot"])

    def load_snapshot(self) -> dict:
        p = self.snapshot_path()
        return json.loads(p.read_text()) if p.exists() else {"chains": {}}

    def diff(self, current: dict[str, list[str]],
             snapshot: dict | None = None) -> list[str]:
        """漂移清单：新增字段/新增链节/链节消失/字段消亡/required 断裂。"""
        snapshot = snapshot if snapshot is not None else self.load_snapshot()
        problems: list[str] = []
        base: dict[str, list[str]] = snapshot.get("chains", {})
        for field, stages in current.items():
            if field not in base:
                problems.append(
                    f"新消费字段未登记快照：{field} → {stages}（--update 收紧）")
                continue
            for s in stages:
                if s not in base[field]:
                    problems.append(f"{field} 新增链节消费：{s}")
            for s in base[field]:
                if s not in stages:
                    problems.append(f"{field} 链节消费消失：{s}（申报面还在？）")
        for field in base:
            if field not in current:
                problems.append(f"快照字段 {field} 已无任何消费（申报面删除？）")
        for field, need in (self.cfg.get("required") or {}).items():
            missing = [s for s in need if s not in current.get(field, [])]
            if missing:
                problems.append(f"关键字段 {field} 缺必需链节：{missing}"
                                "（required 链断裂——前面加了后面没用）")
        return problems

    def update_snapshot(self, current: dict[str, list[str]]) -> None:
        doc = {
            "$comment": "业务链登记快照（chain_audit --update 自动生成）。"
                        "chains=字段→实测消费链节。棘轮：任何链节增减须 --update "
                        "同步并随批提交；required 人工链在配置文件里，不在此文件。",
            "chains": current,
        }
        self.snapshot_path().parent.mkdir(parents=True, exist_ok=True)
        self.snapshot_path().write_text(
            json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

# ---------------------------------------------------------------- CLI

def _report_with_provenance(engine: ChainAudit,
                            current: dict[str, list[str]]) -> int:
    """矩阵 + 证据来源（declared/lexical）+ 豁免账 + 申报账（人类可读，非快照）。"""
    consumed = engine.consumption_map()
    marks = {"declared": 0, "lexical": 0}
    for field, stages in current.items():
        cells = []
        for s in stages:
            kind = consumed.get(s, {}).get(field, "lexical")
            marks[kind] = marks.get(kind, 0) + 1
            cells.append(s if kind == "lexical" else f"{s}({kind})")
        print(f"{field:40s} {' '.join(cells)}")
    print(f"\n{len(current)} 字段 × {len(engine.stage_order())} 链节"
          f"（declared {marks['declared']} / lexical {marks['lexical']}）")
    waived = engine.waived_hits()
    print(f"\n词法豁免生效 {len(waived)} 处（source 级字面命中不计为证据）：")
    for w in waived:
        print("  - " + w)
    stale = engine.stale_waivers()
    if stale:
        print(f"词法豁免空转 {len(stale)} 处"
              "（该 source 已无此字段字面命中——清理或确认申报面）：")
        for s in stale:
            print("  - " + s)
    declared = engine.declarations()
    print(f"\n显式申报 {len(declared)} 条（证据=申报本身，不依赖字面量）：")
    for d in declared:
        print("  - " + d)
    return 0


def main(argv: list[str]) -> int:
    if "--config" not in argv:
        print("usage: chain_audit.py --config <chain-registry.json> "
              "[--check|--update|--report [--provenance]]")
        return 2
    cfg = Path(argv[argv.index("--config") + 1])
    engine = ChainAudit(cfg)
    current = engine.detect_matrix()
    if "--update" in argv:
        engine.update_snapshot(current)
        print(f"[chain-audit] 快照已更新：{len(current)} 字段 → {engine.snapshot_path()}")
        return 0
    if "--report" in argv:
        if "--provenance" in argv:
            return _report_with_provenance(engine, current)
        for field, stages in current.items():
            print(f"{field:40s} {' '.join(stages)}")
        print(f"\n{len(current)} 字段 × {len(engine.stage_order())} 链节")
        return 0
    problems = engine.diff(current)
    if problems:
        print(f"[chain-audit] 业务链漂移 {len(problems)} 处：")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"[chain-audit] 业务链一致：{len(current)} 字段快照比对通过")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
