#!/usr/bin/env bash
# check-html-doc.sh — 结构化 HTML 文档钩子（DOC-021/R29；DOC-023/DOC-024 循环修复）
#
# 作用域（DOC-024 G1）：exclude_dirs > 90_归档 > docs/* ∪ 热目录（结构+镜像）；
# 注册表强制仅热目录；反双源全仓；2c 删 html 同删镜像全仓。
# 路径健壮性：git 列表 -z NUL 分隔。暂存一致性闸（F2）先于一切校验。
# 降级姿态：缺 lxml/缺工具/配置损坏 → 跳过依赖段，bash 闸照跑，留痕
#   .governance/html-doc-degraded.log；「找不到工具不阻断」保留。

REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
PYTHON=$(command -v python3 || command -v python) || exit 0
FAIL=0

find_verify() {
  local self_dir
  self_dir=$(cd -P "$(dirname "$0")" && pwd)
  for c in "$REPO_ROOT/engines/doc_gate/doc_verify_html.py" \
           "$self_dir/../../../engines/doc_gate/doc_verify_html.py" \
           "$REPO_ROOT/scripts/doc-governance/doc_verify_html.py"; do
    [ -f "$c" ] && { echo "$c"; return 0; }
  done
  return 1
}
find_registry() {
  local self_dir
  self_dir=$(cd -P "$(dirname "$0")" && pwd)
  for c in "$REPO_ROOT/scripts/doc-id-registry.py" \
           "$REPO_ROOT/scripts/shared/doc-id-registry.py" \
           "$self_dir/../../../scripts/doc-id-registry.py"; do
    [ -f "$c" ] && { echo "$c"; return 0; }
  done
  return 1
}
VERIFY=$(find_verify)
REGISTRY=$(find_registry)
LIB_DIR=""
DEGRADE_LOG="$REPO_ROOT/.governance/html-doc-degraded.log"

degrade() {
  # TK-central-governance-0007②：降级必须响亮（stderr，不静默 exit 0），
  # 并一次性提示补配置/补依赖命令（硬阻断后置另案，对齐 I-041① 方向）
  echo "check-html-doc: ⚠️ 降级：$1" >&2
  echo "check-html-doc:    （受影响检查已按回退值执行或跳过——请尽快修复依赖）" >&2
  echo "check-html-doc:    补配置：复制中央库 templates 的 doc-governance.json 到项目 config/（或跑 central-governance-bootstrap）" >&2
  mkdir -p "$REPO_ROOT/.governance" 2>/dev/null
  echo "$(date '+%F %T') $1" >> "$DEGRADE_LOG" 2>/dev/null
}

if [ -z "$VERIFY" ]; then
  degrade "未找到 doc_verify_html.py（工具未部署）"
  exit 0
fi
LIB_DIR=$(dirname "$VERIFY")

