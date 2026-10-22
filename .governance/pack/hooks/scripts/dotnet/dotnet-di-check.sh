#!/usr/bin/env bash
# dotnet-di-check.sh — 检查重复 DI 注册（D01 补强；TK-sharpautocode-0001 判重口径修订）
#
# 扫描 .cs 文件中的 Add(Singleton|Scoped|Transient) 调用，判重口径 = **(接口, 实现)
# 二元组**：
#   ① 同接口同实现出现 ≥2 次 → 违规（Last-registration-wins 静默替换，通常错）拦；
#   ② 同接口 ≥2 个**不同**实现（集合注册，消费方注入 IEnumerable<I>）→ 合法形态，
#      仅打 advisory 提示不阻断（TK-sharpautocode-0001：与 TK-0008 同族第二形态，
#      旧「同接口计数」口径把合法集合组合根整组误杀）；
#   ③ 无实现类型的 factory 形态 Add<Lifetime><I>(sp => …) 按 (I, factory) 参与①判重。
# 排除 TryAdd* 和 .Replace()。
# 同文件合法形态内化（TK-sharpautocode-0015，降 advisory 不阻断）：
#   A 显式替换组合根——RemoveAll(typeof(I))/RemoveAll<I>() 后重注册；
#   B 条件分支二选一——同 (接口,实现) 多处命中行之间被 if/else/switch 覆盖。
# 跨文件形态不识别（保守保留拦截）；复杂控制流走 di_check.exclude_files 豁免。
# TK-0008 的条件分支豁免（di_check.exclude_files）保留，与①②正交：豁免面向
# 真例外（如确有意的动态替换）。
#
# 安装：由 hook-runner.sh 自动调度
# 配置：.governance/hooks.json 中 "pre-commit" 包含此 hook
# 路径配置：.governance/dotnet-paths.json 的 "src_dirs"
# 豁免配置（TK-0008）：dotnet-paths.json "di_check.exclude_files"（相对仓库根路径
# 数组），豁免命中运行时留痕、配置写错 fail-closed 响亮告警。

set -e

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || exit 0)
cd "$REPO_ROOT" 2>/dev/null || exit 0

# --full：跳过暂存早退，做全仓体检（CI / 手工 / 跨版本等价性对比用）
FULL=0
for _arg in "$@"; do
    case "$_arg" in
        --full) FULL=1 ;;
    esac
done

if [ "$FULL" = "0" ]; then
    STAGED_CS=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null | grep -E '\.cs$' || true)
    if [ -z "$STAGED_CS" ]; then
        exit 0
    fi
fi

# 配置文件路径（src_dirs 由下方收集文件清单的 python 直接读取，
# 不再单独起一次 python 解析——2026-10-22 重写时合并）
PATHS_FILE="$REPO_ROOT/.governance/dotnet-paths.json"

# 豁免文件清单 → 绝对路径表（供逐文件比对过滤）。
# 复审 🟠-1/🟠-2：豁免必须运行时留痕（放行时打印清单），配置写错必须告警
# （fail-closed 但响亮，不静默退化）。
#
# 2026-10-22 顺带修一处临时文件泄漏：原文件里 trap 被定义三次
# （EXCL_TMP / TMPFILE / FILELIST 各一次），后定义的覆盖前面的，最终只有
# TMPFILE + FILELIST 被清理，EXCL_TMP 每次提交都留在 /tmp。改为先声明全部
# 变量再设一次 trap（rm -f "" 无副作用）。
TMPFILE=""
EXCL_TMP=""
FILELIST=""
trap 'rm -f "$TMPFILE" "$EXCL_TMP" "$FILELIST"' EXIT
EXCL_TMP=$(mktemp)
if [ -f "$PATHS_FILE" ]; then
    python3 -c "
import json, os, sys
try:
    ex = json.load(open('$PATHS_FILE')).get('di_check', {}).get('exclude_files', [])
except (json.JSONDecodeError, OSError) as e:
    print(f'  ⚠️ di_check.exclude_files 读取失败，豁免全部失效（仍按未豁免拦截）：{e}', file=sys.stderr)
    sys.exit(0)
root = '$REPO_ROOT'
for p in ex:
    ap = os.path.join(root, p)
    if os.path.isfile(ap):
        print(ap)
    else:
        print(f'  ⚠️ di_check.exclude_files 条目不是存在的文件（豁免无效）：{p}', file=sys.stderr)"         > "$EXCL_TMP"
