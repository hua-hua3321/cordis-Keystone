<!-- local-ids: W5 | 本文件内 W5 = DOC-041 执行文档工作包编号（真源 docs/archive/2026-10-09-生成与审查重构执行文档.md），非规则 ID -->

# 规格：review_verdict_head_tail（评审记录首尾裸判定）

> 单一真源（W5 体检#1 迁移）：本文件为检查器规格真源；`governance/feedback/w5/triage-summary.md`
> §2 仅为分诊时快照留档。改规格改这里，检查器/测试/README 同步引用本文件。
> 来源草稿：`staging/2026-09-18-topic-cross-project-审查报告输出纪律.md`（双项目异源卡）。

**本批仅 1 项**（差距分析见 §6，不为凑数造脆弱机检）。

### 规格一 `review_verdict_head_tail`（来源：审查报告输出纪律）

| 项 | 规格 |
|---|---|
| name | `review_verdict_head_tail`（snake，与现有 23 项零冲突——对照 `ALL_CHECKS`：frontmatter_* / id_* / links / anchors / stale_docs / doc_size / tbd_todos / references / index_sync / terminology / issues_registry / status_issues_division / plan_doc_structure / plan_doc_hierarchy 等 23 项均无同名或同义） |
| 对象 | 中央库 `docs/` 下评审/复核记录类文档（**必须机检面 = 中央库自身文档**） |
| scope 选择器 | 白名单式文件名正则（建议）：`独立复核记录*.md`、`review-*.md`、`*divergent-review*.md`；**显式排除**含「审核」字样的规划文档 |
| 检查什么 | ①正文首个非空行含裸判定 token（`PASS`/`FAIL` 独立成词，可带「判定：」前缀）；②正文末个非空行含裸判定 token；③首尾判定一致 |
| 判红条件 | a) 首行缺裸判定；b) 尾行缺裸判定；c) 首尾判定不一致（一 PASS 一 FAIL） |
| 正例 | 首行「判定：PASS」、尾行「PASS」→ 绿 |
| 反例（现状实存） | `docs/archive/2026-10-09-生成与审查重构-独立复核记录.md`：全文无裸 PASS/FAIL（以「复核结论一句话」收尾）→ 按本规格首轮判红；按 C6 预注册零假阳性流程交**人工**裁定真/误报（真问题入发现台账，不算假阳性） |
| scope 反例（防误纳） | `docs/archive/2026-09-26-审核门禁断言佐证预检与复扫覆盖矩阵.md`（规划文档，文件名含「审核」但非评审报告）→ 不得纳入检查范围 |
| 测试要点（红绿） | 红：缺尾判定、首尾不一致；绿：首尾一致；另加 scope 测试（规划文档不纳入=绿）。存量回归按 C6 口径对已收口评审记录跑一轮，误报须 = 0 |
| 证据 | 草稿 `staging/2026-09-18-topic-cross-project-审查报告输出纪律.md:19-38`；双项目异源卡（两项目异源卡，source 指针见原草稿）；查重 grep `首尾\|裸判定` 于 rules/candidates/templates 仅命中 R28 正则回溯表无关行；23 检查无文本判定类项 |

## 回改纪律（W5 体检#6）

检查器判红后**允许的回改仅限**：为文档添加首/尾机读判定行（`判定：PASS` / `判定：FAIL`）。
**禁止**改动原文结论、判定义、正文其余内容；判定词必须**忠实于文档既有结论**（由人工裁决后落行，
如 DOC-042 按其 §6「中低残留不构成推翻」判 PASS）。回改记录入
`governance/feedback/w5/regression-findings.jsonl`（resolved 字段）。

## 分层闸 finding code 全集（围栏留存，命名式 ID 闸惯例）

```
RVHT-HEAD-MISSING / RVHT-TAIL-MISSING / RVHT-MISMATCH
```
