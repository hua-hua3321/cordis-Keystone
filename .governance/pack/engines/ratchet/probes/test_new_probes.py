"""structural_set / failure_count 探针验收测试（BACKLOG 裁定6 候补转正）。

覆盖纪律（C3 七面）：正常/异常/边界（boundary 矩阵）/并发无关面/特定
数据（真实语料对拍）/范围（扫描域拒绝）/安全（控制字符、结构异常
fail-loud）。断言一律 assertRaises(gc.ContractError)。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_ROOT = _REPO
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from engines.lib import boundary as bd  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
from engines.lib import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    gate_contract as gc,
)
from engines.ratchet.probes import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    failure_count as tfc,
)
from engines.ratchet.probes import (  # noqa: E402 —— path bootstrap 后本地导入（sys.path 就绪）
    structural_set as ss,
)


def _mkrepo():
    d = Path(tempfile.mkdtemp())
    wf = d / "workflows"
    wf.mkdir()
    (wf / "a.json").write_text('{"templateId": "tmpl-a"}\n')
    (wf / "b.json").write_text('{"templateId": "tmpl-b"}\n')
    (d / "catalog.cs").write_text(
        'class C {\n  string[] CodeforgeTemplateIds = new[] {\n'
        '    "tmpl-a",\n  ];\n}\n')
    return d


def _cfg(root, allowlist=()):
    return ss.template_routing_config(root, "catalog.cs", "workflows",
                                      list(allowlist))


class TestStructuralSet(unittest.TestCase):
    def test_golden_template_routing_equivalence(self):
        """golden 自测：unknown/dangling 集合与旧 flow-ratchet 语义逐位
        等价（tmpl-b 未接线=unknown；catalog 无悬空）。"""
        d = _mkrepo()
        r = ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, _cfg(d))
        self.assertEqual(r["verdict"], "pass")
        dims = {dm["name"]: dm for dm in r["dims"]}
        self.assertEqual(dims["unknown_unrouted"]["current"], ["tmpl-b"])
        self.assertEqual(dims["dangling_catalog"]["current"], [])

    def test_new_unknown_fails(self):
        d = _mkrepo()
        (d / "workflows" / "c.json").write_text('{"templateId": "tmpl-c"}\n')
        r = ss.check([], {"unknown_unrouted": [], "dangling_catalog": []},
                     _cfg(d))
        dm = {dm["name"]: dm for dm in r["dims"]}
        self.assertEqual(dm["unknown_unrouted"]["verdict"], "fail")

    def test_allowlist_embedded(self):
        d = _mkrepo()
        # tmpl-c（不在 catalog）经 allowlist 内嵌豁免——unknown 只剩 tmpl-b
        r = ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []},
                     _cfg(d, allowlist=["tmpl-c"]))
        dims = {dm["name"]: dm for dm in r["dims"]}
        self.assertEqual(dims["unknown_unrouted"]["verdict"], "pass")
        self.assertEqual(dims["unknown_unrouted"]["current"], ["tmpl-b"])

    def test_disappear_is_shrink_required(self):
        d = _mkrepo()
        r = ss.check([], {"unknown_unrouted": ["tmpl-b", "tmpl-x"],
                          "dangling_catalog": ["tmpl-x"]}, _cfg(d))
        dims = {dm["name"]: dm for dm in r["dims"]}
        self.assertEqual(dims["unknown_unrouted"]["verdict"],
                         "shrink-required")

    def test_broken_json_fail_loud(self):
        """结构异常 fail-loud：坏 JSON 禁 --record 吸收（ContractError）。"""
        d = _mkrepo()
        (d / "workflows" / "broken.json").write_text("{bad json")
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": [], "dangling_catalog": []},
                     _cfg(d))

    def test_missing_template_id_fail_loud(self):
        """审核单16-04：顶层缺 templateId = 结构异常（对齐旧 json.loads
        顶层语义——嵌套/缺键不再绿向分歧）。"""
        d = _mkrepo()
        (d / "workflows" / "z.json").write_text('{"other": "x"}\n')
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, _cfg(d))

    def test_zombie_baseline_rejected(self):
        d = _mkrepo()
        with self.assertRaises(gc.ContractError):
            ss.check([], {"幽灵集合": []}, _cfg(d))

    def test_targets_rejected(self):
        d = _mkrepo()
        with self.assertRaises(gc.ContractError):
            ss.check(["x"], {}, _cfg(d))

    def test_type_matrix_baseline_position(self):
        """boundary 矩阵助手：baseline 位整行矩阵（invalid 每型必拒）。"""
        d = _mkrepo()
        cfg = _cfg(d)
        bd.assert_rejects_type_matrix(
            ss.check,
            lambda v: (lambda: ss.check([], v, cfg)),
            valid={"unknown_unrouted": ["tmpl-b"], "dangling_catalog": []},
            invalid_types=("str 非空", "str 空串", "str 纯空白", "int",
                           "bool", "float", "list", "None"))

    def test_source_spec_type_matrix(self):
        d = _mkrepo()
        bd.assert_rejects_all(
            lambda v: ss.check([], {}, dict(
                ss.template_routing_config(d, "catalog.cs", "workflows"),
                sources=v)),
            [("NaN", bd.nan_value()), ("空串", bd.empty_string()),
             ("纯空白", bd.whitespace_only()), ("None", None),
             ("深嵌套", bd.deep_nested_json())])




_SHA = "abc1234567890"


def _anchored(text: str, source: str = "unittest") -> str:
    """报告加 commit 锚（审核单16-01 测试面）：文本源加锚行；
    pytest_json 源注入 JSON 键。"""
    if source == "pytest_json":
        data = json.loads(text)
        data["commit"] = _SHA
        return json.dumps(data)
    return text.rstrip("\n") + "\n# commit: " + _SHA + "\n"


def _tfc(targets, baseline, cfg):
    """统一注入 commit 锚的探针调用（缺省 config.commit 同步）。"""
    cfg = dict(cfg)
    cfg.setdefault("commit", _SHA)
    if "report_text" in cfg:
        cfg["report_text"] = _anchored(cfg["report_text"],
                                       cfg.get("report_source", "unittest"))
    return tfc.check(targets, baseline, cfg)


class TestTestFailureCount(unittest.TestCase):
    UNittest = ("Ran 5 tests in 0.1s\n\nFAILED (failures=1, errors=1)\n"
                "FAIL: test_a (pkg.test_mod)\n"
                "ERROR: test_b (pkg.test_mod)\n")

    def test_golden_unittest_parsing(self):
        r = _tfc([], 2, {"report_source": "unittest",
                              "report_text": self.UNittest})
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["dims"][0]["current"], 2)

    def test_regression_fails(self):
        r = _tfc([], 1, {"report_source": "unittest",
                              "report_text": self.UNittest})
        self.assertEqual(r["verdict"], "fail")

    def test_shrink_requires_explicit_debt_clearance(self):
        """审核单16-01②：shrink 须 allow_shrink 留痕，禁静默 exit 0。"""
        with self.assertRaises(gc.ContractError):
            _tfc([], 5, {"report_source": "unittest",
                         "report_text": self.UNittest})
        r = _tfc([], 5, {"report_source": "unittest",
                         "report_text": self.UNittest,
                         "allow_shrink": {"reason": "批量修复回归",
                                          "approver": "lead"}})
        self.assertEqual(r["verdict"], "shrink-required")
        # 留痕不全（缺 approver）同样红
        with self.assertRaises(gc.ContractError):
            _tfc([], 5, {"report_source": "unittest",
                         "report_text": self.UNittest,
                         "allow_shrink": {"reason": "只写理由"}})

    def test_ok_summary_zero(self):
        r = _tfc([], 0, {"report_source": "unittest",
                              "report_text": "Ran 3 tests in 0.0s\n\nOK\n"})
        self.assertEqual(r["verdict"], "pass")

    def test_unparsable_fail_loud(self):
        with self.assertRaises(gc.ContractError):
            _tfc([], 0, {"report_source": "unittest",
                              "report_text": "输出被截断，无汇总行"})

    def test_pytest_json(self):
        report = json.dumps({"tests": [
            {"nodeid": "a.py::t1", "outcome": "passed"},
            {"nodeid": "a.py::t2", "outcome": "failed"}]})
        r = _tfc([], 1, {"report_source": "pytest_json",
                              "report_text": report})
        self.assertEqual(r["verdict"], "pass")

    def test_dotnet_output_parity_semantics(self):
        """对拍：check-test-ratchet.sh 解析+判定语义等价重放（同输入）。"""
        # 真实 dotnet 中文汇总为单行（含 通过!/失败! 与 失败: N）
        out = ("通过!  40 失败!  失败: 2\n"
               "   失败 GenomeFactory.Host.Tests.T1 [1ms]\n"
               "   失败 GenomeFactory.Host.Tests.T2 [2ms]\n")
        r = _tfc([], 2, {"report_source": "dotnet_output",
                              "report_text": out})
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["dims"][0]["current"], 2)
        r2 = _tfc([], 1, {"report_source": "dotnet_output",
                               "report_text": out})
        self.assertEqual(r2["verdict"], "fail")  # 旧口径：> 基线 exit 1
        # 旧口径：无汇总行 = 无法解析 = exit 1
        with self.assertRaises(gc.ContractError):
            _tfc([], 0, {"report_source": "dotnet_output",
                              "report_text": "build 失败输出"})

    def test_type_matrix_baseline_position(self):
        bd.assert_rejects_type_matrix(
            tfc.check,
            lambda v: (lambda: _tfc([], v, {
                "report_source": "unittest",
                "report_text": "Ran 1 tests\n\nOK\n"})),
            valid=0,
            invalid_types=("str 非空", "str 空串", "str 纯空白", "float",
                           "dict", "list", "None"))

    def test_config_bad_source_and_missing_report(self):
        with self.assertRaises(gc.ContractError):
            _tfc([], 0, {"report_source": "魔法源",
                              "report_text": "x"})
        with self.assertRaises(gc.ContractError):
            _tfc([], 0, {"report_source": "unittest"})


if __name__ == "__main__":
    unittest.main()


class TestStructuralSetCoverageGaps(unittest.TestCase):
    """C1 缺口收口：structural_set 全分支（导入回退行豁免）。"""

    def test_line_tokens_extractor(self):
        d = _mkrepo()
        (d / "tokens.txt").write_text(
            "alpha beta  # comment_kept\n// gamma 整行注释\ndelta\n")
        cfg = {"root": str(d),
               "sources": {"tok": {"kind": "line_tokens",
                                   "file": "tokens.txt"}},
               "sets": {"s": {"base": ["tok"]}}}
        r = ss.check([], {"s": ["#", "alpha", "beta", "comment_kept",
                                "delta", "//", "gamma", "整行注释"]}, cfg)
        self.assertEqual(r["verdict"], "pass")

    def test_line_tokens_cs_strip(self):
        d = _mkrepo()
        (d / "t.cs").write_text("alpha // 注释 beta\nurl https://e.com 保留\n")
        cfg = {"root": str(d),
               "sources": {"tok": {"kind": "line_tokens", "file": "t.cs",
                                   "comment_style": "cs"}},
               "sets": {"s": {"base": ["tok"]}}}
        r = ss.check([], {"s": ["alpha", "url", "https://e.com", "保留"]}, cfg)
        self.assertEqual(r["verdict"], "pass")

    def test_extractor_error_branches(self):
        d = _mkrepo()
        base_sets = {"s": []}

        def cfg_with(src):
            return {"root": str(d), "sources": {"x": src},
                    "sets": {"s": {"base": ["x"]}}}

        cases = [
            ("未知 kind", {"kind": "魔法"}, "未知 kind"),
            ("literal values 非 str 列表",
             {"kind": "literal", "values": [1, 2]}, "literal 源"),
            ("literal values 非列表",
             {"kind": "literal", "values": "x"}, "literal 源"),
            ("缺 file", {"kind": "regex_groups",
                         "pattern": "x", "key_format": "{x}"}, "缺必填键"),
            ("缺 pattern", {"kind": "regex_groups", "file": "catalog.cs",
                            "key_format": "{x}"}, "缺 'pattern'"),
            ("缺 key_format", {"kind": "regex_groups", "file": "catalog.cs",
                               "pattern": "x"}, "缺 'key_format'"),
            ("锚点未找到", {"kind": "regex_groups", "file": "catalog.cs",
                          "anchor": "不存在锚点", "pattern": "x",
                          "key_format": "{x}"}, "锚点未找到"),
            ("key_format 引用不存在组",
             {"kind": "regex_groups", "file": "catalog.cs",
              "pattern": "(?P<cid>[a-z-]+)",
              "key_format": "{ghost}"}, "不存在的命名组"),
        ]
        for label, src, expect in cases:
            with self.subTest(label):
                with self.assertRaises(gc.ContractError, msg=label) as cm:
                    ss.check([], base_sets, cfg_with(src))
                self.assertIn(expect, str(cm.exception))

    def test_spec_non_dict(self):
        d = _mkrepo()
        with self.assertRaises(gc.ContractError):
            ss.check([], {}, {"root": str(d), "sources": {"x": "坏 spec"},
                              "sets": {"s": {"base": ["x"]}}})

    def test_set_expr_errors(self):
        d = _mkrepo()
        ok_src = {"kind": "regex_groups", "file": "catalog.cs",
                  "pattern": "(?P<cid>[a-z]+)", "key_format": "{cid}"}
        cases = [
            ("表达式非 dict", {"sources": {"x": ok_src},
                              "sets": {"s": "坏"}}),
            ("缺 base", {"sources": {"x": ok_src},
                         "sets": {"s": {"minus": ["x"]}}}),
            ("base 非列表", {"sources": {"x": ok_src},
                             "sets": {"s": {"base": "x"}}}),
            ("引用未声明", {"sources": {"x": ok_src},
                          "sets": {"s": {"base": ["幽灵"]}}}),
            ("引用非法项", {"sources": {"x": ok_src},
                          "sets": {"s": {"base": [42]}}}),
        ]
        for label, cfg in cases:
            with self.subTest(label):
                with self.assertRaises(gc.ContractError, msg=label):
                    ss.check([], {"s": []}, dict(cfg, root=str(d)))

    def test_config_missing_sources_or_sets(self):
        d = _mkrepo()
        with self.assertRaises(gc.ContractError):
            ss.check([], {}, {"root": str(d), "sets": {"s": {"base": ["x"]}}})
        with self.assertRaises(gc.ContractError):
            ss.check([], {}, {"root": str(d), "sources": {}})

    def test_baseline_set_entry_non_str(self):
        d = _mkrepo()
        cfg = _cfg(d)
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": [42],
                          "dangling_catalog": []}, cfg)

    def test_baseline_missing_set_key(self):
        d = _mkrepo()
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": []}, _cfg(d))

    def test_validate_json_ok_and_bad(self):
        d = _mkrepo()
        # 合法 json：validate_json 开启照常提取
        r = ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []},
                     dict(_cfg(d), ))
        self.assertEqual(r["verdict"], "pass")
        # 坏 json：fail-loud（12-02 收口的 validate_json 支）
        (d / "workflows" / "corrupt.json").write_text("{nope")
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, _cfg(d))

    def test_template_routing_config_shape(self):
        d = _mkrepo()
        cfg = ss.template_routing_config(d, "catalog.cs", "workflows",
                                         ["allow-1"])
        self.assertEqual(cfg["sources"]["allowlist_unrouted"]["values"],
                         ["allow-1"])
        self.assertIn("unknown_unrouted", cfg["sets"])


class TestTestFailureCountCoverageGaps(unittest.TestCase):
    def test_report_text_non_str(self):
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_text": 42})

    def test_report_oversize_preflight(self):
        """审核单17-04：读前 stat 预检（超限不先吃满内存）。"""
        d = Path(tempfile.mkdtemp())
        (d / "big.txt").write_text("x" * (tfc.REPORT_MAX_BYTES + 1))
        with self.assertRaises(gc.ContractError) as cm:
            tfc.check([], 0, {"report_source": "unittest",
                              "report_file": "big.txt", "root": str(d),
                              "commit": _SHA})
        self.assertIn("17-04", str(cm.exception))

    def test_report_file_without_commit_anchor_red(self):
        d = Path(tempfile.mkdtemp())
        (d / "out.txt").write_text("Ran 1 tests\n\nOK\n")
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_file": "out.txt", "root": str(d),
                              "commit": _SHA})

    def test_commit_anchor_mismatch_red(self):
        with self.assertRaises(gc.ContractError):
            _tfc([], 0, {"report_source": "unittest",
                         "report_text": "Ran 1 tests\n\nOK\n",
                         "commit": "deadbeef9999999"})

    def test_report_file_missing(self):
        d = Path(tempfile.mkdtemp())
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_file": "不存在.txt", "root": str(d)})

    def test_report_file_ok(self):
        d = Path(tempfile.mkdtemp())
        (d / "out.txt").write_text("Ran 1 tests\n\nOK\n# commit: "
                                   + _SHA + "\n")
        r = tfc.check([], 0, {"report_source": "unittest",
                              "report_file": "out.txt", "root": str(d),
                              "commit": _SHA})
        self.assertEqual(r["verdict"], "pass")

    def test_ok_with_fail_lines_takes_names(self):
        """OK 汇总但列 FAIL 行 → 以失败行为准（解析器口径锚定）。"""
        r = _tfc([], 1, {"report_source": "unittest",
                         "report_text": "Ran 2 tests\n\nOK\n"
                                        "FAIL: test_x (m)\n"})
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(r["dims"][0]["current"], 1)

    def test_unittest_summary_failures_only(self):
        r = _tfc([], 1, {"report_source": "unittest",
                         "report_text": "FAILED (failures=1)\n"})
        self.assertEqual(r["verdict"], "pass")

    def test_pytest_json_corrupt_and_bad_shape(self):
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "pytest_json",
                              "report_text": "{坏"})
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "pytest_json",
                              "report_text": '{"tests": "坏"}'})

    def test_dotnet_summary_without_count(self):
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "dotnet_output",
                              "report_text": "失败! 无计数\n"})

    def test_dir_form_without_validate_and_ts_strip(self):
        d = _mkrepo()
        cfg = ss.template_routing_config(d, "catalog.cs", "workflows")
        # 反向半声明同步移除（审核单18-03：两者必须同开同关）
        cfg["sources"]["workflow_ids"].pop("validate_json")
        cfg["sources"]["workflow_ids"].pop("require_top_keys")
        # 正则面形态：pattern 必须显式声明（顶层路径才禁 pattern，19-03）
        cfg["sources"]["workflow_ids"]["pattern"] = (
            r'"templateId"\s*:\s*"(?P<tid>[^"]+)"')
        cfg["sources"]["workflow_ids"]["key_format"] = "{tid}"
        r = ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)
        self.assertEqual(r["verdict"], "pass")  # 关闭校验仍提取正常
        (d / "t.ts").write_text("alpha // beta\n")
        cfg2 = {"root": str(d),
                "sources": {"tok": {"kind": "line_tokens", "file": "t.ts",
                                    "comment_style": "ts"}},
                "sets": {"s": {"base": ["tok"]}}}
        r2 = ss.check([], {"s": ["alpha"]}, cfg2)  # ts 剥注释面
        self.assertEqual(r2["verdict"], "pass")

    def test_parser_unknown_source_direct(self):
        with self.assertRaises(gc.ContractError):
            tfc.parse_failure_count("魔法源", "x")

    def test_single_file_form_consumes_validate_and_topkeys(self):
        """审核单17-01（白板攻击形态回归）：单文件分支必须消费
        validate_json/require_top_keys——嵌套 id 与坏 JSON 全红。"""
        d = _mkrepo()
        base = {"kind": "regex_groups", "file": "w.json"}
        sets = {"s": {"base": ["x"]}}
        root = {"root": str(d), "sources": {"x": base}, "sets": sets}
        # ①validate_json=true 缺 require_top_keys = 半声明配置 → 红
        (d / "w.json").write_text('{"nested": {"templateId": "deep"}}\n')
        half = dict(root, sources={"x": dict(
            base, validate_json=True,
            pattern=r'"templateId"\s*:\s*"(?P<tid>[^"]+)"',
            key_format="{tid}")})
        with self.assertRaises(gc.ContractError):
            ss.check([], {}, half)
        # ②单文件嵌套 id + require_top_keys → 红（白板攻击形态）
        full = dict(root, sources={"x": dict(
            base, validate_json=True, require_top_keys=["templateId"],
            key_format="{templateId}")})
        with self.assertRaises(gc.ContractError):
            ss.check([], {"s": []}, full)
        # ③单文件坏 JSON → 红
        (d / "w.json").write_text("{nope")
        with self.assertRaises(gc.ContractError):
            ss.check([], {"s": []}, full)
        # ④合法顶层 → 提取 pass
        (d / "w.json").write_text('{"templateId": "tmpl-top"}\n')
        r = ss.check([], {"s": ["tmpl-top"]}, full)
        self.assertEqual(r["verdict"], "pass")

    def test_baseline_bool_rejected(self):
        with self.assertRaises(gc.ContractError):
            tfc.check([], True, {"report_source": "unittest",
                                 "report_text": "OK\n"})


class TestRoundOneProbeGaps(unittest.TestCase):
    """缺口探针第 1 轮审核修复单缺口收口（C1 门禁实测拦截后补齐）。"""

    def test_report_oversize_both_paths(self):
        big = "x" * (tfc.REPORT_MAX_BYTES + 1)
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_text": big, "commit": _SHA})
        d = Path(tempfile.mkdtemp())
        (d / "big.txt").write_text(big)
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_file": "big.txt", "root": str(d),
                              "commit": _SHA})

    def test_pytest_non_dict_entry_skipped(self):
        report = json.dumps({"tests": ["非 dict 条目",
                                       {"nodeid": "a::t",
                                        "outcome": "failed"}]})
        r = _tfc([], 1, {"report_source": "pytest_json",
                         "report_text": report})
        self.assertEqual(r["verdict"], "pass")

    def test_missing_commit_and_targets_and_oversize_msg(self):
        with self.assertRaises(gc.ContractError):
            tfc.check([], 0, {"report_source": "unittest",
                              "report_text": _anchored("OK\n")})  # 缺 commit
        with self.assertRaises(gc.ContractError):
            tfc.check(["x"], 0, {"report_source": "unittest",
                                 "report_text": _anchored("OK\n"),
                                 "commit": _SHA})

    def test_walk_onerror_and_exclusions_and_caps(self):
        """审核单16-03：权限错归契约异常；排除名单；条目/文本上限。"""
        d = Path(tempfile.mkdtemp())
        noread = d / "workflows" / "locked"
        noread.mkdir(parents=True)
        (noread / "a.json").write_text("{}")
        noread.chmod(0o000)
        try:
            with self.assertRaises(gc.ContractError):
                ss.check([], {"s": []},
                         {"root": str(d),
                          "sources": {"x": {"kind": "regex_groups",
                                            "file": "workflows",
                                            "pattern": "a",
                                            "key_format": "{a}",
                                            "validate_json": True,
                                            "require_top_keys": ["a"]}},
                          "sets": {"s": {"base": ["x"]}}})
        finally:
            noread.chmod(0o755)

    def test_dir_text_and_topkey_branches(self):
        d = Path(tempfile.mkdtemp())
        wf = d / "workflows"; wf.mkdir()
        (wf / "ok.json").write_text('{"templateId": "t1"}\n')
        # require_top_keys 非列表
        bad = _cfg(d)
        bad["sources"]["workflow_ids"]["require_top_keys"] = "templateId"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["t1"],
                          "dangling_catalog": []}, bad)
        # 顶层非对象
        (wf / "arr.json").write_text("[1,2]\n")
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["t1"],
                          "dangling_catalog": []}, _cfg(d))
        (wf / "arr.json").unlink()
        # key_format 缺失（顶层分支）
        nofmt = _cfg(d)
        nofmt["sources"]["workflow_ids"].pop("key_format")
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["t1"],
                          "dangling_catalog": []}, nofmt)
        # key_format 引用未提供键（顶层分支）
        ghostfmt = _cfg(d)
        ghostfmt["sources"]["workflow_ids"]["key_format"] = "{ghost}"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["t1"],
                          "dangling_catalog": []}, ghostfmt)
        # 文本总量上限
        (wf / "fat.json").write_text('{"templateId": "t2", "pad": "'
                                     + "x" * (ss.MAX_DIR_TEXT_BYTES) + '"}')
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["t1"],
                          "dangling_catalog": []}, _cfg(d))

    def test_shadow_names_rejected(self):
        """审核单16-05：集合名与源名相撞声明期封口。"""
        d = _mkrepo()
        cfg = _cfg(d)
        cfg["sets"]["workflow_ids"] = {"base": ["catalog_ids"]}
        with self.assertRaises(gc.ContractError):
            ss.check([], {}, cfg)

    def test_require_top_keys_nonlist(self):
        d = _mkrepo()
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["require_top_keys"] = "templateId"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)


class TestRoundThreeGaps(unittest.TestCase):
    """WB18 收口轮回归测试。"""

    def test_reverse_half_declaration_red(self):
        """审核单18-03：require_top_keys 开而 validate_json 未开 = 红。

        I-089①：定向断言 `未开 validate_json`——夹具经 `_cfg()` 构建的
        workflow_ids 按规定**不声明 pattern**（审核单19-03：顶层键路径
        声明 pattern 即配置矛盾），撤去 :119-123 守卫后旁路错误「正则面
        缺 'pattern'」（`structural_set.py:222-225`，因 `top_keys = top_keys
        if vj else None` 使顶层语义分支被跳过）会顶包，无差别
        `assertRaises` 照绿。定向断言使该锁重新承重。
        """
        d = _mkrepo()
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"].pop("validate_json")
        with self.assertRaisesRegex(gc.ContractError, "未开 validate_json"):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)

    def test_topkeys_path_anchor_end_rejected(self):
        """审核单18-04：顶层路径下 anchor/end 声明显式红（禁静默吞）。"""
        d = _mkrepo()
        for key in ("anchor", "end"):
            cfg = _cfg(d)
            cfg["sources"]["workflow_ids"][key] = "x"
            with self.assertRaises(gc.ContractError, msg=key):
                ss.check([], {"unknown_unrouted": ["tmpl-b"],
                              "dangling_catalog": []}, cfg)

    def test_single_file_oversize_preflight(self):
        """审核单18-02：单文件读前 stat 预检超限红。"""
        d = _mkrepo()
        (d / "fat.json").write_text(
            '{"templateId": "t"}' + " " * (ss.MAX_DIR_TEXT_BYTES + 1))
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["file"] = "fat.json"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)


class TestWB19Hardening(unittest.TestCase):
    """残留硬化批（WB19/FV18-01/FV12-01）回归测试。"""

    def test_fv18_01_empty_anchor_end_rejected(self):
        """FV18-01：anchor/end 空串声明同拦（is not None 判定）。"""
        d = _mkrepo()
        for key in ("anchor", "end"):
            cfg = _cfg(d)
            cfg["sources"]["workflow_ids"][key] = ""  # 顶层路径空串声明
            with self.assertRaises(gc.ContractError, msg=key):
                ss.check([], {"unknown_unrouted": ["tmpl-b"],
                              "dangling_catalog": []}, cfg)

    def test_wb19_03_pattern_on_top_path_rejected(self):
        """审核单19-03：顶层路径声明 pattern = 配置矛盾显式红。"""
        d = _mkrepo()
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["pattern"] = "x"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)

    def test_wb19_01_single_file_double_check(self):
        """审核单19-01：单文件 stat 预检 + read 后二次复核双道。
        stat/read 间替换放大由 read 后复核拦截（TOCTOU 窗口闭合）。"""
        d = _mkrepo()
        (d / "fat.json").write_text(
            '{"templateId": "t"}' + " " * (ss.MAX_DIR_TEXT_BYTES + 1))
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["file"] = "fat.json"
        with self.assertRaises(gc.ContractError) as cm:
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)
        self.assertIn("18-02", str(cm.exception))  # stat 预检先红

    def test_wb19_01_line_tokens_preflight(self):
        """审核单19-01：line_tokens 分支补 stat 预检。"""
        d = _mkrepo()
        (d / "big.txt").write_text("x" * (ss.MAX_DIR_TEXT_BYTES + 1))
        cfg = {"root": str(d),
               "sources": {"tok": {"kind": "line_tokens",
                                   "file": "big.txt"}},
               "sets": {"s": {"base": ["tok"]}}}
        with self.assertRaises(gc.ContractError):
            ss.check([], {"s": []}, cfg)

    def test_wb19_01_read_after_double_check(self):
        """审核单19-01 双道第二腿：stat 过但 read 放大 → 读后复核红
        （mock stat 模拟 TOCTOU 替换放大）。"""
        d = _mkrepo()
        (d / "w.json").write_text('{"templateId": "t"}\n')
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["file"] = "w.json"
        cfg["sources"]["workflow_ids"]["validate_json"] = False
        cfg["sources"]["workflow_ids"].pop("require_top_keys")
        cfg["sources"]["workflow_ids"]["pattern"] = "tmpl"
        cfg["sources"]["workflow_ids"]["key_format"] = "{tid}"
        # 盘上真实内容放大（stat 被 mock 成 10 字节 → 预检放行 →
        # read 后复核必须红：TOCTOU 替换放大的等价模拟）
        (d / "w.json").write_text(
            '{"templateId": "t"}' + " " * (ss.MAX_DIR_TEXT_BYTES + 1))
        from unittest import mock

        def small_stat(self, *a, **k):
            fake = type("S", (), {"st_size": 10, "st_mode": 0o100644})()
            return fake
        with mock.patch.object(Path, "stat", small_stat):
            with self.assertRaises(gc.ContractError) as cm:
                ss.check([], {"unknown_unrouted": [],
                              "dangling_catalog": []}, cfg)
        self.assertIn("19-01", str(cm.exception))

    def test_line_tokens_stat_oserror(self):
        d = _mkrepo()
        cfg = {"root": str(d),
               "sources": {"tok": {"kind": "line_tokens",
                                   "file": "幽灵.txt"}},
               "sets": {"s": {"base": ["tok"]}}}
        with self.assertRaises(gc.ContractError):
            ss.check([], {"s": []}, cfg)

    def test_require_top_keys_nonlist(self):
        d = _mkrepo()
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["require_top_keys"] = "templateId"
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)

    def test_top_json_top_not_dict(self):
        d = _mkrepo()
        (d / "w.json").write_text("[1,2]\n")
        cfg = _cfg(d)
        cfg["sources"]["workflow_ids"]["file"] = "w.json"  # 单文件形态
        with self.assertRaises(gc.ContractError):
            ss.check([], {"unknown_unrouted": ["tmpl-b"],
                          "dangling_catalog": []}, cfg)


class TestTK0044StdoutPurity(unittest.TestCase):
    """0044③：failure_count 失败清单走 stderr，stdout 只出一行 JSON
    （要件③报告契约——按行 parse 的台账聚合方不把杂散行当损坏）。"""

    def test_failure_list_goes_to_stderr_stdout_one_json_line(self):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            r = _tfc([], 2, {"report_source": "unittest",
                             "report_text": "Ran 2 tests\n\nOK\n"
                                            "FAIL: test_a (m)\n"
                                            "FAIL: test_b (m)\n"})
        lines = [ln for ln in out.getvalue().splitlines() if ln.strip()]
        self.assertEqual(lines, [])  # stdout 零杂散（JSON 行归引擎层）
        gc.validate_report(r)
        self.assertEqual(r["dims"][0]["current"], 2)
        self.assertIn("test_a", err.getvalue())  # 清单在 stderr
        self.assertIn("[failure_count]", err.getvalue())
