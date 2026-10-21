# fix-discipline — 修复代理派单纪律模板（DOC-031 复盘提炼，2026-10-07）

<!-- local-ids: B1-B5 C1-C3 | DOC-031 §7 第 3 步基建/增补与测试广度任务编号（批次派单据自维护，定义见合并 commit 2523b6b 的任务书） -->

> 用法：lead 向修复代理派修复单时，将本文件全文注入代理 prompt（或按条引用）。
> 真源：本文件（templates/review-gate/，软链分发）。来源与实证：DOC-031 12 轮
> 审核循环五根因复盘（同目录方案文档 §9；知识库跨项目决策 2026-10-07 经验卡）。
>
> **通用化注记（TK-central-governance-0060）**：本文件**项目无关**（纪律条文
> 不含注册项目名/专有路径），随 bootstrap / review-gate-bootstrap 下发；
> 项目差异走配置与族规格 JSON。五面收口总账见
> `docs/archive/2026-10-10-G4-0060-通用化清单.md`。

## 五条修复纪律（每次修复 diff 强制自查，逐条留证）

1. **同族清零**：修复被点名的缺陷后，必须回答"这个缺陷类在全部同构位置
   还有几处？"——grep 按「同 API / 同模式 / 同异常家族」枚举，逐处修复或
   逐处声明豁免理由。**完成定义 = 该缺陷类全仓出现次数为 0**，不是"被点名
   那一处为 0"。修复单须带字段：「本缺陷类全仓同类位置：N 处，已修 M，
   豁免 K（理由）」。（实证：ReDoS 同族 3 轮、裸 ValueError 同族 3 轮）
   → 机械面（**修复后扇出**）：`python3 -m engines.verdict_verify.family_fanout
   check --spec <族规格.json> --root .`（见下「修复后扇出核查」节）。
2. **不变量随 diff 走**：提交前过固定不变量清单，新代码路径逐条对照：
   - 一切 raise 是契约类型（禁裸 ValueError/KeyError/TypeError 逃逸）
   - 一切校验分支 fail-closed（禁静默跳过/静默吞/默认值兜底放行）
   - 边界七件套：空串 / 纯空白 / null byte / NaN·inf / 超长 / 二进制 / 绝对路径
   - 并发面：check-then-act 必须锁内 CAS；exists→read 必须改 try-read
   - 资源面：replace 前 fsync、新建文件目录 fsync、锁/临时文件清理策略
   - 注入面：config/基线字段直达报告或执行路径的，逐一验型 + 白名单
   - 同名去重：可按名归属的集合（dims/条目）禁重复名
3. **断言最窄化**：assertRaises 一律断言最精确类型，禁断言父类
   （ContractError ⊂ ValueError，断言父类 = 假绿）；存在性/文本 grep 类
   测试必须标注"占位自检，非行为测试"。
4. **回归声称必附测试**：commit message 声称"无回归/零误伤/修复"的，
   diff 必须含 tests/ 改动；无测试附带的回归声称自动打回。
   （实证：某 commit 声称零误伤实际误拒全部合法形态，零测试附带）
5. **等价验证必须双向**：对拍/等价性验证必须同时有正例（违例被拦）和
   负例（清债放行）且 fail 路径有实录；空对空（双 0 违例）记 SKIP 不计
   PASS。验证器自身不许消费被验证方的输出作期望值（防自证循环）。

## 九条模板条文（提示词层，机械不可判定故不进引擎）

6. **编号预登记**：审核发现编号前缀（WB/FV/DEC 等）开工首日决定——登记
   进 doc-id-registry，或全程中性措辞（"审核单N-x"）。禁中途混用。
7. **docstring 运行命令必须实跑**：代码 docstring 中给出的运行方式，写入
   前实跑一次；禁凭记忆写。
8. **行为差异必须裁定入档**：同族模块间有意的行为差异，入 DECISIONS.md
   并锚定各自旧实现——未裁定 = 漂移。
9. **核验员双职责**：修复核验 = 验旧账清零 + 扫本轮修复 diff 新引入面，
   后者为必填报告节。
