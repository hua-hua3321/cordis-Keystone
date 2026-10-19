"""test_family_extract — 缺陷族清单提取验收测试（DOC-031 §7 第 3a 步）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

try:  # 包模式
    from engines.lib import gate_contract as gc
    from engines.verdict_verify import family_extract as fe
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import gate_contract as gc
    from engines.verdict_verify import family_extract as fe


class TestExtractFamilies(unittest.TestCase):
    def test_numbered_with_family_and_closed(self):
        entries = fe.extract_families(
            "| R-G01 | ReDoS 静态拒绝落地 | 已修 | 2026-10-07 |\n", "doc.md")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["id"], "R-G01")
        self.assertIn("ReDoS", entries[0]["families"])
        self.assertTrue(entries[0]["closed"])

    def test_unnumbered_degradation(self):
        entries = fe.extract_families("（P1·待修）TOCTOU 竞态窗口\n")
        self.assertIsNone(entries[0]["id"])
        self.assertIn("TOCTOU", entries[0]["families"])
        self.assertFalse(entries[0]["closed"])

    def test_no_tag_line_skipped(self):
        self.assertEqual(fe.extract_families("普通叙述行，无编号无标签\n"), [])

    def test_inline_closed_word(self):
        entries = fe.extract_families("注入类问题已关闭\n")
        self.assertIn("注入", entries[0]["families"])
        self.assertTrue(entries[0]["closed"])

    def test_multi_id_line_each_entry(self):
        entries = fe.extract_families("A-1 B-2 同属异常逃逸\n")
        self.assertEqual([e["id"] for e in entries], ["A-1", "B-2"])


class TestExtractFromFile(unittest.TestCase):
    def test_missing_file_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            fe.extract_from_file(Path("/nonexistent-xyz-无.md"))

    def test_real_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ISSUES.md"
            p.write_text("## 待办\n| R-G02 | 路径逃逸 | open |\n")
            entries = fe.extract_from_file(p)
            self.assertEqual(entries[0]["source"], "ISSUES.md")
            self.assertEqual(entries[0]["id"], "R-G02")


class TestManifest(unittest.TestCase):
    def test_manifest_grouping(self):
        entries = fe.extract_families(
            "R-G01 ReDoS 已修\nR-G02 ReDoS 待修\nR-G03 注入 已关闭\n")
        m = fe.to_manifest(entries)
        self.assertEqual(m["families"]["ReDoS"], ["R-G01", "R-G02"])
        self.assertEqual(m["closed_ids"], ["R-G01", "R-G03"])
        self.assertEqual(m["open_ids"], ["R-G02"])

    def test_unnumbered_manifest_key(self):
        m = fe.to_manifest(fe.extract_families("TOCTOU 待修\n"))
        self.assertEqual(m["families"]["TOCTOU"], ["?"])
        self.assertEqual(m["open_ids"], [])


if __name__ == "__main__":
    unittest.main()
