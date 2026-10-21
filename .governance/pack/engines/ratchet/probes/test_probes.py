"""探针层 golden 自测试（DOC-031 §7 第 2 步；六探针逐一覆盖）。

运行（两种方式均已实跑通过）：
  python3 -m unittest discover engines/ratchet/probes -p "test_*.py" -t .
  python3 -m unittest engines.ratchet.probes.test_probes
环境跳过声明：全部测试类使用 tempfile 自建夹具，零 skip（本机 POSIX）。
含探针层 import 纪律检查（assert_probe_imports_clean）。

测试广度七面清单（增补 C3，新增探针测试 PR 按此自查；C1 分支覆盖
100% 门禁 = 本清单的机械等价物，verify_gate.sh 步 d 强制）：
  ①正常（合法输入全路径）②异常（契约违反逐类）③边界（boundary
  fixture 库，BoundaryMatrixIntegration）④并发（flock/TOCTOU/竞态窗口）
  ⑤特定数据（真实语料回归）⑥范围（扫描域/越界拒绝）⑦安全（ReDoS/
  注入/控制字符/动态导入）。
"""
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from engines.dead_code_ratchet import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    DeadCodeRatchet,
)
from engines.lib import boundary as bd  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
from engines.lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    gate_contract as gc,
)
from engines.lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    testsupport as ts,
)
from engines.ratchet.probes import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    _common as pcommon,
)
from engines.ratchet.probes import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    dead_code,
    dep_exports,
    golden_file,
    line_count,
    pattern_count,
    vocab_count,
)


def _mkcorpus():
    d = Path(tempfile.mkdtemp())
    (d / "a.ts").write_text("mock.module('x'); // mock.module('c')\n"
                            "// mock.module('comment')\nmock.module('y')\n")
    (d / "b.cs").write_text("int x = 1; // noted https://e.com\nFoo();\n")
    (d / "flow.json").write_text('{"templateId": "t1"}\n')
    (d / "catalog.cs").write_text(
        "class C {\n"
        "  string[] CodeforgeTemplateIds = new[] {\n"
        '    "alpha",\n    "beta",\n  ];\n'
        "}\n")
    return d


class TestPatternCount(unittest.TestCase):
    def setUp(self):
        self.root = _mkcorpus()
        self.cfg = lambda **kw: {"root": str(self.root), **kw}

    def test_count_semantics_total(self):
        r = pattern_count.check(["a.ts"], 3, self.cfg(
            pattern=r"mock\.module\(", comment_style="ts", semantics="count"))
        # a.ts：行 1 代码段 1 hit（// 后剔除），行 3 1 hit → total=2 < 3
        self.assertEqual(r["verdict"], "shrink-required")
        self.assertEqual(r["dims"][0]["current"], 2)

    def test_count_fail_on_new(self):
        r = pattern_count.check(["a.ts"], 1, self.cfg(
            pattern=r"mock\.module\(", comment_style="ts", semantics="count"))
        self.assertEqual(r["verdict"], "fail")

    def test_set_semantics_mock_discipline(self):
        base = {"a.ts": ["mock.module('x'); // mock.module('c')",
                        "mock.module('y')"]}
        r = pattern_count.check(["a.ts"], base, self.cfg(
            pattern=r"mock\.module\(", comment_style="ts", semantics="set"))
        self.assertEqual(r["verdict"], "pass")
        # 新增一行 → fail
        (self.root / "a.ts").write_text("mock.module('x')\nmock.module('z');\n")
        r2 = pattern_count.check(["a.ts"], base, self.cfg(
            pattern=r"mock\.module\(", comment_style="ts", semantics="set"))
        self.assertEqual(r2["verdict"], "fail")
        # 清掉存量 → shrink-required
        (self.root / "a.ts").write_text("mock.module('x'); // mock.module('c')\n")
        r3 = pattern_count.check(["a.ts"], base, self.cfg(
            pattern=r"mock\.module\(", comment_style="ts", semantics="set"))
        self.assertEqual(r3["verdict"], "shrink-required")

    def test_bad_semantics_rejected(self):
        with self.assertRaises(gc.ContractError):
            pattern_count.check(["a.ts"], 0, self.cfg(
                pattern="x", semantics="regex"))


