"""test_engine — 裁定期核验引擎验收测试（DOC-031 §7 第 3a 步）。

断言纪律：一切契约违反断言 assertRaises(gc.ContractError)——禁断言
父类 ValueError（父类断言=假绿：ContractError ⊂ ValueError）。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.verdict_verify import engine
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.verdict_verify import engine


class TestParseVerdictPeriods(unittest.TestCase):
    def test_period_full_form(self):
        fs = engine.parse_verdict_periods("- R-G01（P1·已执行）\n")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["id"], "R-G01")
        self.assertEqual(fs[0]["severity"], "P1")
        self.assertEqual(fs[0]["status"], "已执行")
        self.assertTrue(fs[0]["closed"])

    def test_period_open_status(self):
        fs = engine.parse_verdict_periods("X-9（P0·待修）\n")
        self.assertFalse(fs[0]["closed"])

    def test_unnumbered_degradation(self):
        fs = engine.parse_verdict_periods("（P2·已修）\n")
        self.assertEqual(len(fs), 1)
        self.assertIsNone(fs[0]["id"])
        self.assertTrue(fs[0]["closed"])

    def test_plain_line_no_finding(self):
        self.assertEqual(engine.parse_verdict_periods("普通文本行\n"), [])

    def test_multiple_periods_one_line(self):
        fs = engine.parse_verdict_periods("A-1（P1·已执行） B-2（P2·待修）\n")
        self.assertEqual([f["id"] for f in fs], ["A-1", "B-2"])

    def test_closed_status_vocabulary_exact(self):
        # "执行中" 不是已关闭词（strip 后精确匹配，禁子串误判）
        fs = engine.parse_verdict_periods("A-1（P1·执行中）\n")
        self.assertFalse(fs[0]["closed"])


class TestParseCommitSubjects(unittest.TestCase):
    def test_fix_prefix_ids_closed(self):
        fs, dropped = engine.parse_commit_subjects(
            ["fix(wt-DOC-031): R-G03——同族清零机械化落地"])
        self.assertEqual([f["id"] for f in fs], ["R-G03"])
        self.assertTrue(fs[0]["closed"])

    def test_non_fix_prefix_no_claim(self):
        fs, dropped = engine.parse_commit_subjects(["docs: R-G03——纯文档"])
        self.assertEqual((fs, dropped), ([], []))

    def test_fix_without_id_degrades(self):
        fs, _ = engine.parse_commit_subjects(["fix: 收紧豁免出口"])
        self.assertEqual(len(fs), 1)
        self.assertIsNone(fs[0]["id"])

    def test_subject_ids_gated_by_known_ids(self):
        """审核单11-06：subject 提取 ID 须先在裁定期 findings 出现。"""
        subjects = ["fix: R-G03——真修",
                    "fix: 支持 HTTP-2 与 UTF-8 编码面——协议词噪声"]
        fs, dropped = engine.parse_commit_subjects(
            subjects, known_ids={"R-G03"})
        # 全被滤的 fix 主体降级为无编号条目（可见性优先于静默丢弃）
        self.assertEqual([f["id"] for f in fs], ["R-G03", None])
        self.assertIn("HTTP-2", dropped)
        self.assertIn("UTF-8", dropped)


class TestSelfEvidence(unittest.TestCase):
    def test_id_twice_no_gap(self):
        corpus = "发现 R-G01 描述\n处置：R-G01 已修订落文\n"
        gaps = engine.self_evidence_gaps(
            engine.parse_verdict_periods("R-G01（P1·只改doc 不算）\n"),
            corpus, external="tests/test_x.py 覆盖 R-G01\n")
        self.assertEqual(gaps, [])

    def test_doc_self_satisfy_is_gap(self):
        """审核单11-01 反向测试：doc 内把 ID 写两遍（自满足）必须判 fail。"""
        corpus = "发现 R-G01\n处置：R-G01 已执行（doc 内自满足）\n"
        gaps = engine.self_evidence_gaps(
            engine.parse_verdict_periods("R-G01（P1·已执行）\n"), corpus,
            external="")
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["external_count"], 0)

    def test_id_once_is_gap(self):
        corpus = "处置：R-G01\n"  # doc 1 次 + external 1 次 = 2 → 不缺
        gaps = engine.self_evidence_gaps(
            engine.parse_verdict_periods("R-G01（P1·已执行）\n"), corpus,
            external="R-G01 落文面")
        self.assertEqual(gaps, [])
        # 总命中不足 min_count → 缺
        gaps2 = engine.self_evidence_gaps(
            engine.parse_verdict_periods("R-G01（P1·已执行）\n"), "",
            external="R-G01 落文面")
        self.assertEqual(len(gaps2), 1)
        self.assertEqual(gaps2[0]["count"], 1)

    def test_open_finding_not_reconciled(self):
        gaps = engine.self_evidence_gaps(
            engine.parse_verdict_periods("R-G01（P1·待修）\n"), "")
        self.assertEqual(gaps, [])

    def test_unnumbered_uses_desc_head(self):
        f = engine._finding(None, "P2", "已修", True, 1, "raw", "收紧豁免出口")
        # 缺省 min_count=2：doc 1 次 + external 1 次 = 过
        gaps = engine.self_evidence_gaps([f], "收紧豁免出口已落文",
                                         external="收紧豁免出口（tests 面证据）")
        self.assertEqual(gaps, [])
        # external 空 → 即使 doc 内出现也缺（doc 外零落文）
        gaps2 = engine.self_evidence_gaps([f], "收紧豁免出口已落文收紧豁免出口",
                                          external="", min_count=1)
        self.assertEqual(len(gaps2), 1)

    def test_min_count_invalid_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            engine.self_evidence_gaps([], "x", min_count=0)


class TestObligations(unittest.TestCase):
    def test_obligation_present_no_gap(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "test_x.py").write_text("def test_x(): ...\n")
            fs = engine.parse_verdict_periods("R-G01（P1·已执行；义务:test_x）\n")
            self.assertEqual(engine.obligation_gaps(fs, Path(d)), [])

    def test_obligation_missing_is_gap(self):
        with tempfile.TemporaryDirectory() as d:
            fs = engine.parse_verdict_periods("R-G01（P1·已执行；义务:test_no）\n")
            gaps = engine.obligation_gaps(fs, Path(d))
            self.assertEqual(len(gaps), 1)
            self.assertEqual(gaps[0]["obligation"], "test_no")

    def test_tests_dir_missing_is_contract_error(self):
        fs = engine.parse_verdict_periods("R-G01（P1·已执行；义务:test_x）\n")
        with self.assertRaises(gc.ContractError):
            engine.obligation_gaps(fs, Path("/nonexistent-–无此目录-xyz"))


class TestFamilyClear(unittest.TestCase):
    def test_classify_keywords(self):
        fams = engine.classify_families("FV样例（P1·已执行）：ReDoS 静态拒绝")
        self.assertIn("ReDoS", fams)

    def test_family_residue_fail_on_hit(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.py").write_text("raise ValueError('x')\n")
            res = engine.family_residue({"裸ValueError": 1}, Path(d))
            self.assertEqual(len(res["hits"]["裸ValueError"]), 1)
            self.assertTrue(res["mechanical"]["裸ValueError"])

    def test_family_residue_clean(self):
        with tempfile.TemporaryDirectory() as d:
            res = engine.family_residue({"裸ValueError": 1}, Path(d))
            self.assertEqual(res["hits"], {})

    def test_non_mechanical_family_marked(self):
        with tempfile.TemporaryDirectory() as d:
            res = engine.family_residue({"ReDoS": 2}, Path(d))
            self.assertFalse(res["mechanical"]["ReDoS"])
            self.assertEqual(res["hits"], {})

    def test_code_root_missing_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            engine.family_grep("裸ValueError", Path("/nonexistent-xyz-无"))

    def test_binary_scan_target_is_contract_error(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b.py").write_bytes(b"\xff\xfe\x00bad")
            with self.assertRaises(gc.ContractError):
                engine.family_grep("裸ValueError", Path(d))


class TestDiffScan(unittest.TestCase):
    def test_added_line_violation_listed(self):
        scan = engine.diff_scan_section(
            "+++ b/x.py\n@@\n-old\n+raise ValueError('新洞')\n", ["x.py"])
        self.assertEqual(scan["files"], ["x.py"])
        self.assertEqual(scan["added_lines"], 1)
        self.assertEqual(scan["new_violations"],
                         [{"family": "裸ValueError", "location": "x.py:+4"}])

    def test_context_and_header_lines_not_scanned(self):
        scan = engine.diff_scan_section(
            "--- a/x.py\n+++ b/x.py\n context raise ValueError('旧账')\n",
            ["x.py"])
        self.assertEqual(scan["added_lines"], 0)
        self.assertEqual(scan["new_violations"], [])


class TestRunVerification(unittest.TestCase):
    def test_clean_run_pass_and_schema(self):
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"; code.mkdir()
            ev = Path(d) / "evidence"; ev.mkdir()
            (ev / "R-G01-notes.md").write_text("R-G01 落文证据\n")
            env = engine.run_verification(
                ["R-G01（P1·已执行）", "处置：R-G01 落文自证"],
                [], code, None, evidence_roots=[ev])
            rep = env["report"]
            gc.validate_report(rep)
            self.assertEqual(rep["verdict"], "pass")
            # B8：diff_scan 必填节存在
            self.assertIn("diff_scan", env)
            self.assertIn("files", env["diff_scan"])

    def test_dirty_run_fails(self):
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"; code.mkdir()
            (code / "bad.py").write_text("raise ValueError('x')\n")
            env = engine.run_verification(
                ["R-G01（P1·已执行）：裸ValueError 类"], [], code, None)
            self.assertEqual(env["report"]["verdict"], "fail")
            dims = {d_["name"]: d_ for d_ in env["report"]["dims"]}
            self.assertEqual(dims["self_evidence"]["verdict"], "fail")
            self.assertEqual(dims["family_residue"]["verdict"], "fail")
            # 同族位置列出（findings 是信封层扩展节，schema 保持封闭）
            self.assertIn("裸ValueError", env["findings"]["family_hits"])

    def test_findings_finding_count(self):
        import tempfile
        env = engine.run_verification(
            ["A-1（P1·已修） B-2（P2·待修）"], ["fix: C-3——desc"],
            Path(tempfile.mkdtemp()), None)
        self.assertEqual(env["findings"]["total"], 3)
        self.assertEqual(env["findings"]["closed"], 2)


class TestObligationsSkippedAnnotation(unittest.TestCase):
    """I-100：缺 `--tests-dir` 时测试义务维**不得**按 0 计 pass 进入聚合；
    未执行必须显式标注（信封 `skipped_dims` + CLI stderr 告警行）。"""

    def _env(self, doc_texts, tests_dir):
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"
            code.mkdir()
            return engine.run_verification(doc_texts, [], code, tests_dir)

    def test_unrun_dim_not_counted_as_pass(self):
        """异常/承重：有义务但无 tests_dir → 该维**不入** dims（不虚报
        pass），且信封显式标注未对账义务条数。"""
        env = self._env(["R-G01（P1·已执行；义务:test_x）"], None)
        names = [d_["name"] for d_ in env["report"]["dims"]]
        self.assertNotIn("test_obligations", names)
        self.assertEqual(len(env["skipped_dims"]), 1)
        sk = env["skipped_dims"][0]
        self.assertEqual(sk["name"], "test_obligations")
        self.assertTrue(sk["reason"].strip())
        self.assertEqual(sk["unverified_obligations"], 1)

    def test_no_obligation_still_annotated_with_zero(self):
        """边界：无义务 + 无 tests_dir → 仍标注（未执行），但计数为 0。"""
        env = self._env(["R-G01（P1·已执行）"], None)
        self.assertEqual(len(env["skipped_dims"]), 1)
        self.assertEqual(env["skipped_dims"][0]["unverified_obligations"], 0)
        self.assertNotIn(
            "test_obligations",
            [d_["name"] for d_ in env["report"]["dims"]])

    def test_dim_present_when_tests_dir_given(self):
        """正常：给了 tests_dir → 该维在 dims 且顺序不变，标注为空。"""
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"
            code.mkdir()
            tests = Path(d) / "tests"
            tests.mkdir()
            (tests / "test_x.py").write_text("def test_x(): ...\n")
            env = engine.run_verification(
                ["R-G01（P1·已执行；义务:test_x）"], [], code, tests)
        self.assertEqual([d_["name"] for d_ in env["report"]["dims"]],
                         ["self_evidence", "test_obligations",
                          "family_residue", "diff_scan"])
        self.assertEqual(env["skipped_dims"], [])

    def test_cli_warning_on_stderr_stdout_still_single_json(self):
        """异常：告警走 stderr，stdout 仍为**单行**合法 JSON（既有约定）。"""
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "doc.md"
            doc.write_text("R-G01（P1·已执行）\n处置：R-G01\n")
            ev = Path(d) / "ev"
            ev.mkdir()
            (ev / "n.md").write_text("R-G01 证据\n")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = engine.main(["--doc", str(doc), "--code-root", d,
                                  "--evidence-root", str(ev)])
        self.assertEqual(rc, gc.EXIT_PASS)
        lines = [ln for ln in out.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, "stdout 必须只出一行合法报告")
        self.assertIn("test_obligations", json.loads(lines[0])["skipped_dims"][0]["name"])
        self.assertIn("test_obligations", err.getvalue())


class TestCliExitCodes(unittest.TestCase):
    def test_cli_contract_error_exit_2(self):
        rc = engine.main(["--code-root", "/nonexistent-xyz-无", "--doc", "x"])
        self.assertEqual(rc, gc.EXIT_ERROR)

    def test_cli_fail_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "doc.md"
            doc.write_text("R-G01（P1·已执行）：裸ValueError\n")
            rc = engine.main(["--doc", str(doc), "--code-root", d])
            self.assertEqual(rc, gc.EXIT_FAIL)

    def test_cli_pass_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "doc.md"
            doc.write_text("R-G01（P1·已执行）\n处置：R-G01\n")
            ev = Path(d) / "ev"; ev.mkdir()
            (ev / "n.md").write_text("R-G01 证据\n")
            rc = engine.main(["--doc", str(doc), "--code-root", d,
                              "--evidence-root", str(ev)])
            self.assertEqual(rc, gc.EXIT_PASS)


class TestRoundOneHardening(unittest.TestCase):
    """第 3 步第 1 轮审核修复单回归测试（P1/P2 各条）。"""

    def test_diff_scan_full_pattern_no_keyword_gate(self):
        """审核单11-02①：shell=True 无关键词前文也必须被抓。"""
        scan = engine.diff_scan_section(
            "+++ b/x.py\n+subprocess.run(cmd, shell=True)\n", ["x.py"])
        self.assertEqual(len(scan["new_violations"]), 1)
        self.assertEqual(scan["new_violations"][0]["family"], "注入")

    def test_diff_scan_dim_enters_aggregation(self):
        """审核单11-02②：diff 新引入面非零 → 顶层非 pass。"""
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"; code.mkdir()
            ev = Path(d) / "ev"; ev.mkdir()
            (ev / "n.md").write_text("R-G01 证据\\n")
            env = engine.run_verification(
                ["R-G01（P1·已执行）", "处置：R-G01"], [], code, None,
                diff_text="+++ b/x.py\n+subprocess.run(cmd, shell=True)\n",
                evidence_roots=[ev])
            self.assertEqual(env["report"]["verdict"], "fail")
            names = {d_["name"] for d_ in env["report"]["dims"]}
            self.assertIn("diff_scan", names)

    def test_fix_claim_case_variants(self):
        from engines import commit_msg_gate as cmg
        for word in ("Fix:", "FIX:", "fixed", "fixing", "修复了", "修正"):
            self.assertTrue(cmg.has_regression_claim(f"{word} something"),
                            word)

    def test_fix_claim_word_boundary_still_safe(self):
        from engines import commit_msg_gate as cmg
        for word in ("fixture", "prefix", "affix"):
            self.assertFalse(cmg.has_regression_claim(f"add {word} util"))

    def test_is_test_path_structure(self):
        from engines import commit_msg_gate as cmg
        self.assertTrue(cmg.is_test_path("tests/test_x.py"))
        self.assertTrue(cmg.is_test_path("src/x.test.ts"))
        self.assertTrue(cmg.is_test_path("engines/lib/test_ledger.py"))
        self.assertTrue(cmg.is_test_path("pkg/foo_test.py"))
        # 子串误配封死（审核单11-07）
        self.assertFalse(cmg.is_test_path("src/attest.py"))
        self.assertFalse(cmg.is_test_path("src/fastest.py"))
        self.assertFalse(cmg.is_test_path("docs/protest-notes.md"))

    def test_family_grep_vendor_and_test_exclusions(self):
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "src"; code.mkdir()
            (code / "bad.py").write_text("raise ValueError('生产码红')\\n")
            (code / "test_doc.py").write_text("raise ValueError('测试教学')\\n")
            tools = Path(d) / ".tools"; tools.mkdir()
            (tools / "v.py").write_text("raise ValueError('vendor')\\n")
            hits = engine.family_grep("裸ValueError", Path(d))
            joined = "\\n".join(hits)
            self.assertIn("bad.py", joined)
            self.assertNotIn("test_doc.py", joined)
            self.assertNotIn(".tools", joined)
            # 测试专属族：只扫测试文件
            t_hits = engine.family_grep("断言父类假绿", Path(d))
            self.assertNotIn("bad.py", "\\n".join(t_hits))

    def test_prose_claims_listed(self):
        """FV10-02：无锚散文已修声明进降级告警面（可见，不充当证据）。"""
        env = engine.run_verification(
            ["（P1·已修）纯散文修复声明"], [],
            Path(tempfile.mkdtemp()), None)
        self.assertTrue(env["findings"]["prose_closed_claims"])


class TestRoundTwoHardening(unittest.TestCase):
    """第 3 步第 2 轮审核修复单回归测试。"""

    def test_external_roots_recorded_and_same_source_excluded(self):
        """审核单12-02：roots 存证 + 与裁定期文档同源排除。"""
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "doc.md"
            doc.write_text("R-G01（P1·已执行）\n处置：R-G01\n")
            # 同源攻击：把 doc 所在目录整个当 evidence-root 喂回来
            env = engine.run_verification(
                [doc.read_text(encoding="utf-8")], [],
                Path(d), None, evidence_roots=[Path(d)],
                doc_paths=[doc])
            self.assertEqual(env["findings"]["evidence_roots_used"], [],
                             "与 doc 同源的 root 不得计入落文面")
            gaps = env["findings"]["self_evidence_gaps"]
            self.assertEqual(len(gaps), 1)  # doc 外零落文 → 必缺
            # 正常 root：存证可复核
            ev = Path(d) / "ev"; ev.mkdir()
            (ev / "n.md").write_text("R-G01 证据\n")
            env2 = engine.run_verification(
                [doc.read_text(encoding="utf-8")], [],
                Path(d), None, evidence_roots=[ev], doc_paths=[doc])
            self.assertEqual(env2["findings"]["evidence_roots_used"],
                             [str(ev.resolve())])
            self.assertEqual(env2["findings"]["self_evidence_gaps"], [])

    def test_diff_scan_tests_and_docs_lines_not_counted(self):
        """审核单12-05：tests/docs 新增行不计（族定向统一口径）。"""
        diff = ("+++ b/tests/test_demo.py\n"
                "+raise ValueError('教学示例')\n"
                "+++ b/docs/note.md\n"
                "+raise ValueError('markdown 示例')\n"
                "+++ b/src/bad.py\n"
                "+raise ValueError('真红')\n")
        scan = engine.diff_scan_section(diff, [])
        fams = [v["family"] for v in scan["new_violations"]]
        self.assertIn("裸ValueError", fams)
        self.assertEqual(len(scan["new_violations"]), 1,
                         "tests/docs 行不得计入生产族红面")

    def test_family_grep_foo_test_suffix_excluded(self):
        """FV11-01：foo_test.py（_test 后缀形态）被结构判定排除。"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pkg_foo_test.py").write_text(
                "raise ValueError('x')\n")
            hits = engine.family_grep("裸ValueError", Path(d))
            self.assertEqual(hits, [])

    def test_family_targeting_single_source(self):
        from engines import commit_msg_gate as cmg
        self.assertEqual(engine.TEST_ONLY_FAMILIES, {"断言父类假绿"})
        self.assertTrue(cmg.is_test_path("pkg/foo_test.py"))


