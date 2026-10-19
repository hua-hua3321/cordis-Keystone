#!/usr/bin/env bash
# ============================================================
# 来源：提取自 envoytask（2026-08-22）——归属：共享脚本（JS 生态通用）
# 用途：本地/CI 依赖漏洞门禁——OSV 扫描结果 vulnerabilities 非空即 fail
# 依赖：同目录 osv_scan.py（中央库布局两者同在 scripts/shared/）
# 场景：Trivy 无二进制 / bun audit 对 npmmirror 404 时，OSV API 是可靠 SCA 通道
# 用法：bash security-sca-gate.sh [lockfile 路径]（默认 bun.lock，相对当前工作目录）
# ============================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

LOCK="${1:-bun.lock}"
OUT="$(python3 "$SCRIPT_DIR/osv_scan.py" "$LOCK" 2>/tmp/osv-sca-stderr.log)"
COUNT="$(echo "$OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d.get('vulnerabilities', [])))")"
TOTAL="$(echo "$OUT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('total_packages', 0))")"

if [ "$COUNT" != "0" ]; then
  echo "❌ SCA gate FAIL：$TOTAL 个解析版本中发现 $COUNT 条已知漏洞：" >&2
  echo "$OUT" | python3 -c "
import json,sys
for v in json.load(sys.stdin).get('vulnerabilities', []):
    print(f\"  {v['name']}@{v['version']}: {', '.join(v['ids'])}\", file=sys.stderr)
"
  exit 1
fi
echo "✅ SCA gate PASS：$TOTAL 个解析版本，0 已知漏洞"
