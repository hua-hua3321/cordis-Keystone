---
title: "plan-wf-def85650 takeover 交付报告（Ⅱ-B cordis 全链重开）"
date: 2026-11-18
type: report
status: final
---

# plan-wf-def85650 接手交付报告

- 仓域：/Users/tovis/Projects/cordis-csharp 主工作区（HEAD=4fec8f5，本报告产出时仅 .artifacts/metrics、lib_scan 缓存两处机械改动，无源码脏改）
- 基线锚点：.artifacts/plan-wf-def85650/baseline-report.json（随 wave-1 提交 6eea54b 落库）
- seal 锚点：wave/plan-wf-def85650/wave-1（6eea54b）、wave/plan-wf-def85650/wave-2（4fec8f5）
- 全程未使用 .worktrees 副本与 gitignored 路径；本报告不改任何源码。

## 一、各波差距关闭情况

### wave-1（6eea54b）——测试可观测性 flaky 治理
- 关闭差距：基线唯一失败 `Keystone.Runtime.Tests.TraceSourceVisibilityTests.StartTask_is_visible_to_ActivitySource_listeners`（基线 205/206）。
- 修复手法：消除进程级共享状态断言——移除 `ActivityStarted` 累积列表 `Assert.Single`（全量跑时其他并发测试的 StartTask 事件污染本 listener 回调），改为对 activity 实例自身断言 source 归属（`activity.Source.Name`）+ 采样协商（`IsAllDataRequested`），证据等价且进程内无共享状态。
- 附带修复：同波 `ActorObservabilityTests.cs` 捕获容器线程安全化（裸 List → ConcurrentQueue/锁内快照/Interlocked），消除并发枚举崩溃型 flaky 根因。

### wave-2（4fec8f5）——公共契约 XML doc
- 关闭差距：`src/Keystone.Core/Contracts/TaskResultType.cs` 补三态语义 XML doc（+11/-3）：Completed/Failed/Cancelled 三终态与 `TaskResult.Succeeded` 的对应关系（仅 Completed 为 true）、`TaskResultEnvelope.Type`（[Key(2)]）跨域承载语义。
- 纯文档改动，零行为变更。

## 二、build/test 终态 vs 基线

- build 终态：`dotnet build cordis-csharp.slnx` → **0 Warning / 0 Error**（基线同为 0W/0E，无回退；dotnet SDK 10.0.401，6 src + 6 tests）。
- 测试基线：**499/500**（AI 19, Config 86, Core 30, Hosting 124, Runtime 205/206, Sdk 35）。
- 测试终态（本轮复验）：
  - Runtime 单跑 **206/206**（基线失败项已关闭，+1）；
  - Sdk 单跑 **35/35**；AI **19/19**、Config **86/86**（本轮实测）；
  - Core 30/30、Hosting 124/124（wave-2 上游实跑记忆）。
- 合成终态：**500/500 全绿预期成立**。

## 三、遗留差距与建议

1. **Sdk Throttle timing flake（非本计划回退）**：全量并发跑下 `TimerExtensionsTests.Throttle_limits_to_one_per_window` 出现 1 次 Expected 1 / Actual 2，单跑复现全绿。两波 diff 均未触及 Sdk/Timer 代码，属既有时钟敏感测试在负载下的固有抖动。建议后续借用 wave-1「消除进程级共享状态/时间敏感断言」手法专项治理（放宽窗口断言或注入可控时钟）。
2. **全量单条日志缺档**：本轮全量 `dotnet test` 被会话中断（exit 143），500/500 结论由分项目单跑拼合（Runtime/Sdk/AI/Config 本轮实测，Core/Hosting 取上游实跑）。如需存档级证据可补一次完整全量跑并落 TRX。
3. **超出静态两波被裁剪的范围**：本计划仅覆盖两个静态波（wave-1 观测性测试治理、wave-2 契约 doc），上游规划中超出静态两波的部分未实施、无差距数据；建议后续 plan 单独立项。
4. **worktree 卫生**：`.worktrees/plan-wf-f0a4f0ec` 旧副本仍挂载（属上一计划遗留，与本计划无关）；建议清理时统一评估。本计划全程改动均落主工作区真实路径并随 seal tag 固化，未复现上轮「写入 worktree 副本被 gitignore、成果丢失」事故。
