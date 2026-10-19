"""doc_gate/engine — 域④薄装配（DOC-031 §7 第 4 步；A-08 裁定）。

三机械闸语义不变（闸体实现全部在支撑件 doc_verify_html，本层不复制
判定逻辑，只做 gate_contract Report 语义接线）：
- rev_gate：评审收敛闸（P0/P1 未 resolved/wontfix 即红）；
- canonical：正典键双断言 + status 一致性 + dup 闸（注册表缺失=
  跳过并提示的原语义；canonical_strict=True 升 error）；
- domain_check：data-domain 值域校验（注册表缺失=error 的原语义，
  fail-loud）。

报告：每闸一维 {name, current=违例数, baseline=0, verdict}，verdict 按
gate_contract 聚合；闸的逐条违例文本经 stderr 人读摘要输出（要件③）。
"""
from __future__ import annotations

import sys
from pathlib import Path

try:  # 包模式
    from engines.doc_gate import doc_verify_html as dvh
    from engines.lib import gate_contract as gc
except ImportError:  # discover 平铺模式
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.doc_gate import doc_verify_html as dvh
    from engines.lib import gate_contract as gc

GATE_NAMES = ("rev_gate", "canonical", "domain_check")


def _resolve_domains(project_dir: Path, config: dict) -> set[str] | None:
    """terms 检查的 domains 口径统一（TK-central-governance-0051③）：
    域注册表优先（load_domain_registry 的 reg['domains']），config['domains']
    仅作回退；两者皆无 → None（保持 @domain:X 显式报错语义）。

    R2 P2-2：注册表「缺失」= 合法回退（静默）；「存在但解析失败/调用层
    异常」= stderr 告警后回退——不再裸 except 静默吞掉真实损坏。"""
    reg = reg_err = None
    try:
        reg, reg_err = dvh.load_domain_registry(
            project_dir, config.get("domain_registry"))
    except Exception as exc:
        # 调用层异常 ≠ 注册表缺失——存在但读不出，告警后再回退
        print(f"[doc_gate][domain] 注册表加载异常（{exc!r}）——回退 config 口径",
              file=sys.stderr)
        reg_err = str(exc)
    if reg is not None and not reg_err and reg.get("domains"):
        return set(reg["domains"])
    # load_domain_registry 契约：缺失的错误文本含「缺失」；解析失败/形态
    # 非法的错误文本不含——仅后者需要人眼告警（缺失是合法回退面）
    if reg is None and reg_err and "缺失" not in str(reg_err):
        print(f"[doc_gate][domain] {reg_err}——回退 config 口径", file=sys.stderr)
    return set(config["domains"]) if config.get("domains") else None


def _terms_check(docs: list, files: list[str], project_dir: Path,
                 config: dict, domains: set[str] | None) -> list[str]:
    """canonical terms 检查（CLI --canonical/--domain-check 隐含面，WB14-01
    单源化）：注册表加载（非 strict 缺失=提示跳过）→ 同 key 多变体 → 逐文件
    canonical_check。返回错误列表。
    I-073：ex_p/ex_i 死变量已删（exemption 面由 canonical_check 内部
    消费同注册表）；canonical_registry 声明但装载为空 = 反向半声明，
    显式 ContractError（禁裸 TypeError 逃逸）。"""
    declared = config.get("canonical_registry")
    if declared is not None and not isinstance(declared, (str, Path)):
        raise gc.ContractError(
            f"config.canonical_registry 须为 str/Path，得到 "
            f"{type(declared).__name__}")
    # I-073②：domain_check 隐含路径 strict 恒 False——传 mention_strict=False
    # 让缺注册表提示不承诺 `--canonical-strict`（该路径不消费该开关）。
    reg, reg_err, hint = dvh.load_canonical_registry(
        project_dir, declared, strict=False, mention_strict=False)
    if reg_err:
        return [reg_err]
    if hint:
        # hint 文案订正（I-073）：此分支=注册表缺席的跳过提示，不是
        # 「成功装载」语义；文案与行为对齐
        print(f"  ℹ️ [canonical terms] 注册表缺席，本面跳过：{hint}",
              file=sys.stderr)
        return []
    errs = list(dvh.duplicate_variant_check(reg))
    for i, doc in enumerate(docs):
        if doc.root is None:
            errs.append(f"{files[i]}: [canonical] 不可解析")
            continue
        _, ce = dvh.canonical_check(doc, reg, domains=domains)
        errs += [f"{files[i]}: {e}" for e in ce]
    return errs


def _dim(name: str, errs: list[str]) -> dict:
    if errs:
        for e in errs:
            print(f"  ❌ [{name}] {e}", file=sys.stderr)
    return {"name": name, "current": len(errs), "baseline": 0,
            "verdict": "fail" if errs else "pass"}


def _parse(files: list[str], project_dir: Path) -> list:
    docs = []
    for raw in files:
        fp = Path(raw)
        if not fp.is_absolute():
            fp = project_dir / fp
        try:
            docs.append(dvh.parse_structured(fp))
        except OSError as exc:
            # 文件缺失/不可读 = 配置错误（error 语义），禁裸 OSError 逃逸
            raise gc.ContractError(f"文档不可读：{fp}（{exc}）") from exc
    return docs


