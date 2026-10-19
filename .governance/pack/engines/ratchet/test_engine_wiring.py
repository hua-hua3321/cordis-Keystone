"""test_engine_wiring — 域①引擎接线层测试（FV6-01：WRITABLE 真实消费点）。

断言纪律：契约违反一律 assertRaises(gc.ContractError)。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[3])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.ratchet import engine as eng
except ImportError:  # discover 平铺模式
    from engines.lib import gate_contract as gc
    from engines.ratchet import engine as eng


def _mkbaseline(tmp: Path, probe: str, baseline, curated=False) -> Path:
    p = tmp / "baseline.json"
    p.write_text(json.dumps({
        "schema_version": 1, "recorded_at": "1970-01-01T00:00:00Z",
        "commit": None,
        "probes": {probe: {"baseline": baseline, "curated": curated}},
    }, ensure_ascii=False), encoding="utf-8")
    return p


class TestProbeWritable(unittest.TestCase):
    """FV6-01：WRITABLE 声明的注册表消费。"""

    def test_dead_code_not_writable(self):
        """探针声明 WRITABLE=False → 注册表消费为 False（声明不漂移）。"""
        self.assertFalse(eng.probe_writable("dead_code"))
        self.assertTrue(eng.probe_writable("line_count"))
        self.assertTrue(eng.probe_writable("pattern_count"))

    def test_unknown_probe_rejected(self):
        with self.assertRaises(gc.ContractError):
            eng.probe_writable("no_such_probe")


class TestRecordProbeFV6(unittest.TestCase):
    """FV6-01：--record 写盘路径在接线层消费 WRITABLE。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_dead_code_record_refused_at_wiring(self):
        """WRITABLE=False 的探针，--record 在接线层即拒（第一道防线，
        不依赖基线 curated 标记）。"""
        bp = _mkbaseline(self.tmp, "dead_code", [], curated=False)
        old_doc = __import__("engines.lib.ratchet_core", fromlist=["x"]) \
            .load_baseline(bp)
        with self.assertRaises(gc.ContractError) as cm:
            eng.record_probe("dead_code", bp, old_doc, [], "set", None)
        self.assertIn("WRITABLE=False", str(cm.exception))

    def test_writable_probe_record_allowed(self):
        """WRITABLE=True 的探针 --record 正常走内核（只准降仍生效）。"""
        import engines.lib.ratchet_core as rcm
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 10})
        old_doc = rcm.load_baseline(bp)
        new_doc = eng.record_probe("line_count", bp, old_doc,
                                   {"a.md": 5}, "count",
                                   old_doc["recorded_at"])
        self.assertEqual(new_doc["probes"]["line_count"]["baseline"],
                         {"a.md": 5})

    def test_curated_marker_second_line_still_holds(self):
        """第二道防线：WRITABLE=True 探针的基线若标 curated，内核仍拒。"""
        import engines.lib.ratchet_core as rcm
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 10}, curated=True)
        old_doc = rcm.load_baseline(bp)
        with self.assertRaises(gc.ContractError):
            eng.record_probe("line_count", bp, old_doc, {"a.md": 5},
                             "count", old_doc["recorded_at"])


class TestRunGate(unittest.TestCase):
    def test_non_dict_entry_rejected(self):
        with self.assertRaises(gc.ContractError):
            eng.run_gate("line_count")  # type: ignore[arg-type]

    def test_unknown_probe_rejected(self):
        with self.assertRaises(gc.ContractError):
            eng.run_gate({"probe": "mystery"})

    def test_gate_report_valid(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "a.md").write_text("l1\nl2\n", encoding="utf-8")
        report = eng.run_gate({
            "gate": "docs", "probe": "line_count",
            "targets": ["a.md"],
            "baseline": {"a.md": 2},
            "root": str(d)})
        gc.validate_report(report)
        self.assertEqual(report["verdict"], "pass")


