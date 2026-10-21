# ruff: noqa: E501 —— 文档/docstring 内长行（不可行内 noqa）
"""test_doc_gate — 域④文档门验收测试（DOC-031 §7 第 4 步）。

- 三机械闸语义不变（rev-gate/canonical/domain-check 对照旧 CLI 行为）；
- engine 薄装配 Report 语义（gate_contract）；
- 兼容转发 shim（扁平名重导出）；
- 边界 fixture 抽测（禁裸 ValueError）。

断言纪律：契约违反一律 assertRaises(gc.ContractError)。
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:  # 包模式
    from engines.doc_gate import engine
    from engines.lib import gate_contract as gc
except ImportError:  # discover 平铺模式
    from engines.doc_gate import engine
    from engines.lib import gate_contract as gc

# 格式基准 + 测试夹具（DOC-025 示例，内含一个 open P1——rev-gate 必红）
EXAMPLE = _ROOT + "/docs/plans/DOC-025-rev-history-example.html"

GOOD_DOC_HTML = """<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="doc-id" content="DOC-901"/>
<meta name="format" content="structured-html-v1"/>
<meta name="status" content="active"/>
<meta name="title" content="doc_gate 自测夹具"/>
<meta name="date" content="2026-10-08"/>
</head><body>
<doc-meta id="doc" doc-id="DOC-901" format="structured-html-v1" status="active" title="doc_gate 自测夹具" date="2026-10-08"/>
<section id="sec-0" title="正文"><p id="p-main">正文一段。</p></section>
<section id="rev-ledger" title="评审台账"><table>
<tr id="ledger-head"><th>意见号</th><th>元素id</th><th>级别</th><th>主题</th><th>状态</th></tr>
</table></section>
</body></html>
"""


def _good_doc(tmp: Path) -> str:
    """干净夹具落盘（engine.check 以文件为输入）。"""
    p = Path(tmp) / "good.html"
    p.write_text(GOOD_DOC_HTML, encoding="utf-8")
    return str(p)


def _resolved_copy(tmp: Path) -> Path:
    """示例夹具的收敛副本（open → resolved，rev-gate 应绿）。"""
    p = tmp / "resolved-example.html"
    p.write_text(Path(EXAMPLE).read_text(encoding="utf-8")
                 .replace('data-status="open"',
                          'data-status="resolved"'), encoding="utf-8")
    return p


class TestRevGate(unittest.TestCase):
    """闸①：收敛闸语义不变。"""

    def test_open_p1_fails(self):
        """示例夹具（open P1）必须红——与旧 CLI `--rev-gate` exit 1 同判。"""
        report = engine.check([EXAMPLE], {}, gates=("rev_gate",))
        self.assertEqual(report["verdict"], "fail")
        dim = report["dims"][0]
        self.assertEqual((dim["name"], dim["baseline"]), ("rev_gate", 0))
        self.assertGreater(dim["current"], 0)

    def test_resolved_passes(self):
        with tempfile.TemporaryDirectory() as d:
            report = engine.check([str(_resolved_copy(Path(d)))], {},
                                  gates=("rev_gate",))
            self.assertEqual(report["verdict"], "pass")

    def test_cli_parity(self):
        """装配层判定与支撑件 CLI 退出码对拍（语义不变的机械证据）。"""
        from engines.doc_gate import doc_verify_html as dvh

        # 装配层与支撑件 rev_gate 错误数逐条一致（语义不变的机械证据）
        from engines.doc_gate import html_doc_lib as hdl
        doc = hdl.parse_structured(Path(EXAMPLE))
        errs = dvh.rev_gate(doc)
        report = engine.check([EXAMPLE], {}, gates=("rev_gate",))
        self.assertEqual(report["dims"][0]["current"], len(errs))


class TestCanonical(unittest.TestCase):
    """闸②：正典双断言 + 注册表缺失跳过语义不变。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_missing_registry_skips_with_hint(self):
        """注册表缺失 = 跳过并提示（原 fail-open 语义），verdict pass。"""
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            report = engine.check([_good_doc(self.tmp)], {}, gates=("canonical",))
        self.assertEqual(report["verdict"], "pass")
        self.assertIn("跳过", buf.getvalue())

    def test_strict_missing_registry_fails(self):
        """canonical_strict=True：缺失升错误（原 --canonical-strict 语义）。"""
        report = engine.check([_good_doc(self.tmp)],
                              {"canonical_strict": True},
                              gates=("canonical",))
        self.assertEqual(report["verdict"], "fail")
        self.assertGreater(report["dims"][0]["current"], 0)


