#!/usr/bin/env bash
# Keystone 统一跑测入口（P73 起 · 对齐全局 Y-252 长任务纪律）
#
# 背景：用户级 /Users/tovis/Directory.Build.targets 的 TestRunGuard 拦截一切裸跑
# dotnet test（非对称凭据：TEST_RUN_GUARD_TOKEN 须指向真实存在的一次性 token 文件）。
# 本脚本是本仓唯一合法测试入口，机械执法四层防线：
#   L1 挂起检测   --blame-hang：单测试超过 hang-timeout 自动杀掉并留报告（挂点写名不猜）
#   L2 整跑硬帽   超过 test-timeout 杀整跑 + 保留 tail 日志（防运行时级挂死）
#   L3 假绿闸     日志必须有测试汇总行且 Total>0（防 --filter 拼错/零测试假绿 exit 0）
#   L4 凭据卫生   uuidgen 签发一次性 token，trap rm 保证时效（退出即删）
# 另保留：MSBUILDDISABLENODEREUSE=1（源头禁 MSBuild 节点孤儿，零进程副作用）；
#         冷环境探针（缺 project.assets.json 先 restore，hang 帽自动延长）。
# 未引入 SharpAutoCode 版的 M33 组间体检/env_hygiene（本仓无并行组互踩场景，需要时再引）。
#
# 用法:
#   bash scripts/test_run.sh tests/Keystone.Config.Tests/Keystone.Config.Tests.csproj --filter 'FullyQualifiedName~Xxx'
#   HANG_TIMEOUT=120 TEST_TIMEOUT=480 bash scripts/test_run.sh ...   # 覆盖默认帽
#
# 退出码:
#   0  全绿   2  整跑硬帽   3  假绿（无汇总行/Total=0）   其它 = dotnet test 原始退出码
set -u
cd "$(dirname "$0")/.."

PROJECT="${1:?用法: test_run.sh <测试项目.csproj> [额外 dotnet test 参数...]}"; shift

HANG_TIMEOUT="${HANG_TIMEOUT:-120}"    # 单测试挂起判定：2 分钟
TEST_TIMEOUT="${TEST_TIMEOUT:-480}"    # 整跑硬帽：8 分钟
STAMP="$(date +%Y%m%d-%H%M%S)"
RESULTS_DIR="${RESULTS_DIR:-.tmp/test-run/$STAMP}"
mkdir -p "$RESULTS_DIR"
export MSBUILDDISABLENODEREUSE=1

echo "── test_run: hang 帽 ${HANG_TIMEOUT}s / 整跑帽 ${TEST_TIMEOUT}s / 结果 $RESULTS_DIR ──"

# 冷环境探针（A2 假绿）：缺 assets 先 restore；冷态 hang 帽自动延长（restore+build 三段链 120s 必超）
if [ -f "$PROJECT" ]; then
  ASSETS_JSON="$(dirname "$PROJECT")/obj/project.assets.json"
else
  ASSETS_JSON="$PROJECT/obj/project.assets.json"
fi
if [ ! -f "$ASSETS_JSON" ]; then
  echo "[test_run] ⚠ 冷环境探针命中：$ASSETS_JSON 缺失——先 dotnet restore"
  dotnet restore "$PROJECT" --nologo
  if [ -z "${HANG_TIMEOUT+x}" ]; then
    HANG_TIMEOUT=480
    echo "[test_run] ⚠ 冷环境 hang 帽自动延长：120→480s"
  fi
fi

# L4：非对称凭据 token（守卫验证文件存在；trap 保证退出即删）
GUARD_TOKEN="${TMPDIR:-/tmp}/trg-$(uuidgen 2>/dev/null || echo "$$-$RANDOM$RANDOM").token"
: > "$GUARD_TOKEN"
export TEST_RUN_GUARD_TOKEN="$GUARD_TOKEN"
trap 'rm -f "$GUARD_TOKEN"' EXIT
set -m   # 后台作业独立进程组（pgid==pid），超帽只杀本树

LOG="$RESULTS_DIR/run-$STAMP.log"
dotnet test "$PROJECT" -c Debug --nologo -p:NuGetAudit=false -p:NuGetAuditMode=default \
  --blame \
  --blame-hang --blame-hang-timeout "${HANG_TIMEOUT}s" --blame-hang-dump-type mini \
  --results-directory "$RESULTS_DIR" \
  "$@" > "$LOG" 2>&1 &
PID=$!

ELAPSED=0
while kill -0 "$PID" 2>/dev/null; do
  sleep 5; ELAPSED=$((ELAPSED + 5))
  if [ "$ELAPSED" -ge "$TEST_TIMEOUT" ]; then
    echo "── ✗ 整跑硬帽触发（${TEST_TIMEOUT}s）：只杀本跑测进程树 ──"
    kill -9 -- -$PID 2>/dev/null || kill -9 "$PID" 2>/dev/null
    tail -30 "$LOG"
    echo "── 判定：非单测挂起（无 hang 报告则为基建级卡死），禁止原样重跑，先按日志归因 ──"
    exit 2
  fi
done
wait "$PID"; EXIT=$?

# L3 假绿闸：必须有汇总行且 Total>0。
# 中文汇总行实测形态（net10 zh-CN）："已通过! - 失败: 0，通过: 7，已跳过: 0，总计: 7"
# 英文形态："Passed!  - Failed: 0, Passed: 7, Skipped: 0, Total: 7"
# 提取：从汇总行抓「总计/Total: N」；中文逗号（全角）由 .* 跨字节匹配，bracket 内只放 ASCII。
SUMMARY_LINE=$(grep -aE '(Passed!|已通过).*-.*(Failed|失败).*(Total|总计)' "$LOG" | tail -1)
if [ -z "${SUMMARY_LINE:-}" ]; then
  echo "── ✗ 假绿：日志中没有任何测试汇总行（零测试被执行）──"
  echo "     常见原因：--filter 拼错 / 匹配不到测试 / --list-tests 只列不跑"
  echo "     全日志 ${LOG}"
  exit 3
fi
TOTAL=$(printf '%s' "$SUMMARY_LINE" | grep -aoE '(总计|Total)[:：] *[0-9]+' | grep -oE '[0-9]+' | tail -1)
if [ -z "${TOTAL:-}" ] || [ "$TOTAL" -eq 0 ]; then
  echo "── ✗ 假绿：测试总数 Total=${TOTAL:-空} ──"
  echo "     汇总行：${SUMMARY_LINE}"
  echo "     全日志 ${LOG}"
  exit 3
fi

# 挂起报告提示
HANG_REPORT=$(ls -t "$RESULTS_DIR"/*.hang 2>/dev/null | head -1)
if [ -n "$HANG_REPORT" ]; then
  echo "── ⚠ 检测到挂起测试（hang 报告：${HANG_REPORT}）──"
fi

echo "── 结果（tail，全日志 ${LOG}）──"
tail -8 "$LOG"
if [ "$EXIT" -ne 0 ]; then
  echo "── ✗ 跑测失败（exit ${EXIT}）：先 --filter 钉测复现定位，禁止整跑重跑 ──"
  exit "$EXIT"
fi
echo "── ✓ 全绿（${ELAPSED}s，测试数 ${TOTAL}）──"