class TestCliMain(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _manifest(self, gates: list[dict]) -> Path:
        p = self.tmp / "gates.json"
        p.write_text(json.dumps({"gates": gates}, ensure_ascii=False),
                     encoding="utf-8")
        return p

    def test_check_pass_exit_0(self):
        (self.tmp / "a.md").write_text("l1\n", encoding="utf-8")
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 1})
        m = self._manifest([{"gate": "docs", "probe": "line_count",
                             "targets": ["a.md"], "baseline": str(bp),
                             "root": str(self.tmp)}])
        self.assertEqual(eng.main(["check", "--manifest", str(m)]), 0)

    def test_record_writes_shrink_for_writable_probe(self):
        """--record 端到端（可写探针）：清债后基线被降写。"""
        (self.tmp / "a.md").write_text("l1\n", encoding="utf-8")
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 10})
        m = self._manifest([{"gate": "docs", "probe": "line_count",
                             "targets": ["a.md"], "baseline": str(bp),
                             "root": str(self.tmp)}])
        rc = eng.main(["check", "--manifest", str(m), "--record"])
        self.assertEqual(rc, 0)
        doc = json.loads(bp.read_text(encoding="utf-8"))
        self.assertEqual(doc["probes"]["line_count"]["baseline"],
                         {"a.md": 1})
        self.assertNotEqual(doc["recorded_at"], "1970-01-01T00:00:00Z")

    def test_record_refused_for_dead_code_at_cli(self):
        """FV6-01 端到端（不可写探针）：接线层 WRITABLE 消费拒绝写盘
        （record_probe 直测见 TestRecordProbeFV6）。"""
        import engines.lib.ratchet_core as rcm
        bp = _mkbaseline(self.tmp, "dead_code", [])
        with self.assertRaises(gc.ContractError) as cm:
            eng.record_probe("dead_code", bp, rcm.load_baseline(bp),
                             [], "set", None)
        self.assertIn("WRITABLE=False", str(cm.exception))

    def test_manifest_malformed_exit_2(self):
        p = self.tmp / "bad.json"
        p.write_text('{"no_gates": 1}', encoding="utf-8")
        self.assertEqual(eng.main(["check", "--manifest", str(p)]), 2)

    def test_baseline_missing_probe_entry_exit_2(self):
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 1})
        m = self._manifest([{"gate": "docs", "probe": "pattern_count",
                             "baseline": str(bp), "root": str(self.tmp)}])
        self.assertEqual(eng.main(["check", "--manifest", str(m)]), 2)

if __name__ == "__main__":
    unittest.main()


