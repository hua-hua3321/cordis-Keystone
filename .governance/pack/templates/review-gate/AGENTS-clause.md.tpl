<!-- local-ids: G3 G4 G5 | G1-G5 = TK-0048 断点编号；W2/W5 = DOC-041 工作包编号（均非规则 ID） -->
### wiring-audit（接线拷问 v2，十七问）

- **规划期强制**：创建或修改 `{{TASK_DIR}}/*.md`（拆任务 / 写验收标准），或规划守卫 / 闸门 / 配置键 / 新接缝时，**必须先完整执行** [`.governance/skills/wiring-audit/SKILL.md`](.governance/skills/wiring-audit/SKILL.md) 的拷问清单（v2 十七问），并把答案固化为任务文件的两个章节：`## 接线对账表`（Q1-Q5 接缝对账）+ `## 拷问摘要`（Q6-Q17 判定与依据）。**拷问在规划期执行**（状态切到"执行中"之前），不得实现后倒推填——`{{TASK_CHECK_CMD}}` 在"执行中"状态强制校验必填项（Q6/Q12/Q13/Q14/Q15/Q16/Q17）的证据指针（file:line / 测试名 / grep 输出）。跳过 = 机器臂拦截（Arm-C）。
- **扩问必须走命令（R21 联动，2026-08-29 起）**：新增/扩展拷问项必须用中央库 `python3 scripts/governance.py add-question <问题文件>`（只手写问题内容本身，真源插入/口径替换/常量锚点/技能渲染/id-spec/TEMPLATE 骨架/同步/四重复检全自动）；**禁止手工多点改 Q 口径**——Q15 升级漏回灌真源、Q16/Q17 手工滚导致 TEMPLATE 回归，两次事故同根因。
- **执行期自动**（无需任何人记得）：Arm-A（配置键 ↔ 生产消费点对账）、Arm-C（任务文件接线对账表 + 拷问摘要存在性 + 必填 Q 锚点 + 执行中状态证据指针）、Arm-D（受保护资源 ↔ 拒绝用例覆盖）随 `{{TEST_CMD}}` 门禁逐文件执行；Arm-B（死代码棘轮，生产不可达导出不得新增）= `{{ARM_B_CMD}}`，CI 阻断。豁免只走显式登记（SKILL.md 豁免机制），不允许默默存在。
- **终审送审**（review-gate 门闩联动）：完工送审时，送审材料必须附上任务文件『接线对账表』**和**『拷问摘要』的**原文**与门禁命令清单（`{{TEST_CMD}}`、`{{ARM_B_CMD}}`{{TYPECHECK_SENTENCE}}）。独立审核员复跑门禁即等于复跑四个机器臂（Arm-A/B/C/D），按对账表逐行核对接线、按拷问摘要逐项核对 Q6-Q17（随机抽查证据指针实跑验证，对不上即 FAIL）；缺少对账表或拷问摘要原文的送审会被审核员退回。

## 完成门禁（DOC-031 契约，2026-10-08 起）

- **完成定义**：修复/交付声明完成前，必须运行项目门禁并贴 exit 0 输出：
  项目 TEST_CMD + `.governance/engines` 探针门禁（gates.yaml 有基线的探针
  逐个 check）+ 批次内有 verify_gate 的加跑 verify_gate。任一步非 0 = 未
  完成，禁止以部分通过充当完成。
- **收口转档（G3/TK-0048）**：批次收口固定步跑 `python3 scripts/backlog_to_issues.py`
  （缺省 dry-run 检测 BACKLOG 未清偿→ISSUES；`--apply` 才写盘）+ close_gate
  双命令（verify_gate + verdict_verify，G4）。
- **回归声称必附测试**（commit-msg 闸自动执法）：message 含 fix/修复/修正
  字样而 staged diff 无测试文件改动 → 提交被拒；确无测试面的走
  HOOKS_SKIP 显式留痕（skip-log + 台账，禁静默）。
- **同族清零**：修复被点名缺陷后，grep 同族位置全量修复或声明豁免——
  完成定义 = 该缺陷类全仓计数 0，不是被点名处为 0。
- **边界七件套自查**：新代码路径提交前对照（空串/纯空白/null byte/
  NaN·inf/超长/二进制/绝对路径）——缺失即测试广度不足。
- 完整纪律见中央库 `templates/review-gate/fix-discipline.md`（派单时注入）。
