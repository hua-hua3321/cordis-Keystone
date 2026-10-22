"""lib_scan — 跨检查器共享扫描层（TK-sharpautocode-0030 需求2）。

背景：多个检查器对同一批文件重复「全库遍历 + 读文算事实」。cProfile 实测
（SharpAutoCode v1-consumption 39.7s）：16.4s 是 86.4 万次 posix.stat、
17.9s 是 303 万次 socket.recv——瓶颈不是扫描逻辑，是重复 IO。根因：各检查器
各自 `rglob("*")` 全库遍历 + 各自读文，无共享层。

本模块是**遍历 + 内容寻址缓存**的标准件：

- os.walk 单遍（scandir d_type，跳过目录名剪枝免逐文件 stat 试错）；
- 内容寻址持久索引：条目按 `(size, mtime_ns)` 校验，未变即命中——不读文、
  不调用 extractor；索引落 `<base>/.governance/.cache/lib_scan/index.json`
  （`.governance/.cache/` 是仓内既定缓存位，五语言 gitignore 模板与中央
  `.gitignore` 均已覆盖，I-155 同款约定，无需改模板面）；
- 提取器注册表：extractor = 纯函数 `(text, relpath) -> dict`，本层只管
  「何时算、存哪、何时失效」，检查器语义零改动；缓存按 ns/version 分区，
  extractor 版本 bump 即该分区全量重建。

纪律（缓存是性能件，永不影响门禁结论）：

- 索引损坏 / 形态不符 / index_version 旧 → fail-open 全量重算；
- 缓存目录不可写 → stderr 警告，结论不受影响；
- extractor 返回非 dict → TypeError 上抛（不静默吞门禁信号）；
- 读取 OSError → 跳过该文件并留痕（与参考实现一致）；
- `persist=False` / `--validate` 只读自检不落盘；
- **并发写竞争是良性的**：原子写（tmp+os.replace）保证索引文件永不半套，
  但两个钩子同时写不同 ns 时后写者可能覆盖前者的 ns 条目——后果仅是该
  ns 下次扫描缓存未命中（重算），结论不变（缓存是性能件）。

用法::

    from engines.lib import lib_scan

    def extract(text, relpath):
        return {"lines": text.count("\\n")}

    facts = lib_scan.scan("my-checker", ["src"], (".cs",), ("obj", "bin"),
                          extract, version=1, base=Path.cwd())
    # facts: {relpath: {"lines": ...}}（relpath 为相对 base 的 posix 串）

自检::

    python3 engines/lib/lib_scan.py --validate   # 遍历集与 rglob 口径等价
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path

# 索引 schema 版本：不一致即整体作废（fail-open 全量重建）
INDEX_VERSION = 1
# 缓存落点（相对 base）——`.governance/.cache/` 为仓内既定缓存根（I-155）
CACHE_PARTS = (".governance", ".cache", "lib_scan")
INDEX_NAME = "index.json"
# 默认剪枝目录名（遍历期按名剪枝；调用方可覆盖）
DEFAULT_SKIP_PARTS = (".git", ".worktrees", "node_modules", "__pycache__",
                      ".venv", "venv", "obj", "bin", "dist", "build")

# 提取器注册表：ns -> (extractor, version)
_REGISTRY: dict = {}


class ScanResult:
    """scan_detailed 的结构化结果（scan() 只返回 .facts）。

    普通类而非 dataclass：本模块可被 importlib 以合成模块名加载
    （deep-governance 检查器的向上解析），dataclass 的注解解析要求
    模块已入 sys.modules，普通类无此依赖。
    """

    __slots__ = ("facts", "stats")

    def __init__(self, facts=None, stats=None):
        self.facts = {} if facts is None else facts
        self.stats = {} if stats is None else stats

    def __repr__(self):
        return f"ScanResult(files={self.stats.get('files')}, " \
               f"hits={self.stats.get('hits')}, " \
               f"computed={self.stats.get('computed')})"


def register(ns: str, extractor, version: int = 1) -> None:
    """登记命名提取器（scan 的 extractor 省略时按 ns 查找）。"""
    if not isinstance(ns, str) or not ns:
        raise ValueError("lib_scan: ns 必须是非空字符串")
    if not callable(extractor):
        raise TypeError("lib_scan: extractor 必须可调用")
    _REGISTRY[ns] = (extractor, version)


def registered(ns: str):
    """查注册表；未登记返回 None。"""
    return _REGISTRY.get(ns)


# ── 索引读写 ──────────────────────────────────────────────────────────

def _index_path(base_abs: Path) -> Path:
    return base_abs.joinpath(*CACHE_PARTS, INDEX_NAME)


def _load_index(base_abs: Path) -> tuple[dict, str | None]:
    """读索引；任何异常/形态不符 → (空索引, 原因)。fail-open，不抛。"""
    path = _index_path(base_abs)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"namespaces": {}}, None
    except (OSError, ValueError) as exc:
        return {"namespaces": {}}, f"索引解析失败: {exc}"
    if not isinstance(raw, dict) or raw.get("index_version") != INDEX_VERSION:
        return {"namespaces": {}}, "index_version 不匹配或形态不符"
    ns_map = raw.get("namespaces")
    if not isinstance(ns_map, dict):
        return {"namespaces": {}}, "namespaces 形态不符"
    return raw, None


def _atomic_write_json(path: Path, data: dict) -> None:
    """同目录临时文件 + os.replace 原子落盘（并发钩子安全）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".index-",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# ── 扫描主链 ──────────────────────────────────────────────────────────