fi
if [ -s "$EXCL_TMP" ]; then
    # 运行时留痕：豁免命中即明示（TK-0008「豁免并留痕」）
    echo "  ⚠️ 已按 di_check.exclude_files 豁免 $(wc -l < "$EXCL_TMP" | tr -d ' ') 个文件的重复检测："
    sed 's/^/     - /' "$EXCL_TMP"
fi

# 扫描所有 DI 注册 → (接口, 实现) 二元组表（TK-sharpautocode-0001 判重口径）
TMPFILE=$(mktemp)

# 先收集待扫文件清单（应用豁免），再交 python 解析二元组（bash sed 提不出实现列）。
#
# 2026-10-22 重写：原实现用 `grep -rlE 'services\.(Add...)<'` 全仓扫。macOS BSD
# grep 对 1573 个 UTF-8 `.cs` 单次约 11 秒；改为单进程一次遍历后 0.15 秒。
# 只换「文件发现」这一层，判重口径（TK-0001 二元组 / TK-0008 豁免 / TK-0015
# 同文件合法形态）与解析逻辑一字未改。
# 路径一律用 os.path.join(REPO_ROOT, src_dir) 构造，与旧版 `grep "$DIR"` 输出的
# 绝对路径逐字符一致（不能用 realpath，否则 /tmp 与 /private/tmp 会错配豁免表）。
FILELIST=$(mktemp)
python3 - "$REPO_ROOT" "$PATHS_FILE" "$EXCL_TMP" > "$FILELIST" <<'PYEOF'
import json
import os
import re
import sys
from pathlib import Path

repo_root, paths_file, excl_file = sys.argv[1], sys.argv[2], sys.argv[3]

src_dirs = ["src"]
if os.path.isfile(paths_file):
    try:
        with open(paths_file, encoding="utf-8") as f:
            data = json.load(f)
        got = data.get("src_dirs") or ["src"]
        if isinstance(got, list):
            src_dirs = [str(d) for d in got]
    except (OSError, ValueError):
        src_dirs = ["src"]