class TestCoverageAssert(unittest.TestCase):
    """审核单12-01：coverage_assert 独立断言脚本（fail-open 修复面）。"""

    def _run(self, report: str, exempt: str, gaps: str):
        import subprocess
        script = Path(_ROOT) / "docs/plans/DOC-031-parity/coverage_assert.py"
        d = Path(tempfile.mkdtemp())
        (d / "r.txt").write_text(report, encoding="utf-8")
        (d / "e.json").write_text(exempt, encoding="utf-8")
        (d / "g.md").write_text(gaps, encoding="utf-8")
        # P2③：显式传 root（=真实仓根）——缺省腿由脚本位置推导，两条腿都
        # 不得依赖 cwd（verify_gate.sh 从仓根跑，测试从 tmp 跑）。
        r = subprocess.run([sys.executable, str(script),
                            str(d / "r.txt"), str(d / "e.json"),
                            str(d / "g.md"), str(_ROOT)],
                           capture_output=True, text=True)
        return r.returncode, r.stdout

    @staticmethod
    def _rows() -> str:
        """WB13-02：report 行集从磁盘实际生产模块生成（对账口径同步）——
        全部 miss/brpart=0 干净行。静态导入（步 f 禁动态导入）。"""
        from engines import commit_msg_gate as cmg
        mods: list[str] = []
        for r in ("engines/lib", "engines/ratchet",
                  "engines/doc_gate", "engines/sentinel"):
            for f in sorted((Path(_ROOT) / r).rglob("*.py")):
                rel = f.relative_to(_ROOT).as_posix()
                if not cmg.is_test_path(rel):
                    mods.append(rel)
        return "".join(f"{m}   20      0     10      0   100%\n"
                       for m in sorted(mods))

    def test_clean_report_passes(self):
        rc, out = self._run(self._rows(), json.dumps({"exempt": []}),
                            "占位\n")
        self.assertEqual((rc, out.strip()), (0, ""))

    def test_empty_report_fails_loud(self):
        rc, out = self._run("", json.dumps({"exempt": []}), "占位\n")
        self.assertEqual(rc, 1)
        self.assertIn("门禁失败", out)

    def test_corrupt_exempt_fails_loud(self):
        rc, out = self._run(self._rows(), "{坏掉的 json", "占位\n")
        self.assertEqual(rc, 1)
        self.assertIn("豁免单损坏", out)

    def test_missing_module_row_fails(self):
        rows = "\n".join(ln for ln in self._rows().splitlines()
                         if "gate_contract" not in ln) + "\n"
        rc, out = self._run(rows, json.dumps({"exempt": []}), "占位\n")
        self.assertEqual(rc, 1)
        self.assertTrue("gate_contract" in out or "行数异常" in out,
                        f"缺行必须显式红：{out}")