class TestDomainCheck(unittest.TestCase):
    """闸③：域值域校验，注册表缺失 fail-loud 语义不变。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_missing_registry_is_error(self):
        with self.assertRaises(gc.ContractError) as cm:
            engine.check([_good_doc(self.tmp)], {}, gates=("domain_check",))
        self.assertIn("域注册表缺失", str(cm.exception))

    def test_valid_registry_passes(self):
        reg = Path(tempfile.mkdtemp()) / "reg.json"
        reg.write_text(json.dumps({"domains": ["gate", "gate.client"]}),
                       encoding="utf-8")
        report = engine.check([_good_doc(self.tmp)],
                              {"domain_registry": str(reg)},
                              gates=("domain_check",))
        self.assertEqual(report["verdict"], "pass")


class TestEngineContract(unittest.TestCase):
    """装配层契约面。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_three_gates_full_report(self):
        reg = Path(tempfile.mkdtemp()) / "reg.json"
        reg.write_text(json.dumps({"domains": ["gate"]}), encoding="utf-8")
        with tempfile.TemporaryDirectory() as d:
            report = engine.check([str(_resolved_copy(Path(d)))],
                                  {"domain_registry": str(reg),
                                   "gate": "docs"})
            gc.validate_report(report)
            self.assertEqual({d_["name"] for d_ in report["dims"]},
                             {"rev_gate", "canonical", "domain_check"})
            self.assertEqual(report["verdict"], "pass")

    def test_unknown_gate_rejected(self):
        with self.assertRaises(gc.ContractError):
            engine.check([_good_doc(self.tmp)], {}, gates=("rev_gate", "mystery"))

    def test_empty_files_rejected(self):
        with self.assertRaises(gc.ContractError):
            engine.check([], {}, gates=("rev_gate",))

    def test_config_type_matrix(self):
        """边界 fixture：config 位坏输入全部 ContractError（禁裸异常）。"""
        for label, v in [("None", None), ("int", 7), ("str", "cfg"),
                         ("None 值 dict", {"project_dir": None})]:
            with self.assertRaises(gc.ContractError, msg=label):
                engine.check([_good_doc(self.tmp)], v, gates=("rev_gate",))


