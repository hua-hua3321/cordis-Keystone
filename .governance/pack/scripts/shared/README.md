---
id: SHARED-README
title: shared 脚本说明
type: reference
status: active
date: 2026-10-11
---

# 共享脚本索引

> 从各项目提取的可复用脚本——以模板/参考实现的形式提供。
> 所有脚本均已参数化（`--project-dir` 传入路径），无硬编码路径。

## 用法

脚本按生态分子目录（`common/` 语言无关、`ts-js/`、`dotnet/`、`doc-governance/`）。

```bash
# Python 脚本
python3 <中央库>/scripts/shared/common/<name>.py --project-dir <项目路径>

# 带生态子目录的
python3 <中央库>/scripts/shared/ts-js/check-task-plan.py --project-dir <项目路径>

# PowerShell 脚本
pwsh -NoProfile <中央库>/scripts/shared/dotnet/<name>.ps1 -ProjectDir <项目路径>
```

## 脚本清单

> 本文件是 `scripts/shared/**` 的**登记册**（与 `../README.md` 分工：那本登记
> `scripts/` 顶层的自治理工具）。`check-capability-wiring` 维度 A 按目录选册，
> 两本任一点名即算已登记——**此处漏一条，该脚本就会被判「未登记」**（I-027）。

| 脚本 | 用途 | 类型 | 语言无关 |
|------|------|------|---------|
| `common/check-governance.py` | 项目治理健康检查（AGENTS/GOVERNANCE/graphifyignore/注册/引用路径） | 即用 | ✅ 是 |
| `common/doc-health-check.py` | 文档健康检查（frontmatter/过期/旧术语/状态分类） | 即用 | ✅ 是 |
| `common/check_graphify_reminder.py` | 代码变更后提醒更新知识图谱 | 即用 | ✅ 是 |
| `common/cleanup-orphans.sh` | 孤儿进程三查清理（serve/testhost 孤儿 + MSBuild/VBCSCompiler 构建服务器关停 + /tmp clr-debug-pipe FIFO）。**bash 脚本**，参数化形态为环境变量 `PROJECT_PATTERN`（缺省 CognitiveTree——与本面惯用的 `--project-dir` 惯例不同，属脚本自含契约，原样保真收编）；②③腿含 dotnet 特有面（③腿 clr-debug-pipe 为 .NET 运行时特有，非 dotnet 项目空转无害）。来源：cognitive-tree-csharp 收编（TK-cognitive-tree-csharp-0011 / DOC-114） | 即用 | ⚠️ 部分（②③腿 dotnet 特有） |
| `common/doc-consistency-checker.py` | **模板**：文档交叉引用一致性检查（需修改 CONFIG 接入项目）。**注意**：这是 ox 的通用抽象版（R10），不是中央库自用检查器 `check-doc-consistency.py` 的副本 | 模板 | ✅ 是 |
> 文档治理五模块（html_doc_lib/doc_verify_html/doc_edit/md_to_html/doc_render）已收编至 `engines/doc_gate/`（P0-3 / TK-0095），本目录不再保留 shim。

