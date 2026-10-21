"""test_engine — 域②sentinel 架构收编验收测试（DOC-031 §7 第 4 步）。

架构断言面：①Registry 1:1（check_id/ledger_row 双唯一）；②零屏蔽裁决
（未豁免 fail→verdict fail；allowlisted 可见不计红；检查器缺席→红）；
③allowlist 三必填（reason/added_by/expires，过期即响亮失败）；④fail 必
附 flag/disposition。P1-P14 项目数据不搬——检查器全为测试注入。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:  # 包模式
    from engines.lib import boundary as bd
    from engines.lib import gate_contract as gc
    from engines.sentinel import engine as se
except ImportError:  # discover 平铺模式
    from engines.lib import boundary as bd
    from engines.lib import gate_contract as gc
    from engines.sentinel import engine as se


def _spec(cid="S-01", row="P1", mode="auto"):
    def fn(ctx):
        return se.CheckResult(cid, row, ctx)
    return se.CheckSpec(cid, row, mode, "测试检查器", fn)


def _reg(*specs):
    return se.Registry(tuple(specs))


def _pass(cid="S-01", row="P1"):
    return se.CheckResult(cid, row, "pass", ("count=0",))


def _fail(cid="S-01", row="P1", path="src/a.py"):
    return se.CheckResult(cid, row, "fail", (f"{path}:3 危险形态",),
                          "失效标志原文", "对照台账核实→登记或修复")


class TestRegistryOneToOne(unittest.TestCase):
    """架构①：台账行↔检查器 1:1。"""

    def test_valid_registry(self):
        r = _reg(_spec(), _spec("S-02", "P2"))
        self.assertEqual(r.known_checks, {"S-01", "S-02"})

    def test_duplicate_check_id_rejected(self):
        with self.assertRaises(gc.ContractError):
            _reg(_spec(), _spec())

    def test_duplicate_ledger_row_rejected(self):
        """一行两检查器 = 1:1 破坏，红（mimosa 架构核心不变量）。"""
        with self.assertRaises(gc.ContractError) as cm:
            _reg(_spec("S-01", "P1"), _spec("S-02", "P1"))
        self.assertIn("1:1", str(cm.exception))

    def test_bad_mode_rejected(self):
        with self.assertRaises(gc.ContractError):
            _reg(se.CheckSpec("S-01", "P1", "semi", "d", lambda c: None))


class TestZeroShieldAdjudication(unittest.TestCase):
    """架构②：零屏蔽裁决。"""

    def _adj(self, results, entries=()):
        reg = _reg(_spec(), _spec("S-02", "P2"))
        al = se.Allowlist(tuple(
            se.AllowEntry(e.get("check", "S-01"), e.get("path", "src/a.py"),
                          "理由", "登记人", None, i + 1)
            for i, e in enumerate(entries)))
        return se.adjudicate(reg, results, al)

    def test_fail_without_allowlist_is_fail(self):
        env = self._adj([_fail(), _pass("S-02", "P2")])
        self.assertEqual(env["report"]["verdict"], "fail")
        self.assertEqual(env["report"]["dims"][0]["current"], 1)
        self.assertEqual(env["results"][0].status, "fail")  # 输出可见不吞

    def test_allowlisted_fail_visible_not_red(self):
        env = self._adj([_fail(), _pass("S-02", "P2")],
                        [{"check": "S-01", "path": "src/a.py"}])
        self.assertEqual(env["report"]["verdict"], "pass")
        self.assertEqual(env["results"][0].status, "fail")  # allowlisted 可见

    def test_all_pass(self):
        env = self._adj([_pass(), _pass("S-02", "P2")])
        self.assertEqual(env["report"]["verdict"], "pass")

    def test_missing_checker_is_red(self):
        """检查器缺席（Registry 声明未运行）→ registry_coverage 红。"""
        env = self._adj([_pass()])
        dims = {d["name"]: d for d in env["report"]["dims"]}
        self.assertEqual(dims["registry_coverage"]["verdict"], "fail")
        self.assertEqual(env["report"]["verdict"], "fail")

    def test_manual_status_not_red(self):
        """manual 状态透传不计红（人工清单由台账复核，非机械豁免）。"""
        env = self._adj([se.CheckResult("S-01", "P1", "manual", ("清单",)),
                         _pass("S-02", "P2")])
        self.assertEqual(env["report"]["verdict"], "pass")


class TestAllowlist(unittest.TestCase):
    """架构③：显式 allowlist（理由/登记人/到期）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.reg = _reg(_spec())
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "a.py").write_text("x=1\n", encoding="utf-8")

    def _write(self, payload) -> Path:
        p = self.tmp / "al.json"
        p.write_text(json.dumps(payload, ensure_ascii=False),
                     encoding="utf-8")
        return p

    def _al(self, **over) -> dict:
        e = {"check": "S-01", "path": "src/a.py", "reason": "台账行引用",
             "added_by": "登记人", "expires": None}
        e.update(over)
        return {"schemaVersion": "sentinel-allowlist/v1", "entries": [e]}

    def test_load_ok(self):
        al = se.load_allowlist(self._write(self._al()), self.reg,
                               root=self.tmp)
        self.assertEqual(len(al.entries), 1)

    def test_missing_file_loud(self):
        with self.assertRaises(gc.ContractError) as cm:
            se.load_allowlist(self.tmp / "none.json", self.reg)
        self.assertIn("禁止静默", str(cm.exception))

    def test_reason_required(self):
        p = self._write(self._al(reason=" "))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_added_by_required(self):
        p = self._write(self._al(added_by=""))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_unknown_check_rejected(self):
        p = self._write(self._al(check="S-99"))
        with self.assertRaises(gc.ContractError) as cm:
            se.load_allowlist(p, self.reg)
        self.assertIn("未知", str(cm.exception))

    def test_expired_is_loud_failure(self):
        """到期即响亮失败（过期条目整个门禁断电——登记人复审续期）。"""
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        p = self._write(self._al(expires=yesterday))
        with self.assertRaises(gc.ContractError) as cm:
            se.load_allowlist(p, self.reg, root=self.tmp)
        self.assertIn("已过期", str(cm.exception))

    def test_bad_date_rejected(self):
        p = self._write(self._al(expires="2026-13-99"))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_path_must_exist_in_root(self):
        p = self._write(self._al(path="src/ghost.py"))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg, root=self.tmp)

    def test_schema_version_enforced(self):
        p = self._write({"schemaVersion": "other/v2", "entries": []})
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_expiring_warnings_window(self):
        soon = (date.today() + timedelta(days=3)).isoformat()
        al = se.load_allowlist(self._write(self._al(expires=soon)),
                               self.reg, root=self.tmp)
        w = se.collect_expiring_warnings(al, 7)
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["days_left"], 3)
        self.assertEqual(se.collect_expiring_warnings(al, 1), [])

    def test_negative_days_rejected(self):
        al = se.Allowlist(())
        with self.assertRaises(gc.ContractError):
            se.collect_expiring_warnings(al, -1)

    def test_expiring_warnings_bad_date_rejected(self):
        """I-079②：扫描腿不得裸 `ValueError`——非法日期即 ContractError。

        载入腿（`load_allowlist`）已校验日期，但 `Allowlist` 可被直接
        构造（内存态/其它构造路径），扫描腿须自带判据，fail-loud 同源。
        """
        al = se.Allowlist((se.AllowEntry(
            "S-01", "src/a.py", "reason", "owner", "2026-13-99", 0),))
        with self.assertRaises(gc.ContractError) as cm:
            se.collect_expiring_warnings(al, 30)
        self.assertIn("非法日期", str(cm.exception))

    def test_expiring_non_str_expires_is_contract_error(self):
        """I-093：扫描腿非 str `expires`（123/1.5/`b".."`/list）不许裸 `TypeError`。

        赋值型边界例（T5 组）：与载入腿 `load_allowlist` 的
        `isinstance(expires, str)` 守卫同源——`Allowlist` 可被直接构造
        （内存态/其它构造路径），扫描腿必须自带同一判据面；
        空串/纯空白为 str 形态，走 `ValueError` 腿同样归 `ContractError`。
        """
        for bad in (123, 1.5, b"..", ["2026-10-01"], "", "  "):
            with self.subTest(expires=bad):
                al = se.Allowlist((se.AllowEntry(
                    "S-01", "src/a.py", "reason", "owner", bad, 0),))
                with self.assertRaises(gc.ContractError) as cm:
                    se.collect_expiring_warnings(al, 30)
                self.assertIn("expires", str(cm.exception))


