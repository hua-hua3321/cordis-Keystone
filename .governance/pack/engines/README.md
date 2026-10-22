---
id: ENG-README
title: engines 运行时说明
type: reference
status: active
date: 2026-10-11
---

<!-- local-ids: G4 G5 | G1-G5 = TK-0048 断点编号；W2/W5 = DOC-041 工作包编号（均非规则 ID） -->
# engines — 治理机器臂通用引擎

> 本目录是**唯一真源**。项目**禁止复制**本目录文件到项目内——一律**软连接**部署，
> 中央库升级即时生效，杜绝多副本漂移。项目差异（扫哪里、基线在哪、阈值多少）
> 全部进项目自己的配置文件（如 `.governance/arms.yaml`），引擎代码零项目耦合。

## 部署方式（项目侧）

```bash
# 1) 软连接引擎（相对路径，随仓库走）
ln -s ../../../../central-governance/engines/chain_audit.py      <项目>/skills/xxx/scripts/chain_audit.py
ln -s ../../../../central-governance/engines/dead_code_ratchet.py <项目>/skills/xxx/tests/dead_code_ratchet_engine.py

# 2) 注册启用：项目 .governance/arms.yaml 里把对应臂 enabled 置 true 并写配置
#    （未注册 = 不启用 = 门禁不跑该臂；注册后 check-arm-registration.py 核对落地物）

# 3) 核对：python3 ../central-governance/scripts/check-arm-registration.py <项目目录>
```

## 引擎清单

| 引擎 | 管什么 | 一句话原理 |
|---|---|---|
| `chain_audit.py` | 业务链登记臂（Arm-E 型）：上游新增字段后，下游各链节必须真的在消费 | 申报面字段 × 链节消费矩阵 + 快照双向棘轮，任何链节增减精确报红 |
| `dead_code_ratchet.py` | 死代码棘轮臂（Arm-B 型）：零引用定义只许减不许增 | AST 扫零引用定义 + 人工基线（每条写理由）双向棘轮 |
| `ratchet/` | 通用棘轮引擎域①（probe 注册表 + 装配接线层）：八探针 `pattern_count` / `line_count` / `vocab_count` / `golden_file` / `dep_exports` / `dead_code` / `structural_set` / `failure_count` | gates 条目装配 probe.check → gate_contract Report；基线写入权逐探针声明（WRITABLE=True 引擎 `--record` 只准降，False 人工 curated 拒 `--record`） |
| `sentinel/` | 审计→门禁域②（mimosa_fp_sentinel 架构收编）：台账行↔检查器 1:1 Registry、零屏蔽裁决、显式 allowlist（理由/登记人/到期三必填） | 检查器由项目侧 CheckSpec 注入；裁决以 gate_contract Report 输出（fail=存在未豁免 fail）；pass→0 / fail→1 / ContractError→2 |
| `verdict_verify/` | 裁定期核验域③：裁定期解析→目标节 grep 自证→测试义务对账→同族清零→本轮 diff 新引入面扫描 | 自证命中 ≥min_self_evidence 且至少 1 次来自 doc 之外落文面；同族模式残留 >0 即 fail；报告 dims **基础三维 = `self_evidence` / `family_residue` / `diff_scan`**（`diff_scan` 恒在），`test_obligations` 为**条件增维**（按 `--tests-dir` 插入索引 1）、`family_fanout` 亦为条件增维（给了族规格才追加）；**未执行维度不虚报 pass**（缺 `--tests-dir` 时 `test_obligations` 不入 dims，改列信封 `skipped_dims` + stderr 告警；无族规格时 `family_fanout` 维本就不产出、不参与聚合，TK-central-governance-0080 I-100） |
| `doc_gate/` | 文档门禁域④薄装配（闸体在支撑件 doc_verify_html）：rev_gate 评审收敛 / canonical 正典键双断言 / domain_check 值域三闸；`config_resolve.py` = 项目 doc-governance.json **单一解析入口**（config/ 优先 → 根；双份并存明确警告；读侧/写点共用，I-147） | 每闸一维 Report，verdict 按 gate_contract 聚合；本层只接线不复制判定逻辑 |
| `report_gate.py` | 报告面声称-证据绑定闸（TK-central-governance-0057）：完成报告里「已修/已落文/零误伤/已清零」类声称必须带 `[证据:...]` 或显式 `[意见]`；verify 步 `report-claims` 消费 | 默认结构模式 + `--execute` 抽验证据真实性；`--json` 单行信封；证据语法是契约，改动随批提交 |
| `commit_msg_gate.py` | commit-msg 链门禁：skip-log↔台账对账（孤儿豁免逐条列出）+ 回归声称闸 | message 含回归修复声称而暂存 diff 无测试改动 → 拒绝提交；契约违反单点归 exit 2 |
| `check_template_generality.py` | 模板通用性闸（TK-central-governance-0059①）：`templates/` 不得出现注册项目名/专有路径（对 `governance/active-projects.json` 比对） | 专有路径形态/配置串值 = ERROR（阻断）；裸散文提及 = **ERROR**（阻断；空理由 = ERROR）——豁免须显式登记且带理由（`templates/` 侧豁免表） |
| `check_agents_preservation.py` | AGENTS.md 内容保全不变量（TK-central-governance-0059②）：diff 级白名单——变更只许动 canonical 标记块/指针节 | 归一（含孤立标记修复）后两侧 canonical 行集合必须逐行相等；丢失/凭空新增/整块删除 = ERROR（含「为留余量删事实」形态） |
| `lib/boundary.py` | 标准边界 fixture 库（测试消费，非运行时门禁面）：NaN/inf/空串/null byte/二进制/超长/符号链接/深嵌套 JSON 构造器 | `assert_rejects_all`（坏输入全拒）+ `assert_rejects_type_matrix`（C2 类型矩阵一行生成） |
| `check_apply_contract.py`（引擎入口；闸体 `scripts/check-apply-contract.py`） | 写盘通道安全契约接入闸（TK-0055/0059 四层组合）：①白名单写盘 API + 未知兜底拒绝（`lib/write_surface.py`，仓根全量 rglob + 显式 deny 表）②运行时执法腿（`lib/runtime_audit.py` 用 `sys.addaudithook` 插桩——写事件全来自契约模块 + dry-run 零写事件）③站点基线快照 + 棘轮（`.governance/baselines/write-sites.json`，新增/变更站点即红）④诚实降级（`--undetectable` 已知不可检形态清单） | 判定/基线/运行时三腿独立可复现；新增写盘通道必须接入契约或登记归类表 + 站点基线审批 |
| `lib/` 契约核心与台账层（`gate_contract` / `ratchet_core` / `ledger` / `apply_contract` / `agents_pointer` / `testsupport`） | 四域 + 跨仓写盘通道共同消费的契约基座：统一 Report schema 与退出码（`gate_contract.CONTRACT_VERSION`）、棘轮内核（只准降/CAS/原子锁；锁值读侧单源 `gate_contract.baseline_lock_value`——顶层 `recorded_at` 优先 → `_meta.recorded_at` 回退，兼容项目侧历史形态，TK-sharpautocode-0017）、三节台账、跨仓写盘安全契约（缺省 dry-run/脏检查/原子写/执行账/auto-commit/主检出守卫/写盘前置断言，TK-central-governance-0055）、AGENTS 条款指针判据单源（`POINTER_REF` / `POINTER_BLOCK_MAX_LINES`=4 / `POINTER_SECTION_MAX_LINES`=8 + 承载判据，TK-central-governance-0076③；取值依据见 `scripts/README.md`）、测试支撑 | 非独立门——被 ratchet/sentinel/verdict_verify/doc_gate 与 `--apply` 写盘脚本引用；`--record` 写盘唯一路径 `ratchet_core.record_baseline`（占位串禁入基线，TK-central-governance-0044①；无锁值基线前置拒，TK-sharpautocode-0017） |

