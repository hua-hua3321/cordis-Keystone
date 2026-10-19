# review-gate 治理配套模板簇

> 服务于 review-gate 完工送审体系（独立审核员 + 审核门闩）的项目级配套引导。
> 由 `review-gate-bootstrap` 技能在项目内引导生成；本目录是**唯一真源**，
> 项目内生成物是代入真实值的**投影**（C207 索引派生原则）。

## 成熟度

- validated-projects: 1（一个注册项目，S3-C 死代码守卫事故整改，2026-08-18 起；
  项目名以 `governance/active-projects.json` 注册表为准——本模板不复述项目名）
- 十七问清单已实战验证；机器臂仅在一个项目技术栈（bun + knip + runtime-config）验证过
- 跨项目 FAIL 模式交叉验证 ≥2 个项目后，按正常生命周期流程评估晋升
  （阈值真源：[`governance/PROMOTION.md`](../../governance/PROMOTION.md) §二；
  本文的「≥2」与该处一致，改动时以真源为准）

## 簇内文件

| 文件 | 用途 |
|------|------|
| `SKILL.md.tpl` | 十七问拷问清单（生成到项目 `.governance/skills/wiring-audit/SKILL.md`）|
| `AGENTS-clause.md.tpl` | AGENTS.md 治理条款（规划期强制 + 执行期机器臂 + 终审送审）|
| `reconciliation-section.md.tpl` | 任务文件『接线对账表』空章节模板 |
| `zero-context-review.md` | 零限制对照审核协议（TK-0018）：带视角双代理收敛 + 零限制对照代理持收敛判定权；输入白名单/探查路径摘要/复验轨+新挖轨分层（全量收敛闸 ≤1 次/批）。协议文档（无占位符，非 `.tpl`），引用不投影 |

## 占位符参考（`{{...}}` 由 bootstrap 技能从项目实读代入，禁止手填假值）

| 占位符 | 含义 | 发现来源 |
|--------|------|----------|
| `{{SRC_DIR}}` | 生产源码目录 | 目录扫描（apps/api/src、src/、lib/ …）|
| `{{TEST_FILE_GLOB}}` | 测试文件匹配 | 测试框架惯例（src/__tests__/*.test.ts …）|
| `{{TASK_DIR}}` | 任务文件目录 | 项目惯例；无则提议 `meta/tasks/` |
| `{{TEST_CMD}}` | 全量测试门禁命令 | package.json scripts / pyproject / Makefile |
| `{{TYPECHECK_CMD}}` | 类型检查命令 | 同上；无类型系统则删该句 |
| `{{LINT_CMD}}` | lint 命令 | 同上；无则删该句 |
| `{{CONFIG_READER}}` | 运行时配置读取调用形式 | 配置体系探测；探测不到则降级为通用表述 |
| `{{ARM_B_CMD}}` | 死代码棘轮命令 | knip 存在时生成；否则该臂降级为「需人工建设」 |

**宁空勿假**：任何占位符无法从项目中发现真实值时，写「需人工补」并明说，
不许编造命令名或路径——破碎门禁比没有门禁更糟。
