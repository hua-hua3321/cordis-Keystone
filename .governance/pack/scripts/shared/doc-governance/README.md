---
id: DOGOV-README
title: doc-governance 工具说明
type: reference
status: active
date: 2026-10-11
---

# 统一文档治理 — doc-governance

<!-- local-ids: W2 W4 W5 B5 | 本文档内 W2/W4 = 文档治理检查批次标签（plan_doc_structure 结构闸属 W2 批、plan_doc_hierarchy 分层闸属 W4 批）；W5 = DOC-041 工作包批次标签（review_verdict_head_tail 首尾裸判定属 W5 批）；B5 = DOC-041 继承断链指标标签——均非规则 ID -->

通用、配置驱动的文档治理工具。所有项目用同一套脚本、同一套配置格式，不再各自造轮子。

## 设计原则

1. **配置驱动** — 项目特有规则（类型枚举、ID 格式、状态机）写在 JSON 配置里，不改脚本
2. **模块化** — 32 个检查项各自独立，可在配置中启用/禁用
3. **零外部依赖** — 纯 Python stdlib，无需 pip install
4. **多输出格式** — Human 可读 + JSON（Agent 友好）
5. **跨项目** — 不包含任何项目特有逻辑

## 快速开始

### edit_plan.py — 编辑意图确定性执行器（TK-0022）

plan.json 描述 op 序列（定位以唯一 id 为主键，DOC-021 D-1 / DOC-025 A-2 五步链），
无 LLM 纯机械执行：逐 op 先验断言 → 写盘 → **整体回读强断言** → 全过才写
applied 凭证（含 plan hash/时间戳/逐 op 结果）。任一断言失败 → 回滚到执行前
字节 + 非零退出 + 不出凭证（根除「applied≠写盘」事故类）。删除类 op 必须带
`confirm_subtree_text`（用 `--dump #id` 获取子树全文人工确认），回读时做
整子树净零断言。

```bash
# 查看删除目标子树全文（构造 confirm_subtree_text 用）
python3 edit_plan.py --file x.html --dump "#note-1"
# 执行
python3 edit_plan.py --file x.html --plan plan.json --credential x.applied.json
```

### doc_governance.py — 文档治理引擎

```bash
# 用默认配置扫描
python3 doc_governance.py --project-dir /path/to/project

# 带项目自定义配置
python3 doc_governance.py --project-dir . --config project-doc-config.json

# 详细输出
python3 doc_governance.py --project-dir . --verbose

# JSON 输出（Agent 用）
python3 doc_governance.py --project-dir . --json

# 只输出 ERROR 级别
python3 doc_governance.py --project-dir . --only ERROR

# 保存报告
python3 doc_governance.py --project-dir . --output report.json

# 只跑指定检查（可重复；无视配置 enabled 开关）
python3 doc_governance.py --project-dir . --check plan_doc_structure
```

## 中央台账增改姿势（DOC-085 B4a，2026-10-17 起）

中央库台账 `docs/ISSUES.md` 是**渲染产物**（结构源 = `governance/issues.source.html`，
structured-html-v1）——台账表格**不可手改**（直写渲染物会被
`check-doc-consistency::check_issues_rendered` 漂移检查 fail-closed 拦下）。增改姿势：

```bash
# 条目编辑（断言强制，I-064：#id 选择器必须附 --expect-attr/--expect-text）
python3 <中央库>/engines/doc_gate/doc_edit.py \
  --file <中央库>/governance/issues.source.html \
  --select "#I-NNN" --expect-text "<标题子串>" replace-substr "旧" "新"

# 手工改源后重渲染（原子写）
python3 <中央库>/scripts/render_issues.py --write

# BACKLOG 收口转档（写源 + 自动重渲染）
python3 <中央库>/scripts/backlog_to_issues.py --apply
```

XML 语法坏走 `xml_lint.py --files <源> --fix`；条目 id 必须 `^I-\d+$`（渲染器强制）。

## 项目接入 — 三步走

### 第1步：复制脚本到项目

```bash
cp -r <中央库>/scripts/shared/doc-governance/ 项目目录/scripts/doc-governance/
```

### 第2步：创建项目配置