def _norm_roots(roots, base_abs: Path) -> list:
    if isinstance(roots, (str, Path)):
        roots = [roots]
    out = []
    for r in roots:
        rp = Path(r)
        if not rp.is_absolute():
            rp = base_abs / rp
        out.append(rp.resolve())
    return out


def _relkey(path: Path, base_abs: Path) -> str:
    return os.path.relpath(str(path), str(base_abs)).replace(os.sep, "/")


def scan_detailed(ns, roots, suffixes, skip_parts=None, extractor=None,
                  version=1, persist=True, base=None) -> ScanResult:
    """扫描 + 缓存主链；返回 ScanResult(facts, stats)。

    - `ns`：缓存分区名（建议 "<域>-<检查器>"，如 "dotnet-obsolete-attrs"）；
    - `roots`：待遍历目录（相对 base 或绝对路径；不存在则跳过）；
    - `suffixes`：文件名后缀元组，如 `(".cs",)`；
    - `skip_parts`：剪枝目录名（None = DEFAULT_SKIP_PARTS）；
    - `extractor`：纯函数 `(text, relpath) -> dict`；省略则按 ns 查注册表；
    - `version`：extractor 版本，bump 即使该 ns 分区全量重建；
    - `persist`：False 时不读写索引（只读用法，如 --validate）；
    - `base`：缓存根与 relpath 基准（None = 当前工作目录）。
    """
    base_abs = Path(base).resolve() if base is not None else Path.cwd().resolve()
    if extractor is None:
        entry = registered(ns)
        if entry is None:
            raise ValueError(f"lib_scan: ns {ns!r} 未注册 extractor")
        extractor, version = entry
    if not callable(extractor):
        raise TypeError("lib_scan: extractor 必须可调用")
    if isinstance(suffixes, str):
        suffixes = (suffixes,)
    suffixes = tuple(suffixes)
    if not suffixes:
        raise ValueError("lib_scan: suffixes 不能为空")
    skip = set(DEFAULT_SKIP_PARTS if skip_parts is None else skip_parts)

    index, cache_error = ({"namespaces": {}}, None)
    cache_loaded = False
    if persist:
        index, cache_error = _load_index(base_abs)
        cache_loaded = cache_error is None
    ns_entry = index["namespaces"].get(ns)
    old_entries = {}
    if isinstance(ns_entry, dict) and ns_entry.get("version") == version:
        cand = ns_entry.get("entries")
        if isinstance(cand, dict):
            old_entries = cand

    facts: dict = {}
    new_entries: dict = {}
    hits = computed = skipped = 0
    for root_abs in _norm_roots(roots, base_abs):
        if not root_abs.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(root_abs),
                                                    topdown=True):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for fn in filenames:
                if not fn.endswith(suffixes):
                    continue
                full = Path(dirpath) / fn
                rel = _relkey(full, base_abs)
                try:
                    st = os.stat(full)
                except OSError as exc:
                    skipped += 1
                    print(f"⚠️ lib_scan 警告：stat 失败，跳过 {rel}"
                          f"（{exc}）", file=sys.stderr)
                    continue
                cached = old_entries.get(rel)
                if (isinstance(cached, dict)
                        and cached.get("size") == st.st_size
                        and cached.get("mtime_ns") == st.st_mtime_ns
                        and isinstance(cached.get("facts"), dict)):
                    hits += 1
                    facts[rel] = cached["facts"]
                    new_entries[rel] = cached
                    continue
                try:
                    text = full.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    skipped += 1
                    print(f"⚠️ lib_scan 警告：读取失败，跳过 {rel}"
                          f"（{exc}）", file=sys.stderr)
                    continue
                extracted = extractor(text, rel)
                if not isinstance(extracted, dict):
                    raise TypeError(
                        f"lib_scan: extractor 必须返回 dict（{rel} 得到 "
                        f"{type(extracted).__name__}）——不静默吞门禁信号")
                computed += 1
                facts[rel] = extracted
                new_entries[rel] = {"size": st.st_size,
                                    "mtime_ns": st.st_mtime_ns,
                                    "facts": extracted}

    ordered = {rel: facts[rel] for rel in sorted(facts)}
    stats = {"files": len(ordered), "hits": hits, "computed": computed,
             "skipped": skipped, "persisted": False,
             "cache_loaded": cache_loaded,
             "cache_error": cache_error}

    if persist:
        merged = {k: v for k, v in index["namespaces"].items() if k != ns}
        merged[ns] = {"version": version, "entries": new_entries}
        payload = {"index_version": INDEX_VERSION, "namespaces": merged}
        try:
            _atomic_write_json(_index_path(base_abs), payload)
            stats["persisted"] = True
        except OSError as exc:
            # 缓存不可写 = 纯性能降级；结论已算完，绝不阻断调用方
            print(f"⚠️ lib_scan 警告：缓存不可写（{exc}）"
                  "——性能降级为全量，结论不受影响", file=sys.stderr)
            stats["cache_error"] = stats["cache_error"] or f"写入失败: {exc}"
    return ScanResult(facts=ordered, stats=stats)


