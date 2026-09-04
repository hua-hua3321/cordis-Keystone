---
title: "cordis-csharp 治理规则"
---

# cordis-csharp 治理规则

> 继承 [`central-governance`](../central-governance) 通用治理框架。
> 自动生成于 2026-08-15

---

## 项目信息

| 项目 | 值 |
|------|-----|
| 名称 | cordis-csharp |
| 根目录 | /Users/tovis/Projects/cordis-csharp |
| 语言 | dotnet |
| 构建命令 | <!-- 如 dotnet build, npm run build --> |
| 测试命令 | <!-- 如 dotnet test, npm test --> |

---

## 共享基础设施

本项目自动继承以下共享 MCP 服务和技能包。详见 [`config/shared-infrastructure.md`](../central-governance/config/shared-infrastructure.md) 和 [`config/skill-matrix.json`](../central-governance/config/skill-matrix.json)。

| 类型 | 名称 | 说明 |
|---|---|
| 📦 Skill | central-governance | 治理规则管理（init/rules/check/contribute） |
| 📦 Skill | error-knowledge-mcp | 跨项目错误模式知识库 |
| 📦 Skill | graphify | 知识图谱（代码结构分析） |
| 📦 Skill | qmd | 知识库混合检索（按需启用） |
| 🔌 MCP | error-knowledge | 错误搜索/记录/统计服务 |
| 🔌 MCP | qmd | BM25 + 向量 + LLM 重排序检索 |

---

## 选用规则

> **规则清单真源**：[`[../central-governance/rules/dotnet/_manifest.yaml`](../central-governance/rules/dotnet/_manifest.yaml)
> 中央库新增/变更规则自动生效，本项目不再复制规则清单。
> 下表仅保留**本项目落地要求**（项目特有内容）；规则说明见中央库规则文件。


<!-- 勾选当前项目适用的规则，不用的删掉或注释 -->

### 通用规则（所有语言）

- [ ] R00
- [ ] R01
- [ ] R02
- [ ] R03
- [ ] R04
- [ ] R05
- [ ] R06
- [ ] R07
- [ ] R08
- [ ] R09
- [ ] R10
- [ ] R11
- [ ] R12
- [ ] R13
- [ ] R14
- [ ] R15
- [ ] R16
- [ ] R17
- [ ] R18
- [ ] R19
- [ ] R20
- [ ] R21
- [ ] R22
- [ ] R23
- [ ] R24
- [ ] R25

### 语言专用规则（dotnet）

- [ ] D01
- [ ] D02
- [ ] D03
- [ ] D04
- [ ] D05
- [ ] D06
- [ ] D07
- [ ] D08

---

## 项目特有规则

> 以下为本项目独有的规则，不属于中央库。
> 标注 `<!-- @publish -->` 的表示愿意共享到中央库（scan 会收集）；
> 不标注的默认为 `@local`（仅本项目）。

### 规则 0：AOT 就绪编码标准（最高优先级，先于一切规则）

<!-- @publish -->
<!--
触发条件：本项目任何 C# 代码编写/审查/提交
约束动作：即使当前不采用 NativeAOT（ADR-0002：JIT + Roslyn 动态编译），所有代码必须按 AOT 兼容标准编写——
  1) 禁止 Reflection.Emit / Expression.Compile / 运行时动态程序集（Roslyn 插件编译层是唯一刻意例外）
  2) 反射动态加载仅限插件加载层，业务代码禁止运行时反射（改用 Source Generator / 编译期已知类型）
  3) 序列化显式（[MessagePackObject]/[JsonSerializable]），不依赖运行时反射序列化
  4) 禁止 CSharpScript / CodeDom / Assembly.Load(byte[]) 于宿主路径
  5) IOptions 配置绑定用编译期泛型，不写反射式绑定
  6) 规避 AOT 不兼容 API（BinaryFormatter / Type.GetType(string) 运行时解析等）
  7) 裁剪告警（ILLink/rd.xml）视为构建错误处理
  验证：提交前跑 `dotnet publish -c Release -r <rid> --self-contained /p:PublishAot=true` 冒烟，或 `dotnet build -warnaserror` 无裁剪警告
为什么有效：AOT 兼容是单向约束——从 JIT 迁 AOT 成本极高（反射/动态生成/序列化全要重写），从 AOT 标准写 JIT 代码零成本。写码时守 AOT 标准 = 后期切换零改动。跨项目通用：任何"当前不 AOT 但未来可能"的 .NET 项目都应遵守。
-->

**本项目当前不采用 NativeAOT（ADR-0002），但所有代码必须按 AOT 兼容标准编写**——后期切换 AOT 零改动直接可用。完整约束见 AGENTS.md 规则 0。唯一例外：插件加载层（Roslyn 内存编译 + 独立 ALC，ADR-0002/ADR-0001）。

