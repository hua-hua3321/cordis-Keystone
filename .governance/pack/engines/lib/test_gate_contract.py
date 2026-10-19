"""gate_contract 验收测试（DOC-031 §7 第 1 步，C-04 判据点名）。

运行（两种方式均已实跑通过）：
  python3 -m unittest discover engines/lib -p "test_*.py"
  python3 -m unittest engines.lib.test_gate_contract

环境跳过声明（PIPELINE.md worktree 点目录教训）：仅
TestAtomicWriteAndLock 的并发 CAS 测试在非 POSIX 平台 skip（依赖 fcntl
flock）；其余全部测试类在 worktree 环境实跑。
"""
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path

try:  # 包模式（engines.lib.test_gate_contract）
    from engines.lib import gate_contract as gc
    from engines.lib import testsupport as ts
except ImportError:  # discover 平铺模式
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_contract as gc
    import testsupport as ts

POSIX = hasattr(os, "fork")


class TestExitCodes(unittest.TestCase):
    """要件①：退出码 0/1/2 常量。"""

    def test_exit_code_constants(self):
        self.assertEqual(gc.EXIT_PASS, 0)
        self.assertEqual(gc.EXIT_FAIL, 1)
        self.assertEqual(gc.EXIT_ERROR, 2)


class TestVerdictEnum(unittest.TestCase):
    """要件②：verdict 五枚举闭合。"""

    def test_five_verdicts(self):
        self.assertEqual(gc.VERDICTS, {"pass", "fail", "error",
                                       "skip", "shrink-required"})

    @staticmethod
    def _dim(name="d", verdict="pass"):
        return {"name": name, "current": 1, "baseline": 2, "verdict": verdict}

    def test_make_report_rejects_unknown_verdict(self):
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", [self._dim()], "maybe", "ref", "t")


