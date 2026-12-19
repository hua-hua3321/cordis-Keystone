---
id: ADR-0019
title: volatile 配置精细通道——字段级原地提交 + 显式订阅（批判性借鉴裁定）
status: accepted
date: 2026-12-19
deciders: [tovis, keystone-agent]
tags: [config, volatile, hot-update, subscription, otel]
---

# ADR-0019：volatile 配置精细通道——字段级原地提交 + 显式订阅

## 背景

用户裁定（2026-12-19）：借鉴策略从"全部语义按 Cordis 对齐"升级为**批判性借鉴**——
以插件体系整体最优为准，对无优化方向或有负面影响的改进慎重处置。

Cordis loader 自 2026-09-21 起引入 volatile schema 机制（`3f7016a422` + 后续 10+ 轮
重构）：schema 标 volatile 的字段变更不重挂载插件——`equalExceptVolatile` 判定 +
`_commitVolatile` 原地提交 + 定向 `loader/volatile-update` 事件。Keystone P69 的原地
通道是**实例级**（同 ALC 新实例重建），高频配置微调（日志级别/超时/开关）仍触发
dispose→重建→effect 收敛全链，有抖动成本。

## 决策

### 采纳：volatile 判定面 + 精细通道（对齐上游）

- `ConfigField.Volatile` 标记 + `ConfigSchema.EqualExceptVolatile(prev, next)`：
  缺省字段按 schema default 参与比较（absent-as-default）、schema 外字段严格比较、
  volatile-only 差异 = 相等；
- 宿主 `UpdatePluginAsync` 判定链：唯一变化是 config 且 volatile-only → **精细通道**
  （`PluginLoader.ApplyVolatileUpdate`：订阅就地提交，插件实例完全不重建）；
  普通/混合变化 → 既有 P69 原地通道（同 ALC 新实例）；
- `ConfigChangedFact(entryId, changedKeys)` 入审计流（DC-11 尽力写）。

### 刻意偏离：显式订阅而非活引用（比上游更优）

Cordis 的 `config.greeting.get()` 是**透明活引用**——插件闭包持有 config 对象，
volatile 字段值"自动"变。C# 侧不采纳，理由：

1. **类型安全**：活引用靠 schema 元数据在运行时改写属性语义，C# 无 proxy 文化，
   透明改写需 Expression.Compile（违反规则 0）或 DynamicObject（隐式行为反直觉）；
2. **边界清晰**：`IConfigSubscription<T>` 显式订阅——开发者明确知道"这是可变配置"，
   不会误把快照当永久值（Cordis 文档需花大篇幅警告 "Do not retain that value"）；
3. **AOT 白名单**：volatile 值限纯数据标量（string/bool/int/long/double）——
   每个泛型实例化点编译期已知（IL3050 安全），对齐 Cordis "拒绝函数/类实例/cycles"
   立场且更严格。

### 判定失败不致命（P72 re-arm 兼容）

旧 config 非法（FAILED 条目——P72 re-arm 场景）时判定阶段解析失败 → volatileOnly=false
走常规通道：修复非法配置正是 UpdatePluginAsync 的本职，判定绝不阻塞修复。

## 后果

- 正面：高频配置微调零实例重建（消除 effect 收敛抖动）；审计面可回答"何时哪些
  字段被热调"；非 volatile 声明的插件零行为变化（schema 无 volatile = 判定恒 false
  → 全走 P69 通道，兼容既有部署）。
- 负面/接受：volatile 字段限标量白名单（容器/嵌套对象暂不支持——需要时再扩）；
  插件必须显式订阅才能感知变更（不订阅则永远读初值——SDK 文档明示）。
- 备选否决：① 照搬活引用（见上，C# 无透明 proxy 安全路径）；② 仅靠 P69 实例级
  通道（高频微调抖动成本）；③ 订阅走 event bus（插件要自己过滤 entryId——误订阅
  风险，显式订阅对象更安全）。

## 验证

Config 7 例（T1 判等四类成案）+ Runtime 6 例（T2 订阅语义）+ Hosting 4 例
（端到端：volatile-only 不重建 / 普通重建 / 混合常规 / 非法值保持 Active）。