class TestWB13Round4(unittest.TestCase):
    """WB13-03 同源内容指纹排除 + WB13-05 diff quotepath/added_lines 口径
    （第 4 步批）。"""

    DOC = "WB13-01（P2·已修）\nWB13-01（P2·已修）\n"

    def test_wb13_03_copy_only_external_excluded_by_fingerprint(self):
        """同文副本换目录喂回（路径与裁定期文档不同源）——内容指纹排除后
        external=0，落文自证缺口必须显式出账。"""
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            doc = Path(d1) / "doc.md"
            doc.write_text(self.DOC, encoding="utf-8")
            (Path(d2) / "copy.md").write_text(self.DOC, encoding="utf-8")
            env = engine.run_verification(
                [self.DOC], [], code_root=Path(d2), tests_dir=None,
                evidence_roots=[Path(d2)], doc_paths=[doc])
            gaps = env["findings"]["self_evidence_gaps"]
            self.assertTrue(gaps, "同文副本充当唯一落文面必须出缺口")
            self.assertTrue(all(g["external_count"] == 0 for g in gaps))

    def test_wb13_03_distinct_evidence_still_counts(self):
        """对照：异文落文面命中 → external≥1，不出缺口（不误伤）。"""
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            doc = Path(d1) / "doc.md"
            doc.write_text(self.DOC, encoding="utf-8")
            (Path(d2) / "ledger.md").write_text(
                "台账：WB13-01（P2·已修）\n", encoding="utf-8")
            env = engine.run_verification(
                [self.DOC], [], code_root=Path(d2), tests_dir=None,
                evidence_roots=[Path(d2)], doc_paths=[doc])
            self.assertEqual(env["findings"]["self_evidence_gaps"], [])

    def test_wb13_05_quotepath_header_path_resolved(self):
        """WB13-05：`+++"b/docs/\346.."` 引号形态解析为真实路径——非 ASCII
        路径 .py 新增行不再整文件漏扫。"""
        dequoted = engine._dequote_diff_path('"b/docs/\\346\\226\\207.py"')
        self.assertEqual(dequoted, "b/docs/文.py")
        scan = engine.diff_scan_section(
            '+++ "b/docs/\\346\\226\\207.py"\n+import subprocess\n'
            "+ok = 1\n", [])
        self.assertEqual(scan["added_lines"], 2)

    def test_wb13_05_plain_header_unchanged(self):
        """普通形态不受去引号影响；added_lines 口径=仅 .py 新增行。"""
        scan = engine.diff_scan_section(
            "+++ b/docs/x.py\n+import subprocess\n"
            "+++ b/docs/x.md\n+not counted\n", [])
        self.assertEqual(scan["added_lines"], 1)
        self.assertEqual(
            engine._dequote_diff_path("docs/x.py"), "docs/x.py")