class TestReportSchema(unittest.TestCase):
    """要件③：报告 JSON schema（dim 层与顶层同一封闭口径）。"""

    def _report(self, **kw):
        base = dict(gate="g", probe="p",
                    dims=[{"name": "d", "current": 1, "baseline": 2,
                           "verdict": "fail"}],
                    verdict="fail", baseline_ref="g@abc",
                    ts="2026-10-07T00:00:00Z",
                    contract_version=gc.CONTRACT_VERSION)
        base.update(kw)
        return base

    def _mk(self, **kw):
        """make_report 不收 contract_version（引擎恒写当前版本）；本助手
        从校验形态基座剥除该键后转交。"""
        payload = self._report(**kw)
        payload.pop("contract_version", None)
        return gc.make_report(**payload)

    def test_make_and_validate_roundtrip(self):
        r = self._mk()
        gc.validate_report(r)
        self.assertEqual(gc.render_report_line(r).count("\n"), 0)

    def test_missing_required_field_rejected(self):
        r = self._report()
        del r["baseline_ref"]
        with self.assertRaises(gc.ContractError):
            gc.validate_report(r)

    def test_unknown_field_rejected(self):
        with self.assertRaises(gc.ContractError):
            gc.validate_report(self._report(extra=1))

    def test_dim_missing_field_rejected(self):
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", [{"name": "d", "current": 1,
                                       "verdict": "pass"}],
                           "pass", "ref", "t")

    def test_dim_extra_field_rejected_closed(self):
        with self.assertRaises(gc.ContractError):
            gc.validate_report(self._report(
                dims=[{"name": "d", "current": 1, "baseline": 2,
                       "verdict": "pass", "extra": 1}]))

    def test_dim_bad_verdict_rejected(self):
        with self.assertRaises(gc.ContractError):
            gc.check_dim({"name": "d", "current": 1, "baseline": 2,
                          "verdict": "maybe"})

    def test_nan_infinity_rejected(self):
        """WB4-01：NaN/Infinity 逃逸 schema 封口。"""
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(gc.ContractError):
                gc.check_dim({"name": "d", "current": bad, "baseline": 1,
                              "verdict": "pass"})
            with self.assertRaises(gc.ContractError):
                gc.check_dim({"name": "d", "current": 1, "baseline": bad,
                              "verdict": "pass"})

    def test_render_line_strict_json_clean(self):
        """WB4-01：报告行经 strict json.loads（parse_constant 拒收）可消费。"""
        r = self._mk()
        line = gc.render_report_line(r)
        json.loads(line, parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(f"non-finite: {c}")))

    def test_version_offset_warns_not_raises(self):
        """TK-central-governance-0039①：contract_version 偏移当前已知版本
        → warnings 通道提示（不抛——前向兼容由未来解析方承接）。"""
        r = self._report(contract_version=999)
        warnings: list[str] = []
        gc.validate_report(r, warnings=warnings)
        self.assertEqual(len(warnings), 1)
        self.assertIn("999", warnings[0])
        self.assertIn(str(gc.CONTRACT_VERSION), warnings[0])
        # 当前版本不产生警告；warnings=None（缺省）行为与旧签名完全一致
        cur: list[str] = []
        gc.validate_report(self._report(), warnings=cur)
        self.assertEqual(cur, [])
        self.assertEqual(gc.validate_report(self._report()), None)

    def test_version_offset_no_warnings_arg_still_passes(self):
        """0039①：不传 warnings 的旧调用面零行为漂移（版本偏移不抛）。"""
        gc.validate_report(self._report(contract_version=999))

    def test_warnings_only_after_schema_pass(self):
        """R1 双审 P2③：warnings 追加移到 schema 校验通过之后——schema
        不合法（缺必填字段）时即使版本也偏移，也不得污染 warnings。"""
        bad = self._report(contract_version=999)
        del bad["gate"]
        warnings: list[str] = []
        with self.assertRaises(gc.ContractError):
            gc.validate_report(bad, warnings=warnings)
        self.assertEqual(warnings, [])

    def test_version_offset_bool_float_no_warning_leak(self):
        """R1 双审 P2③：布尔/浮点 contract_version 在 schema 封闭检查即拒，
        不进 warnings 探测面（探测面只服务「schema 合法但版本偏移」）。"""
        for label, bad in [("bool", True),
                           ("float", float(gc.CONTRACT_VERSION)),
                           ("float999", 999.0)]:
            warnings: list[str] = []
            with self.assertRaises(gc.ContractError, msg=label):
                gc.validate_report(self._report(contract_version=bad),
                                   warnings=warnings)
            self.assertEqual(warnings, [], label)

    def test_dim_name_must_be_nonempty(self):
        """WB4-02：dim.name 空名穿透。"""
        for bad in ("", "  ", None, 1):
            with self.assertRaises(gc.ContractError):
                gc.check_dim({"name": bad, "current": 1, "baseline": 2,
                              "verdict": "pass"})

    def test_duplicate_dim_names_rejected(self):
        """WB4-03：实判定报告 dims 同名 → 归属歧义拒。"""
        dup = [{"name": "d", "current": 1, "baseline": 0, "verdict": "fail"},
               {"name": "d", "current": 2, "baseline": 0, "verdict": "fail"}]
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", dup, "fail", "ref", "t")
        with self.assertRaises(gc.ContractError):
            gc.validate_report(self._report(dims=dup, verdict="fail"))

    def test_whitespace_only_scalar_rejected(self):
        """WB4-07：纯空白串穿透封口。"""
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", [], "error", "ref", "  ")
        with self.assertRaises(gc.ContractError):
            gc.make_skiplog_entry("g", "t", "s", "   ")

    def test_top_verdict_must_match_dims_aggregate(self):
        """WB2-02：dims 全 fail + 顶层 pass 的自相矛盾报告拒绝。"""
        fail_dims = [{"name": "d1", "current": 1, "baseline": 0,
                      "verdict": "fail"},
                     {"name": "d2", "current": 2, "baseline": 0,
                      "verdict": "fail"}]
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", fail_dims, "pass", "ref", "t")
        with self.assertRaises(gc.ContractError):
            gc.validate_report(self._report(dims=fail_dims, verdict="pass"))
        # 聚合一致（fail > shrink-required）→ 放行
        mixed = [fail_dims[0],
                 {"name": "d2", "current": 1, "baseline": 3,
                  "verdict": "shrink-required"}]
        gc.make_report("g", "p", mixed, "fail", "ref", "t")
        gc.validate_report(self._report(dims=mixed, verdict="fail"))

    def test_error_and_skip_exempt_from_aggregation(self):
        """WB2-02：error/skip 是整体语义，不参与聚合校验。"""
        fail_dims = [{"name": "d1", "current": 1, "baseline": 0,
                      "verdict": "fail"}]
        for verdict in ("error", "skip"):
            gc.make_report("g", "p", fail_dims, verdict, "ref", "t")

    def test_scalar_fields_must_be_nonempty_str(self):
        """WB2-04：gate/probe/ts 空名穿透台账归属，拒绝。"""
        with self.assertRaises(gc.ContractError):
            gc.make_report("", "p", [], "error", "ref", "t")
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "", [], "error", "ref", "t")
        with self.assertRaises(gc.ContractError):
            gc.make_report("g", "p", [], "error", "ref", "")
        with self.assertRaises(gc.ContractError):
            gc.validate_report(self._report(gate=123))

    def test_skiplog_scalar_fields_nonempty(self):
        """WB2-04：skiplog 的 gate/ts/pre_commit_sha 非空 str。"""
        for kw in ({"gate": ""}, {"ts": ""}, {"pre_commit_sha": ""},
                   {"reason": ""}, {"gate": None}):
            args = {"gate": "g", "ts": "t", "pre_commit_sha": "s",
                    "reason": "r"}
            args.update(kw)
            with self.assertRaises(gc.ContractError):
                gc.make_skiplog_entry(**args)

    def test_empty_dims_pass_forbidden(self):
        """A2-09：空门直通禁止——dims=[] 只许 error/skip。"""
        for verdict in ("pass", "fail", "shrink-required"):
            with self.assertRaises(gc.ContractError):
                gc.make_report("g", "p", [], verdict, "ref", "t")
            with self.assertRaises(gc.ContractError):
                gc.validate_report(self._report(dims=[], verdict=verdict))

    def test_empty_dims_allowed_for_error_and_skip(self):
        for verdict in ("error", "skip"):
            gc.make_report("g", "p", [], verdict, "ref", "t")

    def test_baseline_ref_is_per_gate_entry_hash(self):
        """A2-01：哈希粒度=单条 gate 条目；改无关条目不影响本 gate ref。"""
        entry = {"probe": "line_count", "targets": ["src/a.cs"]}
        ref1 = gc.make_baseline_ref("mygate", entry)
        self.assertEqual(
            ref1, f"mygate@{gc.content_hash(gc.canonical_json(entry))}")
        # 无关来源的另一份等值条目（同内容）→ ref 不变
        self.assertEqual(ref1, gc.make_baseline_ref("mygate", dict(entry)))
        # 本条目内容变 → ref 变
        changed = dict(entry, targets=["src/b.cs"])
        self.assertNotEqual(ref1, gc.make_baseline_ref("mygate", changed))
        # 键序不同、内容同 → 哈希同（canonical）
        self.assertEqual(
            gc.content_hash(gc.canonical_json(entry)),
            gc.content_hash(gc.canonical_json(
                {"targets": ["src/a.cs"], "probe": "line_count"})))


