"""structural_set — 结构集合断言探针（DOC-031 第 2 步 BACKLOG 裁定6 候补转正）。

check(targets, baseline, config) -> Report
- 语义=set 的推广：基线/当前值为「结构化集合」——由 config 声明的提取器
  产出条目集，再按集合代数组装命名集合，与基线做集合差比对
  （新增条目=fail / 消失条目=shrink-required，沿 pattern_count set 口径）。
- 首版提取器三种：
  * regex_groups：对文件（可 anchor/end 定界区间）按正则命名组提取，
    key_format 模板引用命名组拼接条目键；
  * line_tokens：行级 token 集（按空白切分，可选剥注释风格）；
  * literal：config 内嵌字面量集合（allowlist 内嵌形态）。
- config 形态：
    sources: {名称: {kind, ...}}
    sets:    {集合名: {"minus": [源/集合名…], "base": [源/集合名…]}}
    （集合表达式：base 项并集 − minus 项并集；可引用其它集合做差）
- 基线：{集合名: 排序条目列表}。
- 结构异常（提取器目标缺失/锚点未命中/字段缺失/未知 kind/缺 sets 键）
  一律 gc.ContractError（fail-loud）——结构性问题禁 --record 吸收。

写入权（U-06）：结构维度禁 --record（对齐 flow-ratchet template_routing
"接线决策必须显式改基线 allowlist（git diff 留痕）"——本探针 WRITABLE=False）。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

try:  # 包模式
    from engines.ratchet.probes._common import (build_report, compile_pattern,
                                                gc, match_timeout, rc,
                                                read_text_checked,
                                                resolve_target)
except ImportError:  # discover 平铺模式
    from engines.ratchet.probes._common import (build_report, compile_pattern,
                                                gc, match_timeout, rc,
                                                read_text_checked,
                                                resolve_target)

SEMANTICS = ("set",)
EXTRACTOR_KINDS = ("regex_groups", "line_tokens", "literal")
WRITABLE = False  # 结构维度禁 --record 吸收（U-06）
# 审核单16-03：目录遍历硬上限（防无界遍历/权限错静默）
WALK_EXCLUDED_DIRS = frozenset({".git", "node_modules", ".tools",
                                "bin", "obj", "__pycache__"})
MAX_WALK_ENTRIES = 20000
MAX_DIR_TEXT_BYTES = 8 * 1024 * 1024  # 审核单16-02：目录累计文本上限


def _walk_json_files(root: Path, source_name: str) -> list[Path]:
    """os.walk 显式捕权限错（onerror → ContractError，禁静默空集）+
    排除名单 + 条目数上限（审核单16-03）。"""
    out: list[Path] = []

    def _onerror(exc):
        raise gc.ContractError(
            f"源 {source_name!r} 目录遍历失败（权限/IO）：{exc}")

    count = 0
    for dirpath, dirnames, filenames in os.walk(root, onerror=_onerror):
        dirnames[:] = sorted(d for d in dirnames if d not in WALK_EXCLUDED_DIRS)
        for name in sorted(filenames):
            if name.endswith(".json"):
                count += 1
                if count > MAX_WALK_ENTRIES:
                    raise gc.ContractError(
                        f"源 {source_name!r} 目录条目数超上限 "
                        f"（>{MAX_WALK_ENTRIES}，审核单16-03）")
                out.append(Path(dirpath) / name)
    return out


def _extract(source_name: str, spec, root: Path) -> set[str]:
    """提取器分派（kind 白名单；未知 kind = 契约异常）。"""
    if not isinstance(spec, dict):
        raise gc.ContractError(
            f"structural_set 源 {source_name!r} spec 须为 dict，"
            f"得到 {type(spec).__name__}")
    kind = spec.get("kind")
    if kind not in EXTRACTOR_KINDS:
        raise gc.ContractError(
            f"structural_set 源 {source_name!r} 未知 kind {kind!r}"
            f"（{EXTRACTOR_KINDS}）")
    if kind == "literal":
        values = spec.get("values")
        if not isinstance(values, list) or any(
                not isinstance(v, str) for v in values):
            raise gc.ContractError(
                f"literal 源 {source_name!r} values 须为 str 列表")
        return set(values)
    # 文件面提取器
    if "file" not in spec:
        raise gc.ContractError(
            f"源 {source_name!r} 缺必填键 'file'")
    p = resolve_target(root, spec["file"], what=f"源 {source_name!r} 目标")
    if kind == "regex_groups":
        pattern = spec.get("pattern")
        # 审核单17-01：顶层键提取路径（validate_json+require_top_keys）
        # 不需要正则——pattern 缺省合法；正则面分支下方按需校验
        rx = (compile_pattern(pattern, f"源 {source_name!r} pattern")
              if isinstance(pattern, str) else None)
        key_format = spec.get("key_format")
        if not isinstance(key_format, str) or not key_format.strip():
            raise gc.ContractError(f"源 {source_name!r} 缺 'key_format'")
        # 审核单17-01/17-02：validate_json 与 require_top_keys 全形态
        # （单文件+目录）统一消费——单文件分支不再逃逸顶层语义；
        # validate_json=true 但缺 require_top_keys = 半声明配置，fail-loud。
        _top_values: list[str] = []
        top_keys = spec.get("require_top_keys")
        # 审核单18-03（反向半声明）+17-02：validate_json 与 require_top_keys
        # 必须同开同关——任一半声明 = 配置矛盾 ContractError
        vj, rk = bool(spec.get("validate_json")), top_keys is not None
        if vj and (not rk or not isinstance(top_keys, list) or not top_keys):
            raise gc.ContractError(
                f"源 {source_name!r} validate_json=true 须同时声明 "
                "require_top_keys（键名列表）——半声明配置禁入（审核单"
                "17-01/17-02：单文件分支顶层语义不可绕过）")
        if rk and not vj:
            raise gc.ContractError(
                f"源 {source_name!r} 声明了 require_top_keys 但未开 "
                "validate_json——配置矛盾（审核单18-03，与 16-05 遮蔽封口"
                "同风格）")
        # 审核单18-04 + FV18-01：顶层路径下 anchor/end 被静默吞——显式红
        # （is not None 判定：空串声明同样拦，防"声明了却不生效"的半配置）
        if top_keys is not None and (spec.get("anchor") is not None
                                     or spec.get("end") is not None):
            raise gc.ContractError(
                f"源 {source_name!r} 顶层键提取路径不接受 anchor/end"
                "（配置矛盾禁静默，审核单18-04/FV18-01——空串声明同拦）")
        # 审核单19-03：顶层路径下 pattern 被静默吞——同 18-04 风格显式红
        if top_keys is not None and spec.get("pattern") is not None:
            raise gc.ContractError(
                f"源 {source_name!r} 顶层键提取路径不接受 pattern"
                "（配置矛盾禁静默，审核单19-03——正则面在顶层路径不运行）")
        top_keys = top_keys if vj else None
        texts: list[str] = []
        if p.is_dir():
            # 目录形态：os.walk 逐文件提取（排除名单/条目上限/权限错
            # 显式红见 _walk_json_files；文本总量上限防无界读）。
            files = _walk_json_files(p, source_name)
            total = 0
            for f in files:
                tx = read_text_checked(f) or ""
                total += len(tx.encode("utf-8"))
                if total > MAX_DIR_TEXT_BYTES:
                    raise gc.ContractError(
                        f"源 {source_name!r} 目录累计文本超上限 "
                        f"（>{MAX_DIR_TEXT_BYTES} 字节，审核单16-02）")
                texts.append((f.name, tx))  # noqa: 保留文件名供顶层错误定位
        else:
            # 审核单18-02：单文件读前 stat 预检（与 failure_count 17-04
            # 同口径——超限不先吃满内存）
            try:
                size = p.stat().st_size
            except OSError as exc:
                raise gc.ContractError(
                    f"源 {source_name!r} 目标不可读：{p}（{exc}）") from exc
            if size > MAX_DIR_TEXT_BYTES:
                raise gc.ContractError(
                    f"源 {source_name!r} 目标超长度上限（{size} > "
                    f"{MAX_DIR_TEXT_BYTES} 字节，审核单18-02）")
            data = read_text_checked(p) or ""
            # 审核单19-01：read 后二次字节复核（17-04 双道口径——stat
            # 与 read 之间文件可被替换放大，TOCTOU 窗口闭合）
            if len(data.encode("utf-8")) > MAX_DIR_TEXT_BYTES:
                raise gc.ContractError(
                    f"源 {source_name!r} 目标读后超长度上限（实际字节 > "
                    f"{MAX_DIR_TEXT_BYTES}，审核单19-01 二次复核）")
            texts = [(Path(spec["file"]).name, data)]
        if top_keys is not None:
            # 顶层键提取语义（与旧 json.loads 顶层对齐）：嵌套同键不再
            # 绿向分歧；顶层缺键/非 str/顶层非对象 = 结构异常 fail-loud。
            key_format = spec.get("key_format")
            if not isinstance(key_format, str) or not key_format.strip():
                raise gc.ContractError(
                    f"源 {source_name!r} 缺 'key_format'")
            for fname, tx in texts:
                try:
                    data = json.loads(tx)
                except json.JSONDecodeError as exc:
                    raise gc.ContractError(
                        f"源 {source_name!r} 目标 JSON 解析失败：{fname}"
                        f"（{exc}）") from exc
                if not isinstance(data, dict):
                    raise gc.ContractError(
                        f"源 {source_name!r} 目标 JSON 顶层须为对象：{fname}")
                values = {}
                for k in top_keys:
                    v = data.get(k)
                    if not isinstance(v, str) or not v:
                        raise gc.ContractError(
                            f"源 {source_name!r} 目标 {fname} 顶层缺必填键 "
                            f"{k!r}（或非 str）——结构异常 fail-loud")
                    values[k] = v
                try:
                    _top_values.append(key_format.format(**values))
                except (KeyError, IndexError) as exc:
                    raise gc.ContractError(
                        f"源 {source_name!r} key_format 引用未提供键："
                        f"{exc}") from exc
        else:
            # 正则面（未经 validate_json 声明的源）：锚点区间定界
            pass
        spans = []
        anchor = spec.get("anchor")
        terminator = spec.get("end", "")
        for fname, tx in texts:
            # texts 形态=(文件名, 全文)；顶层语义分支上文已 continue
            start, end = 0, len(tx)
            if top_keys is not None:
                continue  # 顶层语义：不再做正则面（消绿向分歧）
            if anchor is not None:
                start = tx.find(anchor)
                if start < 0:
                    raise gc.ContractError(
                        f"源 {source_name!r} 锚点未找到：{anchor}")
                stop = tx.find(terminator, start) if terminator else -1
                end = stop if stop >= 0 else len(tx)
            spans.append((start, end, tx))
        out = set(_top_values)
        if rx is None and spans:
            raise gc.ContractError(
                f"源 {source_name!r} 正则面缺 'pattern'（顶层键提取路径"
                "不应产生正则区间——配置矛盾）")
        with match_timeout(10):  # 审核单16-02：双道防线②（运行时兜底）
            for s, e, tx in spans:
                for m in rx.finditer(tx[s:e]):
                    keys = {k: v or "" for k, v in m.groupdict().items()}
                    try:
                        out.add(key_format.format(**keys))
                    except (KeyError, IndexError) as exc:
                        raise gc.ContractError(
                            f"源 {source_name!r} key_format {key_format!r}"
                            " 引用了不存在的命名组：" f"{exc}") from exc
        return out
    # line_tokens：行级 token 集（审核单19-01：补 stat 预检——此前该
    # 分支无任何长度防线）
    try:
        if p.stat().st_size > MAX_DIR_TEXT_BYTES:
            raise gc.ContractError(
                f"源 {source_name!r} 目标超长度上限（审核单19-01 预检）")
    except OSError as exc:
        raise gc.ContractError(
            f"源 {source_name!r} 目标不可读：{p}（{exc}）") from exc
    style = spec.get("comment_style")
    tokens = set()
    for line in (read_text_checked(p) or "").splitlines():
        if style == "cs":
            line = _strip_cs(line)
        elif style == "ts":
            idx = line.find("//")
            line = line if idx < 0 else line[:idx]
        tokens.update(line.split())
    return tokens


def _strip_cs(line: str) -> str:
    idx = line.find("//")
    while idx > 0 and line[idx - 1] == ":":
        idx = line.find("//", idx + 2)
    return line[:idx] if idx >= 0 else line


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, dict):
        raise gc.ContractError("structural_set 基线须为 {集合名: 条目列表} 映射")
    if targets:
        # 扫描域由 config 声明（PB2-08 同族：显式拒绝优于静默忽略）
        raise gc.ContractError(
            f"structural_set 探针不接受 targets（扫描域由 config 定义），"
            f"得到 {targets!r}")
    root = Path(config.get("root", "."))
    sources_spec = config.get("sources")
    sets_spec = config.get("sets")
    if not isinstance(sources_spec, dict) or not isinstance(sets_spec, dict):
        raise gc.ContractError(
            "structural_set config 缺必填键 'sources'/'sets'（均须为映射）")
    unknown_sets = sorted(set(baseline) - set(sets_spec))
    if unknown_sets:
        # 僵尸基线封口（WB7-05 原则）：基线登记但 sets 缩水的条目显式拒
        raise gc.ContractError(
            f"structural_set 基线含 sets 未声明的集合 {unknown_sets}（僵尸基线）")

    values: dict[str, set[str]] = {}
    shadow = sorted(set(sources_spec) & set(sets_spec))
    if shadow:
        # 审核单16-05：集合名与源名相撞会静默覆盖提取结果——声明期封口
        raise gc.ContractError(
            f"structural_set 集合名与源名相撞（命名遮蔽）：{shadow}")
    for name, spec in sources_spec.items():
        values[name] = _extract(name, spec, root)

    # 集合代数：base 并集 − minus 并集；集合可引用其它集合（拓扑序简单
    # 处理：先源后集合，集合引用集合时按声明序求值）
    order = list(sets_spec)
    for set_name, expr in sets_spec.items():
        if not isinstance(expr, dict) or "base" not in expr:
            raise gc.ContractError(
                f"集合 {set_name!r} 表达式须为 {{'base': […], 'minus': […]}}")
        base_names = expr["base"]
        minus_names = expr.get("minus", [])
        if not isinstance(base_names, list) or not isinstance(
                minus_names, list):
            raise gc.ContractError(
                f"集合 {set_name!r} 的 base/minus 须为名称列表")

        def _union(names):
            out: set[str] = set()
            for n in names:
                if not isinstance(n, str):
                    raise gc.ContractError(
                        f"集合 {set_name!r} 引用了非法项 {n!r}")
                if n not in values:
                    raise gc.ContractError(
                        f"集合 {set_name!r} 引用了未声明的源/集合 {n!r}")
                out |= values[n]
            return out

        values[set_name] = _union(base_names) - _union(minus_names)

    dims = []
    for set_name in sorted(sets_spec):
        cur = sorted(values[set_name])
        if set_name not in baseline:
            # 新集合未登记 = 结构新增未入契约（fail-loud，非 shrink）
            raise gc.ContractError(
                f"structural_set 基线缺集合 key：{set_name!r}（新集合须显式"
                "改基线留痕，禁 --record 吸收）")
        registered = baseline[set_name]
        if not isinstance(registered, list) or any(
                not isinstance(v, str) for v in registered):
            raise gc.ContractError(
                f"集合 {set_name!r} 基线须为 str 列表，得到 {registered!r}")
        dims.append(rc.compare_dim(set_name, "set", cur, sorted(registered)))
    return build_report(config.get("gate", "structural_set"),
                        "structural_set", dims, baseline, config)


def template_routing_config(root: Path, catalog_file: str, workflows_dir: str
                            , allowlist: list[str] | None = None) -> dict:
    """flow-ratchet template_routing 维的等价表达（迁移便捷构造器）。"""
    allowlist = allowlist or []
    return {
        "root": str(root),
        "sources": {
            "workflow_ids": {
                "kind": "regex_groups",
                "file": workflows_dir,  # 目录形态：os.walk *.json（排除名单+上限）
                # 顶层键提取路径不声明 pattern（审核单19-03：声明即配置矛盾）
                "key_format": "{templateId}",
                "validate_json": True,
                "require_top_keys": ["templateId"],
            },
            "catalog_ids": {
                "kind": "regex_groups",
                "file": catalog_file,
                "anchor": "CodeforgeTemplateIds",
                "end": "];",
                "pattern": r'"(?P<cid>[^"\n]+)"',
                "key_format": "{cid}",
            },
            "allowlist_unrouted": {"kind": "literal", "values": allowlist},
        },
        "sets": {
            "unknown_unrouted": {"base": ["workflow_ids"],
                                 "minus": ["catalog_ids",
                                           "allowlist_unrouted"]},
            "dangling_catalog": {"base": ["catalog_ids"],
                                 "minus": ["workflow_ids"]},
        },
    }