read_config() {
  local cfg found=""
  for cfg in "$REPO_ROOT/config/doc-governance.json" "$REPO_ROOT/doc-governance.json"; do
    [ -f "$cfg" ] || continue
    "$PYTHON" - "$cfg" "$LIB_DIR/default-config.json" <<'PY' 2>/dev/null && return 0
import json, sys
D = ("docs/50_实施规划", "docs/30_产品定义")
proj_path, base_path = sys.argv[1], sys.argv[2]
merged = {"hot_dirs": list(D), "exclude_dirs": [], "ratchet_diff_lines": 10,
          "enabled": True}
try:
    base = (json.load(open(base_path, encoding="utf-8")).get("html_doc") or {})
    merged.update({k: v for k, v in base.items() if v is not None})
except Exception:
    pass
broken = False
try:
    proj = json.load(open(proj_path, encoding="utf-8")).get("html_doc")
except Exception:
    proj = None
    broken = True
if isinstance(proj, dict):
    merged.update({k: v for k, v in proj.items() if v is not None})
elif proj is not None:
    broken = True
hd = merged.get("hot_dirs")
if not isinstance(hd, list) or not hd:
    broken = True
    hd = list(D)
ex = merged.get("exclude_dirs", [])
if not isinstance(ex, list):
    broken = True  # DOC-024 新4：exclude_dirs 非 list 同 hot_dirs 口径
    ex = []
rd = merged.get("ratchet_diff_lines", 10)
if not isinstance(rd, int):
    rd = 10
en = "run" if str(merged.get("enabled", True)).strip().lower() in ("true", "1", "yes") else "skip"
print("broken" if broken else "ok")
print(rd)
print(en)
print(len(hd))
for d in hd:
    print(d)
print(len(ex))
for d in ex:
    print(d)
PY
    found=1
    break
  done
  if [ -z "$found" ] && [ -f "$LIB_DIR/default-config.json" ]; then
    "$PYTHON" - "$LIB_DIR/default-config.json" <<'PY' && return 0
import json, sys
try:
    c = json.load(open(sys.argv[1], encoding="utf-8")).get("html_doc") or {}
    hd = c.get("hot_dirs", ())
    ex = c.get("exclude_dirs", [])
    print("ok")
    print(c.get("ratchet_diff_lines", 10))
    print("run" if str(c.get("enabled", True)).strip().lower() in ("true", "1", "yes") else "skip")
    print(len(hd))
    for d in hd:
        print(d)
    print(len(ex))
    for d in ex:
        print(d)
except Exception:
    pass
PY
  fi
  return 1
}

RATCHET_LINES=10
ENABLED=run
HOT_DIRS=()
EXCLUDE_DIRS=()
if CONF_OUT=$(read_config); then
  CFG_LINES=()
  while IFS= read -r d; do
    CFG_LINES+=("$d")
  done <<< "$CONF_OUT"
  TOTAL=${#CFG_LINES[@]}
  CFG_STATUS=${CFG_LINES[0]}
  RATCHET_LINES=${CFG_LINES[1]}
  ENABLED=${CFG_LINES[2]}
  HOT_COUNT=${CFG_LINES[3]}
  # P2-1（2026-10-12 审核）：空值前置默认，避免算术空操作数直接中止脚本
  # ——留位后的自检（EXPECT != TOTAL）照常降级回退默认值
  EX_COUNT=${CFG_LINES[$((4 + HOT_COUNT))]:-0}
  EXPECT=$((4 + HOT_COUNT + 1 + EX_COUNT))
  [ "$CFG_STATUS" = "broken" ] && degrade "项目 doc-governance.json 的 html_doc 节损坏/类型错，已回退中央默认值"
  # P2-4 协议自检：总行数必须 = 4 + HOT_COUNT + 1 + EX_COUNT（不符=解析错位，回退默认）
  if [ "$TOTAL" -ne "$EXPECT" ]; then
    degrade "配置解析行数错位（${TOTAL} != ${EXPECT}），回退内置默认值"
    RATCHET_LINES=10
    ENABLED=run
    HOT_DIRS=("docs/50_实施规划" "docs/30_产品定义")
    EXCLUDE_DIRS=()
  else
    for ((i=0; i<HOT_COUNT; i++)); do
      d=${CFG_LINES[$((4 + i))]}
      [ -n "$d" ] && HOT_DIRS+=("$d")
    done
    for ((j=0; j<EX_COUNT; j++)); do
      d=${CFG_LINES[$((5 + HOT_COUNT + j))]}
      [ -n "$d" ] && EXCLUDE_DIRS+=("$d")
    done
  fi
else
  degrade "配置读取失败（python 异常？），回退内置默认值"
  HOT_DIRS=("docs/50_实施规划" "docs/30_产品定义")
fi

[ "$ENABLED" = "skip" ] && exit 0

TMPDIR_INPUT=${TMPDIR:-/tmp}
if ! TMPDIR_PHYSICAL=$(cd -P "$TMPDIR_INPUT" 2>/dev/null && pwd -P); then
  echo "check-html-doc: 无法规范化 TMPDIR（${TMPDIR_INPUT}）" >&2
  exit 1
fi

STAGED_LIST_TMP=""
TMPR=""
GATE_EXEMPT_TMP=""

create_hook_tmp() {
  local label="$1" candidate candidate_dir candidate_base rc
  if candidate=$(mktemp "$TMPDIR_PHYSICAL/check-html-doc.XXXXXX"); then
    :
  else
    rc=$?
    printf 'check-html-doc: 创建临时文件失败（%s）：mktemp rc=%s\n' "$label" "$rc" >&2
    return 1
  fi
  candidate_dir=${candidate%/*}
  candidate_base=${candidate##*/}
  if [ -z "$candidate" ] || [ "$candidate_dir" != "$TMPDIR_PHYSICAL" ] \
      || [ ! -f "$candidate" ] || [ -L "$candidate" ]; then
    printf 'check-html-doc: 创建临时文件失败（%s）：mktemp 返回不安全路径\n' "$label" >&2
    return 1
  fi
  case "$candidate_base" in
    check-html-doc.??????) ;;
    *)
      printf 'check-html-doc: 创建临时文件失败（%s）：mktemp 返回不安全路径\n' "$label" >&2
      return 1 ;;
  esac
  printf '%s\n' "$candidate"
}