class TestLineCount(unittest.TestCase):
    def setUp(self):
        self.root = _mkcorpus()

    def test_per_file_ratchet(self):
        base = {"b.cs": 3}
        r = line_count.check(["b.cs"], base, {"root": str(self.root)})
        self.assertEqual(r["verdict"], "shrink-required")  # 实际 2 行 < 3
        self.assertEqual(r["dims"][0]["current"], 2)

    def test_missing_target_fail_loud(self):
        with self.assertRaises(gc.ContractError):
            line_count.check(["gone.cs"], {"gone.cs": 1},
                             {"root": str(self.root)})


class TestGoldenFile(unittest.TestCase):
    def setUp(self):
        self.root = _mkcorpus()
        import hashlib
        self.h = hashlib.sha256((self.root / "b.cs").read_bytes()).hexdigest()

    def test_snapshot_pass_fail_shrink(self):
        base = {"b.cs": self.h, "gone.cs": "deadbeef"}
        r = golden_file.check(["b.cs", "new.cs", "gone.cs"], base,
                              {"root": str(self.root)})
        verdicts = {d["name"]: d["verdict"] for d in r["dims"]}
        self.assertEqual(verdicts["b.cs"], "pass")
        self.assertEqual(verdicts["new.cs"], "fail")   # 未纳入快照契约
        self.assertEqual(verdicts["gone.cs"], "shrink-required")
        self.assertEqual(r["verdict"], "fail")

    def test_mutation_fails(self):
        (self.root / "b.cs").write_text("tampered\n")
        r = golden_file.check(["b.cs"], {"b.cs": self.h},
                              {"root": str(self.root)})
        self.assertEqual(r["verdict"], "fail")


class TestDepExports(unittest.TestCase):
    def test_parse_and_ratchet(self):
        knip = json.dumps({"issues": [
            {"file": "src/a.ts:1", "exports": [{"name": "deadFn"}]},
            {"file": "src/b.ts", "exports": []}]})
        base = ["deadFn@src/a.ts"]
        r = dep_exports.check([], base, {"knip_json": knip})
        self.assertEqual(r["verdict"], "fail")  # ?@src/b.ts 新增
        r2 = dep_exports.check([], base + ["?@src/b.ts"],
                               {"knip_json": knip})
        self.assertEqual(r2["verdict"], "shrink-required" if False else "pass")
        self.assertEqual(r2["dims"][0]["current"],
                         ["?@src/b.ts", "deadFn@src/a.ts"])

    def test_parse_legacy_dict_structure(self):
        knip = json.dumps({"issues": {"src/c.ts": [
            {"file": "src/c.ts", "exports": [{"name": "x"}]}]}})
        self.assertEqual(dep_exports.parse_knip_json(knip), ["x@src/c.ts"])


class TestVocabCount(unittest.TestCase):
    def setUp(self):
        self.root = _mkcorpus()

    def test_pattern_and_array_ids(self):
        dims = {"kind": {"file": "b.cs", "pattern": r"Foo\("},
                "catalog": {"file": "catalog.cs", "mode": "array_ids",
                            "anchor": "CodeforgeTemplateIds"}}
        r = vocab_count.check([], {"kind": 1, "catalog": 2},
                              {"root": str(self.root), "dims": dims})
        vs = {d["name"]: d["verdict"] for d in r["dims"]}
        self.assertEqual(vs, {"kind": "pass", "catalog": "pass"})
        self.assertEqual(r["dims"][1]["current"], 2)  # alpha, beta

    def test_anchor_missing_fail_loud(self):
        dims = {"x": {"file": "b.cs", "mode": "array_ids",
                      "anchor": "Nope"}}
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {"x": 0},
                              {"root": str(self.root), "dims": dims})


class TestDeadCodeProbe(unittest.TestCase):
    def test_curated_probe_end_to_end(self):
        root = Path(tempfile.mkdtemp())
        (root / "pkg").mkdir()
        (root / "pkg" / "m.py").write_text(
            "def alive(): return 1\n"
            "def dead_one(): return 2\n\n"
            "alive()\n")
        cfgp = root / "cfg.json"
        cfgp.write_text(json.dumps({
            "root": ".", "prod_globs": ["pkg/*.py"], "baseline": "b.json"}))
        (root / "b.json").write_text(json.dumps({}))  # 引擎装载用；探针不用
        engine = DeadCodeRatchet(cfgp)
        dead = engine.dead_definitions()
        self.assertIn("m.py:dead_one", dead)
        r = dead_code.check([], dead, {
            "config_path": str(cfgp), "gate": "dead_code"})
        self.assertEqual(r["verdict"], "pass")
        # curated 缩减（人工收紧）→ shrink-required；不提供 --record
        r2 = dead_code.check([], ["m.py:dead_one", "m.py:ghost"], {
            "config_path": str(cfgp)})
        # ghost 已消失 → shrink-required（人工收紧提示，不阻断）
        self.assertEqual(r2["verdict"], "shrink-required")
        self.assertFalse(dead_code.WRITABLE)  # U-06：人工 curated


