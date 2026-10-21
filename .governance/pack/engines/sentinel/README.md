---
id: ENG-SENTINEL-README
title: sentinel/engine 项目侧 CheckSpec 建表跑法
type: reference
status: active
date: 2026-10-21
---

# sentinel/engine — 项目侧 CheckSpec 建表跑法（R36 调用点接线文档）

> 面向**项目侧**接线人（hook/CI 调用方）。引擎本体 `engine.py` 无 CLI 是设计：
> 检查器由项目侧以 `CheckSpec` 注入注册表（项目真值留项目，引擎零项目数据）。
> 本文档消 TK-sharpautocode-0008 指认的「R36 哨兵引擎无调用点」缺口。

## 一、最小建表（四步）

**项目侧接线第 0 步——import 根是 `<项目>/.governance`，不是项目根**：
engines 以镜像部署在 `<项目>/.governance/engines/`（拷贝/软链，部署真源见
`deploy_governance_links.py`；路径自判定用 `governance_paths.py engines_mirror`）。
**中央库侧**脚本才用仓根作 import 根（中央 `engines/` 在根下）。

```python
import sys
from pathlib import Path

# 项目侧：engines 镜像在 .governance 下（review-g10 P1-1：项目根无 engines）
ROOT = Path(__file__).resolve().parent / ".governance"   # 项目侧脚本在项目根时
sys.path.insert(0, str(ROOT))
# 中央库侧脚本则改为：ROOT = Path(__file__).resolve().parent（engines 在仓根下）

from engines.sentinel.engine import (
    CheckResult, CheckSpec, Registry, Allowlist, run, exit_code,
)

# ① 每条审计台账行 = 一个 CheckSpec（1:1 契约，R36）
def check_no_todo(ctx):                          # ctx = 项目侧上下文对象，项目自定义
    hits = list((ctx["root"] / "src").rglob("TODO-FIXME-BLOCKER"))
    if hits:
        # fail 必附 flag_triggered + disposition（零屏蔽：亮明失效标志与处置，
        # 缺任一 ⇒ ContractError 红，引擎拒收静默失败）
        return CheckResult(
            check_id="no-todo", ledger_row="P1",
            status="fail",
            flag_triggered="TODO-FIXME-BLOCKER 残留",
            disposition="移除标记或走 allowlist 登记豁免（三必填）")
    return CheckResult(check_id="no-todo", ledger_row="P1", status="pass")

registry = Registry(specs=(
    CheckSpec(check_id="no-todo", ledger_row="P1", mode="auto",
              description="阻断标记零残留", fn=check_no_todo),
    # mode="manual" 的检查器状态原样透传（人工核对类），不参与 verdict 自动判
))

# ② 跑（load 由调用方完成后传入；allowlist 为空传空表）
env = run(registry, ctx={"root": ROOT}, allowlist=Allowlist(entries=()))

# ③ 取裁决 + ④ 退出码（WB14-03② 调用方契约）
print(env["report"]["verdict"])   # pass / fail
sys.exit(exit_code(env))          # pass→0；fail→1
```

`ContractError`（配置漂移/检查器异常/身份不一致）由**调用方**归退出码 2
（与 `gc.EXIT_*` 同口径）——不要吞，吞了就是零屏蔽被绕过。

## 二、契约要点（构造即校验，违反即 ContractError）

| 契约 | 判据 |
|---|---|
| 1:1 注册 | `check_id` 全局唯一；`ledger_row` 全局唯一（一行一检查器） |
| 身份一致 | 检查器返回的 `check_id`/`ledger_row` 必须与 spec 完全相等 |
| 零屏蔽 | `status="fail"` 必附 `flag_triggered` + `disposition` |
| allowlist | `AllowEntry(check, path, reason, added_by, expires)` 三必填（reason/added_by/到期语义），`expires` 过期即响亮失败；匹配 = check 精确相等 + 仓库相对 POSIX 路径精确相等（无 glob） |

allowlist 化的 fail 输出**可见不计红**（`allowlisted` 状态保留在
`env["results"]`）；1:1 对账结果收在 `env["registry_missing"]` /
`env["registry_extra"]`（缺检查器=配置漂移，不叫 warnings——零屏蔽下
对账异常必须显眼）。逐字段语义见 `engine.py` 模块 docstring 与
`gate_contract.Report`。

## 三、台账挂接（R36/R38 配套）

- 检查器对应的审计台账行写在项目 `.governance/review-ledger.jsonl`（追加式、
  `.gitattributes` `merge=union`；bootstrap 已建实体文件）；`ledger_row` 与
  台账行标识 1:1。
- 裁决/决策记录写 `.governance/decisions.jsonl`（R38 四字段：见
  `rules/common/38-*.md`）。
- hook/CI 接线：调用本引擎的脚本以 `exit_code(env)` 退出，退出码语义
  0=pass / 1=fail / 2=ContractError，与探针门禁 `gates.yaml` 体系同口径。
