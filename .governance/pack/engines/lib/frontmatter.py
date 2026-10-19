"""frontmatter — markdown frontmatter 单一解析实现（P1-2 / DOC-090 / TK-0097）。

五个消费方历史语义并不等价（utils 保留 `_body` 字符串值；doc_governance_lib
解析 bool/int/list；md_to_html 返回 (meta, body) 且跳过缩进/特殊行；
render_issues 严格校验；doc-health 已退役）。本模块以**显式模式**承载全部
语义，消费方按原口径传参，逐键行为保持不变；后续新增消费方只准调用这里。

模式：
- typed=False：值保持原始字符串（utils 口径）；
- typed=True：bool/int/list/空串按 doc_governance_lib 口径解析；
- body=True：结果含 `_body`（frontmatter 后正文；strip_body 控制是否 strip）；
- skip_special=True：跳过缩进/`|`/`#` 起始行（md_to_html 口径）；
- strict=True：无起始行/含无冒号行抛 ValueError（render_issues 口径）。
"""
from __future__ import annotations

import re

_FM_RE = re.compile(r"^---\s*\n(.*?)\n?---\s*\n?(.*)", re.DOTALL)
_DGL_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)
_MD_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")


def parse(text: str, *, typed: bool = False, body: bool = False,
          strip_body: bool = True, skip_special: bool = False,
          strict: bool = False, strip_quotes: bool = False,
          profile: str | None = None) -> dict:
    data: dict = {}
    if profile == "dgl":
        m = _DGL_RE.match(text)
    elif profile == "md":
        m = _MD_RE.match(text)
    else:
        m = _FM_RE.match(text)
    if not m:
        if strict:
            raise ValueError("缺 frontmatter 起始行")
        if body:
            data["_body"] = text.strip() if strip_body else text
        return data

    current_list_key = None
    for line in m.group(1).split("\n"):
        if skip_special and line.startswith((" ", "\t", "|", "#")):
            continue
        stripped = line.strip()
        if not stripped:
            continue
        if typed and current_list_key and re.match(r"^-\s+", stripped):
            val = re.sub(r"^-\s+", "", stripped)
            if isinstance(data.get(current_list_key), list):
                data[current_list_key].append(
                    val if profile == "dgl" else val.strip("'\""))
            continue
        if typed and current_list_key and stripped and ":" not in stripped:
            if isinstance(data.get(current_list_key), str):
                data[current_list_key] += " " + stripped
            continue
        current_list_key = None
        if ":" not in line:
            if strict:
                raise ValueError(f"frontmatter 行形态非法：{line!r}")
            continue
        if not typed:
            key, val = line.split(":", 1)
            _v = val.strip()
            data[key.strip()] = _v.strip("'\"") if strip_quotes else _v
            continue
        km = _KEY_RE.match(stripped)
        if not km:
            continue
        key, val = km.group(1), km.group(2).strip()
        if val.lower() in ("true", "false"):
            data[key] = val.lower() == "true"
        elif val == "" or val == "[]":
            data[key] = []
            current_list_key = key if val == "" else None
        elif val.startswith("[") and val.endswith("]"):
            data[key] = [x.strip().strip("'\"") for x in val[1:-1].split(",")
                         if x.strip()]
        elif val.isdigit():
            data[key] = int(val)
        else:
            data[key] = val.strip("'\"")

    if body:
        if profile == "md":
            rest = text[m.end():]
        else:
            rest = m.group(2)
        data["_body"] = rest.strip() if strip_body else rest
    return data