## 跨域通用件（G4 通用化，TASK-0060②）

**去耦合**：引擎与项目零耦合——项目专名不得出现在引擎源码；配置进项目，引擎留中央。
四域 + 写盘通道共同消费的通用件（项目侧经软链/分发获得，禁止复制；**件名为逻辑名，真源路径列为唯一落盘位置**——DOC-096 批A 补列，此前只有逻辑名、无路径，读者会去找 `name.py` 而落空）：

| 件 | 真源 | 管什么 |
|---|---|---|
| `apply_contract` | `engines/lib/apply_contract.py` | 跨仓写盘安全契约（缺省 dry-run/脏检查/原子写/执行账/auto-commit/主检出守卫） |
| `evidence_bundle` | `scripts/evidence_bundle.py` | 证据包打包（声称-证据绑定的传输形态，供审核增量消费） |
| `context_pack` | `templates/task-dispatch/context-pack.md.tpl` | 上下文预消化包（任务书/增量包生成，控 token 成本；纯模板，项目填槽） |
| `family_fanout` | `engines/verdict_verify/family_fanout.py` | 缺陷族扇出（同族清零判定的机检面） |
| `live_numbers` | `scripts/check_report_numbers.py` | 活数字对账（`<!--num:…-->` 标签与实值一致） |
| `lib_scan` | `engines/lib/lib_scan.py` | 跨检查器共享扫描层（TK-sharpautocode-0030 需求2）：os.walk 单遍 + 内容寻址持久索引（`<base>/.governance/.cache/lib_scan/index.json`，条目按 size+mtime_ns 校验）+ 提取器注册表（纯函数 `(text, relpath) -> dict`，ns/version 分区缓存）。缓存是性能件：损坏 fail-open 全量、不可写仅警告、extractor 非 dict 上抛。`--validate` 自检遍历集与 rglob 口径等价 |
| `env_classify` | `scripts/env_inherent.py` | 环境固有分级（REAL / ENV-INHERENT，worktree 拓扑固有红不计入阻断） |