class TestFV1201(unittest.TestCase):
    """FV12-01：added_lines 只计生产面行（tests 行不计入任何指标）。"""

    def test_added_lines_excludes_test_files(self):
        diff = ("+++ b/src/bad.py\n"
                "+raise ValueError('生产红')\n"
                "+++ b/tests/test_bad.py\n"
                "+raise ValueError('测试教学')\n")
        scan = engine.diff_scan_section(diff, [])
        self.assertEqual(scan["added_lines"], 1)  # tests 行不计
        self.assertEqual(len(scan["new_violations"]), 1)
        self.assertIn("FV12-01", scan["added_lines_scope"])


# 双审 R2【P1】：main 守卫移至文件末尾（TestTK0044CliContract 之后）——
# 9eb0e7c 曾把守卫插在本类之前，直跑 `python3 test_engine.py` 只收集 53 例，
# 新增 3 例 CLI 契约回归不可达（同族缺陷当场复发）。文件末尾只允许出现
# 这一处守卫；新增测试类一律加在守卫之前。

class TestTK0044CliContract(unittest.TestCase):
    """0044④⑤：CLI 输入契约——文件缺失归 exit 2（不裸 FileNotFoundError
    exit 1）；错误行走 stderr，stdout 不出不合 schema 的 JSON。"""

    def test_missing_subjects_file_exit_2(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = engine.main(["--subjects-file", "/nonexistent/s.txt"])
        self.assertEqual(rc, 2)
        self.assertIn("不可读", err.getvalue())

    def test_missing_diff_file_exit_2_stderr_no_stdout_json(self):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = engine.main(["--diff-file", "/nonexistent/d.diff"])
        self.assertEqual(rc, 2)
        self.assertEqual(out.getvalue().strip(), "")  # stdout 干净
        self.assertIn("不可读", err.getvalue())

    def test_non_utf8_subjects_file_exit_2(self):
        """双审 R1 P2-1：--subjects-file 非 UTF-8 → 契约异常 exit 2，不裸
        UnicodeDecodeError traceback（与 --doc 同型）。"""
        import contextlib
        import io
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.txt"
            p.write_bytes(b"\xff\xfe invalid utf-8 \xff")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = engine.main(["--subjects-file", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("不可读", err.getvalue())


if __name__ == "__main__":
    unittest.main()