class TestSingleHome(unittest.TestCase):
    """P0-3（TK-0095）：doc-gate 单源——旧位置 shim 已删，扁平名不再导入。"""

    def test_old_shim_files_removed(self):
        shared = Path(_ROOT) / "scripts/shared/doc-governance"
        for name in ("doc_verify_html.py", "html_doc_lib.py", "doc_edit.py",
                     "doc_render.py", "md_to_html.py"):
            self.assertFalse((shared / name).exists(), name)
        # default-config 保留兼容软链（内容单源=engines），供 17 仓旧链接过渡
        compat = shared / "default-config.json"
        self.assertTrue(compat.exists())
        self.assertEqual(compat.resolve(),
                         (Path(_ROOT) / "engines/doc_gate/default-config.json").resolve())

    def test_flat_name_not_importable(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run([sys.executable, "-c", "import doc_verify_html"],
                               cwd=td, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ModuleNotFoundError", r.stderr)
class TestCoverageRound4(unittest.TestCase):
    """第 4 步覆盖率收口：装配分支逐支驱动（分支门禁 100% 面）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.good = _good_doc(self.tmp)
        self.bad = self.tmp / "bad.html"
        self.bad.write_text("<html><body>< unclosed", encoding="utf-8")

    def _canon_reg(self) -> str:
        p = self.tmp / "terms.json"
        p.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "正文",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def test_canonical_with_registry_pass_and_violation(self):
        """注册表在场：正典落点命中 → pass；落点缺失 → fail（逐键断言）。"""
        ok = engine.check([self.good], {"canonical_registry": self._canon_reg()},
                          gates=("canonical",))
        self.assertEqual(ok["verdict"], "pass")
        p = self.tmp / "terms-miss.json"
        p.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "不存在的式子",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        miss = engine.check([self.good],
                            {"canonical_registry": str(p)},
                            gates=("canonical",))
        self.assertEqual(miss["verdict"], "fail")

    def test_duplicate_variant_check_wired(self):
        """同 key 多变体（注册表层）在 canonical 闸接线（TK-0023）。"""
        p = self.tmp / "terms-dup.json"
        p.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "正文",
             "allowed-locations": ["#p-main"]},
            {"canonical-key": "k1", "pattern": r"正文\d+",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        rep = engine.check([self.good], {"canonical_registry": str(p)},
                           gates=("canonical",))
        self.assertEqual(rep["verdict"], "fail")

    def test_unparseable_doc_reported_not_crash(self):
        """畸形 XML：root=None 分支逐闸走「不可解析」错误（不裸异常）。"""
        rep = engine.check([str(self.bad)], {},
                           gates=("rev_gate", "canonical"))
        self.assertEqual(rep["verdict"], "fail")

    def test_missing_file_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            engine.check([str(self.tmp / "ghost.html")], {},
                         gates=("rev_gate",))

    def test_relative_path_resolved_against_project_dir(self):
        rep = engine.check(["good.html"],
                           {"project_dir": str(self.tmp)},
                           gates=("rev_gate",))
        self.assertEqual(rep["verdict"], "pass")

    def test_domain_check_unparseable_and_bad_registry(self):
        reg = self.tmp / "reg.json"
        reg.write_text(json.dumps({"domains": ["gate"]}), encoding="utf-8")
        rep = engine.check([str(self.bad)],
                           {"domain_registry": str(reg)},
                           gates=("domain_check",))
        self.assertEqual(rep["verdict"], "fail")
        bad_reg = self.tmp / "bad-reg.json"
        bad_reg.write_text(json.dumps({"domains": "不是数组"}),
                           encoding="utf-8")
        with self.assertRaises(gc.ContractError):
            engine.check([self.good], {"domain_registry": str(bad_reg)},
                         gates=("domain_check",))


if __name__ == "__main__":
    unittest.main()


class TestDomainRegistryGrammar(unittest.TestCase):
    """domain_registry_errors 接线：层级 >2 层的注册表逐条报红。"""

    def test_deep_prefix_family_reported(self):
        tmp = Path(tempfile.mkdtemp())
        reg = tmp / "reg.json"
        reg.write_text(json.dumps({"domains": ["gate.client.x"]}),
                       encoding="utf-8")
        rep = engine.check([_good_doc(tmp)], {"domain_registry": str(reg)},
                           gates=("domain_check",))
        self.assertEqual(rep["verdict"], "fail")
        self.assertGreater(rep["dims"][0]["current"], 0)


if __name__ == "__main__":
    unittest.main()


class TestWB14InProcessSmoke(unittest.TestCase):
    """WB14-05：doc_edit / md_to_html in-process 冒烟对拍——import 新实现
    直调 main（argv 注入），旧位 shim 同 argv 输出对拍等价。"""

    DOC = GOOD_DOC_HTML

    def _docedit_args(self, f: Path) -> list[str]:
        return ["doc_edit.py", "--file", str(f), "--select",
                "//doc-meta[@id='doc']", "--dry-run",
                "set-meta", "status", "reviewing"]

    def test_doc_edit_main_in_process(self):
        """新实现直调：合法编辑 dry-run rc=0；破损文档 fail-loud rc!=0。"""
        from engines.doc_gate import doc_edit as impl
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.html"
            f.write_text(self.DOC, encoding="utf-8")
            argv = self._docedit_args(f)
            old_argv = sys.argv
            sys.argv = argv
            try:
                self.assertEqual(impl.main(), 0)
                bad = Path(d) / "bad.html"
                bad.write_text("<html><body>< unclosed", encoding="utf-8")
                sys.argv = ["doc_edit.py", "--file", str(bad), "--select",
                            "//p", "--dry-run", "set-inner", "x"]
                self.assertNotEqual(impl.main(), 0)
            finally:
                sys.argv = old_argv

    def test_doc_edit_impl_runs(self):
        """单源后 doc_edit CLI 可直跑（旧 shim 已删）。"""
        import subprocess
        impl = Path(_ROOT) / "engines/doc_gate/doc_edit.py"
        self.assertFalse((Path(_ROOT) / "scripts/shared/doc-governance/doc_edit.py").exists())
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.html"
            f.write_text(self.DOC, encoding="utf-8")
            r = subprocess.run([sys.executable, str(impl)] + self._docedit_args(f)[1:],
                               capture_output=True, text=True)
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)

    def test_md_to_html_main_in_process(self):
        """md 机械转换直调：合法 md → 产物含 doc-meta/format 标记 rc=0。"""
        from engines.doc_gate import md_to_html as impl
        with tempfile.TemporaryDirectory() as d:
            md = Path(d) / "a.md"
            md.write_text("# 标题\n\n正文一段。\n", encoding="utf-8")
            old_argv = sys.argv
            sys.argv = ["md_to_html.py", "--file", str(md), "--force"]
            try:
                self.assertEqual(impl.main(), 0)
            finally:
                sys.argv = old_argv
            html_out = md.with_suffix(".html")
            self.assertTrue(html_out.is_file())
            text = html_out.read_text(encoding="utf-8")
            self.assertIn("structured-html-v1", text)


if __name__ == "__main__":
    unittest.main()


class TestWB14DomainCombo(unittest.TestCase):
    """WB14-01：domain_check 隐含 canonical terms 语义——engine 与旧 CLI
    同 fixture 双通道同判（正反两向实录）。"""

    DOC = GOOD_DOC_HTML  # p-main 内文本「正文一段。」

    def _docs(self, tmp: Path) -> dict:
        dom = tmp / "domain-reg.json"
        dom.write_text(json.dumps({"domains": ["gate"]}), encoding="utf-8")
        canon_hit = tmp / "canon-hit.json"
        canon_hit.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "正文",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        canon_miss = tmp / "canon-miss.json"
        canon_miss.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "不存在的式子",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        f = tmp / "d.html"
        f.write_text(self.DOC.replace("<p id=\"p-main\">正文一段。</p>",
                                      "<p id=\"p-main\" data-domain=\"gate\">"
                                      "正文一段。</p>"), encoding="utf-8")
        return {"doc": str(f), "domain": str(dom),
                "hit": str(canon_hit), "miss": str(canon_miss)}

    def _cli_rc(self, project_dir: str, doc: str, domain: str,
                canon: str) -> int:
        from engines.doc_gate import doc_verify_html as dvh
        old = sys.argv
        sys.argv = ["doc_verify_html", "--project-dir", project_dir,
                    "--files", doc, "--domain-check",
                    "--domain-registry", domain,
                    "--canonical-registry", canon, "--hook"]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                return dvh.main()
        finally:
            sys.argv = old

    def test_positive_cli_and_engine_agree_fail(self):
        """正向实录：canonical 缺位 → 旧 CLI --domain-check rc=1 且
        engine.check(domain_check) verdict=fail（隐含 terms 语义同判）。"""
        with tempfile.TemporaryDirectory() as d:
            fx = self._docs(Path(d))
            self.assertEqual(
                self._cli_rc(d, fx["doc"], fx["domain"], fx["miss"]), 1)
            rep = engine.check(
                [fx["doc"]],
                {"domain_registry": fx["domain"],
                 "canonical_registry": fx["miss"]},
                gates=("domain_check",))
            self.assertEqual(rep["verdict"], "fail")

    def test_negative_cli_and_engine_agree_pass(self):
        """反向实录：canonical 命中 → 旧 CLI rc=0 且 engine verdict=pass。"""
        with tempfile.TemporaryDirectory() as d:
            fx = self._docs(Path(d))
            self.assertEqual(
                self._cli_rc(d, fx["doc"], fx["domain"], fx["hit"]), 0)
            rep = engine.check(
                [fx["doc"]],
                {"domain_registry": fx["domain"],
                 "canonical_registry": fx["hit"]},
                gates=("domain_check",))
            self.assertEqual(rep["verdict"], "pass")

    def test_canonical_registry_missing_hint_not_error(self):
        """terms 注册表缺失：沿用「跳过并提示」原语义（值域校验照常）。"""
        with tempfile.TemporaryDirectory() as d:
            fx = self._docs(Path(d))
            rep = engine.check(
                [fx["doc"]], {"domain_registry": fx["domain"]},
                gates=("domain_check",))
            self.assertEqual(rep["verdict"], "pass")


class TestI073HintNeutral(unittest.TestCase):
    """I-073②：domain_check 隐含 terms 路径不消费 `--canonical-strict`
    （`engine._terms_check` 的 strict 恒 False）——其缺注册表提示必须中性，
    不得再承诺「可升为错误」（WB15-03 误导面）；CLI `--canonical-strict`
    路径确实消费 strict，提示保持原样（按调用来源区分）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_domain_check_implied_terms_hint_neutral(self):
        """engine 隐含路径：提示仍可见（跳过语义不丢）但不含 strict 承诺。"""
        reg = Path(tempfile.mkdtemp()) / "reg.json"
        reg.write_text(json.dumps({"domains": ["gate"]}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rep = engine.check([_good_doc(self.tmp)],
                               {"domain_registry": str(reg)},
                               gates=("domain_check",))
        self.assertEqual(rep["verdict"], "pass")
        err = buf.getvalue()
        self.assertIn("注册表缺席", err)             # fail-open 提示不丢
        self.assertNotIn("--canonical-strict", err)  # I-073②：中性化

    def test_cli_path_keeps_strict_note(self):
        """CLI 路径确实消费 strict（`--canonical-strict` 与 --domain-check 连用
        可升错误）——默认 mention_strict=True，提示保留 strict 后缀。"""
        from engines.doc_gate import doc_verify_html as dvh
        _, _, hint = dvh.load_canonical_registry(Path(self.tmp), None,
                                                 strict=False)
        self.assertIn("--canonical-strict", hint)


class TestI071DualGateDedup(unittest.TestCase):
    """I-071：gates 同含 canonical 与 domain_check 时 terms 检查只执行一次
    ——同一错误不跨维重复计、注册表单载、hint 单打（WB15-01 双计消解锁）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def _fx(self) -> dict:
        tmp = Path(self.tmp)
        dom = tmp / "dom.json"
        dom.write_text(json.dumps({"domains": ["gate"]}), encoding="utf-8")
        miss = tmp / "canon-miss.json"
        miss.write_text(json.dumps({"terms": [
            {"canonical-key": "k1", "pattern": "不存在的式子",
             "allowed-locations": ["#p-main"]},
        ]}, ensure_ascii=False), encoding="utf-8")
        f = tmp / "d.html"
        f.write_text(GOOD_DOC_HTML.replace(
            '<p id="p-main">正文一段。</p>',
            '<p id="p-main" data-domain="gate">正文一段。</p>'),
            encoding="utf-8")
        return {"doc": str(f), "domain": str(dom), "miss": str(miss)}

    @staticmethod
    def _dims(rep: dict) -> dict:
        return {d["name"]: d["current"] for d in rep["dims"]}

    def test_both_gates_terms_single_dim(self):
        """双闸同开：terms 错误只归 canonical 维，domain_check 维为 0，
        stderr 中该错误恰出现 1 次（不双报/不双打）。"""
        fx = self._fx()
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rep = engine.check([fx["doc"]],
                               {"domain_registry": fx["domain"],
                                "canonical_registry": fx["miss"]},
                               gates=("canonical", "domain_check"))
        dims = self._dims(rep)
        self.assertEqual(dims["canonical"], 1)
        self.assertEqual(dims["domain_check"], 0)
        self.assertEqual(buf.getvalue().count("正典表述缺位"), 1)

    def test_domain_only_still_implies_terms(self):
        """单开 domain_check：terms 隐含语义不丢（错误归 domain_check 维）。"""
        fx = self._fx()
        rep = engine.check([fx["doc"]],
                           {"domain_registry": fx["domain"],
                            "canonical_registry": fx["miss"]},
                           gates=("domain_check",))
        self.assertEqual(self._dims(rep)["domain_check"], 1)


if __name__ == "__main__":
    unittest.main()