# 豁免清单（绝对路径）；EXCL_TMP 只收存在的文件，与旧版一致
excluded: set[str] = set()
if os.path.isfile(excl_file):
    with open(excl_file, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line:
                excluded.add(line)

# 与旧版 grep 的 hint 正则逐字符一致（`services.` 前缀 + `<` 紧跟）
HINT = re.compile(r"services\.(Add(Singleton|Scoped|Transient))<")
# 等价于 --exclude-dir=obj/bin/Generated：按路径段判，不依赖是否有前导 /
EXCLUDE_DIRS = {"obj", "bin", "Generated"}


def is_excluded_dir(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return any(p in EXCLUDE_DIRS for p in parts[:-1])


for d in src_dirs:
    root = os.path.join(repo_root, d)
    if not os.path.isdir(root):
        continue
    for p in sorted(Path(root).rglob("*.cs")):
        rel = os.path.join(d, str(p.relative_to(root)))
        if is_excluded_dir(rel):
            continue
        ap = os.path.join(root, str(p.relative_to(root)))
        if ap in excluded:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if HINT.search(text):
            print(ap)
PYEOF

if [ -s "$FILELIST" ]; then
python3 - "$FILELIST" >> "$TMPFILE" <<'PYEOF'
import re, sys
from collections import defaultdict

# Add<Lifetime><I, Impl> → (I, Impl)；Add<Lifetime><I>(...) 无实现 → (I, factory)。
# 行级匹配（与 TK-0008 行扫口径一致）；排除 TryAdd / .Replace()。
CALL = re.compile(
    r"services\.Add(?:Singleton|Scoped|Transient)\s*<\s*([^>,\s]+)\s*"
    r"(?:,\s*([^>\n]+?))?\s*>")
# TK-sharpautocode-0015：同文件合法形态判据（静态可证的两类，降 advisory 不阻断）：
#   A 显式替换组合根——RemoveAll(typeof(I)) / RemoveAll<I>() 后重注册；
#   B 条件分支二选一——同 (接口,实现) 的多处命中行之间文本被
#     if/else/switch 关键字覆盖（保守近似：任一对未覆盖即仍判真重复；
#     复杂控制流形态走 di_check.exclude_files 豁免）。
# 跨文件形态不识别（RemoveAll 在 A 文件、Add 在 B 文件）——保守保留拦截。
REMOVE = re.compile(
    r"RemoveAll\s*(?:<\s*([\w.]+)\s*>|\(\s*typeof\s*\(\s*([\w.]+)\s*\)\s*\))")
COND = re.compile(r"\b(if|else|switch)\b")


def process(path):
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return
    lines = text.splitlines()
    hits = []            # (lineno, iface, impl)
    removed = {}         # 接口短名 → [RemoveAll 行号]（文件级收集，判定限对内）
    for lineno, line in enumerate(lines, 1):
        if "TryAdd" in line or ".Replace(" in line:
            continue
        rm = REMOVE.search(line)
        if rm:
            for g in rm.groups():
                if g:
                    removed.setdefault(g.strip().split(".")[-1], []) \
                        .append(lineno)
        m = CALL.search(line)
        if m:
            iface, impl = m.group(1).strip(), (m.group(2) or "").strip()
            if not impl:
                impl = "(factory)"  # factory 形态：实现类型静态不可知，按占位参与判重
            hits.append((lineno, iface, impl))
    groups = defaultdict(list)
    for h in hits:
        groups[(h[1], h[2])].append(h)
    for (iface, impl), items in groups.items():
        legal = None
        if len(items) > 1:
            lo = min(it[0] for it in items)
            hi = max(it[0] for it in items)
            # 形态 A：显式替换——RemoveAll 行号落在重复对**之内**
            # （review P2-1：文件级宽放会把无关方法的真重复一并放过）
            if any(lo < rl < hi for rl in removed.get(
                    iface.split(".")[-1], [])):
                legal = "replace(RemoveAll后重注册)"
            else:
                # 形态 B：条件分支——命中对**含两端行**的文本被条件关键字
                # 覆盖（review P2-2：K&R 单行花括号形态的 if/else 词面在
                # 命中行自身；P2-3：逐行剥 // 注释，注释词面不构成覆盖）
                pairwise_ok = True
                for a in range(len(items)):
                    for b in range(a + 1, len(items)):
                        seg = "\n".join(
                            seg_line.split("//")[0]
                            for seg_line in lines[items[a][0] - 1:items[b][0]])
                        if not COND.search(seg):
                            pairwise_ok = False
                            break
                    if not pairwise_ok:
                        break
                if pairwise_ok:
                    legal = "conditional(条件分支二选一)"
        for lineno, i2, p2 in items:
            if legal:
                print(f"  ℹ️ advisory（TK-sharpautocode-0015 合法形态 {legal}，"
                      f"不参与判重）：{path}:{lineno} {i2} ← {p2}", file=sys.stderr)
            else:
                print(f"{i2}\t{p2}\t{path}:{lineno}")

for path in open(sys.argv[1], encoding="utf-8"):
    process(path.strip())
PYEOF
fi

# ① 真重复：同 (接口, 实现) 二元组 ≥2 次 → 拦
DUPLICATES=$(cut -f1,2 "$TMPFILE" | sort | uniq -d | head -10)
if [ -n "$DUPLICATES" ]; then
    echo "  ❌ 发现重复 DI 注册（同接口同实现，Last-registration-wins 静默替换）："
    echo "$DUPLICATES" | while IFS="$(printf '\t')" read -r iface impl; do
        echo "     $iface ← $impl"
        grep -F "$(printf '%s\t%s' "$iface" "$impl")" "$TMPFILE" | sed 's/^/       - /'
    done
    echo "     若为同文件条件分支组合根（按配置二选一注册属合法），可在"
    echo "     .governance/dotnet-paths.json 的 di_check.exclude_files 声明豁免（TK-0008）"
    exit 1
fi

# ② 多实现集合组：同接口 ≥2 个不同实现 → 合法形态，advisory 提示不阻断
COLLECTIONS=$(cut -f1 "$TMPFILE" | sort | uniq -d | head -10)
if [ -n "$COLLECTIONS" ]; then
    echo "  ℹ️ advisory：检测到多实现集合注册（同接口多个不同实现，合法形态——"
    echo "     消费方注入 IEnumerable<接口>；不阻断。TK-sharpautocode-0001）："
    echo "$COLLECTIONS" | while IFS= read -r iface; do
        impls=$(awk -F"\t" -v i="$iface" '$1==i{print "       - "$2}' "$TMPFILE")
        echo "     ${iface}（$(echo "$impls" | grep -c .) 个实现）"
        echo "$impls"
    done
fi

exit 0
