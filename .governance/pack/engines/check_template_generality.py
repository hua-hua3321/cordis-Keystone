#!/usr/bin/env python3
# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""check_template_generality — `templates/` 项目通用性不变量闸（TK-0059①，PIPE-8）。

硬规则（owner 2026-10-08/09 明令）：**模板必须通用**——`templates/` 下不得
出现注册项目的专有内容（项目名/专有路径）。项目专有内容属项目文件夹，混进
模板会随 bootstrap/软链部署扩散到全部项目（一次污染、处处漂移）。

判据（对 `governance/active-projects.json` 注册表比对——`name` 与 `path`
**都用**，P2⑪ 订正：旧实现读 `path` 后弃用，实为纯名字判据，与本文不符）：

| 级别 | 形态 | 判据 |
|---|---|---|
| ERROR | 专有路径 | 注册表 `path` 原文出现；或绝对路径含项目名（`/Users/<x>/Projects/<项目名>`、`~/Projects/<项目名>`）、相对/路径段形态（`../<项目名>`、`./<项目名>/`、`<项目名>/`） |
| ERROR | 项目名出现在配置串 | 同一行含 JSON/命令形态（`"<项目名>`、`<项目名>:`、`--project <项目名>`、`<项目名>/`）——会被当值消费 |
| ERROR | 裸散文提及（P2⑪） | 项目名出现在注释/散文——**阻断**（owner 规则「模板不得含项目专有内容」对所有形态生效；旧实现恒 WARNING 且 warning 不改退出码＝只对路径/配置串生效）。仅 `TEMPLATE_GENERALITY_EXEMPT` 显式登记（理由必填）才放行 |

豁免（allowlist 哲学，gate_contract 要件④同款）：裸散文提及按
`TEMPLATE_GENERALITY_EXEMPT` 显式登记「位置 + 理由」，未登记即 ERROR；
**位置粒度（P2⑦）**：`templates/<rel>:<行号>`（最窄）→
`templates/<rel>:<唯一子串>` → `templates/<rel>`（整文件，兼容）；理由必填
（空理由 = ERROR）。

用法（真实入口，P2⑤ 订正）：
    python3 engines/check_template_generality.py [--root <仓根>] [--json]
    钩子包装：hooks/scripts/common/check-template-generality.sh
退出码：0 = 无 ERROR；1 = 存在 ERROR；2 = 参数/环境错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# ── 裸散文提及的显式豁免（位置精确匹配 + 理由必填）──────────────
# P2⑦（TK-0059 双审 R1）：键粒度**细化**——旧实现键=相对文件路径，一处登记
# 即豁免该文件**全部**裸散文行（文件粒度 = 豁免面过宽，先例窗口会整文件打开）。
# 现支持三级键（按精度从高到低匹配，命中即豁免该行）：
#   ① `templates/<rel>:<行号>`      精确行（最窄，推荐）
#   ② `templates/<rel>:<唯一子串>`  行内含该子串（行号漂移时用）
#   ③ `templates/<rel>`             整文件（保留兼容；理由里必须写明范围）
# 理由必填（空理由 = ERROR）。默认空——当前仓模板已清理到零裸散文提及。
TEMPLATE_GENERALITY_EXEMPT: dict[str, str] = {}

# P2⑦（R4）：扩展名白名单 → **非二进制即扫**（fail-closed）。
# 旧白名单缺 `.toml/.jsonl/.js/.ts/.cs/.go/.cfg/.ini` 等——这些载体里同样可能
# 出现项目专有路径，白名单一漏即静默放行。现改为「二进制嗅探」：读前 N 字节，
# 含 NUL 即判二进制跳过；其余一律扫。未知扩展不再 fail-open。
BINARY_SNIFF_BYTES = 8192


def is_binary_file(path: Path) -> bool:
    """读前 N 字节判二进制（含 NUL）。不可读 → 视为二进制（跳过）。"""
    try:
        with open(path, "rb") as fh:
            return b"\x00" in fh.read(BINARY_SNIFF_BYTES)
    except OSError:
        return True


def load_project_names(root: Path) -> tuple[list[str], list[str]]:
    """注册表 → (names, paths)；注册表缺失/损坏抛 ValueError。"""
    reg = Path(root) / "governance" / "active-projects.json"
    if not reg.is_file():
        raise ValueError(f"注册表缺失：{reg}（判据真源不可得）")
    data = json.loads(reg.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"注册表形态非法（非 list）：{reg}")
    names, paths = [], []
    for it in data:
        if not isinstance(it, dict) or not it.get("name"):
            raise ValueError(f"注册表条目缺 name：{it!r}")
        names.append(str(it["name"]))
        if it.get("path"):
            paths.append(str(it["path"]))
    if not names:
        raise ValueError(f"注册表为空：{reg}")
    return names, paths


def name_patterns(name: str) -> tuple[re.Pattern, re.Pattern]:
    """(边界名, 路径名) 正则。边界用前后非 [\\w.-] 守卫——防 `ox` 命中
    `proxy`/`.ox`；路径名放行 `/` 前缀（路径段形态）。"""
    esc = re.escape(name)
    boundary = re.compile(rf"(?<![\w.-]){esc}(?![\w.-])")
    in_path = re.compile(rf"(?<![\w.-]){esc}(?![\w-])")
    return boundary, in_path


# 专有路径形态（ERROR 硬形态）：绝对路径/家目录/相对上级或当前目录
def _proprietary_path_re(name: str) -> re.Pattern:
    esc = re.escape(name)
    return re.compile(
        rf"(?<![\w.-]){esc}/"                # <name>/（路径段起始）
        rf"|\.\./{esc}(?![\w-])"             # ../<name>
        rf"|~/[A-Za-z0-9_.\-/]*(?<![\w.-]){esc}(?![\w-])"  # ~/…/<name>
        rf"|(?<![\w.-])/{esc}(?![\w-])"      # /<name>
    )


