"""dead_code — AST 零引用探针（DOC-031 域①收编 #3；收编 engines/dead_code_ratchet.py）。

**写入权决策（U-06，收编前置声明）**：保持**人工 curated**——引擎不提供
--record，基线每条必须写理由（既有设计，§2.2 豁免①的例外项；迁移后复评）。

check(targets, baseline, config) -> Report
- 复用 engines/dead_code_ratchet.py 引擎本体（A-03 禁复制实现）；判定
  语义逐字节不变——basename quirk 与人工 curated 口径被既有测试钉死，
  本探针不"修"。
- baseline：curated 死代码清单（list[str]，"文件:名字"形态）；
  set 语义比对：基线外新死代码 fail，已转活/已删 shrink-required。
- config: config_path（引擎配置文件，同 dead_code_ratchet schema）、
  arm（可选注册表臂名）、corpus_floor（可选，语料下限）。
- corpus_floor 违例（语料规模异常）产出独立 fail 维（对齐旧引擎 exit 1）。
"""
from __future__ import annotations

from pathlib import Path

from engines.dead_code_ratchet import DeadCodeRatchet
from engines.ratchet.probes._common import build_report, gc, rc

SEMANTICS = ("set",)  # 人工 curated，无 --record

# 写入权声明（U-06）——引擎层据此禁用该 probe 的 --record
WRITABLE = False


def check(targets: list[str], baseline, config: dict) -> dict:
    if not isinstance(baseline, (list, tuple)):
        raise gc.ContractError("dead_code 基线须为 curated 清单（list）")
    if targets:
        # PB2-08：扫描域由 config_path 定义——显式拒绝优于静默忽略
        raise gc.ContractError("dead_code 探针不接受 targets（扫描域由 "
                               f"config_path 定义），得到 {targets!r}")
    if "config_path" not in config:
        # WB6-04：缺 config_path 收 ContractError 指名（不裸 KeyError）
        raise gc.ContractError("dead_code 探针 config 缺必填键 'config_path'")
    try:
        engine = DeadCodeRatchet(Path(config["config_path"]),
                                 arm=config.get("arm"))
        _unregistered, _stale, total = engine.check()
    except gc.ContractError:
        raise
    except Exception as exc:
        # WB8-04：引擎异常边界归一（如配置缺 'baseline' 键的裸 KeyError）
        raise gc.ContractError(
            f"dead_code 引擎执行失败（config_path={config['config_path']!r}）："
            f"{type(exc).__name__}: {exc}") from exc
    # set 语义比对：current=实测零引用定义清单，baseline=curated 清单
    dims = [rc.compare_dim("dead_code", "set",
                           sorted(engine.dead_definitions()),
                           sorted(baseline))]
    floor = config.get("corpus_floor")
    if floor is not None:
        # WB8-04：corpus_floor 类型收口（拒 str/bool，对齐 B2-03 口径）
        if not isinstance(floor, int) or isinstance(floor, bool):
            raise gc.ContractError(
                f"dead_code corpus_floor 须为 int，得到 {type(floor).__name__}"
                f"（{floor!r}）")
    if floor and total < floor:
        dims.append({"name": "corpus_floor", "current": total,
                     "baseline": int(floor), "verdict": "fail"})
    return build_report(config.get("gate", "dead_code"),
                        "dead_code", dims, sorted(baseline), config)