## dead_code_ratchet 性能与测试（2026-09-18）

| 项 | 值 |
|---|---|
| 现算法 | `O(语料字节 + 定义数)`——`_corpus_lines()` 语料读盘只做一次 → `_line_hits()` 行级命中索引只建一次 → 每次查询 O(1) 查表 |
| 原算法 | `O(定义数 × 语料字节)`——每个候选定义都 `prod_files()` + 重读全部语料 |
| 实测（video 语料：72 文件 / 26,797 行 / 883 条非装饰器候选） | 单次 `dead_definitions()` **95.63 s → 1.07 s**；`--report` / `--check` stdout 逐字节不变 |
| 引擎测试 | `python3 -m unittest tests.test_dead_code_ratchet_engine`（中央库，44 项） |
| 缓存契约 | **实例内语料视为不变**（与改造前"每次调用读同一批文件"等价）；复用实例且语料可能已变时，先调 `invalidate_cache()` |
| 参照实现 | `_reference_hits_reference()`——改造前的朴素实现，**deprecated，仅供测试对拍**，不参与生产判定 |

**判定语义零变更**：返回集合与排序、元素格式 `文件:名字`、`check()` 三元组、
CLI 文本与退出码、配置 schema、基线纪律（不提供 `--update`）全部不动。

**已知 quirk 原样保留，不要"修好"**：`own_file` 按 `f.name`（basename）比较，
且按 `(basename, 行号)` 取值**整体**跳过语料行 ⇒ 不同目录下的同名文件被视作同一
文件、同一行号会扣减多次。改成绝对路径或"固定减 1"都会改变判定结果；已由
`tests/test_dead_code_ratchet_engine.py::TestBasenameCollisionQuirk` 钉死。

> 起因与完整落地记录（含对方案伪码缺陷的更正、语料缓存与命中索引两阶段的实测）
> 见 `docs/archive/方案B-死代码棘轮引擎性能改造（交中央治理库）.md`。

## chain_audit 配置扩展键（2026-09-15 定）

> 背景：默认口径是**纯子串匹配**（`field in 区域`，无词边界）+ `min_length=2`。
> 字段名短/常见时必然同族噪声——`era` 命中 `enumerate`/`camera`，`track` 命中
> `keyframe_track` 注释——"该链节消费了它"变成巧合；反过来，**真消费也可能只靠
> 巧合字面量在撑**，语义与证据脱节。以下两条键把证据从"碰巧出现的字符串"掰回
> **显式申报**，且**默认路径零变化**（不写这两键的配置，检测结果与旧版逐字相同）。

| 键（写在 `stages[].sources[]` 上） | 语义 |
|---|---|
| `declares: {字段: 理由}` | **显式消费申报**：该 source 消费该字段，证据=申报本身，**无字面量也登记消费**。理由非空必填（空/非字符串 = die，可溯源纪律）。显式申报的字段不受 `min_length` 过滤；字段不在 schema 里也会进矩阵（拼错不会静默消失，由 `--check` 报红）。 |
| `lexical_waivers: [字段…]` 或 `{字段: 理由}` | **词法豁免**：该 source 里该字段的字面命中**不计为证据**（治子串巧合）。**source 级**——同字段在别的 source 仍按字面判，故不会误删真消费。 |
| `field_filters.min_length`（顶层，默认 `2`） | 自动发现字段的最短长度（给子串噪声用的旋钮）；只过滤自动发现，不过滤 `declares`。 |

证据优先级：同字段同 source 既申报又命中 → 记为 `declared`。

- **快照格式未变**：仍是 `{"chains": 字段→链节列表}`，来源只进报告不进快照
  ⇒ 旧快照可读、`--check` 对未升级项目照旧通过、无需迁移；`--update` 幂等。
  > 豁免与显式申报是**配置里的事实**，本就在 diff 里可见；写进快照会让"来源"
  > 变成第二处真源（改配置要动两处），故刻意不写入。
- **可发现入口**：`chain_audit.py --config <cfg> --report --provenance`
  —— 打印矩阵（`gate(declared)` / `lexical` 标记）+ 豁免账（哪些字面命中被压掉、
  哪些豁免已空转）+ 显式申报账。
- 引擎测试：`python3 -m unittest tests.test_chain_audit_engine`（中央库）——默认路径
  黄金锁、申报/豁免语义、source 级作用域、快照兼容与幂等。

## 纪律（与 wiring-audit 豁免机制同源）

1. **引擎与项目零耦合**：项目专名出现在引擎源码 = 违规（项目用回归锁自查，见
   video `test_chain_registry.py::test_engine_is_project_agnostic`）。
2. **配置进项目，引擎留中央**：项目特定参数只写在项目的 arms.yaml/registry.json，
   不改引擎、不复制引擎。
3. **豁免只走显式登记**：基线/快照每条须可溯源（理由/随批提交），不允许默默存在。
