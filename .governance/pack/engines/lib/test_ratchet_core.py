"""ratchet_core 验收测试（DOC-031 §7 第 1 步，C-04 判据点名）。

运行（两种方式均已实跑通过）：
  python3 -m unittest discover engines/lib -p "test_*.py"
  python3 -m unittest engines.lib.test_ratchet_core
环境跳过声明：全部测试类使用 tempfile 自建夹具，不依赖 git/网络/PyYAML
——**零 skip，全部在 worktree 环境实跑**（并发 CAS 测试在
test_gate_contract，非 POSIX 的 skip 声明见该文件）。
"""
import json
import tempfile
import unittest
from pathlib import Path

try:  # 包模式（engines.lib.test_ratchet_core）
    from engines.lib import gate_contract as gc
    from engines.lib import ratchet_core as rc
except ImportError:  # discover 平铺模式
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_contract as gc
    import ratchet_core as rc


def _baseline_doc(probe="p1", baseline=3, curated=False):
    return {"schema_version": 1,
            "recorded_at": "2026-10-07T00:00:00Z",
            "probes": {probe: {"baseline": baseline, "curated": curated}}}


class TestBaselineLoading(unittest.TestCase):
    """基线装载：损坏/缺失/schema 不合 → error 语义。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = Path(self.dir) / "baseline.json"

    def test_missing_baseline_is_error_semantics(self):
        with self.assertRaises(rc.BaselineError):
            rc.load_baseline(self.path)

    def test_corrupt_baseline_is_error_semantics(self):
        self.path.write_text("{oops")
        with self.assertRaises(rc.BaselineError):
            rc.load_baseline(self.path)

    def test_schema_mismatch_is_error_semantics(self):
        self.path.write_text('{"foo": 1}')
        with self.assertRaises(rc.BaselineError):
            rc.load_baseline(self.path)
        self.path.write_text('{"probes": {"p1": {}}}')
        with self.assertRaises(rc.BaselineError):
            rc.load_baseline(self.path)

    def test_valid_baseline_loads(self):
        self.path.write_text(json.dumps(_baseline_doc()))
        doc = rc.load_baseline(self.path)
        self.assertEqual(doc["probes"]["p1"]["baseline"], 3)


class TestCompareSemantics(unittest.TestCase):
    """比对：count / set 双语义（含 shrink-required 合法下降、类型收紧）。"""

    def test_count_fail_on_increase(self):
        self.assertEqual(rc.compare_dim("d", "count", 5, 3)["verdict"], "fail")

    def test_count_pass_on_equal(self):
        self.assertEqual(rc.compare_dim("d", "count", 3, 3)["verdict"], "pass")

    def test_count_shrink_required_on_decrease(self):
        self.assertEqual(rc.compare_dim("d", "count", 1, 3)["verdict"],
                         "shrink-required")

    def test_count_requires_int_rejects_bool(self):
        """B2-03：count 语义 `type(x) is int`——bool 是 int 子类，必须拒。"""
        for bad_cur, bad_base in ((True, 3), (3, True), ("5", 3), (3, 5.0)):
            with self.assertRaises(gc.ContractError):
                rc.compare_dim("d", "count", bad_cur, bad_base)

    def test_dim_output_is_closed_four_keys(self):
        d = rc.compare_dim("d", "count", 1, 3)
        self.assertEqual(set(d), set(gc.DIM_FIELDS))

    def test_set_fail_on_new_items(self):
        self.assertEqual(rc.compare_dim("d", "set", ["a", "b"],
                                        ["a"])["verdict"], "fail")

    def test_set_shrink_required_on_gone_items(self):
        self.assertEqual(rc.compare_dim("d", "set", ["a"],
                                        ["a", "b"])["verdict"],
                         "shrink-required")

    def test_set_pass_on_equal_sets(self):
        self.assertEqual(rc.compare_dim("d", "set", ["b", "a"],
                                        ["a", "b"])["verdict"], "pass")

    def test_set_rejects_non_list(self):
        """A2-07：set 语义拒非 list/tuple（str 可迭代但属类型误用）。"""
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", "abc", ["a"])
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", ["a"], "abc")
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", {"a"}, ["a"])

    def test_set_rejects_unhashable_elements(self):
        """WB2-01：不可哈希元素（如 [dict]）裸 TypeError 收进契约异常。"""
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", [{"a": 1}], ["a"])
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", ["a"], [{"b": 2}])
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "set", [["x"]], ["a"])

    def test_unknown_semantics_rejected(self):
        with self.assertRaises(gc.ContractError):
            rc.compare_dim("d", "regex", 1, 1)

    def test_aggregate_takes_strictest(self):
        self.assertEqual(rc.aggregate_verdict(
            ["pass", "shrink-required", "fail"]), "fail")
        self.assertEqual(rc.aggregate_verdict(["fail", "error"]), "error")
        self.assertEqual(rc.aggregate_verdict(["shrink-required"]),
                         "shrink-required")
        with self.assertRaises(gc.ContractError):
            rc.aggregate_verdict([])


class TestRecordOnlyDown(unittest.TestCase):
    """--record 只准降：上调拒绝（count 与 set 双口径）。"""

    def test_count_raise_refused(self):
        with self.assertRaises(rc.RefuseRaise):
            rc.check_record_allowed(3, 5, "count")

    def test_count_lower_allowed(self):
        rc.check_record_allowed(3, 2, "count")

    def test_set_new_items_refused(self):
        with self.assertRaises(rc.RefuseRaise):
            rc.check_record_allowed(["a"], ["a", "b"], "set")

    def test_set_subset_allowed(self):
        rc.check_record_allowed(["a", "b"], ["a"], "set")

    def test_set_bad_shape_is_contract_error(self):
        with self.assertRaises(gc.ContractError):
            rc.check_record_allowed(["a"], "abc", "set")


class TestRecordAtomicAndLock(unittest.TestCase):
    """--record 原子写 + flock CAS 乐观锁冲突 + curated 设防。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = Path(self.dir) / "baseline.json"
        self.T0 = "2026-10-07T00:00:00Z"
        self.path.write_text(json.dumps(_baseline_doc()))
        self.doc = rc.load_baseline(self.path)

    def test_record_lower_writes_and_refreshes_lock(self):
        new = rc.record_baseline(self.path, self.doc, "p1", 1, "count",
                                 expected_recorded_at=self.T0)
        self.assertEqual(new["probes"]["p1"]["baseline"], 1)
        on_disk = rc.load_baseline(self.path)
        self.assertEqual(on_disk["probes"]["p1"]["baseline"], 1)
        self.assertNotEqual(on_disk["recorded_at"], self.T0)
        self.assertEqual([p.name for p in Path(self.dir).iterdir()
                          if p.suffix == ".tmp"], [])  # 无 tmp 残留

    def test_record_lock_value_is_globally_unique(self):
        rc.record_baseline(self.path, self.doc, "p1", 2, "count",
                           expected_recorded_at=self.T0)
        first = rc.load_baseline(self.path)["recorded_at"]
        doc2 = rc.load_baseline(self.path)
        rc.record_baseline(self.path, doc2, "p1", 1, "count",
                           expected_recorded_at=first)
        second = rc.load_baseline(self.path)["recorded_at"]
        self.assertNotEqual(first, second)  # 微秒+uuid4 唯一（A2-02）

    def test_stale_writer_rejected_after_concurrent_write(self):
        """A2-02 陈旧写者攻击：装载后他人已写 → 锁值变化 → 必拒。"""
        rc.record_baseline(self.path, self.doc, "p1", 2, "count",
                           expected_recorded_at=self.T0)
        with self.assertRaises(gc.LockConflict):
            rc.record_baseline(self.path, self.doc, "p1", 1, "count",
                               expected_recorded_at=self.T0)

    def test_record_conflict_exits_2_semantics(self):
        # 装载后他人已写（recorded_at 变了）→ LockConflict → 引擎归 exit 2
        rc.record_baseline(self.path, self.doc, "p1", 2, "count",
                           expected_recorded_at=self.T0)
        with self.assertRaises(gc.LockConflict):
            rc.record_baseline(self.path, self.doc, "p1", 1, "count",
                               expected_recorded_at=self.T0)

    def test_record_raise_refused_without_write(self):
        with self.assertRaises(rc.RefuseRaise):
            rc.record_baseline(self.path, self.doc, "p1", 9, "count",
                               expected_recorded_at=self.T0)
        self.assertEqual(rc.load_baseline(self.path)["probes"]["p1"]
                         ["baseline"], 3)

    def test_record_unknown_probe_is_contract_error(self):
        """A2-07：未知 probe 收进 ContractError（原 KeyError 裸抛）。"""
        with self.assertRaises(gc.ContractError):
            rc.record_baseline(self.path, self.doc, "nope", 1, "count",
                               expected_recorded_at=self.T0)

    def test_record_curated_probe_forbidden(self):
        """B2-07：curated 基线禁引擎写盘（dead_code 人工口径）。"""
        curated_path = Path(self.dir) / "curated.json"
        curated_path.write_text(json.dumps(
            _baseline_doc(probe="dead_code", curated=True)))
        doc = rc.load_baseline(curated_path)
        with self.assertRaises(gc.ContractError):
            rc.record_baseline(curated_path, doc, "dead_code", [], "set",
                               expected_recorded_at=doc["recorded_at"])
        # 盘上未被改写（仍是装载时的原值）
        self.assertEqual(rc.load_baseline(curated_path)["probes"]["dead_code"]
                         ["baseline"], 3)

    def test_non_str_semantics_is_contract_error(self):
        """WB3-03：semantics 非 str（如 list）→ ContractError，不裸 TypeError。"""
        for bad in (["count"], None, 1):
            with self.assertRaises(gc.ContractError):
                rc.compare_dim("d", bad, 1, 1)
            with self.assertRaises(gc.ContractError):
                rc.check_record_allowed(1, 2, bad)

    def test_set_refuse_raise_mixed_type_elements(self):
        """WB3-04：混合类型新增元素不再 sorted 裸 TypeError。"""
        with self.assertRaises(rc.RefuseRaise):
            rc.check_record_allowed(["a"], ["a", 1, ("t",), b"x"], "set")

    def test_mapping_baseline_dimwise_record(self):
        """WB3-01：映射形态基线（维名→值）逐维只准降 + 合并写回。"""
        map_path = Path(self.dir) / "map.json"
        map_path.write_text(json.dumps({
            "schema_version": 1, "recorded_at": self.T0,
            "probes": {"line_count": {"baseline": {"a.cs": 10, "b.cs": 5},
                                      "curated": False}}}))
        doc = rc.load_baseline(map_path)
        new = rc.record_baseline(map_path, doc, "line_count",
                                 {"a.cs": 7}, "count",
                                 expected_recorded_at=self.T0)
        # 降维写回 + 未提及维原样保留
        self.assertEqual(new["probes"]["line_count"]["baseline"],
                         {"a.cs": 7, "b.cs": 5})
        # 上调单维 → RefuseRaise
        doc2 = rc.load_baseline(map_path)
        with self.assertRaises(rc.RefuseRaise):
            rc.record_baseline(map_path, doc2, "line_count",
                               {"b.cs": 9}, "count",
                               expected_recorded_at=doc2["recorded_at"])
        # 新增维 → RefuseRaise（新维=上调）
        doc3 = rc.load_baseline(map_path)
        with self.assertRaises(rc.RefuseRaise):
            rc.record_baseline(map_path, doc3, "line_count",
                               {"c.cs": 1}, "count",
                               expected_recorded_at=doc3["recorded_at"])
        # 非 dict → ContractError
        with self.assertRaises(gc.ContractError):
            rc.record_baseline(map_path, doc3, "line_count", 5, "count",
                               expected_recorded_at=doc3["recorded_at"])

    def test_mapping_str_dim_snapshot_update_allowed(self):
        """WB3-01：golden_file 型 str 维=快照更新语义，--record 允许改写。"""
        map_path = Path(self.dir) / "snap.json"
        map_path.write_text(json.dumps({
            "schema_version": 1, "recorded_at": self.T0,
            "probes": {"golden_file": {"baseline": {"g1": "aaa"},
                                       "curated": False}}}))
        doc = rc.load_baseline(map_path)
        new = rc.record_baseline(map_path, doc, "golden_file",
                                 {"g1": "bbb"}, "set",
                                 expected_recorded_at=self.T0)
        self.assertEqual(new["probes"]["golden_file"]["baseline"],
                         {"g1": "bbb"})

    def test_mapping_str_dim_empty_new_value_rejected(self):
        """WB4-05：str 维新值须非空 str——dict 覆写禁静默改坏基线形态。"""
        map_path = Path(self.dir) / "snap.json"
        map_path.write_text(json.dumps({
            "schema_version": 1, "recorded_at": self.T0,
            "probes": {"golden_file": {"baseline": {"g1": "aaa"},
                                       "curated": False}}}))
        doc = rc.load_baseline(map_path)
        for bad in ("", None, 5):
            with self.assertRaises(gc.ContractError):
                rc.record_baseline(map_path, doc, "golden_file",
                                   {"g1": bad}, "set",
                                   expected_recorded_at=doc["recorded_at"])
        # 盘上未被改写
        self.assertEqual(rc.load_baseline(map_path)["probes"]["golden_file"]
                         ["baseline"]["g1"], "aaa")

    def test_record_non_dict_probe_entry_rejected(self):
        """WB4-06：probe 条目非 dict → 装载即拒；绕过装载直调也拒。"""
        bad_path = Path(self.dir) / "badshape.json"
        bad_path.write_text(json.dumps({
            "schema_version": 1, "recorded_at": self.T0,
            "probes": {"p1": 3}}))
        with self.assertRaises(rc.BaselineError):
            rc.load_baseline(bad_path)
        doc = json.loads(bad_path.read_text())
        with self.assertRaises(gc.ContractError):
            rc.record_baseline(bad_path, doc, "p1", 1, "count",
                               expected_recorded_at=self.T0)

    def test_mapping_path_semantics_param_still_validated(self):
        """WB4-06：映射路径 semantics 形参仍过 SEMANTICS 校验。"""
        map_path = Path(self.dir) / "map.json"
        map_path.write_text(json.dumps({
            "schema_version": 1, "recorded_at": self.T0,
            "probes": {"line_count": {"baseline": {"a": 1},
                                      "curated": False}}}))
        doc = rc.load_baseline(map_path)
        with self.assertRaises(gc.ContractError):
            rc.record_baseline(map_path, doc, "line_count", {"a": 0},
                               ["count"],
                               expected_recorded_at=doc["recorded_at"])


class TestLibImportDiscipline(unittest.TestCase):
    """A2-04：白名单制 import 纪律（实现见 testsupport，本文件为内核侧断言）。"""

    def test_no_domain_imports(self):
        try:
            from engines.lib import testsupport as ts
        except ImportError:
            import testsupport as ts
        ts.assert_lib_imports_clean(Path(rc.__file__))


class TestRecordNoLockValue(unittest.TestCase):
    """TK-sharpautocode-0017 C4：无锁值基线 --record 明确拒绝。

    旧路径落到 atomic_write_json 的通用 CAS 文案（未指向根因）；C4 在
    record_baseline 内前置拦，文案明示「缺 recorded_at 锁值」。
    """

    def test_record_baseline_no_lock_value_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "baseline.json"
            p.write_text(json.dumps({"probes": {"p1": {"baseline": 3}}}),
                         encoding="utf-8")
            doc = rc.load_baseline(p)
            with self.assertRaises(gc.ContractError) as cm:
                rc.record_baseline(p, doc, "p1", 2, "count",
                                   expected_recorded_at=None)
            self.assertIn("缺 recorded_at 锁值", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