class TestRunner(unittest.TestCase):
    """Template Method：逐 spec 执行 + fail 必附 flag/disposition。"""

    def test_identity_mismatch_rejected(self):
        rogue = se.CheckResult("S-XX", "P9", "pass")
        reg = _reg(se.CheckSpec("S-01", "P1", "auto", "d",
                                lambda c: rogue))
        with self.assertRaises(gc.ContractError):
            se.run(reg, None, se.Allowlist(()))

    def test_fail_without_flag_rejected(self):
        bad = se.CheckSpec("S-01", "P1", "auto", "d", lambda c:
                           se.CheckResult("S-01", "P1", "fail", ("x",)))
        with self.assertRaises(gc.ContractError) as cm:
            se.run(_reg(bad), None, se.Allowlist(()))
        self.assertIn("flag_triggered", str(cm.exception))

    def test_non_checkresult_rejected(self):
        bad = se.CheckSpec("S-01", "P1", "auto", "d", lambda c: "pass")
        with self.assertRaises(gc.ContractError):
            se.run(_reg(bad), None, se.Allowlist(()))

    def test_run_end_to_end_report_valid(self):
        good = se.CheckSpec("S-01", "P1", "auto", "d", lambda c: _pass())
        env = se.run(_reg(good), None, se.Allowlist(()))
        gc.validate_report(env["report"])