在项目根目录创建 `doc-governance.json`，基于 `default-config.json` 改写：

```json
{
  "scan": {
    "include_dirs": ["docs", "AGENTS.md"],
    "classify_rules": [
      ["AGENTS\\.md$", "active"],
      ["docs/", "active"],
      ["planning/", "reference"],
      ["archive/", "deprecated"]
    ]
  },
  "frontmatter": {
    "required_common": ["id", "type", "status"],
    "type_enum": ["PRD", "ARCH", "ADR", "TASK", "SPEC"],
    "status_machine": {
      "PRD": ["draft", "review", "active", "superseded"],
      "ADR": ["proposed", "accepted", "deprecated"]
    }
  },
  "checks": {
    "frontmatter_present": { "enabled": true, "severity": "ERROR" },
    "type_enum": { "enabled": true, "severity": "ERROR" },
    "status_enum": { "enabled": true, "severity": "ERROR" },
    "links": { "enabled": true, "severity": "ERROR" }
  }
}
```

### 第3步：运行验证

```bash
python3 scripts/doc-governance/doc_governance.py --project-dir . --config doc-governance.json
```

## 检查项清单

| 检查项 | 代码前缀 | 来源 | R10 维度 | 说明 | 默认 |
|--------|---------|------|----------|------|:---:|
| Frontmatter 存在性 | FM | DEP | frontmatter 标准 | 文档是否缺少 YAML frontmatter | ✅ |
| Frontmatter 必填字段 | FM | DEP | frontmatter 标准 | 按 type 分别检查必填字段 | ✅ |
| ID 唯一性 | ID | DEP | 编号连续性 | 同一 ID 不可出现在多个文档 | ❌ |
| ID 格式 | ID | DEP | 编号连续性 | 按 type 检查 ID 是否符合 pattern | ❌ |
| Type 枚举 | TYPE | DEP | frontmatter 标准 | type 是否在允许列表中 | ❌ |
| Status 枚举 | STATUS | DEP | 决策生命周期 | status 是否符合 type 的状态机 | ❌ |
| 依赖关系 | DEP | DEP | 引用存在性 | depends_on 引用的 ID 是否存在 | ❌ |
| Supersedes 双向 | SUP | DEP | 决策生命周期 | superseded_by 必须对应 supersedes（值可为 ID 或相对路径）+ 目标存在 + status/归档位置校验 | ✅（DOC-094 批C 实测） |
| 链接断裂 | LINK | DEP | 引用存在性 / 链接格式 | markdown 链接目标是否存在 | ❌ |
| Stale 文档 | STALE | SAC | — | 活跃文档超过 N 天未更新（`stale_source`: mtime/git） | ✅ |
| 文档体积 | SIZE | DEP | — | 文档行数超限 | ❌ |
| TBD/TODO 标记 | TBD | OX/DEP | — | 未完成的占位标记 | ❌ |
| 引用一致性 | REF | OX | 引用存在性 | 章节/任务编号引用是否有效 | ❌ |
| **索引一致性** | IDX | envoytask | **主索引 / ADR-INDEX 一致** | README 索引行 ↔ frontmatter 版本/状态/覆盖/死链（`--fix` 以 frontmatter 为真源重写失配单元格） | ❌ |
| **验收标准强制承载** | ACCEPT | R39 | — | proposal/plan/spec 类文档（frontmatter `type` ∈ proposal/plan/spec，或路径在 `docs/plans/` 下，或 `docs/*.md` 顶层且自带验收节）必须含 `## 验收标准` 或 `## DoD` 节，否则 `ACCEPT-MISSING`；**硬排除** `docs/archive`、`docs/90_归档`、`.render.md/.render.html` 镜像（I-149①）；验收节引用的 `test_*.py` / `tests.test_x` / `test_xxx` / `文件::类::方法` 不存在 → `ACCEPT-TEST-MISSING`（I-149②/I-156①）；占位只认**段级等值**的显式信号（`…`/`...`、去 `test_` 前缀后整名等值的 `placeholder`/`tbd`（`test_placeholder_validation` 这类真名照判，三轮 P2-E）、纯 x stem `test_x`/`test_xxx`、`your_*` 段、`path/to`/`some/repo` 前缀；`<...>` 内**无 `/` 的元变量**（`tests/<test_file>.py`、散文 `<test_file>`、整文件 `<test_file.py>`）按占位忽略，**含 `/` 的路径形态** `<tests/test_ghost.py>` 仍剥括号判存在性（三轮 P1-1；判别只看有无 `/`——无 `/` 的 `<test_ghost.py>` 亦按元变量忽略 = 已知边界，要判具体文件请写带路径形态；元变量文件 + nodeid `<test_file>.py::test_ok` 整条按模板，三轮 P2-3 / 四轮 P2-4）；`sample`/`todo`/`dummy`/`example`/`myproject` 及 `test_file`/`test_name` 等普通名字缺失即红，I-156②二轮）；跨仓仅在 `../`/绝对路径/显式跨仓前缀（`acceptance.cross_repo_prefixes` 或注册表项目名）时跳过，否则按本仓缺失报（I-156③）；节内提到 pytest/unittest/测试却解析不出引用 → `ACCEPT-TEST-UNRESOLVED`（WARNING advisory，不阻断，I-156④；围栏内已有可解析 nodeid、`<test>` 元变量、「无回归」结论语不提示，P2-2 二轮）；豁免 = 正文标记 `> R39 豁免：<非空理由>`。`--check acceptance` 显式跑、无视 enabled；缺省关；verify 的 `plan-structure` 步以 `config/doc-governance-verify.json` 把 severity 降为 WARNING（advisory 列存量，I-154②） | ❌ |
| 旧术语检测 | TERM | SAC | 术语一致性 | 已重命名的旧术语引用 | ❌ |
| **过时标记与回链协议** | STALE | DOC-108 | 单一事实源 | M4：stale 声明块（`<!-- stale: 原因 | 指向: #锚点或路径 | date: 日期 -->`，字段序/全角竖线容错）指向不存在 → `STALE-ORPHAN`；「附录：变更记录」列表项数 > appendix_max（默认 10，FIFO）→ `STALE-APPENDIX-OVERFLOW`（只报不改写）。lifecycle=decision 豁免（决策翻转归 R10 ADR supersede 链）；归档面不扫；围栏内不算实体；缺省关（试点=central-governance） | ✅（TK-central-governance-0118） |
| **覆盖面新鲜度联动** | COVERS | DOC-108 | — | M5：frontmatter `covers` 路径末次提交晚于文档末次提交 → `COVERS-STALE`（WARNING 提醒非阻断；单次 git log --name-only 建路径→末次提交映射，cap 4000 提交，缺 ts 走 `COVERS-CAP` INFO 不假报）；豁免=checks.covers_drift.covers_ignore 或 frontmatter covers_ignore 显式登记（命中 `COVERS-IGNORED` 可见，禁默默跳过）；叠加在 stale_docs（纯 date）之上不替换；缺省关（试点=central-governance，cron 面） | ✅（TK-central-governance-0118） |
| **process 过期未归档** | TTL | DOC-108 | — | M4 补源（月报第三计数上游）：lifecycle=process 且 ttl 已过期且不在归档目录（doc_placement.archive_dirs）→ `PROCESS-TTL-EXPIRED`（WARNING 提醒归档）；ttl 非日期形态宁少管不判；缺省关（试点=central-governance） | ✅（TK-central-governance-0118） |
| **问题台账登记** | REG | video | 单一事实源 | `docs/ISSUES.md` 台账结构：🔴/🟡 区须含证据指针、✅ 区须含验证证据（R26） | ❌ |
| **STATUS/ISSUES 一致性分工** | SIS | video | 单一事实源 | 状态面「还需要/阻塞」只放摘要+指针，禁表格化复制台账；计数一致与编号唯一（R27） | ❌ |
| **计划文档结构闸** | PLAN | W2 | — | 计划文档结构：`marker_sections` 标记节 + `q_range` 内每条 Q 判定（适用/不适用）与依据 file:line + 全文禁 forbidden_literal + `review` 枚举（常量真源 `wiring-constants.json` `plan_doc` 节，缺失/解析异常 fail-closed；`--check plan_doc_structure` 显式跑、无视 enabled）。W4 起批次成员（frontmatter `task_type` 或继承节）必答 Q 集降为 `task_types` 子集。**候选面（I-154①）**：review 键 / `<!-- plan-doc: vN -->` 锚 / `type ∈ {proposal,plan,spec}`（归档/90_归档/drafts 除外）/ `docs/*.md` 顶层且自带验收节（P2-4：`type` ∈ report/reference/governance 等非规划类型排除）；具名豁免 = 正文 `> PLAN-STRUCT 豁免：<理由>`（P2-3：理由须成句 ≥8 字、非占位，verbose 下以 INFO `PLAN-STRUCT-EXEMPT` 列清单；I-156⑤：理由须带 issue/决策引用（如 I-156/DOC-041/ADR-0001），否则豁免仍生效但报 WARNING `PLAN-STRUCT-EXEMPT-UNREF`；`I-NNN` 还须在 `docs/ISSUES.md` 台账存在，否则另报 WARNING `PLAN-STRUCT-EXEMPT-BADREF`（台账缺失不校验）），历史存量走 `legacy_exempt` 名单（来源在 wiring-constants，verbose 逐篇列 INFO） | ❌ |
| **大规划分层闸** | PLAN | W4 | — | 批次内决策 ID 唯一（`PLAN-HIER-DUP`）+ 继承引用有定义（断链报红，B5 指标）+ 含决策表必含合流节（`PLAN-HIER-MERGE`）+ 合流节 `.md` 相对路径存在（`PLAN-HIER-MERGE-REF`）+ 成员 `task_type` ∈ 键集（`PLAN-HIER-TTYPE`）（常量真源 `plan-suite.constants.json`，缺失/坏 JSON fail-closed `PLAN-HIER-CONSTANTS`；`--check plan_doc_hierarchy` 显式跑、无视 enabled） | ❌ |
| **评审记录首尾裸判定** | REVIEW | W5 | — | `docs/` 下评审/复核记录类文档（文件名白名单：含「独立复核记录」/以 `review-` 开头/含 `divergent-review`；文件名含「审核」的规划文档显式排除）：正文首、末非空行各须含裸判定 token（`PASS`/`FAIL` 独立成词，可带「判定：」前缀）且首尾一致——缺首 `RVHT-HEAD-MISSING` / 缺尾 `RVHT-TAIL-MISSING` / 不一致 `RVHT-MISMATCH`（`--check review_verdict_head_tail` 显式跑、无视 enabled；规格真源 `templates/review-gate/review-verdict-spec.md`（含回改纪律：仅补机读判定行，禁改原文结论）） | ❌ |
| **收件箱完整性** | INBOX | G3 | — | 收件箱 `governance/inbox/tasks.jsonl`（含 `archive/*.jsonl`）：①重复 ID（`INBOX-DUP-ID`，活跃面）②归档复活（`INBOX-ARCHIVE-REVIVAL`，活跃行命中归档 ID 集合）③认领态回退（`INBOX-CLAIM-REGRESSION`：in-progress+owner → pending 无 owner 且**无显式消解事件**；三腿 = 调用检出 HEAD↔工作树 / HEAD↔index（`--staged`）/ 父提交↔合并结果（`HEAD^@` 或 `--base <ref>`））④不可判定 fail-closed（`INBOX-UNREADABLE` / `INBOX-REGRESS-UNDECIDABLE`）。非中央库仓无 `governance/inbox/tasks.jsonl` 即自动 no-op（TK-0072 跨检出编号真源 / TK-0073 运行态账本防护） | ❌ |
| **真源登记表** | SSOT | DOC-108 | 单一事实源 | `ssot` 段（主题→唯一真源路径）：同一路径被 ≥2 主题声明 `SSOT-DUAL`（posix 归一）/ 登记路径不存在 `SSOT-MISSING` / `lifecycle: living` 未登记且无 `topic_relation: supersedes` `SSOT-ORPHAN` / 段形态非法 `SSOT-CONFIG`（fail-closed）。无 ssot 段 = no-op。配置见本文末 SSOT 节 | ❌ |
| **创建门禁·命名阻断** | GATE | DOC-108 | — | M2 轻量层：**staged 新增** .md 命名命中五模式锚定正则（TEMP_/DRAFT/PLANNING_/EXPLORATION_/*_v[0-9]*）→ `CREATE-GATE-NAMING`（48 小时过期物禁入 git；工作树与存量不追溯）；复用 `--staged` 通道；patterns 可配置；非法正则 `CREATE-GATE-CONFIG` fail-closed | ❌ |

> **「默认」列口径**（P2-1 订正；二轮 P2 再订正）：该列 = 内置**基础档**
> `default-config.json` 的 `checks.<name>.enabled` 初值——✅ 表示缺省启用，
> ❌ 表示缺省关（opt-in）。**⚠️ 三档并非等价**：`config.tier-light.json` 在本表
> 各检查项的**启用状态**上与基础档一致（仅省略 `issues_registry` /
> `status_issues_division` 两个 opt-in 键，键缺失 = 引擎 `.get(enabled, False)`
> 即关，语义等同 off）；`config.tier-full.json` 在此基础上**批量覆写启用** opt-in
> 项（实测：表中 `plan_doc_structure`、`review_verdict_head_tail` 在 tier-full
> 里均为 `true`，`inbox_integrity`/`plan_doc_hierarchy` 仍为 `false`）。
> **「已接入 verify 步」与「缺省启用」是两回事**：`inbox_integrity` /
> `plan_doc_structure` / `plan_doc_hierarchy` / `review_verdict_head_tail`
> 在基础档缺省都关，但中央库 `governance.py verify` 的 `plan-structure` 步用
> `--check` **显式跑**（`--check` 无视 enabled 开关，tier 覆写与否不影响该步）。

> **判据边界**（P2-5）：①重复 ID 只查**活跃面**——归档面内部同日重复（崩溃重跑
> 产物）刻意不报；②「归档复活」= 活跃行命中归档 ID 集合（活跃 ∩ 归档），不是
> 「活跃+归档全体去重」（归档面内部重复属归档面历史，见①）；③认领态回退腿的
> 旧/新态**同取调用检出**（编号真源归主检出是另一条腿，两腿各自同源，禁跨源比对）；
> ④认领态回退腿的显式消解豁免须**时序成立**——`released_date`/`escalated_date`
> 不得早于旧态 `claimed_date`、亦不得晚于当前时刻（落在「旧态认领 → 新态」
> 窗口内且非未来写入），事件日期缺失/不可解析、陈旧或未来事件一律不豁免
> （fail-closed）。


分层闸 finding code 全集（W4-A；含断链码，命名式 ID 闸按惯例只在围栏内列示例）：

```text
PLAN-HIER-DUP / PLAN-HIER-B5 / PLAN-HIER-MERGE / PLAN-HIER-MERGE-REF / PLAN-HIER-TTYPE / PLAN-HIER-CONSTANTS
```


> DEP = digital-employee-platform, SAC = SharpAutoCode, OX = ox, envoytask = 2026-08-15 实战反馈泛化
> 「R10 维度」列对账 rules/common/10-doc-governance.md §5 的检查维度菜单；标 — 的为健康类检查，不属 R10 菜单。

## 配置参考

完整配置定义见 `default-config.json`：

- **scan.include_dirs** — 扫描目录列表（支持 `.` 表示项目根）
- **scan.classify_rules** — 目录正则 → 状态映射
- **frontmatter.required_common** — 所有文档都必填的字段
- **frontmatter.required_by_type** — 按 type 的必填字段
- **frontmatter.allow_missing_frontmatter_in** — 允许无 frontmatter 的目录
- **frontmatter.type_enum** — 允许的 type 值列表
- **frontmatter.status_machine** — 每个 type 允许的 status 值列表
- **frontmatter.id_patterns** — 每个 type 的 ID 格式 regex
- **checks.\<name\>.enabled** — 是否启用该检查
- **checks.\<name\>.severity** — 显式覆盖该检查的输出级别（ERROR/WARNING/INFO）；不配置 = 检查代码内默认级别；bool 简写（`"links": true`）不覆盖级别
- **frontmatter.id_field** — doc_id 取自哪个 frontmatter 字段（默认 `id`；项目标准用 `doc_id` 等别名时配置）
- **index_sync.readme_name / columns / columns_overrides / id_cell_pattern / collective_pattern / exempt** — 索引一致性检查的索引表结构（默认列序 id/链接/状态/版本；**列序判定优先级 = columns_overrides（按路径后缀覆写）> 索引表头自动映射 > 全局 columns**；集合行如 `ADR-001~009` 链接目录即覆盖目录内全部文档；exempt 为导航式根索引/元文档豁免名单；行含文档链接但 id 词法不符 → `INDEX-ID-SUSPECT` WARNING，不再静默跳过；**列序按表逐张计算**（同文件多表各用自己的表头解析，图例/速查表不会被当作文档索引表）；`--auto-index` 只在「表头可直接映射四核心列」或 `columns_overrides` 显式指定的表插入，fenced code block 内的示例表不参与；`--fix` 写回单元格按本行实际解析列序，非全局 columns）
- **index_sync.html_sources** — IDX 旁路结构化 html 的采集 glob（默认 `["docs/**/*.html"]`；`[]` = 显式关闭）。**须为项目内相对 glob 的字符串 list**：写成字符串或绝对 glob 会产 `INDEX-HTML-SOURCES` ERROR（fail-loud，不再静默关闭/裸崩）。
- **index_sync.baseline_path** — 索引 baseline（默认 `.governance/baselines/doc-index-sync.json`）。`--record-baseline` 当次把已记录违例降级为 INFO（显式放宽本身 exit 0），同次新违例仍以 ERROR 阻断；记录按 **check 面合并**：只替换本次运行的 check（`index_sync`/`doc_placement`）的条目，其它面条目原样保留，重复执行同一 record 幂等（entries/checks 不丢不变，`checks` 由合并后条目推导）；`INDEX-BASELINE-SUPPRESSED`（INFO）/`INDEX-BASELINE-STALE`（WARNING）/`INDEX-BASELINE-HAND-EXPAND`（WARNING）/`INDEX-ROW-ADDED`（INFO）**不受 `checks.<name>.severity` 覆盖**。
- **镜像派生真源 = frontmatter `derived-readonly: true`**（P2-6）——带该键的文档（`.render.md` / 手工镜像）**不入 IDX 分母、不报 `INDEX-MISSING`/`INDEX-COUNT-MISMATCH`**；判定不再看文件名。存量旧镜像（`.render.md` 但没有 `derived-readonly: true`）会按普通文档入账并报 ERROR——迁移姿势：按 `check-html-doc`（`engines/doc_gate/md_to_html.py`）重新导出镜像，或补 `derived-readonly: true`。
- **`_user_disabled`（install 翻转豁免）** — `checks.<name>._user_disabled: true`（check 级 boolean）表示「用户显式关闭，`hooks/install.sh --apply` / `sync_project_hooks.py --apply` 不得再翻回 true」；删掉该键或显式改 false 才恢复自动翻转语义。形态唯一（boolean，不是 list），无独立 CLI 写入方——手工在配置里加该键即可锁定。
- **doc_governance.py 配置发现** — 不带 `--config` 时自动查找 `<项目>/config/doc-governance.json` → `<项目>/doc-governance.json`（与 check-html-doc 钩子同构），找不到才回退内置默认，报告头标明实际配置路径
- **配置解析单一入口（I-147）** — 该优先级已收敛到 `engines/doc_gate/config_resolve.py`：`doc_governance` / `doc-tier-check` / `doc_verify_html` / `md_to_html` 与 bootstrap / doc-heavy-scaffold **写点**共用；**双份并存时以 `config/` 为准并向 stderr 发明确警告**（每项目每进程一次），不再静默分叉。写点规则 `target_config_path()`：任一既有配置优先（绝不制造第二份），都无时 `config/` 目录存在写 `config/`、否则写根
- **health.stale_days** — stale 阈值天数
- **health.stale_source** — `mtime`（默认）| `git`（取最后提交时间，clone/checkout 重写 mtime 后仍准确；失败回退 mtime）
- **health.max_doc_lines** — 文档行数上限
- **references.patterns** — 引用模式 {名称: 正则}
- **terminology.old_terms** — 旧术语映射 {旧术语: 新术语}
- **checks.issues_registry.path** — 问题台账相对路径（R26；默认 `docs/ISSUES.md`）
- **acceptance.type_values / plan_dirs / marker_globs / required_sections / exempt_marker / exclude_dirs / exclude_suffixes / check_test_refs / test_root / test_file_glob** — R39 机检（`acceptance` check）作用域与判据：`type_values`（默认 proposal/plan/spec）或 `plan_dirs`（默认 docs/plans）命中即受检；`marker_globs`（默认 `docs/*.md`，顶层非递归）命中的文档**自带验收节**时纳入（战略/总纲类，I-154）；`required_sections`（默认 验收标准/DoD）任一标题命中即通过；`exempt_marker`（默认 `R39 豁免`）用于正文豁免标记 `> R39 豁免：<非空理由>`（空理由不豁免，且豁免文档跳过引用判据）；`exclude_dirs`（默认 docs/archive、docs/90_归档、90_归档）与 `exclude_suffixes`（默认 .render.md/.render.html）为硬排除；`check_test_refs`（默认 true）+ `test_root`（tests）+ `test_file_glob`（test_*.py）启用「验收节引用的测试存在」判据
- **checks.status_issues_division.status_path / issues_path** — 状态面与台账面文档相对路径（R27；默认 `docs/STATUS.md` / `docs/ISSUES.md`）；两份文档须成对，启用即承诺建立

