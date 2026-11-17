#!/bin/bash
# provenance(begin)
# 中央化收编：来源仓 cognitive-tree-csharp / 原路径 scripts/cleanup-orphans.sh
# 收编日期 2026-11-15 / TK-cognitive-tree-csharp-0011 / 计划 DOC-114（worktree wt-G117）
# 保真方式：原样拷贝，逻辑零改动；剥离本定界块后须与来源原件逐行全等
# （tests/test_asset_ingest_g117.py B4 保真对账钉）。
# provenance(end)
# 孤儿进程三查清理（97_97 五波复盘固化——模式 20；AGENTS.md 注意事项 7a 同族）
# 用途：每波 worktree 合并+清理后、或会话收尾时运行；区分本会话孤儿与并行会话活跃进程。
# 参数化（TK-cognitive-tree-csharp-0009 拆卡②中央分诊要求）：PROJECT_PATTERN=<应用名前缀>
#   缺省 CognitiveTree；pkill 精确腿按「<PATTERN>.Cli serve」形态匹配——dll 命名不同的项目
#   把 PROJECT_PATTERN 设为完整 dll 名前缀（如 'Foo.Bar.Cli'）。testhost/MSBuild/VBCSCompiler
#   三腿语言通用；③腿（clr-debug-pipe FIFO）为 .NET 运行时特有，非 dotnet 项目空转无害。
set -uo pipefail

echo "═══ ① 孤儿 serve/testhost 检查 ═══"
ORPHANS=$(ps aux | grep -iE "${PROJECT_PATTERN:-CognitiveTree}.*serve|testhost" | grep -v grep)
if [ -n "$ORPHANS" ]; then
  echo "$ORPHANS"
  echo "  → 终止中（pkill 按模式）..."
  pkill -f "${PROJECT_PATTERN:-CognitiveTree}.Cli serve" 2>/dev/null || true
  pkill -f "testhost" 2>/dev/null || true
  sleep 2
  REMAIN=$(ps aux | grep -iE "${PROJECT_PATTERN:-CognitiveTree}.*serve|testhost" | grep -v grep | wc -l | tr -d ' ')
  echo "  → 终态剩余: $REMAIN"
else
  echo "  ✓ 零孤儿"
fi

echo "═══ ② 构建服务器关停（VBCSCompiler+MSBuild nodeReuse 节点）═══"
MSBUILD_COUNT=$(ps aux | grep "MSBuild.dll" | grep -v grep | wc -l | tr -d ' ')
VBCS_COUNT=$(ps aux | grep "VBCSCompiler" | grep -v grep | wc -l | tr -d ' ')
echo "  关停前: MSBuild=$MSBUILD_COUNT VBCS=$VBCS_COUNT"
dotnet build-server shutdown 2>&1 | grep -E "关闭" | head -2 || true
sleep 1
pkill -f "MSBuild.dll /noautoresponse" 2>/dev/null || true
pkill -f "VBCSCompiler" 2>/dev/null || true
echo "  （下次构建自动重启，无害）"

echo "═══ ③ /tmp clr-debug-pipe FIFO 清理（Y-75 同族——无写者 FIFO 阻塞套件）═══"
FIFO_COUNT=$(ls /tmp/clr-debug-pipe-* 2>/dev/null | wc -l | tr -d ' ')
if [ "$FIFO_COUNT" != "0" ]; then
  rm -f /tmp/clr-debug-pipe-*
  echo "  清理 $FIFO_COUNT 个 FIFO"
else
  echo "  ✓ 零残留"
fi

echo "═══ ④ 注意事项 ═══"
echo "  并行会话的活跃进程（如 dotnet run --project 其他项目）不属本脚本范围——"
echo "  杀之前逐个定性：本会话孤儿（杀）vs 并行会话工作进程（保留）。"
echo "═══ 三查完成 ═══"