cleanup_hook_tmp() {
  [ -n "$GATE_EXEMPT_TMP" ] && rm -f "$GATE_EXEMPT_TMP"
  [ -n "$STAGED_LIST_TMP" ] && rm -f "$STAGED_LIST_TMP"
  [ -n "$TMPR" ] && rm -f "$TMPR"
  return 0
}
trap cleanup_hook_tmp EXIT

# ── 创建闸（TK-central-governance-0007①）：热目录新建 *.html 必须出示机械
#    转换凭证（md_to_html 产物的 doc-meta generator 标记）或 doc_edit 留痕
#    （带 id 的 doc-meta）——无凭证+无 id 的手写 HTML 拒绝并提示正确路径。
#    存量豁免走 config html_doc.create_gate_exempt_files（对齐 TK-0008
#    dotnet-paths.json 豁免留痕先例）。fail-closed：只拦新建，存量不动。
#    判定（热目录/豁免/凭证）收进单次 python，规避 bash 多字节 glob 差异。
GATE_EXEMPT_TMP=$(create_hook_tmp "GATE_EXEMPT_TMP") || exit 1
"$PYTHON" - "$REPO_ROOT/config/doc-governance.json" "$REPO_ROOT/doc-governance.json" > "$GATE_EXEMPT_TMP" <<'PY' 2>/dev/null
import json, sys
ex = []
for p in sys.argv[1:]:
    try:
        d = json.load(open(p, encoding="utf-8")).get("html_doc") or {}
        ex += [x for x in d.get("create_gate_exempt_files", []) if isinstance(x, str)]
    except Exception:
        pass
for x in ex:
    print(x)
PY
STAGED_LIST_TMP=$(create_hook_tmp "STAGED_LIST_TMP") || exit 1
git diff --cached --name-only --diff-filter=A -z -- '*.html' 2>/dev/null \
    > "$STAGED_LIST_TMP" || true
if [ -s "$STAGED_LIST_TMP" ]; then
  "$PYTHON" - "$REPO_ROOT" "$GATE_EXEMPT_TMP" "$STAGED_LIST_TMP" <<'PY'
import json, re, sys
from pathlib import Path

root, exempt_path, staged_path = sys.argv[1], sys.argv[2], sys.argv[3]
exempt = [l.strip() for l in open(exempt_path, encoding="utf-8") if l.strip()]
hot_dirs, exclude_dirs = [], []
candidates = [Path(root) / "config" / "doc-governance.json",
              Path(root) / "doc-governance.json"]
D_DEFAULT = ("docs/50_实施规划", "docs/30_产品定义")  # 与 read_config 回退值同源
for p in candidates:
    try:
        hd = json.loads(p.read_text(encoding="utf-8")).get("html_doc") or {}
    except Exception:
        continue
    hot_dirs = hd.get("hot_dirs") or hot_dirs
    exclude_dirs = hd.get("exclude_dirs") or exclude_dirs
if not hot_dirs:
    # 审核轮 P2-1：html_doc 缺 hot_dirs 时回退内置默认（复用 read_config
    # 合并语义的核心回退值），不再指向恒不存在的 argv[0] 候选
    hot_dirs = list(D_DEFAULT)