10. **对拍重放锚定**：等价验证的"旧侧期望值"必须来自旧实现真实输出
    （stdout 解析或直调旧函数），禁重放逻辑自算；注释锚定旧实现行号。
11. **新测试先跑一次红**：新增测试首跑即绿的，须说明为何不可能假绿；
    防同义反复。
12. **机械改名用工具**：标识符重命名后，提交前 grep 旧名全仓清零自证；
    f-string/转义类语法修复必须实跑该分支一次。
13. **挂账必须全文登记进仓**：审核发现被挂账（延后处理）时，逐条原文+
    fix 方向写入仓内登记文件（如 DOC-031-parity/BACKLOG.md），禁只存在
    于 merge commit 摘要或会话记忆——后续实施代理检索不到 = 挂账变
    丢失。（实证：DOC-031 第 4 步实施代理检索 WB13/WB10 挂账全文，
    仓内零命中，被迫 lead 转贴）
14. **跨项目写盘只走登记通道**：会话内禁顺手修改其他项目/中央库文件；
    合法通道仅两个——统一部署脚本（deploy_governance_links --apply，
    有登记/dry-run/三态报告）与收件箱投递（submit-task 分诊）。「跨项
    目写盘禁令」条款指前者场景，不构成对登记通道的否定。
14. **挂账收口转台账**：批次收口（合入 main）时，登记文件未清偿条目
    逐条转入项目问题台账（docs/ISSUES.md，带原编号回指），登记文件
    退役进归档——禁长期并存形成第二事实源（候选 R35）。
    （实证：某项目台账散在 audits/+meta 致 ISSUES.md 缺位）
15. **覆盖面变更必 check-bump**（I-088，固化进修复轮自检）：凡 diff 触及
    pack 覆盖面（`engines/`、`hooks/`、`scripts/shared/` 及 `PACK_FILES`
    显式清单——含**纯 docstring/注释**改动），**每轮提交前**必须跑
    `python3 scripts/governance_pack.py check-bump`；红则按提示
    `bump --reason … --changed …` 后再提交。实现轮 bump **不豁免**后续
    轮次（审核精化/收尾轮再改覆盖面仍须再 bump）。
    （实证：`G8`/`G10` 与 `TK-sharpautocode-0019` 四次同型——pre-commit 不含
    check-bump，漏 bump 逃到 verify 才红；「只改注释不算改覆盖面」误判
    连续两批成立。提醒腿不可替代本条自检义务。）

## 首轮缺陷族注入（defect-families.md）

派首轮"新挖引导轮"审核单时：把 templates/review-gate/defect-families.md
全文 + verdict_verify family_extract 生成的项目当期未清偿缺陷族，一并注入
审核 prompt 检查要求节。白板收敛轮不注入（R30）。退出机制见该文件
「注入与退出机制」节。

## 修复后扇出核查（TK-central-governance-0056，family_fanout）

`defect-families.md` + `family_extract` 管**审核前注入**（当期未清偿族清单）；
本节管**修复后扇出**——回答「A 处修了，同族 B 处还有没有？」（实证：
`###` 终止符只修 pointerize，同族在 `check-sync.py`×2 与 `session_distill.py`
被下一轮审核抓出；「修 A 漏 B」同一批次 3 次）。

族规格 JSON（`--spec`）：`defect` 必填（缺陷形态正则）；`fixed` 可选
（修正形态正则，命中且 defect 已不命中 = 已修）；`scope` / `include`
圈定扫描面；`waivers` 为豁免声明。

```json
{"family": "markdown-section-terminator",
 "defect": "(?=\\n## ", "fixed": "(?=\\n#{2,3} ",
 "scope": ["scripts"], "include": ["*.py"],
 "waivers": [{"path": "scripts/legacy.py", "line": 12,
              "reason": "待迁移，见 I-0xx", "owner": "<登记人>",
              "expires": "2026-12-31"}]}
```

```bash
python3 -m engines.verdict_verify.family_fanout table --spec family.json  # 人读三态表
python3 -m engines.verdict_verify.family_fanout check --spec family.json  # 0=清零 1=未清零
# 审核轮入口（与裁定期核验同一次调用）：
python3 -m engines.verdict_verify.engine --doc <收敛记录> --family-spec family.json
```