| `doc-governance/doc_governance.py` | **完整文档治理引擎**（14 项检查，配置驱动）；项目经 `hooks/scripts/common/doc-governance.sh` 调用 | 即用+模板 | ✅ 是 |
| `doc-governance/doc_governance_lib.py` | 引擎的库（被 `doc_governance.py` 导入，不单独运行） | 库 | ✅ 是 |
| `doc-governance/edit_plan.py` | edit-plan 确定性执行器（TK-0022：JSON 意图 + 无 LLM 执行 + 写盘回读强断言，applied 凭证仅回读全过后写入；删除类 op 强制 confirm_subtree_text 人工确认 + 整子树净零断言） | 即用 | ✅ 是 |
| `doc-governance/locate.py` | 统一定位管线（TK-0021：五路检测器聚合 canonical/dup/grep/dom/semantic → 归一化候选报告带 revision 戳 → 人工裁决 → target_id 直通 edit_plan.py；semantic advisory 退出码恒 0，候选非门闸） | 即用 | ✅ 是 |
| `doc-governance/xml_lint.py` | 结构化 HTML 严格 XML 检测/修复（well-formed 强制；--fix 原子写回） | 即用 | ✅ 是 |
| `orchestration-lint.py` | 编排语义声明化检查器（TK-sharpautocode-0002/DOC-030）：五原语（散点检测/行数棘轮/声明-消费双向绑定/单源引用图/基线吸收），语义全在项目 config/orchestration-lint.json（引擎零项目知识）；--report/--record/校验三模式，结构性异常恒拒不入基线，merge 上调走 --baseline-bump 显式留痕 | 即用 | ✅ 是 |
| `osv_scan.py` | lockfile → OSV API 依赖漏洞扫描（bun.lock / npm package-lock.json；`bun audit` 404 或 npm 缺 lockfile 时的可靠通道，位置参数传 lockfile 路径） | 即用 | ❌ JS 生态 |
| `security-sca-gate.sh` | SCA 安全门：调同目录 `osv_scan.py`，vulnerabilities 非空即 exit 1（本地/CI 门禁） | 即用 | ❌ JS 生态 |
| `ts-js/check-task-plan.py` | ts-js 项目 pre-commit 任务规划校验（五要素 + 拷问摘要 + 证据指针），常量读 `.governance/wiring-constants.json` | 即用 | ❌ JS 生态 |
| `ts-js/task-plan-check.sh` | 上者的 hook wrapper（检测 staged 任务文件 → 调 check-task-plan.py） | 即用 | ❌ JS 生态 |
| `dotnet/ci-gate.ps1` | 通用 CI 门禁（构建+测试+依赖审计） | 即用 | ❌ .NET |
| `dotnet/bootstrap-dev.ps1` | 通用开发环境启动（Docker Compose 依赖管理 + 构建）；项目参数经**同级目录的 `bootstrap-dev.config.json`** 注入，故可软链引用（真源修复自动跟随），也兼容复制进项目改 CONFIG 的老用法 | 即用+模板 | ❌ .NET |
| `dotnet/bootstrap-dev.config.example.json` | 上者的项目配置模板（复制到项目根并改名 `bootstrap-dev.config.json`） | 模板 | ❌ .NET |

### 即用型

不需要修改，直接运行：

```bash
python3 scripts/shared/common/check-governance.py --project-dir .
python3 scripts/shared/common/doc-health-check.py --project-dir . --verbose
python3 scripts/shared/common/check_graphify_reminder.py --project-dir .
pwsh -NoProfile scripts/shared/dotnet/ci-gate.ps1 -ProjectDir .
# OSV 依赖漏洞扫描 + SCA 门禁（lockfile 路径为位置参数）
python3 scripts/shared/osv_scan.py /path/to/repo/bun.lock
bash scripts/shared/security-sca-gate.sh /path/to/repo/bun.lock
```

### 模板型

复制到项目后需修改配置部分再使用：

```bash
# 文档一致性检查
cp scripts/shared/common/doc-consistency-checker.py 项目目录/scripts/
# 修改 CONFIG 中的文档路径和引用模式
python3 项目目录/scripts/doc-consistency-checker.py --project-dir .

# 开发环境启动 —— 方式 A（推荐）：软链引用真源 + 项目侧配置，不产生漂移副本
ln -s ../../central-governance/scripts/shared/dotnet/bootstrap-dev.ps1 项目目录/bootstrap-dev.ps1
cp scripts/shared/dotnet/bootstrap-dev.config.example.json 项目目录/bootstrap-dev.config.json
# 按项目实况改这几项：Project / ComposeProject / Containers(容器名+端口) / RunCommand
pwsh -NoProfile 项目目录/bootstrap-dev.ps1

# 开发环境启动 —— 方式 B（等价可选）：复制进项目改顶部 $CONFIG
cp scripts/shared/dotnet/bootstrap-dev.ps1 项目目录/
# 修改脚本顶部的 $CONFIG 哈希表（项目名、容器、端口等）
pwsh -NoProfile 项目目录/bootstrap-dev.ps1
```