exempt_set = set(exempt)
fail = False
for raw in open(staged_path, encoding="utf-8").read().split("\0"):
    f = raw.strip()
    if not f:
        continue
    if any(f.startswith(e.rstrip("/") + "/") for e in exclude_dirs):
        continue
    if f in exempt_set:
        print(f"check-html-doc: ⚠️ {f} 按 html_doc.create_gate_exempt_files "
              f"豁免创建闸（留痕）")
        continue
    if not any(f.startswith(h.rstrip("/") + "/") for h in hot_dirs):
        continue  # 非热目录不在本闸范围
    try:
        text = open(f"{root}/{f}", encoding="utf-8", errors="replace").read(65536)
    except OSError:
        text = ""
    has_gen = ('generator="md_to_html"' in text
               or ("机械转换自" in text and "md_to_html.py" in text))
    has_id = bool(re.search(r"<doc-meta\b[^>]*\bid=", text))
    if has_gen or has_id:
        continue  # 凭证（机械转换）或 doc_edit 留痕（带 id）
    fail = True
    print("  ❌ 创建闸（TK-central-governance-0007）：热目录新建 HTML 缺少合规"
          f"凭证：{f}")
    print("     要求：doc-meta 带 id 且可出示机械转换凭证（generator 标记）")
    print("     正确路径：① 由 Markdown 转换：python3 scripts/shared/"
          "doc-governance/md_to_html.py --file <对应.md>")
    print("               ② 结构化创建/编辑：python3 scripts/shared/"
          "doc-governance/doc_edit.py（带 id 与断言）")
    print("     存量豁免：config/doc-governance.json "
          "html_doc.create_gate_exempt_files 登记留痕")
sys.exit(1 if fail else 0)
PY
  GATE_RC=$?
  [ -n "$STAGED_LIST_TMP" ] && rm -f "$STAGED_LIST_TMP"
  STAGED_LIST_TMP=""
  [ "$GATE_RC" -ne 0 ] && FAIL=1
fi

SKIP_VERIFY=0
"$PYTHON" -c "from lxml import etree" 2>/dev/null || {
  SKIP_VERIFY=1
  degrade "缺 lxml（pip3 install --break-system-packages lxml）——python 校验与镜像内容比对跳过"
}