def scan(ns, roots, suffixes, skip_parts=None, extractor=None, version=1,
         persist=True, base=None) -> dict:
    """scan_detailed 的薄包装：只返回 {relpath: facts}。"""
    return scan_detailed(ns, roots, suffixes, skip_parts, extractor,
                         version, persist, base).facts


# ── gc / validate ─────────────────────────────────────────────────────

def gc(base=None) -> dict:
    """清理索引中文件已不存在（或被剪枝目录吞掉）的孤儿条目。"""
    base_abs = Path(base).resolve() if base is not None \
        else Path.cwd().resolve()
    index, err = _load_index(base_abs)
    if err is not None:
        print(f"⚠️ lib_scan 警告：索引不可用，gc 跳过（{err}）",
              file=sys.stderr)
        return {"removed": 0, "kept": 0, "namespaces": 0, "written": False}
    removed = kept = 0
    for ns, entry in index["namespaces"].items():
        entries = entry.get("entries")
        if not isinstance(entries, dict):
            continue
        alive = {}
        for rel in entries:
            if (base_abs / rel).exists():
                alive[rel] = entries[rel]
                kept += 1
            else:
                removed += 1
        entry["entries"] = alive
    if removed:
        _atomic_write_json(_index_path(base_abs), index)
    return {"removed": removed, "kept": kept,
            "namespaces": len(index["namespaces"]), "written": bool(removed)}


def validate(base=None, roots=(".",), suffixes=(".py",),
             skip_parts=None) -> tuple:
    """遍历集与 rglob 口径等价性自检（只读，不落缓存）。

    返回 (ok, diffs, total)：diffs 为两侧对称差（空 = 等价）。
    """
    base_abs = Path(base).resolve() if base is not None \
        else Path.cwd().resolve()
    if isinstance(roots, (str, Path)):
        roots = [roots]
    if isinstance(suffixes, str):
        suffixes = (suffixes,)
    skip = set(DEFAULT_SKIP_PARTS if skip_parts is None else skip_parts)
    res = scan_detailed("__validate__", list(roots), tuple(suffixes), skip,
                        lambda text, rel: {"n": len(text)}, 1, persist=False,
                        base=base_abs)
    scanned = set(res.facts)
    expected = set()
    for root in roots:
        rp = Path(root)
        rp = rp if rp.is_absolute() else base_abs / rp
        for suf in suffixes:
            for p in rp.rglob(f"*{suf}"):
                if not p.is_file():
                    continue
                rel = _relkey(p, base_abs)
                if any(part in skip for part in rel.split("/")):
                    continue
                expected.add(rel)
    diffs = sorted(scanned ^ expected)
    return (not diffs), diffs, len(expected)


# ── CLI ───────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="lib_scan 共享扫描层自检（--validate：遍历集与 rglob "
                    "口径等价）")
    parser.add_argument("--validate", action="store_true",
                        help="等价性自检（只读，不落缓存）")
    parser.add_argument("--base", default=".", help="基准目录（默认 cwd）")
    parser.add_argument("--roots", default=".",
                        help="待遍历目录，逗号分隔（默认 .）")
    parser.add_argument("--suffixes", default=".py",
                        help="文件后缀，逗号分隔（默认 .py）")
    args = parser.parse_args(argv)
    if not args.validate:
        parser.print_usage()
        print("提示：本模块是库；自检请用 --validate", file=sys.stderr)
        return 2
    roots = [r.strip() for r in args.roots.split(",") if r.strip()]
    suffixes = tuple(s.strip() for s in args.suffixes.split(",") if s.strip())
    ok, diffs, total = validate(base=args.base, roots=roots,
                                suffixes=suffixes)
    if ok:
        print(f"✅ lib_scan --validate: 遍历集与 rglob 等价（{total} 个文件）")
        return 0
    print(f"❌ lib_scan --validate: {len(diffs)} 个路径口径不一致"
          f"（遍历 {total} 个 rglob 基准）:")
    for d in diffs[:50]:
        print(f"   {d}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