class TestExceptionTaxonomy(unittest.TestCase):
    """PB2-03/04：异常税则收口 + ReDoS 静态拒绝。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def _cfg(self, pattern):
        return {"root": str(self.root), "pattern": pattern}

    def test_binary_target_is_contract_error(self):
        (self.root / "a.bin").write_bytes(b"\xff\xfe\x00")
        with self.assertRaises(gc.ContractError):
            line_count.check(["a.bin"], {"a.bin": 1},
                             {"root": str(self.root)})
        with self.assertRaises(gc.ContractError):
            pattern_count.check(["a.bin"], 0, self._cfg("x"))

    def test_directory_target_is_contract_error(self):
        (self.root / "sub").mkdir()
        with self.assertRaises(gc.ContractError):
            line_count.check(["sub"], {"sub": 1}, {"root": str(self.root)})

    def test_baseline_missing_key_is_contract_error(self):
        (self.root / "a.cs").write_text("x\n")
        with self.assertRaises(gc.ContractError):
            line_count.check(["a.cs"], {"other": 1}, {"root": str(self.root)})
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {}, {"root": str(self.root),
                                       "dims": {"k": {"file": "a.cs",
                                                      "pattern": "x"}}})

    def test_bad_regex_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            pattern_count.check([], 0, self._cfg("(unclosed"))
        with self.assertRaises(gc.ContractError):
            pattern_count.check([], 0, self._cfg(123))

    def test_redos_pattern_rejected_statically(self):
        """PB2-04：嵌套量词/超长 pattern 静态拒绝（不再挂死）。"""
        with self.assertRaises(gc.ContractError):
            pattern_count.check([], 0, self._cfg("(a+)+b"))
        with self.assertRaises(gc.ContractError):
            pattern_count.check([], 0, self._cfg("a" * 1001))
        (self.root / "a.txt").write_text("ok\n")
        pattern_count.check(["a.txt"], 0, self._cfg("ok"))  # 正常不受影响

    def test_knip_malformed_json_is_contract_error(self):
        for bad in ("{not json", "[1,2]", '{"issues": 3}'):
            with self.assertRaises(gc.ContractError):
                dep_exports.parse_knip_json(bad)

    def test_golden_toctou_missing_is_shrink(self):
        """PB2-03：golden exists→read TOCTOU 改 try-read 判 FileNotFound。"""
        r = golden_file.check(["gone"], {"gone": "abc"},
                              {"root": str(self.root)})
        self.assertEqual(r["verdict"], "shrink-required")


class TestReportHardening(unittest.TestCase):
    """PB2-06：ts 禁 config 覆盖、commit 形态校验。"""

    def test_config_ts_ignored(self):
        root = Path(tempfile.mkdtemp())
        (root / "a.txt").write_text("x\n")
        r = pattern_count.check(["a.txt"], 5, {"root": str(root),
                                               "pattern": "nomatch",
                                               "ts": "1999-01-01T00:00:00Z"})
        self.assertNotEqual(r["ts"], "1999-01-01T00:00:00Z")
        self.assertTrue(r["ts"].endswith("Z"))

    def test_commit_shape_validated(self):
        root = Path(tempfile.mkdtemp())
        (root / "a.txt").write_text("x\n")
        ok = pattern_count.check(["a.txt"], 5, {"root": str(root),
                                                "pattern": "nomatch",
                                                "commit": "abc1234"})
        self.assertEqual(ok["commit"], "abc1234")
        with self.assertRaises(gc.ContractError):
            pattern_count.check(["a.txt"], 5, {"root": str(root),
                                               "pattern": "nomatch",
                                               "commit": "ZZZ"})


class TestKnipNullName(unittest.TestCase):
    """PB2-07：name null → '?'（不产 'None@…' 垃圾行）。"""

    def test_null_name_maps_to_question(self):
        fx = json.dumps({"issues": [{"file": "a.ts",
                                     "exports": [{"name": None}]}]})
        self.assertEqual(dep_exports.parse_knip_json(fx), ["?@a.ts"])


class TestDeadCodeTargetsRejected(unittest.TestCase):
    """PB2-08：dead_code 探针 targets 非空显式拒绝。"""

    def test_targets_rejected(self):
        root = Path(tempfile.mkdtemp())
        (root / "pkg").mkdir()
        (root / "pkg" / "m.py").write_text("def a(): pass\na()\n")
        cfgp = root / "cfg.json"
        cfgp.write_text(json.dumps({"root": ".",
                                    "prod_globs": ["pkg/*.py"],
                                    "baseline": "b.json"}))
        (root / "b.json").write_text("{}")
        with self.assertRaises(gc.ContractError):
            dead_code.check(["somewhere"], [], {"config_path": str(cfgp)})


class TestScanDomainAndRedos(unittest.TestCase):
    """WB6-01/02/03/04/05/06/07。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_redos_alternation_quantified_group_rejected(self):
        """WB6-01：(a|a)+$ 实测 74.6s 指数级——组后跟量词一律拒。"""
        for pat in ("(a|a)+$", "(a|a)*b", "(x+)?y"):
            with self.assertRaises(gc.ContractError, msg=pat):
                pattern_count.check([], 0, {"root": str(self.root),
                                            "pattern": pat})

    def test_match_timeout_raises_contract_error(self):
        """WB6-01 运行时兜底：SIGALRM 超时 → ContractError。"""
        import time

        from engines.ratchet.probes import _common
        with _common.match_timeout(1):
            with self.assertRaises(gc.ContractError):
                time.sleep(2)

    def test_target_outside_root_rejected(self):
        """WB6-02：绝对路径 / ../ 越界一律拒（/etc/passwd 攻击面封口）。"""
        (self.root / "a.txt").write_text("x\n")
        with self.assertRaises(gc.ContractError):
            golden_file.check(["/etc/passwd"], {}, {"root": str(self.root)})
        with self.assertRaises(gc.ContractError):
            line_count.check(["../outside.txt"], {"../outside.txt": 1},
                             {"root": str(self.root)})
        with self.assertRaises(gc.ContractError):
            golden_file.check(["../../etc/passwd"], {},
                              {"root": str(self.root)})
        golden_file.check(["a.txt"], {}, {"root": str(self.root)})  # 域内放行

    def test_baseline_ref_ignores_config_injection(self):
        """WB6-03：baseline_ref 现算——config 注入不影响。"""
        (self.root / "a.txt").write_text("x\n")
        r1 = pattern_count.check(["a.txt"], 5, {"root": str(self.root),
                                                "pattern": "nomatch",
                                                "gate_entry": {"evil": 1}})
        r2 = pattern_count.check(["a.txt"], 5, {"root": str(self.root),
                                                "pattern": "nomatch"})
        self.assertEqual(r1["baseline_ref"], r2["baseline_ref"])

    def test_missing_config_keys_named(self):
        """WB6-04：缺 config_path / spec 缺 pattern·anchor 指名报错。"""
        with self.assertRaises(gc.ContractError):
            dead_code.check([], [], {})
        (self.root / "v.cs").write_text("Stage A\n")
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {"k": 0}, {"root": str(self.root),
                                             "dims": {"k": {"file": "v.cs"}}})
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {"k": 0},
                              {"root": str(self.root),
                               "dims": {"k": {"file": "v.cs",
                                              "mode": "array_ids"}}})

    def test_pattern_missing_target_fail_loud_default(self):
        """WB6-05：默认 fail-loud；skip 显式保留旧行为。"""
        (self.root / "a.txt").write_text("x\n")
        with self.assertRaises(gc.ContractError):
            pattern_count.check(["gone.txt"], 0, {"root": str(self.root),
                                                  "pattern": "x"})
        r = pattern_count.check(["gone.txt", "a.txt"], 0,
                                {"root": str(self.root), "pattern": "nomatch",
                                 "missing_targets": "skip"})
        self.assertEqual(r["verdict"], "pass")

    def test_dep_exports_dict_baseline_rejected(self):
        """WB6-06：baseline dict 不再 sorted 成 key 集合静默 pass。"""
        with self.assertRaises(gc.ContractError):
            dep_exports.check([], {"a": 1}, {"knip_json": "{}"})

    def test_golden_zombie_baseline_entries_shrink(self):
        """WB6-07：baseline 未进 targets 的僵尸条目 → shrink-required。"""
        (self.root / "a.txt").write_text("x\n")
        r = golden_file.check(["a.txt"], {"a.txt": "h", "zombie": "h2"},
                              {"root": str(self.root)})
        vs = {d_["name"]: d_["verdict"] for d_ in r["dims"]}
        self.assertEqual(vs["zombie"], "shrink-required")