## SSOT 写入协议（DOC-108 P1，2026-11-08，TK-central-governance-0116）

两检查项随本文件打包分发，**config 门控默认关**——项目在 doc-governance.json 显式启用。

> 补正注（R23，2026-11-08 收口清偿）：中央库自身 hooks.json 接线曾于 ace470c0 声称但实际未落盘，本清偿提交真补齐（pre-commit 步+triggers+profile.docs 收编）并以回归锁 tests/test_docgov_wiring_clearance.py 钉住；此前'已接线'表述作废。

### ssot_check（M1 真源登记表）

配置形态（doc-governance.json 顶层新增 `ssot` 段）：

```jsonc
{
  "ssot": {
    "architecture": "docs/40_架构设计/40_01_架构设计.md",
    "status": "docs/STATUS.md"
  },
  "checks": { "ssot_check": { "enabled": true } }
}
```

红四码：`SSOT-DUAL`（同一真源路径被 ≥2 主题键声明；判定前路径 posix 归一，
大小写按登记串原样比较不做 casefold——JSON map 键唯一，「同主题两处声明」的
机械可判定形态即同值多键）、`SSOT-MISSING`（登记路径不存在）、`SSOT-ORPHAN`
（扫描面内 frontmatter `lifecycle: living` 文档未登记任何主题且未声明
`topic_relation: supersedes`）、`SSOT-CONFIG`（段形态非法，fail-closed）。
未配置 `ssot` 段 = 检查 no-op（未启用 M1 的项目不凭空报红）。

### creation_gate_naming（M2 轻量层·命名阻断）

```jsonc
{ "checks": { "creation_gate_naming": {
    "enabled": true,
    "patterns": ["^TEMP_", "(^|[._-])DRAFT([._-]|$)", "^PLANNING_",
                 "^EXPLORATION_", "_v[0-9]+\."] } } }
```

只对 **staged 新增**（`git diff --cached --diff-filter=A`）的 `.md` 生效
（48 小时过期物禁入 git；工作树草稿与存量不追溯）。通道复用 `--staged` CLI
形态（signature "inbox"），未新增钩子通道。命中 → `CREATE-GATE-NAMING` 红；
patterns 含非法正则 → `CREATE-GATE-CONFIG`（fail-closed）。

### 字段契约边界

`lifecycle`/`covers`/`topic_relation`/`ttl` 的**枚举与形态执法唯一实现点 =
`scripts/validate_frontmatter.py`**（DOCS_OPTIONAL / LIFECYCLE_VALUES_DOCS）——
本引擎只消费值、不复读枚举。中央库 docs/ 侧 lifecycle 的日常执法面 =
doc-consistency/audit 链（pre-commit validate-frontmatter 触发域仅 rules|candidates）。