**配置兼容性契约**（方式 A；实现见脚本 `Import-ExternalConfig` / `Test-ConfigIsPlaceholder`）：

| 输入情形 | 行为 |
|---------|------|
| 无配置文件 | 完全沿用内置 `$CONFIG`（内置值是**占位值**，见下条） |
| 配置只写部分键 | 逐键覆盖，未写的键保留默认 |
| 配置含未知键 | 告警并忽略（防拼写错字被静默吞掉） |
| 配置键类型不合法 | 该键告警并回退默认值，坏值不会流进 docker 调用 |
| 配置为空/JSON 非法 | 告警并沿用默认，不静默吞错 |
| 仍是占位值（未接入项目） | **报错退出**（fail-closed）——绝不带着 `myproject-dev` 去操作容器 |
| 配置文件位置 | 脚本同目录 → `-ProjectDir` → 当前目录 → git 仓库根，先命中先用；命中时打印完整路径 |

## 编写规范

1. **无硬编码路径** — 所有路径通过 `--project-dir` / `-ProjectDir` 参数传入
2. **argparse** (Python) / **param()** (PowerShell) — 标准参数处理
3. **退出码** — 0 通过 / 1 有问题
4. **纯 Python stdlib** — 不依赖外部包
5. **`--verbose`** — 支持详细输出
6. **`--fix`** — 可选自动修复（如适用）

## 扫描结论

已扫描 6 个项目（ox / yj / envoytask / activeCode / SharpAutoCode / digital-employee-platform），共检查约 150+ 个脚本文件。

**已提取的通用脚本：**
- **`common/doc-health-check.py`** — 聚合了 3 个项目的文档检查实现（central-governance 基础版 + SharpAutoCode 状态分类 + digital-employee-platform frontmatter 校验），支持可配置的目录分类规则和旧术语检测
- **`dotnet/ci-gate.ps1`** — 聚合 digital-employee-platform 的 ci-security-check 和 verify-phase5，提供统一的 .NET 项目 CI 入口
- **`dotnet/bootstrap-dev.ps1`** — 提取 SharpAutoCode bootstrap-dev 的通用 Docker Compose 依赖管理模式

**各项目脚本仍深度耦合到项目特有约定——没有能直接提取共用的现有完整脚本。**
中央库的做法是提供通用参考实现，而不是硬提取项目脚本。

> **2026-09-18 订正（I-027）**：本清单原先只写 basename、且用法示例漏了生态子目录前缀
> （`ci-gate.ps1` 实际在 `dotnet/` 下），并**漏登记** `ts-js/check-task-plan.py` 与
> `ts-js/task-plan-check.sh`。这三处已一并修好——本文件是 `scripts/shared/**` 的登记册，
> 漏项会直接让对应脚本被判「未登记」。

## edit-guard（2026-11-14 新增）

- **edit-guard** — 受控编辑工具 MCP server（本体 `dsh-harness/skills/edit-guard/server.py`，stdio，零依赖）：`plan_edit`（三态预检顾问：direct=原生 edit 直用/inline-markup=剥标记命中返回分段方案/not-found=top3 相似片段诊断）+ `edit_lines`（行号定位编辑，零匹配零转义，内置 mtime 守卫）。配套 SKILL.md：`dsh-harness/skills/edit-guard/SKILL.md`（渐进式披露：编辑事故五症状路由表+退出码纪律+多代理写协调+stash 禁令+worktree 假绿识别）。事故族实证：单会话 26 起编辑事故（匹配边界 10/转义 8/退出码假 OK 17 处/写竞态 1）。注册：`~/.dsh/cordis.patch.yml` insert 块。