class TestProbeImportDiscipline(unittest.TestCase):
    """探针层白名单（testsupport.assert_probe_imports_clean）。"""

    def test_all_probes_clean(self):
        pdir = Path(__file__).resolve().parent
        for f in sorted(pdir.glob("*.py")):
            ts.assert_probe_imports_clean(f)

    def test_probe_forbidden_domain_import(self):
        bad = Path(tempfile.mkdtemp()) / "bad.py"
        bad.write_text("from engines import chain_audit\n")
        with self.assertRaises(AssertionError):
            ts.assert_probe_imports_clean(bad)


class BoundaryMatrixIntegration(unittest.TestCase):
    """B1 消费实证：六探针 × 标准边界 fixture（各 ≥3 项）+ C2 矩阵助手
    （≥4 探针）。全部走 boundary.assert_rejects_all / _type_matrix，
    替代手写单点边界用例；断言一律 gc.ContractError。"""

    def setUp(self):
        self.root = _mkcorpus()
        self.cfg = {"root": str(self.root)}

    def test_line_count_boundary_fixtures(self):
        # ①非有限基线 ②路径坏值组（空串/null byte/绝对/逃逸） ③深嵌套基线值
        bd.assert_rejects_all(
            lambda v: line_count.check(["a.ts"], {"a.ts": v}, self.cfg),
            [("NaN", bd.nan_value()), ("+inf", bd.inf_value()),
             ("-inf", bd.neg_inf_value())])
        bd.assert_rejects_all(
            lambda t: line_count.check([t], {}, self.cfg), bd.bad_targets())
        bd.assert_rejects_all(
            lambda v: line_count.check(["a.ts"], {"a.ts": v}, self.cfg),
            [("深嵌套", bd.deep_nested_json())])

    def test_pattern_count_boundary_fixtures(self):
        # ①非有限总量基线 ②路径坏值组 ③非法 pattern 载荷
        bd.assert_rejects_all(
            lambda v: pattern_count.check(["a.ts"], v, dict(
                self.cfg, semantics="count",
                pattern=r"mock\.module\(")),
            [("NaN", bd.nan_value()), ("+inf", bd.inf_value()),
             ("空串基线", ""), ("纯空白", bd.whitespace_only())])
        bd.assert_rejects_all(
            lambda t: pattern_count.check([t], None, dict(
                self.cfg, semantics="count", pattern="x")), bd.bad_targets())
        bd.assert_rejects_all(
            lambda pat: pattern_count.check(["a.ts"], None, dict(
                self.cfg, semantics="count", pattern=pat)),
            [("null byte", bd.null_byte_str()),
             ("深嵌套", bd.deep_nested_json()),
             ("二进制", bd.binary_bytes())])

    def test_vocab_count_boundary_fixtures(self):
        dims = {"k": {"file": "catalog.cs", "pattern": "alpha"}}
        bd.assert_rejects_all(
            lambda v: vocab_count.check([], {"k": v}, dict(self.cfg, dims=dims)),
            [("NaN", bd.nan_value()), ("+inf", bd.inf_value())])
        bd.assert_rejects_all(
            lambda f: vocab_count.check([], {"k": 1}, dict(
                self.cfg, dims={"k": {"file": f, "pattern": "alpha"}})),
            bd.bad_targets())
        bd.assert_rejects_all(
            lambda v: vocab_count.check([], v, dict(self.cfg, dims=dims)),
            [("深嵌套", bd.deep_nested_json()), ("None", None),
             ("纯空白键", bd.whitespace_only())])

    def test_golden_file_boundary_fixtures(self):
        bd.assert_rejects_all(
            lambda t: golden_file.check([t], {}, self.cfg), bd.bad_targets())

    def test_dep_exports_boundary_fixtures(self):
        bd.assert_rejects_all(
            lambda raw: dep_exports.check([], [], {"knip_json": raw}),
            [("二进制", bd.binary_bytes().decode("latin-1")),
             ("纯空白", bd.whitespace_only()),
             ("null byte", bd.null_byte_str())])

    def test_dead_code_boundary_fixtures(self):
        bd.assert_rejects_all(
            lambda cp: dead_code.check([], [], {"config_path": cp}),
            [("空串", ""), ("null byte", bd.null_byte_str()),
             ("绝对越界", bd.absolute_path())])

    def test_type_matrix_four_probes(self):
        # C2 矩阵消费实证：line_count / pattern_count / vocab_count /
        # dep_exports 的 baseline 位整行矩阵（invalid 每型必拒、valid 必过）
        d = str(self.root)
        bd.assert_rejects_type_matrix(
            line_count.check,
            lambda v: (lambda: line_count.check(["a.ts"], v,
                                                {"root": d})),
            valid={"a.ts": 5},
            invalid_types=("str 非空", "str 空串", "str 纯空白", "int",
                           "bool", "float", "list", "None"))
        bd.assert_rejects_type_matrix(
            pattern_count.check,
            lambda v: (lambda: pattern_count.check(["a.ts"], v, dict(
                self.cfg, semantics="count", pattern=r"mock\.module\("))),
            valid=1,
            invalid_types=("str 非空", "str 空串", "str 纯空白", "float",
                           "list"))
        bd.assert_rejects_type_matrix(
            vocab_count.check,
            lambda v: (lambda: vocab_count.check(
                [], v, dict(self.cfg,
                            dims={"k": {"file": "catalog.cs",
                                        "pattern": "alpha"}}))),
            valid={"k": 1},
            invalid_types=("str 非空", "str 空串", "str 纯空白", "int",
                           "bool", "float", "list", "None"))
        bd.assert_rejects_type_matrix(
            dep_exports.check,
            lambda v: (lambda: dep_exports.check([], v,
                                                 {"knip_json": "{}"})),
            valid=[],
            invalid_types=("str 非空", "str 空串", "str 纯空白", "int",
                           "bool", "float", "dict"))



