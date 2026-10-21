#!/usr/bin/env python3
# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
# ============================================================
# 来源：提取自 envoytask（2026-08-22）——归属：共享脚本（JS 生态通用）
# 用途：lockfile → OSV API 依赖漏洞扫描（bun.lock / npm package-lock.json）
# 场景：bun audit 404（npmmirror）、npm audit 缺 lockfile、需对解析后精确版本做 CVE 核对
# ============================================================
"""依赖漏洞扫描：解析 lockfile 并批量查询 OSV API。

适用场景：bun audit 返回 404、npm audit 缺 lockfile，或想对解析后的精确版本做一次性 CVE 核对。
支持 bun.lock（configVersion 1，packages 段 `"name@version"` 数组元素）与 npm package-lock.json（packages 段 `"node_modules/name": { "version": ... }`）。

用法：
    python3 osv_scan.py <path-to-lockfile>
    python3 osv_scan.py /repo/bun.lock
    python3 osv_scan.py /repo/package-lock.json

输出：stderr 打印人类可读结果；stdout 打印 JSON（total_packages / vulnerabilities）。
"""
import json
import re
import sys
import urllib.request

LOCK = sys.argv[1] if len(sys.argv) > 1 else "bun.lock"

with open(LOCK, encoding="utf-8") as f:
    txt = f.read()

pkgs = set()

if '"node_modules/"' in txt or '"lockfileVersion": 3' in txt[:2000]:
    # npm package-lock.json: "node_modules/<name>": { "version": "x.y.z" }
    # 精确判据：npm lockfile 含 "node_modules/" 键；bun.lock 虽也有
    # lockfileVersion 字段（v1）但无 node_modules/——勿用 lockfileVersion
    # 单独判型（bun.lock 会误入此分支导致 0 解析）。
    for m in re.finditer(r'"node_modules/((?:@[^/]+/)?[^"]+)":\s*\{\s*"version":\s*"([^"]+)"', txt):
        name, ver = m.group(1), m.group(2)
        if re.match(r"^\d", ver):
            pkgs.add((name, ver))
else:
    # bun.lock: 每个条目首元素 "<name>@<version>"
    for m in re.finditer(r'\[\s*"([^"]+@[\w.\-]+)"', txt):
        s = m.group(1)
        name, _, ver = s.rpartition("@")
        # rpartition 后 name 已含 scope 前缀（@scope/pkg）——勿重复加 @
        if re.match(r"^\d", ver):
            pkgs.add((name, ver))

queries = [{"package": {"name": n, "ecosystem": "npm"}, "version": v} for n, v in sorted(pkgs)]
print(f"扫描 {len(queries)} 个解析版本", file=sys.stderr)


def query_osv(batch):
    req = urllib.request.Request(
        "https://api.osv.dev/v1/querybatch",
        data=json.dumps({"queries": batch}).encode(),
        headers={"Content-Type": "application/json"},
    )
    # 批量查询在部分网络环境需 60-90s；30s 会误报网络失败
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read()).get("results", [])


# 分批：querybatch 对大请求体（实测 >1000 个查询）返回 400 Bad Request
BATCH = 500
results = []
for i in range(0, len(queries), BATCH):
    try:
        results.extend(query_osv(queries[i:i + BATCH]))
    except Exception as e:
        print(f"OSV 查询失败（批次 {i // BATCH + 1}）:", e, file=sys.stderr)
        sys.exit(2)
findings = []
for (name, ver), res in zip(sorted(pkgs), results):
    vulns = res.get("vulns") or []
    if vulns:
        findings.append((name, ver, [v.get("id") for v in vulns]))

print("=== OSV 依赖漏洞扫描结果 ===", file=sys.stderr)
if not findings:
    print("未发现已知漏洞。", file=sys.stderr)
else:
    print(f"发现 {len(findings)} 条漏洞：", file=sys.stderr)
    for name, ver, ids in findings:
        print(f"  {name}@{ver}: {', '.join(ids)}", file=sys.stderr)

print(json.dumps({
    "total_packages": len(queries),
    "vulnerabilities": [{"name": n, "version": v, "ids": ids} for n, v, ids in findings],
}, ensure_ascii=False, indent=2))
