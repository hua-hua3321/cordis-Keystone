"""test_boundary — 标准边界 fixture 库验收测试（增补 B1 + C2 矩阵助手）。

消费实证口径：assert_rejects_all / assert_rejects_type_matrix 的行为
契约在此测试；探针侧消费见 engines/ratchet/probes/test_probes.py
（BoundaryMatrixIntegration 类，六探针各 ≥3 项）。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

try:  # 包模式
    from engines.lib import boundary as bd
    from engines.lib import gate_contract as gc
except ImportError:  # discover 平铺模式：bootstrap 仓根
    _ROOT = str(Path(__file__).resolve().parents[2])
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from engines.lib import boundary as bd
    from engines.lib import gate_contract as gc


class TestFixtures(unittest.TestCase):
    def test_scalars(self):
        self.assertTrue(bd.nan_value() != bd.nan_value())  # NaN 自不等
        self.assertEqual(bd.inf_value(), float("inf"))
        self.assertEqual(bd.empty_string(), "")
        self.assertFalse(bd.whitespace_only().strip())
        self.assertIn("\x00", bd.null_byte_str())
        self.assertIn("\x00", str(bd.null_byte_path()))

    def test_binary_bytes_not_utf8(self):
        with self.assertRaises(UnicodeDecodeError):
            bd.binary_bytes().decode("utf-8")

    def test_oversized_gt_1mb(self):
        self.assertGreater(len(bd.oversized_text()), 1024 * 1024)
        with self.assertRaises(gc.ContractError):
            bd.oversized_text(100)  # 口径：必须 >1MB

    def test_deep_nested_json_depth(self):
        node, d = bd.deep_nested_json(50), 0
        while isinstance(node, dict) and "n" in node:
            node, d = node["n"], d + 1
        self.assertEqual(d, 50)

    def test_symlink_pair(self):
        with tempfile.TemporaryDirectory() as t:
            link, target = bd.symlink_pair(Path(t))
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.read_text(encoding="utf-8"),
                             target.read_text(encoding="utf-8"))


class TestAssertRejectsAll(unittest.TestCase):
    def test_all_rejected_passes(self):
        bd.assert_rejects_all(
            lambda v: (_ for _ in ()).throw(gc.ContractError("拒")),
            bd.bad_scalars())

    def test_leak_listed(self):
        bad = [("坏A", "x"), ("坏B", 1)]
        with self.assertRaises(AssertionError) as cm:
            bd.assert_rejects_all(lambda v: None, bad)  # 全漏拒
        self.assertIn("坏A", str(cm.exception))
        self.assertIn("坏B", str(cm.exception))

    def test_wrong_exc_type_listed(self):
        with self.assertRaises(AssertionError) as cm:
            bd.assert_rejects_all(
                lambda v: (_ for _ in ()).throw(ValueError("异型")),
                [("坏", "x")])
        self.assertIn("异型", str(cm.exception))
        self.assertIn("ContractError", str(cm.exception))

    def test_default_bad_groups_nonempty(self):
        self.assertGreaterEqual(len(bd.bad_scalars()), 3)
        self.assertGreaterEqual(len(bd.bad_targets()), 3)
        self.assertGreaterEqual(len(bd.bad_payloads()), 3)


class TestTypeMatrix(unittest.TestCase):
    def test_valid_passes_invalid_all_rejected(self):
        def field(v):
            def run():
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise gc.ContractError(f"拒 {v!r}")
            return run
        bd.assert_rejects_type_matrix(field, lambda v: field(v), valid=3,
                                      invalid_types=("str 非空", "str 空串",
                                                     "str 纯空白", "bool",
                                                     "dict", "list", "None"))

    def test_valid_rejected_is_assertion_error(self):
        def field(v):
            def run():
                raise gc.ContractError("全部拒")
            return run
        with self.assertRaises(AssertionError) as cm:
            bd.assert_rejects_type_matrix(field, lambda v: field(v),
                                          valid=3, invalid_types=("int",))
        self.assertIn("误拒", str(cm.exception))

    def test_matrix_row_has_nine_types(self):
        self.assertEqual(len(bd._matrix_values(None)), 9)


if __name__ == "__main__":
    unittest.main()