if __name__ == "__main__":
    unittest.main()


class TestWB7Round4(unittest.TestCase):
    """WB7 修复单（第 4 轮）：链式可选量词静态拒 / vocab timeout 包裹 /
    pattern_count 僵尸基线+total 类型收口 / dep 缺键指名+targets 拒 /
    golden TOCTOU 清残 / 家族终结（探针层禁裸 ValueError）。"""

    def setUp(self):
        self.root = _mkcorpus()

    def test_chained_optional_quantifier_rejected(self):
        """WB7-01：a?a?a? 无组链静态拒（n=32 实测 33.4s 的绕过形态）。"""
        for pat in ("a?a?a?", "^" + "a?" * 10 + "$"):
            with self.assertRaises(gc.ContractError):
                pattern_count.check([], 0, {"root": str(self.root),
                                            "pattern": pat})

    def test_vocab_count_pattern_wraps_timeout(self):
        """WB7-01：count_pattern 走 match_timeout（与 pattern_count 同款）。"""
        self.assertIn("match_timeout",
                      inspect.getsource(
                          vocab_count.count_pattern))

    def test_vocab_raises_contract_error(self):
        """FV8-01 家族终结：vocab_count 契约违反归 ContractError。"""
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {}, {"root": str(self.root),
                                       "dims": {"k": {"file": "nofile.cs",
                                                      "pattern": "x"}}})
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {}, {"root": str(self.root),
                                       "dims": {"k": {"file": "a.ts"}}})

    def test_pattern_count_set_baseline_type_rejected(self):
        """WB7-04 同族：set 分支 baseline 非 dict 拒（str 会被 .get 打穿）。"""
        with self.assertRaises(gc.ContractError):
            pattern_count.check(["a.ts"], "not-a-map",
                                {"root": str(self.root), "pattern": "nomatch",
                                 "semantics": "set"})

    def test_pattern_count_total_baseline_type_rejected(self):
        """WB7-04：total 分支 str '5'/bool 被显式拒（原先 int() 静默转）。"""
        for bad in ("5", True, 1.5):
            with self.assertRaises(gc.ContractError):
                pattern_count.check(["a.txt"], bad,
                                    {"root": str(self.root),
                                     "pattern": "nomatch"})

    def test_pattern_count_zombie_set_and_count_dict(self):
        """WB7-05：set/count-dict 分支僵尸基线 → shrink-required。"""
        (self.root / "a.txt").write_text("mock.module('x')\n")
        r = pattern_count.check(["a.txt"], {"a.txt": ["mock.module('x')"],
                                            "zombie.ts": ["gone"]},
                                {"root": str(self.root), "pattern": "nomatch",
                                 "semantics": "set"})
        vs = {d_["name"]: d_["verdict"] for d_ in r["dims"]}
        self.assertEqual(vs["zombie.ts"], "shrink-required")
        r2 = pattern_count.check(["a.txt"], {"a.txt": 1, "zombie.ts": 3},
                                 {"root": str(self.root), "pattern": "nomatch"})
        vs2 = {d_["name"]: d_["verdict"] for d_ in r2["dims"]}
        self.assertEqual(vs2["zombie.ts"], "shrink-required")

    def test_dep_exports_named_missing_key_and_targets_reject(self):
        """WB7-03：缺 knip_json 指名 ContractError；targets 非空显式拒。"""
        with self.assertRaises(gc.ContractError) as ctx:
            dep_exports.check([], None, {})
        self.assertIn("knip_json", str(ctx.exception))
        with self.assertRaises(gc.ContractError):
            dep_exports.check(["/etc/passwd"], None,
                              {"knip_json": "{\"issues\":[]}"})

    def test_dep_raises_contract_error(self):
        """FV8-01 家族终结：dep_exports 契约违反归 ContractError。"""
        with self.assertRaises(gc.ContractError):
            dep_exports.check([], None, {"knip_json": "{not json"})

    def test_golden_dir_target_is_contract_error(self):
        """FV8-01 家族终结：golden 目录目标归 ContractError（原裸 ValueError）。"""
        with self.assertRaises(gc.ContractError):
            golden_file.check([str(self.root)], {},
                              {"root": str(self.root)})

    def test_dead_code_raises_contract_error(self):
        """FV8-01 家族终结：dead_code 契约违反归 ContractError。"""
        with self.assertRaises(gc.ContractError):
            dead_code.check([], "not-a-list", {"config_path": "x"})
        with self.assertRaises(gc.ContractError):
            dead_code.check(["t"], [], {})

    def test_match_timeout_nested_and_nonmain_thread(self):
        """WB7-02：嵌套不取消外层 alarm；非主线程降级 no-op 不炸。"""
        import threading
        results = {}

        def worker():
            try:
                with pcommon.match_timeout(1):
                    with pcommon.match_timeout(1):
                        pass
                results["ok"] = True
            except Exception as exc:  # 裸 ValueError=违归一
                results["ok"] = False
                results["err"] = exc

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertTrue(results.get("ok"), results)