# ── 作用域判定（DOC-024 G1，收敛修订 N5）：exclude_dirs > 90_归档 > docs/* > 热目录 ──
# exclude 命中（含覆盖热目录）= 项目显式关闸，合法；镜像随真源 html 同豁免（同目录联动）。
in_scope() {
  local h
  for h in "${EXCLUDE_DIRS[@]}"; do
    case "$1" in "$h"/*|"$h") return 1 ;; esac
  done
  case "$1" in docs/90_归档/*|90_归档/*) return 1 ;; esac
  case "$1" in docs/*) return 0 ;; esac
  for h in "${HOT_DIRS[@]}"; do
    case "$1" in "$h"/*|"$h") return 0 ;; esac
  done
  return 1
}
in_hot_dirs() {
  local h
  for h in "${HOT_DIRS[@]}"; do
    case "$1" in "$h"/*|"$h") return 0 ;; esac
  done
  return 1
}

STAGED_HTML=() DEL_HTML=() STAGED_MD=() MD_STATUS=() STAGED_MIRRORS=()
STAGED_DELETED=()  # 全部 D 路径，供 2c 集合判定（避免 --quiet/--diff-filter 语义坑）
while IFS= read -r -d '' status; do
  IFS= read -r -d '' p1
  p2=""
  case "$status" in R*) IFS= read -r -d '' p2 ;; esac
  target="${p2:-$p1}"
  case "$status" in
    D) STAGED_DELETED+=("$p1")
       case "$p1" in *.html) DEL_HTML+=("$p1") ;; esac ;;
    *)
      case "$target" in
        *.html) in_scope "$target" && STAGED_HTML+=("$target") ;;
        *.render.md)
          html="${target%.render.md}.html"
          in_scope "$html" && STAGED_MIRRORS+=("$target") ;;
        *.md) STAGED_MD+=("$target"); MD_STATUS+=("$status") ;;
      esac ;;
  esac
done < <(git -c core.quotepath=false diff --cached -z --name-status --diff-filter=ACMDR -- '*.html' '*.render.md' '*.md')

# ── 0. 暂存一致性（F2）──
for f in "${STAGED_HTML[@]}"; do
  if ! git -c core.quotepath=false diff --quiet -- "$f"; then
    echo "  ❌ 暂存与工作区不一致: $f"
    echo "     重新 git add 对齐（或恢复工作区文件）后再提交——否则入库的将不是你看到的内容。"
    FAIL=1
  fi
done

# ── 0.5 ID 注册表强制（仅热目录；I-065）──
for html in "${STAGED_HTML[@]}"; do
  in_hot_dirs "$html" || continue
  if [ -n "$REGISTRY" ] && [ -f "$REGISTRY" ]; then
    if ! "$PYTHON" "$REGISTRY" check "$(basename "$html")" >/dev/null 2>&1; then
      echo "  ❌ ID 未注册: $(basename "$html") 不匹配任何已登记文档 ID 模式。"
      echo "     热文档命名须为 NN_NN_标题.html（模式 doc-html）；"
      echo "     python3 $REGISTRY check $(basename "$html") 可自查。"
      FAIL=1
    fi
  else
    degrade "doc-id-registry.py 不可用，ID 模式强制跳过"
  fi
done

# ── 1. 结构校验 ──
if [ "$SKIP_VERIFY" = "0" ] && [ "${#STAGED_HTML[@]}" -gt 0 ]; then
  echo "check-html-doc: 校验 ${#STAGED_HTML[@]} 个 HTML 文档…"
  args=(--hook --check-refs --files)
  for f in "${STAGED_HTML[@]}"; do args+=("$REPO_ROOT/$f"); done
  "$PYTHON" "$VERIFY" "${args[@]}" || FAIL=1
fi

# ── 2. 镜像闸 ──
in_list() { local want="$1"; shift; local x; for x in "$@"; do [ "$x" = "$want" ] && return 0; done; return 1; }

for html in "${STAGED_HTML[@]}"; do
  mirror="${html%.html}.render.md"
  if ! in_list "$mirror" "${STAGED_MIRRORS[@]}"; then
    echo "  ❌ 缺检索镜像: $html 已修改但 $mirror 未重导。"
    echo "     python3 $LIB_DIR/doc_render.py --file $REPO_ROOT/$html && git add \"$REPO_ROOT/$mirror\""
    FAIL=1
    continue
  fi
  if [ "$SKIP_VERIFY" = "0" ]; then
    TMPR=$(create_hook_tmp "STAGED_HTML_TMPR") || exit 1
    "$PYTHON" "$LIB_DIR/doc_render.py" --stdout --file "$REPO_ROOT/$html" > "$TMPR" 2>/dev/null
    if ! git -c core.quotepath=false show ":$mirror" 2>/dev/null | cmp -s - "$TMPR"; then
      echo "  ❌ 镜像过期: $mirror 与 $html 当前内容不一致（重导后又改了 html？）。"
      echo "     python3 $LIB_DIR/doc_render.py --file $REPO_ROOT/$html && git add \"$REPO_ROOT/$mirror\""
      FAIL=1
    fi
    [ -n "$TMPR" ] && rm -f "$TMPR"
    TMPR=""
  fi
done

for mirror in "${STAGED_MIRRORS[@]}"; do
  html="${mirror%.render.md}.html"
  html_staged=0
  in_list "$html" "${STAGED_HTML[@]}" && html_staged=1
  if [ ! -f "$REPO_ROOT/$html" ] && [ "$html_staged" = "0" ]; then
    echo "  ❌ 孤儿镜像: $mirror 的真源 $html 不存在（html 被改名/删除？）。"
    echo "     请同步 git mv/rm 镜像，或对改名后的 html 重导。"
    FAIL=1
    continue
  fi
  [ "$html_staged" = "1" ] && continue
  if [ "$SKIP_VERIFY" = "0" ] && [ -f "$REPO_ROOT/$html" ]; then
    TMPR=$(create_hook_tmp "STAGED_MIRRORS_TMPR") || exit 1
    "$PYTHON" "$LIB_DIR/doc_render.py" --stdout --file "$REPO_ROOT/$html" > "$TMPR" 2>/dev/null
    if ! git -c core.quotepath=false show ":$mirror" 2>/dev/null | cmp -s - "$TMPR"; then
      echo "  ❌ 镜像过期: $mirror 与 $html 当前内容不一致。"
      echo "     python3 $LIB_DIR/doc_render.py --file $REPO_ROOT/$html && git add \"$REPO_ROOT/$mirror\""
      FAIL=1
    fi
    [ -n "$TMPR" ] && rm -f "$TMPR"
    TMPR=""
  fi
done

for html in "${DEL_HTML[@]}"; do
  mirror="${html%.html}.render.md"
  if [ -f "$REPO_ROOT/$mirror" ] || in_list "$mirror" "${STAGED_MIRRORS[@]}"; then
    if ! in_list "$mirror" "${STAGED_DELETED[@]}"; then
      # 集合判定（--quiet/--diff-filter 组合退出码语义不可靠，DOC-023 执行期发现）
      echo "  ❌ 孤儿镜像: $html 已删除但 $mirror 未同删。"
      echo "     git rm \"$REPO_ROOT/$mirror\""
      FAIL=1
    fi
  fi
done

# ── 2d. P2-5 盲区收口（DOC-024 复审）──
# ① 单独删镜像而 html 存活 → 检索层静默丢失
for mirror in "${STAGED_DELETED[@]}"; do
  case "$mirror" in *.render.md) ;; *) continue ;; esac
  html="${mirror%.render.md}.html"
  if [ -f "$REPO_ROOT/$html" ]; then
    echo "  ❌ 镜像不可单独删除: $mirror 的真源 $html 仍在。"
    echo "     若确要下线检索镜像，请连同 $html 一并处理，或在配置调整作用域。"
    FAIL=1
  fi
done
# ② R 改名 html → 旧镜像必须跟随（R/D），否则旧路径孤儿
while IFS= read -r -d '' status; do
  IFS= read -r -d '' p1
  p2=""
  case "$status" in R*) IFS= read -r -d '' p2 ;; esac
  case "$p1" in
    *.html)
      old_mirror="${p1%.html}.render.md"
      if [ -f "$REPO_ROOT/$old_mirror" ]; then
        if ! git -c core.quotepath=false diff --cached --name-status -- "$old_mirror" | grep -qE "^(R|D)"; then
          echo "  ❌ 孤儿镜像: ${p1} 已改名但 $old_mirror 未跟随。"
          echo "     git mv \"$REPO_ROOT/$old_mirror\" \"${p2%.html}.render.md\"（或 git rm）"
          FAIL=1
        fi
      fi ;;
  esac
done < <(git -c core.quotepath=false diff --cached -z --name-status --diff-filter=R -- '*.html')

# ── 3+4. 反双源（全仓）+ 棘轮（热目录）──
for i in "${!STAGED_MD[@]}"; do
  md="${STAGED_MD[$i]}"
  status="${MD_STATUS[$i]}"
  if [ "$status" = "A" ] && case "$md" in docs/90_归档/*|90_归档/*) true ;; *) false ;; esac; then
    continue
  fi
  if case "$status" in R*) true ;; *) false ;; esac; then
    case "$md" in docs/90_归档/*|90_归档/*) continue ;; esac
  fi
  case "$md" in docs/archive/*|90_归档/*) continue ;; esac
  MD_ABS="$REPO_ROOT/$md"
  if [ -f "$MD_ABS" ] && awk '
    NR==1 && !/^---[[:space:]]*$/ { exit 1 }
    /^---[[:space:]]*$/ { c++; next }
    c==1 && /^status:[[:space:]]*superseded([[:space:]]|$)/ { found=1 }
    END { exit !found }' "$MD_ABS"; then
    echo "  ❌ 反双源: $md 已被结构化 HTML 取代（status: superseded），真源是其同名 .html。"
    echo "     请改 .html（python3 scripts/doc-governance/doc_edit.py），本文件只许重命名进 90_归档。"
    FAIL=1
    continue
  fi
  hit=0
  for hot in "${HOT_DIRS[@]}"; do
    case "$md" in "$hot"/*|"$hot") hit=1; break ;; esac
  done
  [ "$hit" = "1" ] || continue
  case "$md" in */STATUS.md|*/INDEX.md) continue ;; esac
  added=$(git -c core.quotepath=false diff --cached --numstat -- "$md" | awk '{print $1+$2}')
  [ -z "$added" ] && continue
  if [ "$added" -gt "$RATCHET_LINES" ] 2>/dev/null; then
    base=$(basename "$md" .md)
    dir=$(dirname "$REPO_ROOT/$md")
    if [ -f "$dir/$base.html" ] && grep -q "supersedes=\"$base.md\"" "$dir/$base.html" 2>/dev/null; then
      continue
    fi
    echo "  ❌ 棘轮触发: $md 触碰 $added 行 > $RATCHET_LINES 行阈值。"
    echo "     热文档白名单内的大改必须先转结构化 HTML："
    echo "     python3 $LIB_DIR/md_to_html.py --file $REPO_ROOT/$md"
    FAIL=1
  fi