class TestExemptionSemantics(unittest.TestCase):
    """要件④：豁免语义——HOOKS_SKIP 全词精确匹配、SKIP_ALL_HOOKS 收紧、
    skip-log 必填 reason。"""

    def test_hooks_skip_exact_word_not_substring(self):
        skips = gc.parse_hook_skip("doc-governance, dotnet-build")
        self.assertEqual(skips, {"doc-governance", "dotnet-build"})
        self.assertNotIn("doc", skips)
        self.assertNotIn("doc-governance2", skips)

    def test_is_skipped_exact_match(self):
        env = {gc.HOOKS_SKIP_ENV: "gate-a"}
        self.assertTrue(gc.is_skipped("gate-a", env))
        self.assertFalse(gc.is_skipped("gate-a-2", env))
        self.assertFalse(gc.is_skipped("gate-b", env))

    def test_skip_all_hooks_only_literal_one(self):
        """FV-01：有意收紧为仅 =="1"（hook-runner 现状任意非空直通，
        第 3b 步同步收紧并记录行为差异）。"""
        self.assertTrue(gc.is_skipped("any", {gc.SKIP_ALL_HOOKS_ENV: "1"}))
        for v in ("0", "", "true", "yes", " 1"):
            self.assertFalse(gc.is_skipped("any", {gc.SKIP_ALL_HOOKS_ENV: v}))

    def test_skiplog_entry_requires_reason(self):
        with self.assertRaises(gc.ContractError):
            gc.make_skiplog_entry("g", "t", "sha", "")
        e = gc.make_skiplog_entry("g", "t", "sha", "wip")
        self.assertEqual(set(e), set(gc.SKIPLOG_FIELDS))


