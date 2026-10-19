# 收敛看板（convergence-board，DOC-059 / 效率项七）

> 用途：审核循环**每轮一行**，让「每轮新 P1、无早停信号」变得可见。
> 字段缺任一 = 机检红（`tests/test_g3_pipe_templates.py::TestConvergenceBoard`）。
> 流程真源仍是 `governance/inbox/PIPELINE.md` 轮次上限/升级路径——本看板只提供
> 信号与可见性，不另立处置流程。

## 字段契约（十字段，键名钉死）

| 键 | 含义 | 取值口径 |
|----|------|----------|
| `round` | 审核轮次（自 1 起） | 整数 |
| `p0` | 本轮未清 P0 数 | 整数 |
| `p1` | 本轮未清 P1 数 | 整数 |
| `p2` | 本轮 P2 挂账数（不阻塞） | 整数 |
| `new_p0` | 本轮**新**发现 P0 数（区别于旧账未修） | 整数 |
| `new_p1` | 本轮**新**发现 P1 数 | 整数 |
| `early_stop` | 早止损信号 | `none` / `hit:<判据名>` |
| `root_cause` | 根因归属 | `producer` / `consumer` / `shared` / `pending` |
| `contract_parity` | 契约对拍结论 | `aligned` / `drift` / `n/a` |
| `next_action` | 下步 | `fix` / `re-review` / `stop-escalate` / `merge-ready` |

## 早止损判据（三条，命中即在 `early_stop` 标注）

1. **同族连轮**：同一缺陷族（见 `templates/review-gate/defect-families.md`）连续
   ≥2 轮仍出现 → `hit:same-family`，禁止再以「修一点开一轮」消耗轮次。
2. **新增不降**：`new_p1`（或 `new_p0`）连续 2 轮不下降 → `hit:new-not-falling`。
3. **修复引入**：本轮新缺陷族由上轮修复引入 → `hit:fix-regression`。

命中任一：`next_action` 不得为 `re-review`；转 `stop-escalate` 或按 PIPELINE
既有 10 轮上限 escalated/人工路径处置（阈值数字以 PIPELINE 为准，此处不复述）。

## 看板行模板

```text
| round | p0 | p1 | p2 | new_p0 | new_p1 | early_stop | root_cause | contract_parity | next_action |
|------:|---:|---:|---:|-------:|-------:|------------|------------|-----------------|-------------|
| {{n}} | {{}} | {{}} | {{}} | {{}} | {{}} | {{}} | {{}} | {{}} | {{}} |
```

## 填表纪律

- 每轮审核的新挖轨（diff 影响面白板，零投喂）收束后**立即**补一行；全量零限制收敛闸轮
  （即白板收敛轮，≤1 次/批）同表补行；禁止只在收口时回忆填写。
- `new_*` 只计本轮新挖所得；旧账复验未清仍计 `p0/p1` 但不计 `new_*`。
- 早止损命中必须写出判据名，禁只写「感觉难收敛」。