done

# ── DOC-102 批C-2：热目录新建须 html（C4 新建腿；缺口-3）──
# 仅拦「带 id/doc_id frontmatter 的新建文档」——无 id 的临时/说明 md 不入账
# （对齐「新建文档」票面语义；防误伤反双源夹具类无 id 短文）。
for i in "${!STAGED_MD[@]}"; do
  md="${STAGED_MD[$i]}"
  status="${MD_STATUS[$i]}"
  [ "$status" = "A" ] || continue
  case "$md" in docs/90_归档/*|90_归档/*|docs/archive/*|archive/*) continue ;; esac
  case "$md" in */STATUS.md|*/INDEX.md|*/README.md) continue ;; esac
  hit=0
  for hot in "${HOT_DIRS[@]}"; do
    case "$md" in "$hot"/*|"$hot") hit=1; break ;; esac
  done
  [ "$hit" = "1" ] || continue
  MD_ABS="$REPO_ROOT/$md"
  if [ -f "$MD_ABS" ] && awk '
    NR==1 && !/^---[[:space:]]*$/ { exit 1 }
    /^---[[:space:]]*$/ { c++; next }
    c==1 && /^(id|doc_id):[[:space:]]*[^[:space:]]/ { found=1 }
    END { exit !found }' "$MD_ABS"; then
    echo "  ❌ 热目录新建须 structured-html: $md 是新建带 id 的 md 文档。"
    echo "     请改用 structured-html-v1（python3 $LIB_DIR/md_to_html.py 或直接写 .html）："
    echo "     python3 $LIB_DIR/md_to_html.py --file $REPO_ROOT/$md"
    FAIL=1
  fi
done

# ── DOC-102 批C-2：镜像 derived-readonly 断言（补强反手改）──
for mirror in "${STAGED_MIRRORS[@]}"; do
  case "$mirror" in *.render.md) ;; *) continue ;; esac
  if git -c core.quotepath=false show ":$mirror" 2>/dev/null \
      | awk 'NR==1 && !/^---[[:space:]]*$/ { exit 1 }
             /^---[[:space:]]*$/ { c++; next }
             c==1 && /^derived-readonly:[[:space:]]*true([[:space:]]|$)/ { found=1 }
             END { exit !found }'; then
    :
  else
    echo "  ❌ 镜像缺 derived-readonly: $mirror frontmatter 无 derived-readonly: true。"
    echo "     镜像是只读派生物——请用 doc_render.py 重导，禁止手工编辑镜像。"
    echo "     python3 $LIB_DIR/doc_render.py --file $REPO_ROOT/${mirror%.render.md}.html"
    FAIL=1
  fi
done

exit $FAIL