class TestWB8Round6(unittest.TestCase):
    """WB8 修复单：文本侧 TOCTOU/null byte/dead_code 引擎边界/spec dict。"""

    def setUp(self):
        self.root = _mkcorpus()

    def test_read_text_checked_toctou_is_contract_error(self):
        """WB8-02：exists→read 窗口的 FileNotFoundError 归 ContractError。"""
        gone = self.root / "gone.txt"
        with self.assertRaises(gc.ContractError):
            line_count.count_lines(gone)

    def test_resolve_target_null_byte_rejected(self):
        """WB8-03：null byte → ContractError（pathlib 裸 ValueError 封口）。"""
        for name, probe in [("line_count", line_count),
                            ("golden_file", golden_file)]:
            with self.assertRaises(gc.ContractError):
                probe.check(["a\x00b"], {}, {"root": str(self.root)})

    def test_dead_code_engine_boundary_and_floor_type(self):
        """WB8-04：引擎异常边界归一 + corpus_floor 类型收口。"""
        cfg = Path(tempfile.mkdtemp()) / "cfg.json"
        cfg.write_text('{"no_baseline_key": true}')  # 缺 baseline 键
        with self.assertRaises(gc.ContractError):
            dead_code.check([], [], {"config_path": str(cfg)})
        with self.assertRaises(gc.ContractError):
            dead_code.check([], [], {"config_path": str(cfg),
                                     "corpus_floor": "not-int"})
        with self.assertRaises(gc.ContractError):
            dead_code.check([], [], {"config_path": str(cfg),
                                     "corpus_floor": True})

    def test_vocab_spec_non_dict_rejected(self):
        """WB8-05：spec 为 str 时子串误判后裸 AttributeError 封口。"""
        with self.assertRaises(gc.ContractError):
            vocab_count.check([], {"k": 0},
                              {"root": str(self.root),
                               "dims": {"k": "file"}})


