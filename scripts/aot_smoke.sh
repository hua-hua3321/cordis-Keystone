#!/usr/bin/env bash
# AOT 冒烟入口（P73 起）：规则 0 验证命令的环境修复封装。
#
# 环境变化（2026-12-19 实证）：macOS Tahoe + Homebrew OpenSSL 4/brotli/icu4c keg-only
# 布局不再提供非版本号 .dylib 符号链接——.NET 10 AOT 默认链接参数（-lssl -lbrotlienc
# -lbrotlicommon -licucore 等）报 'library not found'。LIBRARY_PATH 显式指路后零警告。
# 若未来 brew 变更链接布局，改本脚本即可（勿散落各调用点）。
#
# 用法: bash scripts/aot_smoke.sh [项目.csproj]   # 默认 Keystone.Hosting
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="${1:-src/Keystone.Hosting/Keystone.Hosting.csproj}"

export LIBRARY_PATH="/opt/homebrew/opt/openssl/lib:/opt/homebrew/opt/brotli/lib:/opt/homebrew/opt/icu4c/lib:/opt/homebrew/opt/zstd/lib${LIBRARY_PATH:+:$LIBRARY_PATH}"

LOG="$(mktemp -d)/aot.log"
dotnet publish "$PROJECT" -c Release -r osx-arm64 -p:PublishAot=true /p:NuGetAudit=false > "$LOG" 2>&1 || {
  echo "── ✗ AOT 发布失败（tail）──"; tail -20 "$LOG"; exit 1;
}

# 环境性豁免：本机 Homebrew OpenSSL4 dylib 为 macOS 26 构建——ld 版本提示非代码缺陷（只增不减清单）
grep -a "building for macOS-12.0, but linking with dylib" "$LOG" >/dev/null && sed -i '' '/building for macOS-12.0, but linking with dylib/d' "$LOG" 2>/dev/null || true
HITS=$(grep -acE "error|warning" "$LOG" || true)
if [ "$HITS" -ne 0 ]; then
  echo "── ✗ AOT 冒烟发现 $HITS 条 error/warning ──"
  grep -aE "error|warning" "$LOG" | sort -u | head -10
  exit 1
fi
echo "── ✓ AOT 冒烟零警告（${PROJECT}）──"