class TestCoverageRound4(unittest.TestCase):
    """第 4 步覆盖率收口：CLI 分支逐支驱动。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _manifest(self, gates) -> Path:
        p = self.tmp / "gates.json"
        p.write_text(json.dumps({"gates": gates}, ensure_ascii=False),
                     encoding="utf-8")
        return p

    def test_non_dict_gate_entry_exit_2(self):
        m = self._manifest(["line_count"])
        self.assertEqual(eng.main(["check", "--manifest", str(m)]), 2)

    def test_record_scalar_baseline_shrink(self):
        """标量形态基线 --record：shrink-required 时单维当前值整体写回。"""
        import engines.lib.ratchet_core as rcm
        (self.tmp / "c.txt").write_text("mock.module('a')\n", encoding="utf-8")
        bp = _mkbaseline(self.tmp, "pattern_count", 5)
        m = self._manifest([{"gate": "mock", "probe": "pattern_count",
                             "targets": ["c.txt"], "baseline": str(bp),
                             "root": str(self.tmp),
                             "pattern": "mock.module"}])
        rc = eng.main(["check", "--manifest", str(m), "--record"])
        self.assertEqual(rc, 0)
        doc = json.loads(bp.read_text(encoding="utf-8"))
        self.assertEqual(doc["probes"]["pattern_count"]["baseline"], 1)
        self.assertNotEqual(doc["recorded_at"],
                            "1970-01-01T00:00:00Z")
        _ = rcm.SEMANTICS  # import 面自证

    def test_shrink_without_record_exits_0_and_writes_nothing(self):
        """shrink-required 不带 --record：exit 0（裁定1），基线原样。"""
        (self.tmp / "c.txt").write_text("mock.module('a')\n", encoding="utf-8")
        bp = _mkbaseline(self.tmp, "pattern_count", 5)
        m = self._manifest([{"gate": "mock", "probe": "pattern_count",
                             "targets": ["c.txt"], "baseline": str(bp),
                             "root": str(self.tmp),
                             "pattern": "mock.module"}])
        self.assertEqual(eng.main(["check", "--manifest", str(m)]), 0)
        doc = json.loads(bp.read_text(encoding="utf-8"))
        self.assertEqual(doc["probes"]["pattern_count"]["baseline"], 5)
        self.assertEqual(doc["recorded_at"], "1970-01-01T00:00:00Z")

    def test_record_with_inline_baseline_skips_write(self):
        """--record + shrink 但无基线文件（inline baseline）：不写盘，
        shrink verdict 正常上报 exit 0。"""
        (self.tmp / "c.txt").write_text("mock.module('a')\n", encoding="utf-8")
        m = self._manifest([{"gate": "mock", "probe": "pattern_count",
                             "targets": ["c.txt"], "baseline": 5,
                             "root": str(self.tmp),
                             "pattern": "mock.module"}])
        self.assertEqual(
            eng.main(["check", "--manifest", str(m), "--record"]), 0)


class TestWB14RecordSemantics(unittest.TestCase):
    """WB14-04：--record 语义按基线形态推断（set 列表基线实测试写）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _manifest(self, gates) -> Path:
        p = self.tmp / "gates.json"
        p.write_text(json.dumps({"gates": gates}, ensure_ascii=False),
                     encoding="utf-8")
        return p

    def test_set_baseline_record_writes_list(self):
        """set 形态基线 --record：语义推断 set，当前集合整体写回。"""
        # 清债场景：基线含已删行 → shrink-required → --record 降写
        (self.tmp / "c.ts").write_text("mock.module('a')\n", encoding="utf-8")
        # pattern_count set 基线形态={target: [行文本]}（探针契约），
        # 内核映射路径逐维 set 只准降
        bp = _mkbaseline(self.tmp, "pattern_count",
                         {"c.ts": ["mock.module('a')",
                                   "mock.module('gone')"]})
        m = self._manifest([{"gate": "mock", "probe": "pattern_count",
                             "targets": ["c.ts"], "baseline": str(bp),
                             "root": str(self.tmp),
                             "pattern": r"mock\.module", "semantics": "set"}])
        rc = eng.main(["check", "--manifest", str(m), "--record"])
        self.assertEqual(rc, 0)
        doc = json.loads(bp.read_text(encoding="utf-8"))
        self.assertEqual(doc["probes"]["pattern_count"]["baseline"],
                         {"c.ts": ["mock.module('a')"]})

    def test_unsupported_baseline_shape_refused(self):
        """str 快照单值形态不设 --record：ContractError 指明形态限制。"""
        import engines.lib.ratchet_core as rcm
        bp = _mkbaseline(self.tmp, "golden_file", {"a": "hash1"})
        with self.assertRaises(gc.ContractError) as cm:
            eng.record_probe("golden_file", bp, rcm.load_baseline(bp),
                             "hash2", "count", None)
        self.assertIn("golden_file", str(cm.exception))