class TestAtomicWriteAndLock(unittest.TestCase):
    """要件⑥：原子写 + flock 全程 CAS 乐观锁（A2-02 重做）。"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "baseline.json"

    def test_atomic_write_roundtrip(self):
        gc.atomic_write_json(self.path, {"recorded_at": "t1", "v": 1})
        self.assertEqual(gc.load_json(self.path)["v"], 1)
        # 无残留 tmp 文件；锁文件归 .governance/locks/ 专目录
        # （0039②：gitignore 豁免面，WB2-06 锁分裂挂账了结）
        self.assertEqual([p.name for p in self.dir.iterdir()
                          if p.suffix == ".tmp"], [])
        lock = gc._lock_path(self.path)
        # 0040③：锁名并入相对 .governance 的路径 sha1 摘要（防不同子目录
        # 同名基线共享一把锁的假互斥）
        self.assertRegex(lock.name, r"^[0-9a-f]{12}-baseline\.json\.lock$")
        self.assertEqual(lock.parent, self.dir / ".governance" / "locks")

    def test_lock_path_no_double_nesting_under_governance(self):
        """R2 P2①：目标已在 .governance/ 内时锁就近归 <.governance>/locks/
        ——不再嵌套出 .governance/.governance/ 走样路径；其余目录维持
        <目标同目录>/.governance/locks/。"""
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / ".governance" / "baselines" / "x.json"
            lock = gc._lock_path(target)
            self.assertNotIn(".governance/.governance", str(lock))
            self.assertEqual(lock.parent, Path(td) / ".governance" / "locks")
        with tempfile.TemporaryDirectory() as td2:
            target = Path(td2) / "proj" / "x.json"
            lock = gc._lock_path(target)
            self.assertEqual(
                lock.parent, Path(td2) / "proj" / ".governance" / "locks")

    def test_legacy_lock_blocks_write(self):
        """R1 双审 P2②：旧位锁（点前缀同目录形态）残留时写前即拒——
        新旧锁互不感知会架空 flock 互斥；报错提示迁移。"""
        legacy = self.dir / ".baseline.json.lock"
        legacy.write_text("", encoding="utf-8")
        with self.assertRaises(gc.LockConflict) as cm:
            gc.atomic_write_json(self.path, {"recorded_at": "t1", "v": 1})
        self.assertIn("旧位锁", str(cm.exception))
        self.assertIn(".baseline.json.lock", str(cm.exception))
        self.assertFalse(self.path.exists())  # 未落盘
        # 旧锁清理后可正常写（迁移路径畅通）
        legacy.unlink()
        gc.atomic_write_json(self.path, {"recorded_at": "t1", "v": 1})
        self.assertEqual(gc.load_json(self.path)["v"], 1)

    def test_lock_conflict_rejected_without_write(self):
        gc.atomic_write_json(self.path, {"recorded_at": "t1"})
        # 持陈旧锁值（盘上已是 t1，仍以 t0 提交）→ 冲突且不写盘
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                                 expected_recorded_at="t0")
        self.assertEqual(gc.load_json(self.path)["recorded_at"], "t1")

    def test_lock_match_allowed(self):
        gc.atomic_write_json(self.path, {"recorded_at": "t1"})
        gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                             expected_recorded_at="t1")
        self.assertEqual(gc.load_json(self.path)["recorded_at"], "t2")

    def test_unconditional_overwrite_only_when_absent(self):
        """WB2-03：expected=None 仅在目标不存在时合法；文件已存在即拒
        （防误用绕过 CAS）。"""
        gc.atomic_write_json(self.path, {"recorded_at": "t0"})  # 首写合法
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t1"})

    def test_expected_lock_with_missing_file_rejected(self):
        """WB2-03：持锁值但目标缺失=陈旧写者（基线被删/并发失控），拒。"""
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t0"},
                                 expected_recorded_at="t-1")

    def test_dangling_symlink_does_not_bypass_unconditional_guard(self):
        """I-108②（承重红）：目标为**悬空符号链接**时，`expected=None` 的
        「已存在即拒」守卫不得被绕过——`exists()` 对悬空链接返 False，
        会让无条件写穿透守卫并把链接本身替换成普通文件（与同函数旧锁位
        `os.path.lexists` 判据语义分裂）。"""
        dangling = self.dir / "nowhere.json"
        self.path.symlink_to(dangling)
        self.assertFalse(self.path.exists())          # exists() 为假
        self.assertTrue(os.path.lexists(self.path))   # lexists() 为真
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t1"})
        self.assertTrue(self.path.is_symlink(), "悬空链接被替换成普通文件")
        self.assertFalse(dangling.exists(), "链接目标被写出")

    def test_dangling_symlink_with_lock_value_rejects_not_bare_oserror(self):
        """I-108②（边界）：持锁值 + 悬空链接 → 仍归 `LockConflict`
        （要件①：一切异常归退出码 2），不裸 `FileNotFoundError` 逃逸。"""
        dangling = self.dir / "nowhere2.json"
        self.path.symlink_to(dangling)
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                                 expected_recorded_at="t1")

    def test_stripped_lock_value_rejected(self):
        """WB2-03：盘上 JSON 合法但缺 recorded_at 键=并发写者剥离锁值的
        静默覆盖通道，按冲突拒（非 str/空串同理）。"""
        self.path.write_text(json.dumps({"v": 1}))  # 无 recorded_at
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                                 expected_recorded_at="t1")
        self.path.write_text(json.dumps({"recorded_at": None, "v": 1}))
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                                 expected_recorded_at="t1")
        # 盘上未被覆盖（仍是剥离后的残值）
        self.assertIsNone(gc.load_json(self.path)["recorded_at"])

    def test_corrupt_file_raises_lock_conflict_on_record(self):
        self.path.write_text("{not json")
        with self.assertRaises(gc.LockConflict):
            gc.atomic_write_json(self.path, {"recorded_at": "t2"},
                                 expected_recorded_at="t1")

    def test_lock_stamp_globally_unique(self):
        stamps = {gc.new_lock_stamp() for _ in range(200)}
        self.assertEqual(len(stamps), 200)

    def test_written_file_mode_0644(self):
        """WB3-07：mkstemp 0600 还原为常规 0644。"""
        gc.atomic_write_json(self.path, {"recorded_at": "t1"})
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), "0o644")

    def test_atomic_write_non_jsonable_payload_rejected(self):
        """WB4-04：写盘入口序列化失败收进 ContractError，且不落盘。"""
        gc.atomic_write_json(self.path, {"recorded_at": "t1"})
        with self.assertRaises(gc.ContractError):
            gc.atomic_write_json(self.path,
                                 {"recorded_at": "t2", "bad": {1, 2}},
                                 expected_recorded_at="t1")
        self.assertEqual(gc.load_json(self.path)["recorded_at"], "t1")

    def test_render_non_jsonable_dim_value_rejected(self):
        """WB3-06：不可 JSON 化 dim 值 → ContractError，不裸 TypeError。"""
        r = gc.make_report("g", "p",
                           [{"name": "d", "current": object(),
                             "baseline": 1, "verdict": "shrink-required"}],
                           "shrink-required", "ref", "t")
        with self.assertRaises(gc.ContractError):
            gc.render_report_line(r)

    @unittest.skipUnless(POSIX, "并发 CAS 测试依赖 POSIX fcntl/fork")
    def test_concurrent_double_writer_exactly_one_wins(self):
        """A2-02 实证：双进程并发持同一陈旧锁值写盘，恰一条成功、
        另一条被 CAS 拒绝——陈旧写者不能覆盖并发写入。"""
        self.path.write_text(json.dumps({"recorded_at": "t1"}))
        ctx = multiprocessing.get_context("fork")
        q = ctx.Queue()
        procs = [ctx.Process(target=_cas_worker,
                             args=(str(self.path), "t1", q))
                 for _ in range(2)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=30)
        results = sorted(q.get(timeout=5) for _ in range(2))
        self.assertEqual(results, ["conflict", "ok"])
        self.assertEqual(gc.load_json(self.path)["recorded_at"], "winner")


def _cas_worker(path_str, expected, q):
    """子进程体：持 expected 锁值做 CAS 写；结果入队。fork 模式下直接
    继承父进程已导入的 gc 模块。"""
    try:
        gc.atomic_write_json(Path(path_str), {"recorded_at": "winner"},
                             expected_recorded_at=expected)
        q.put("ok")
    except gc.LockConflict:
        q.put("conflict")


class TestLibImportDiscipline(unittest.TestCase):
    """A2-04：白名单制 import 纪律——stdlib + lib 自身；域名单从 engines/
    实存动态取；禁 __import__/importlib.import_module 动态导入。
    覆盖 engines/lib 全部 .py 模块。"""

    def test_all_lib_modules_whitelist_clean(self):
        lib_dir = Path(gc.__file__).resolve().parent
        for f in sorted(lib_dir.glob("*.py")):
            ts.assert_lib_imports_clean(f)

    def test_domain_modules_dynamically_detected(self):
        domain = ts.engines_domain_modules()
        self.assertIn("chain_audit", domain)
        self.assertIn("dead_code_ratchet", domain)
        self.assertNotIn("gate_contract", domain)

    def test_dynamic_import_exemption_is_exactly_runtime_audit(self):
        """P0-1（DOC-090）：动态导入豁免仅 runtime_audit（其 API 即载入待审
        脚本）；任何第二个文件名出现即红——防豁免面被悄悄扩大。"""
        self.assertEqual(ts.DYNAMIC_IMPORT_EXEMPT, {"runtime_audit.py"})
        bad = Path(tempfile.mkdtemp()) / "bad_dynamic.py"
        bad.write_text("import importlib.util\n")
        with self.assertRaises(AssertionError):
            ts.assert_lib_imports_clean(bad)

    def test_package_path_domain_import_rejected(self):
        """WB3-02：包路径域导入后门封口——全路径判定。"""
        rejected = [
            "import engines.chain_audit\n",
            "from engines import chain_audit\n",
            "from engines import dead_code_ratchet\n",
            "import engines.dead_code_ratchet\n",
            "from engines import *\n",
            "import engines\n",
        ]
        for i, src in enumerate(rejected):
            bad = Path(tempfile.mkdtemp()) / f"bad{i}.py"
            bad.write_text(src)
            with self.assertRaises(AssertionError, msg=src):
                ts.assert_lib_imports_clean(bad)

    def test_engines_lib_subpath_allowed(self):
        """WB3-02：engines.lib（含自身）是唯一放行的包路径。"""
        ok = Path(tempfile.mkdtemp()) / "ok.py"
        ok.write_text("from engines.lib import gate_contract\n"
                      "import engines.lib.ratchet_core\n")
        ts.assert_lib_imports_clean(ok)  # 不抛即过

    def test_getattr_alias_cached_form_rejected(self):
        """FV3-02：getattr 别名缓存形态——不处于 Call.func 位也红。"""
        bad = Path(tempfile.mkdtemp()) / "bad.py"
        bad.write_text("import builtins\n"
                       "_imp = getattr(builtins, '__import__')\n")
        with self.assertRaises(AssertionError):
            ts.assert_lib_imports_clean(bad)

    def test_exec_eval_compile_rejected(self):
        """WB4-10：exec/eval/compile 动态执行面同封。"""
        for fn in ("exec", "eval", "compile"):
            bad = Path(tempfile.mkdtemp()) / "bad.py"
            bad.write_text(f"{fn}('x = 1')\n")
            with self.assertRaises(AssertionError, msg=fn):
                ts.assert_lib_imports_clean(bad)

    def test_domain_hit_annotated_in_violation(self):
        """WB4-10：域名单真实接入判定——engines.* 违规消息标注域命中。"""
        targets = ["engines.chain_audit", "engines.not_a_module"]
        msg = "\n".join(ts._import_violations(targets,
                                              domain=ts.engines_domain_modules()))
        self.assertIn("engines.chain_audit（engines 包路径仅许 engines.lib；域模块）",
                      msg)
        self.assertIn("非 lib 包路径", msg)

    def test_dynamic_import_call_rejected(self):
        bad = Path(tempfile.mkdtemp()) / "bad.py"
        bad.write_text("import importlib\n"
                       "importlib.import_module('chain_audit')\n")
        with self.assertRaises(AssertionError):
            ts.assert_lib_imports_clean(bad)

    def test_dynamic_import_bypass_forms_rejected(self):
        """FV2-01：局部导入/内置 __import__ 绕过形态全部封口。"""
        forms = [
            "from importlib import import_module\n"
            "import_module('chain_audit')\n",
            "import builtins\ngetattr(builtins, '__import__')('x')\n",
            "x = __import__('chain_audit')\n",
            "from os import path\nm = getattr(path, 'join')\n"
            "__import__('os')\n",
        ]
        for i, src in enumerate(forms):
            bad = Path(tempfile.mkdtemp()) / f"bad{i}.py"
            bad.write_text(src)
            with self.assertRaises(AssertionError, msg=src):
                ts.assert_lib_imports_clean(bad)

    def test_importlib_import_alone_rejected(self):
        """FV2-01：importlib 整模块列白名单外——仅 import 不调用也红。"""
        bad = Path(tempfile.mkdtemp()) / "bad.py"
        bad.write_text("import importlib\n")
        with self.assertRaises(AssertionError):
            ts.assert_lib_imports_clean(bad)
        bad2 = Path(tempfile.mkdtemp()) / "bad2.py"
        bad2.write_text("from importlib import invalidate_caches\n")
        with self.assertRaises(AssertionError):
            ts.assert_lib_imports_clean(bad2)


if __name__ == "__main__":
    unittest.main()


class TestContractVersion(unittest.TestCase):
    """元审核意见③：报告契约版本化——字段进封闭 schema + 变更留痕锚。"""

    def test_version_in_make_report(self):
        r = gc.make_report("g", "p", [{"name": "d", "current": 0,
                                       "baseline": 0, "verdict": "pass"}],
                           "pass", "ref", "t")
        self.assertEqual(r["contract_version"], gc.CONTRACT_VERSION)
        gc.validate_report(r)

    def test_validate_rejects_bad_versions(self):
        base = dict(gate="g", probe="p",
                    dims=[{"name": "d", "current": 0, "baseline": 0,
                           "verdict": "pass"}],
                    verdict="pass", baseline_ref="ref",
                    ts="t", contract_version=gc.CONTRACT_VERSION)
        for label, bad in [("缺失", {k: v for k, v in base.items()
                                     if k != "contract_version"}),
                           ("bool", {**base, "contract_version": True}),
                           ("零", {**base, "contract_version": 0}),
                           ("负", {**base, "contract_version": -1}),
                           ("str", {**base, "contract_version": "1"}),
                           ("浮点", {**base, "contract_version": 1.0})]:
            with self.assertRaises(gc.ContractError, msg=label):
                gc.validate_report(bad)

    def test_version_bump_requires_ledger_anchor(self):
        """变更留痕的机械锚：MODULES.md 必须登记契约版本与留痕纪律——
        version+1 的 PR 若删掉该登记，本测试红。"""
        text = (Path(__file__).resolve().parents[2]
                / "governance/MODULES.md").read_text(encoding="utf-8")
        self.assertIn("contract_version", text)
        self.assertIn("allowlist 级留痕", text)
        self.assertIn(f"`contract_version = {gc.CONTRACT_VERSION}`", text)

    def test_missing_field_semantics_registered(self):
        """I-072：MODULES.md 必须登记「缺 contract_version = legacy v0，
        validate_report 显式拒收」——缺失字段消费语义唯一化，封闭接线方
        自由裁量面。删掉该登记即红（防登记漂移）。"""
        text = (Path(__file__).resolve().parents[2]
                / "governance/MODULES.md").read_text(encoding="utf-8")
        self.assertIn("缺失字段消费语义", text)
        self.assertIn("legacy v0", text)
        # 语义与实现一致：缺字段报告确被显式拒收（fail-closed，非默认兜底）
        base = dict(gate="g", probe="p",
                    dims=[{"name": "d", "current": 0, "baseline": 0,
                           "verdict": "pass"}],
                    verdict="pass", baseline_ref="ref", ts="t")
        with self.assertRaises(gc.ContractError):
            gc.validate_report(base)  # 缺 contract_version


class TestBaselineLockValue(unittest.TestCase):
    """TK-sharpautocode-0017：基线锁值取值单源（顶层优先 → _meta 回退）。

    背景：SharpAutoCode 的 .governance/baselines/line_count.json 把
    recorded_at 内嵌于 _meta（人工留痕形态），旧实现只读顶层 ⇒ 取 None
    ⇒ --record 恒 LockConflict。本类锁定「读侧单源」契约。
    """

    def test_top_level_value(self):
        """正常：顶层形态直读。"""
        self.assertEqual(gc.baseline_lock_value({"recorded_at": "t1"}), "t1")

    def test_meta_fallback(self):
        """边界：顶层缺 → 回退 _meta.recorded_at。"""
        self.assertEqual(
            gc.baseline_lock_value({"_meta": {"recorded_at": "2026-10-08"}}),
            "2026-10-08")

    def test_top_priority_over_meta(self):
        """边界：两者并存 → 顶层优先（硬序）。"""
        doc = {"recorded_at": "top", "_meta": {"recorded_at": "meta"}}
        self.assertEqual(gc.baseline_lock_value(doc), "top")

    def test_empty_or_nonstr_top_falls_back_to_meta(self):
        """边界：顶层非空 str 才算数，空串/非 str 一律回退。"""
        for top in ("", None, 123, []):
            doc = {"recorded_at": top, "_meta": {"recorded_at": "meta"}}
            self.assertEqual(gc.baseline_lock_value(doc), "meta",
                             f"顶层 {top!r} 应回退 _meta")

    def test_meta_not_dict_or_value_not_str(self):
        """异常：_meta 形态不合（非 dict / 值非非空 str）→ None。"""
        self.assertIsNone(gc.baseline_lock_value({"_meta": ["x"]}))
        self.assertIsNone(gc.baseline_lock_value({"_meta": "x"}))
        self.assertIsNone(gc.baseline_lock_value({"_meta": {"recorded_at": 5}}))
        self.assertIsNone(gc.baseline_lock_value({"_meta": {"recorded_at": ""}}))

    def test_no_lock_value_anywhere(self):
        """异常：两侧均无 → None。"""
        self.assertIsNone(gc.baseline_lock_value({"probes": {}}))

    def test_non_dict_input(self):
        """异常：非 dict 输入不裸抛（返回 None，裁决归调用方）。"""
        for bad in (None, [], "x", 5):
            self.assertIsNone(gc.baseline_lock_value(bad))

    def test_read_recorded_at_meta_form(self):
        """C2 读盘单源：_meta 形态可读（红例：改前抛 LockConflict）。"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "baseline.json"
            p.write_text(json.dumps({"_meta": {"recorded_at": "2026-10-08"},
                                     "probes": {}}), encoding="utf-8")
            self.assertEqual(gc._read_recorded_at(p), "2026-10-08")

    def test_read_recorded_at_no_value_anywhere_rejected(self):
        """异常：两侧均无 → 仍按锁值剥离拒（文案与语义不变）。"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "baseline.json"
            p.write_text(json.dumps({"probes": {}}), encoding="utf-8")
            with self.assertRaises(gc.LockConflict):
                gc._read_recorded_at(p)