def check(files: list[str], config: dict,
          gates: tuple[str, ...] = GATE_NAMES) -> dict:
    """三闸统一入口：files + config{project_dir, canonical_registry?,
    canonical_strict?, domain_registry?, dup_min_length?} → Report。
    未知闸名 → ContractError（禁静默跳过）。"""
    if not isinstance(config, dict):
        raise gc.ContractError(f"config 须为 dict：{config!r}")
    unknown = [g for g in gates if g not in GATE_NAMES]
    if unknown:
        raise gc.ContractError(
            f"未知闸名 {unknown}（合法={list(GATE_NAMES)}）")
    if not files:
        raise gc.ContractError("files 为空——空门直通禁止（A2-09 同口径）")
    project_dir_raw = config.get("project_dir", ".")
    if not isinstance(project_dir_raw, (str, Path)):
        raise gc.ContractError(
            f"config.project_dir 须为 str/Path，得到 "
            f"{type(project_dir_raw).__name__}")
    project_dir = Path(project_dir_raw)
    docs = _parse(files, project_dir)

    dims: list[dict] = []
    if "rev_gate" in gates:
        errs: list[str] = []
        for doc in docs:
            errs += (["[rev-gate] 不可解析"] if doc.root is None
                     else [f"{files[i]}: {e}" for i, e in
                           enumerate(dvh.rev_gate(doc))])
        dims.append(_dim("rev_gate", errs))

    if "canonical" in gates:
        strict = bool(config.get("canonical_strict", False))
        reg, reg_err, hint = dvh.load_canonical_registry(
            project_dir, config.get("canonical_registry"), strict=strict)
        if reg_err:
            # strict 缺注册表 / pattern 缺失——原语义 exit 1 级错误
            dims.append(_dim("canonical", [reg_err]))
        else:
            if hint:
                print(f"  ℹ️ [canonical] {hint}", file=sys.stderr)
            errs = []
            if reg is not None:
                errs += dvh.duplicate_variant_check(reg)
            ex_p = tuple((reg or {}).get("exemption-prefixes") or ())
            ex_i = tuple(t.lstrip("#") for t in
                         (reg or {}).get("exemption-ids") or ())
            # R3 P2-2（0051③顺手修）：_resolve_domains 与文档无关，提到
            # per-doc 循环外只算一次（此前每文档重算一遍，纯浪费）。
            domains = _resolve_domains(project_dir, config)
            for i, doc in enumerate(docs):
                if doc.root is None:
                    errs.append(f"{files[i]}: [canonical] 不可解析")
                    continue
                _, sc = dvh.status_consistency_check(doc)
                _, dp = dvh.dup_clause_check(
                    doc, min_len=config.get("dup_min_length",
                                            dvh.DUP_MIN_LEN_DEFAULT),
                    ex_prefixes=ex_p, ex_ids=ex_i)
                errs += [f"{files[i]}: {e}" for e in (*sc, *dp)]
                if reg is not None:
                    # TK-central-governance-0051③：domains 口径统一——terms 检查
                    # 一律取域注册表（与 domain_check 同源），config['domains'] 仅
                    # 作回退。修复前 canonical 分支只看 config['domains']，config 无
                    # 该键时 @domain:X 静默变 None 口径（判定翻转/漏报）。
                    _, ce = dvh.canonical_check(doc, reg, domains=domains)
                    errs += [f"{files[i]}: {e}" for e in ce]
            dims.append(_dim("canonical", errs))

    if "domain_check" in gates:
        reg, reg_err = dvh.load_domain_registry(
            project_dir, config.get("domain_registry"))
        if reg_err:
            # 注册表缺失=error 语义（原 --domain-check fail-loud 不变）
            raise gc.ContractError(reg_err)
        errs = []
        for e in dvh.domain_registry_errors(reg):
            errs.append(f"domain-registry: {e}")
        domains = set(reg["domains"])
        for i, doc in enumerate(docs):
            if doc.root is None:
                errs.append(f"{files[i]}: [domain] 不可解析")
                continue
            _, de = dvh.domain_value_check(doc, reg)
            errs += [f"{files[i]}: {e}" for e in de]
        # WB14-01：复刻旧 CLI --domain-check 的隐含语义（TK-0023
        # canon_enabled = --canonical or --domain-check）——terms 检查
        # （canonical 落点断言/废弃式净零/同 key 多变体）随 domain_check
        # 隐含执行；注册表缺失沿用「跳过并提示」原语义（terms 侧 fail-open）。
        # I-071：canonical 闸同开时 terms 已跑（同注册表同文档面）——
        # 不重复执行（双闸双计会把同一 terms 错误数翻倍）。
        if "canonical" not in gates:
            errs += _terms_check(docs, files, project_dir, config, domains)
        dims.append(_dim("domain_check", errs))

    report = gc.make_report(
        gate=config.get("gate", "doc_gate"), probe="doc_gate.engine",
        dims=dims,
        verdict=gc.aggregate_verdict([d["verdict"] for d in dims]),
        baseline_ref=gc.content_hash("\n".join(files)),
        ts=_now_ts())
    return report


def _now_ts() -> str:
    """报告时间戳（与探针层 now_ts 同口径：UTC %Y-%m-%dT%H:%M:%SZ；
    不直接依赖 probes 层——域依赖纪律 engines.lib 单向下）。"""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