class TestWB10StaticScanPrecision(unittest.TestCase):
    """WB10-01/02/03：_sre_static_scan 精度三修（第 4 步批）——
    固定宽度豁免 / 未知容器保守拒 / 嵌套包裹组透传。裁定见
    docs/plans/DOC-031-parity/DECISIONS.md 裁定9。"""

    def _scan(self, pattern):
        return pcommon._sre_static_scan(pattern)

    def test_wb10_01_fixed_width_repeat_exempt_from_consecutive_count(self):
        """WB10-01：mn==mx 且有限的重复 token 切分点唯一（可证线性），
        不计入「连续 ≥3」——HHMMSS/日期段等字面量级合法形态放行。"""
        for pat in (r"\d{2}\d{2}\d{2}",          # HHMMSS
                    r"[a-z]{2}[a-z]{2}[a-z]{2}",
                    r"(?:\d{4})-(?:\d{2})-(?:\d{2})"):
            self.assertIsNone(self._scan(pat), pat)
        # 可变宽度同 token 连续 ≥3 仍拒（豁免不放大攻击面）
        for pat in (r"a+a+a+", r"\d+\d+\d+", r"(a+)(a+)(a+)"):
            self.assertIn("连续重复", self._scan(pat) or "", pat)
        # 固定宽度与可变宽度混排：a{2} 不顶替 a+ 计数——a{2}(a+)(a+) 放行
        self.assertIsNone(self._scan(r"a{2}(a+)(a+)"))

    def test_wb10_01_compile_accepts_fixed_width(self):
        """WB10-01 接线面：compile_pattern 对固定宽度三连不再误拒。"""
        p = pcommon.compile_pattern(r"\d{2}\d{2}\d{2}", "wb10-01")
        self.assertTrue(p.match("123456"))

    def test_wb10_02_conditional_and_atomic_groups_recursed(self):
        """WB10-02：GROUPREF_EXISTS 两分支与 ATOMIC_GROUP 组体不再静默
        放行——(?(1)a+a+a+) / (?>a+a+a+) 必须可达计数层。"""
        for pat in (r"(a)(?(1)a+a+a+)", r"(?>a+a+a+)b"):
            self.assertIn("连续重复", self._scan(pat) or "", pat)
        # 合法条件组/原子组不误伤
        self.assertIsNone(self._scan(r"(a)(?(1)a+b)"))
        self.assertIsNone(self._scan(r"(?>a+)b"))

    def test_wb10_02_unknown_container_conservative_reject(self):
        """WB10-02：叶子白名单外的未知操作码一律保守拒（静默放行面封死）。
        直接以伪操作码驱动可测内核 _static_scan_items（公开 re 语法无法
        合成未知码）。"""
        from re import _constants as _c
        reason = pcommon._static_scan_items(
            [(_c.SUBPATTERN, (1, 0, None, [(9999, None)]))])  # 未知容器嵌套
        self.assertIsNotNone(reason)
        self.assertIn("保守拒", reason)

    def test_wb10_03_nested_wrapper_group_passthrough(self):
        """WB10-03：((a+)) 单包裹组与 (a+) 同构——(a+)((a+))(a+) 必须判红，
        非同 token 包裹不误伤。"""
        self.assertIn("连续重复", self._scan(r"(a+)((a+))(a+)") or "")
        self.assertIsNone(self._scan(r"(a+)((a+))(x+)"))
        # 双层包裹同构：(((a+)))(((a+)))(((a+)))
        self.assertIn("连续重复", self._scan(r"(((a+)))(((a+)))(((a+)))") or "")

    def test_wb10_boundary_fixture_no_bare_valueerror(self):
        """边界 fixture 抽测：坏输入进 compile_pattern 只许 ContractError
        （禁裸 ValueError/TypeError 逃逸）。"""
        for label, v in [("None", None), ("int", 7), ("bool", True),
                         ("list", ["a"]), ("null byte", "a\x00b"),
                         ("超长", "a" * (pcommon.MAX_PATTERN_LEN + 1))]:
            with self.assertRaises(gc.ContractError, msg=label):
                pcommon.compile_pattern(v, "wb10-boundary")


if __name__ == "__main__":
    unittest.main()