class TestBoundary(unittest.TestCase):
    """边界 fixture 抽测：坏输入只许 ContractError（禁裸 ValueError）。"""

    def test_bad_scalars_rejected(self):
        """results 位坏输入（非 CheckResult 序列成员）不许裸 AttributeError。"""
        reg = _reg(_spec())
        for label, v in bd.bad_scalars():
            with self.assertRaises(gc.ContractError, msg=label):
                se.adjudicate(reg, [v], se.Allowlist(()))


if __name__ == "__main__":
    unittest.main()


class TestCoverageRound4(unittest.TestCase):
    """第 4 步覆盖率收口：allowlist/裁决分支逐支驱动。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "a.py").write_text("x=1\n", encoding="utf-8")
        self.reg = _reg(_spec())

    def _write_raw(self, text: str) -> Path:
        p = self.tmp / "al.json"
        p.write_text(text, encoding="utf-8")
        return p

    def test_allowlist_json_corrupt(self):
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(self._write_raw("{broken"), self.reg)

    def test_allowlist_unreadable_oserror(self):
        p = self._write_raw("{}")
        p.chmod(0o000)
        try:
            with self.assertRaises(gc.ContractError):
                se.load_allowlist(p, self.reg)
        finally:
            p.chmod(0o644)

    def test_allowlist_non_utf8(self):
        p = self.tmp / "al16.json"
        p.write_bytes(b"\xff\xfe{\x00}\x00")  # UTF-16 BOM——非 UTF-8
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_entries_not_list_and_entry_not_dict(self):
        p = self._write_raw(json.dumps(
            {"schemaVersion": "sentinel-allowlist/v1", "entries": "x"}))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)
        p = self._write_raw(json.dumps(
            {"schemaVersion": "sentinel-allowlist/v1", "entries": ["x"]}))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_path_missing_and_expires_non_string(self):
        base = {"schemaVersion": "sentinel-allowlist/v1"}
        p = self._write_raw(json.dumps(
            {**base, "entries": [{"check": "S-01", "path": " "}]}))
        with self.assertRaises(gc.ContractError) as cm:
            se.load_allowlist(p, self.reg)
        self.assertIn("path 缺失", str(cm.exception))
        p = self._write_raw(json.dumps(
            {**base, "entries": [{"check": "S-01", "path": "src/a.py",
                                  "reason": "r", "added_by": "b",
                                  "expires": 7}]}))
        with self.assertRaises(gc.ContractError):
            se.load_allowlist(p, self.reg)

    def test_allowlist_match_no_hit_and_result_path_fallback(self):
        """match 全表未命中 → None；fail 证据无路径锚 → 回退 check_id。"""
        al = se.Allowlist((se.AllowEntry("S-01", "other.py", "r", "b",
                                         None, 1),))
        self.assertIsNone(al.match("S-01", "src/a.py"))
        r = se.CheckResult("S-01", "P1", "fail", ("无路径证据",), "f", "d")
        self.assertEqual(se._result_path(r), "S-01")
        r2 = se.CheckResult("S-01", "P1", "fail", ("docs/n.md:2 x",),
                            "f", "d")
        self.assertEqual(se._result_path(r2), "docs/n.md")

    def test_registry_blank_identity_rejected(self):
        with self.assertRaises(gc.ContractError):
            _reg(se.CheckSpec(" ", "P1", "auto", "d", lambda c: None))

    def test_no_expiry_entry_skips_warning(self):
        al = se.Allowlist((se.AllowEntry("S-01", "src/a.py", "r", "b",
                                         None, 1),))
        self.assertEqual(se.collect_expiring_warnings(al, 30), [])


if __name__ == "__main__":
    unittest.main()


class TestExplicitSchemaVersion(unittest.TestCase):
    def test_explicit_schema_version_accepted(self):
        """schema_version 显式传入（非缺省分支）：合法值正常装载。"""
        tmp = Path(tempfile.mkdtemp())
        p = tmp / "al.json"
        p.write_text(json.dumps(
            {"schemaVersion": "custom/v9", "entries": []}),
            encoding="utf-8")
        al = se.load_allowlist(p, _reg(_spec()),
                               schema_version="custom/v9")
        self.assertEqual(al.entries, ())