# 配置串形态（ERROR）：值/键/命令行/路径拼接位（裸散文不命中）
def _config_context_re(name: str) -> re.Pattern:
    """项目名被当「值」消费的形态：引号内值、键、`--project`、路径拼接、
    列表元素。裸散文提及（句中）不命中 → 落 WARNING 面。

    引号子模式带最短内容约束（`[^\"']*` 两侧都可空，故用「整行含引号 +
    名字」的近似判据：只要同行有引号包裹且名在引号区间内即命中）。
    """
    esc = re.escape(name)
    return re.compile(
        rf"[\"'][^\"']*(?<![\w.-]){esc}(?![\w-])[^\"']*[\"']"  # 引号值
        rf"|[\"']{esc}[\"']\s*:"            # 键位
        rf"|--project\s+{esc}(?![\w-])"     # 命令行参数
        rf"|(?<![\w./-]){esc}/"             # 路径拼接位 name/
    )


def _exempt_reason(rel: str, lineno: int, line: str,
                   exempt: dict[str, str]) -> tuple[bool, str]:
    """P2⑦：按 `rel:行号` → `rel:子串` → `rel` 三级精度解析豁免。

    返回 (是否已豁免, 判定说明)。已豁免要求理由非空；命中键但理由为空
    返回 (False, "空理由") —— 调用方据此报 ERROR（空理由 = 错，不是豁免）。
    """
    prefix = f"{rel}:"
    candidates = (f"{rel}:{lineno}",
                  *[key for key in exempt
                    if key.startswith(prefix)
                    and not key[len(prefix):].isdigit()
                    and key[len(prefix):] in line],
                  rel)
    for key in candidates:
        if key in exempt:
            if exempt[key].strip():
                return True, key
            return False, key
    return False, ""


def scan_text(text: str, rel: str, names: list[str],
              exempt: dict[str, str] | None = None,
              paths: list[str] | None = None
              ) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)。逐行扫描，行号入消息。

    P2⑪：注册表 `path` 原文出现即 ERROR（真用上 `paths`）；裸散文提及未登记
    豁免 → **ERROR**（旧实现恒 WARNING 且不改退出码）。
    """
    errors: list[str] = []
    warnings: list[str] = []
    exempt = exempt or {}
    paths = paths or []
    norm_paths = [p.rstrip("/") for p in paths if p]
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        for p in norm_paths:
            if p and p in line:
                errors.append(
                    f"{rel}:{i}: 注册表专有路径原文（{p}）——模板禁出现项目"
                    f"专有路径：{line.strip()[:120]}")
        for name in sorted(set(names)):
            boundary, in_path = name_patterns(name)
            prop_path = _proprietary_path_re(name)
            config_ctx = _config_context_re(name)
            if not boundary.search(line) and not in_path.search(line):
                continue
            if prop_path.search(line):
                errors.append(
                    f"{rel}:{i}: 专有路径形态（项目 {name!r}）——"
                    f"模板禁出现项目专有路径：{line.strip()[:120]}")
            elif config_ctx.search(line):
                errors.append(
                    f"{rel}:{i}: 项目名出现在配置串（{name!r}）——"
                    f"会被当值消费：{line.strip()[:120]}")
            else:
                ok, key = _exempt_reason(rel, i, line, exempt)
                if ok:
                    continue  # 显式登记豁免（理由非空）
                if key:
                    errors.append(
                        f"{rel}:{i}: 裸散文提及豁免理由为空（项目 {name!r}，"
                        f"豁免键 {key!r}）")
                else:
                    errors.append(
                        f"{rel}:{i}: 裸散文提及项目 {name!r}（未豁免，P2⑪ "
                        f"阻断级）——项目专有内容属项目文件夹："
                        f"{line.strip()[:120]}")
    return errors, warnings


def iter_template_files(root: Path, templates_dir: str = "templates"):
    """遍历模板目录的文本文件（跳过二进制/缓存/.git）。"""
    base = Path(root) / templates_dir
    if not base.is_dir():
        return
    for p in sorted(base.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        if "__pycache__" in p.parts or ".git" in p.parts:
            continue
        if is_binary_file(p):
            continue
        yield p


def check_template_generality(root: Path,
                              templates_dir: str = "templates",
                              exempt: dict[str, str] | None = None
                              ) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)。遍历 templates/ 全文本面。"""
    root = Path(root).resolve()
    names, paths = load_project_names(root)
    errors: list[str] = []
    warnings: list[str] = []
    for p in iter_template_files(root, templates_dir):
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # 非 UTF-8/不可读模板不属本闸判定面（另由 link-integrity 兜）
        e, w = scan_text(text, rel, names, exempt, paths)
        errors.extend(e)
        warnings.extend(w)
    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="templates/ 项目通用性闸")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--templates-dir", default="templates")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        errors, warnings = check_template_generality(
            Path(args.root), args.templates_dir, TEMPLATE_GENERALITY_EXEMPT)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"检查失败：{exc}", file=sys.stderr)
        return 2
    verdict = "fail" if errors else "pass"
    if args.json:
        print(json.dumps({"gate": "check-template-generality",
                          "verdict": verdict, "errors": errors,
                          "warnings": warnings},
                         ensure_ascii=False, sort_keys=True))
    else:
        for w in warnings:
            print(f"  ⚠️  {w}")
        for e in errors:
            print(f"  ❌ {e}")
        print(f"[check-template-generality] verdict={verdict} "
              f"errors={len(errors)} warnings={len(warnings)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