三态：**待修**（defect 仍命中）/ **已修**（已迁移到修正写法）/ **声明豁免**
（理由 + 范围 + 登记人 + 到期**四必填**；过期豁免不压制命中，空转豁免报红）。
判定：待修或过期豁免 > 0 → `family_fanout` 维 fail，**未清零不得进审核轮**。
纪律：每修掉一个 pattern，就用该 pattern 做一次扇出，三态表贴进修复报告
（报告面证据见下节）——「修 A 漏 B」不再靠审核员白板兜。

## 报告面声称-证据绑定（TK-central-governance-0057，report_gate）

commit 面的 `commit-msg-claims` 闸管 message；本节管**报告**：完成报告里
每一条「已修 / 已落文 / 零误伤 / 已清零 / 已通过」类声称必须带**可机验证据**，
否则显式标为 `[意见]`（实证：「声称≠实况」同一批次 7 次，全部靠独立审核方抓出）。

| 证据写法（同 BULLET 块内，可写续行） | 语义 |
|---|---|
| `[证据:cmd=<命令>]` | 实跑，rc 必须为 0（不支持管道/重定向——`shell=False` 注入边界）|
| `[证据:file=<路径>[:<行号>]]` | 文件（及行）存在 |
| `[证据:grep=<正则>@<路径>]` | 命中 ≥1 |
| `[意见]` / `（意见）` | 显式降级为意见，不要求证据；**只认块首逻辑行**（TK-0068③）|

块边界（TK-0068③）：空行、`#` 标题行、`|` 表行均断块；标题行自身不作声称；
每条表行自成一（声称）块——表内「已修复/已清零」不得借相邻行或尾部「（意见）」
整表洗白。`--sample` 必须 ≥1（`0` 即空转，按契约错误 exit 2，TK-0069②）；
`--json` 时 stdout 只出单行 JSON，人读问题清单走 stderr（TK-0069①）。

```bash
python3 -m engines.report_gate check --report <报告.md>            # 结构闸
python3 -m engines.report_gate check --report <报告.md> --execute  # 抽验证据真实性
python3 -m engines.report_gate scan --dir governance --pattern '*report*.md'
```

无证据声称 / 证据抽验失败即红（`--sample N --seed S` 可复现抽样，`N≥1`）。
中央库自身已把该闸挂进 `governance.py verify`（`report-claims` 步）。

## 完成前置门禁（对齐 AGENTS-clause「完成门禁」条款）

修复/交付声明完成前：跑项目门禁（gates 探针 check + TEST_CMD + 有
verify_gate 的批次加跑）exit 0 并贴输出；lead 侧重跑复核，环境差异导致
不过 = 打回。声称-实证不符记一次「幽灵交付」（三次触发正式警告）。

## 引擎化对照（哪些已不必靠自觉——落地后从本文件移入"已完成"节）

| 纪律 | 引擎化载体 | 状态 |
|---|---|---|
| 边界七件套 | engines/lib/boundary.py fixture 库 | 实施中（第 3 步 B1） |
| 断言最窄化 | testsupport AST 扫描告警 | 实施中（B2） |
| 回归附测试 | commit-msg 门禁（fix 无 tests/ 改动→拒） | 实施中（3b/B3） |
| 等价验证双向 | parity record() 强制正负例 | 实施中（B4） |
| 同族清零 | verdict_verify 缺陷类标签+模式 grep（3a/B5）+ **修复后扇出 family_fanout**（TK-central-governance-0056）| ✅ 已生效（扇出：`family_fanout check --spec`）|
| 声称-证据绑定 | 收口门（P0/P1=0）+ verify_gate + **报告面 report_gate**（TK-central-governance-0057，`governance.py verify` 的 report-claims 步）| ✅ 已生效 |
| 快照数字手写 | 报告数字活填/对账 `check_report_numbers.py` + 证据包 `evidence_bundle.py`（TK-central-governance-0053）| ✅ 已生效 |