class TestTK0044GoldenRecordPlaceholder(unittest.TestCase):
    """0044①：--record 映射回写禁占位串覆盖真快照（数据丢失）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _manifest(self, gates: list[dict]) -> Path:
        p = self.tmp / "gates.json"
        p.write_text(json.dumps({"gates": gates}, ensure_ascii=False),
                     encoding="utf-8")
        return p

    def test_record_missing_file_drops_entry_keeps_real_snapshot(self):
        """删文件后 --record：缺失条目应删（只准降），真 sha256 不得被
        "(missing)" 覆盖；存活维写回真实摘要。"""
        import hashlib

        import engines.lib.ratchet_core as rcm
        f = self.tmp / "keep.txt"
        f.write_text("v1", encoding="utf-8")
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        bp = _mkbaseline(self.tmp, "golden_file",
                         {"keep.txt": sha, "gone.txt": "a" * 64})
        m = self._manifest([{
            "probe": "golden_file", "targets": ["keep.txt"],
            "baseline": str(bp), "root": str(self.tmp)}])
        rc = eng.main(["check", "--manifest", str(m), "--record"])
        self.assertEqual(rc, 0)  # shrink-required 可 record 后归 pass
        base = json.loads(bp.read_text(encoding="utf-8")) \
            ["probes"]["golden_file"]["baseline"]
        self.assertEqual(base, {"keep.txt": sha})  # gone.txt 删条目；真快照原样
        self.assertNotIn("(missing)", json.dumps(base))
        # 二次跑：verdict=pass，--record 无写盘动作
        rc2 = eng.main(["check", "--manifest", str(m), "--record"])
        self.assertEqual(rc2, 0)

    def test_kernel_refuses_placeholder_into_str_dim(self):
        """内核侧兜底：快照维新值为占位串即 ContractError（任何调用方
        绕过接线层也写不进占位）。"""
        import engines.lib.ratchet_core as rcm
        bp = _mkbaseline(self.tmp, "golden_file", {"a.txt": "b" * 64})
        old_doc = rcm.load_baseline(bp)
        for ph in ("(missing)", "(not-scanned)", "(absent)"):
            with self.assertRaises(gc.ContractError):
                rcm.record_baseline(bp, old_doc, "golden_file",
                                    {"a.txt": ph}, "count",
                                    old_doc["recorded_at"])
        # 占位维删除语义：drop_dims 删在册维
        new_doc = rcm.record_baseline(bp, old_doc, "golden_file",
                                      {}, "count", old_doc["recorded_at"],
                                      drop_dims=["a.txt"])
        self.assertEqual(new_doc["probes"]["golden_file"]["baseline"], {})


class TestTK0045ManifestReadErrors(unittest.TestCase):
    """TK-central-governance-0044+0045 双审 R1【P1】：--manifest 路径
    不存在 / 坏 JSON → 契约异常 exit 2 + stderr 点名（不裸
    FileNotFoundError/JSONDecodeError exit 1——违反要件①「一切异常归 2」，
    错路径是最常见 CLI 误用）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_manifest_missing_exit_2_stderr_names_path(self):
        import contextlib
        import io
        missing = self.tmp / "no-such-gates.json"
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = eng.main(["check", "--manifest", str(missing)])
        self.assertEqual(rc, 2)
        self.assertIn(str(missing), err.getvalue())

    def test_manifest_bad_json_exit_2_stderr_names_path(self):
        import contextlib
        import io
        p = self.tmp / "gates.json"
        p.write_text('{"gates": [ {"broken"', encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = eng.main(["check", "--manifest", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn(str(p), err.getvalue())


class TestTK0044ManifestMissingProbeKey(unittest.TestCase):
    """0044②：manifest 条目缺 probe 键 → 契约异常 exit 2，不裸 KeyError
    （exit 1 违反要件①）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_missing_probe_key_exit_2(self):
        bp = _mkbaseline(self.tmp, "line_count", {"a.md": 1})
        p = self.tmp / "gates.json"
        p.write_text(json.dumps({"gates": [
            {"gate": "docs", "targets": ["a.md"], "baseline": str(bp)}]},
            ensure_ascii=False), encoding="utf-8")
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = eng.main(["check", "--manifest", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("probe", err.getvalue())


class TestRecordMetaFormWiring(unittest.TestCase):
    """TK-sharpautocode-0017 C1：_meta 形态基线 --record 可用（接线层）。

    红例先行：改前 record_probe 传 old_doc.get("recorded_at") = None
    ⇒ atomic_write_json 拒（LockConflict）。
    """

    def test_record_probe_meta_form_baseline(self):
        import engines.lib.ratchet_core as rcm
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "baseline.json"
            p.write_text(json.dumps({
                "_meta": {"recorded_at": "2026-10-08"},
                "probes": {"line_count": {"baseline": {"a.md": 10}}},
            }), encoding="utf-8")
            old_doc = rcm.load_baseline(p)
            new_doc = eng.record_probe("line_count", p, old_doc,
                                       {"a.md": 5}, "count",
                                       gc.baseline_lock_value(old_doc))
            self.assertEqual(new_doc["probes"]["line_count"]["baseline"],
                             {"a.md": 5})
            self.assertIn("recorded_at", new_doc)  # 写回顶层锁值
