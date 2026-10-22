"""ledger 验收测试（DOC-031 §7 第 1 步，C-04 判据点名）。

运行（两种方式均已实跑通过）：
  python3 -m unittest discover engines/lib -p "test_*.py"
  python3 -m unittest engines.lib.test_ledger
环境跳过声明：全部测试类使用 tempfile 自建 .governance/ 夹具，
不依赖 git/网络/PyYAML——**零 skip，全部在 worktree 环境实跑**。
"""
import os
import tempfile
import unittest
from pathlib import Path

try:  # 包模式（engines.lib.test_ledger）
    from engines.lib import gate_contract as gc
    from engines.lib import ledger as lg
except ImportError:  # discover 平铺模式
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_contract as gc
    import ledger as lg


class TestSections(unittest.TestCase):
    def test_three_sections_defined(self):
        self.assertEqual(lg.SECTIONS,
                         {"issues", "review-ledger", "skip-log"})

    def test_default_filenames(self):
        d = Path("/x/.governance")
        self.assertEqual(lg.ledger_path(d, "review-ledger").name,
                         "review-ledger.jsonl")
        self.assertEqual(lg.ledger_path(d, "skip-log").name, "skip-log.jsonl")

    def test_unknown_section_rejected(self):
        with self.assertRaises(lg.LedgerError):
            lg.ledger_path(Path("/x"), "decisions")
        with self.assertRaises(lg.LedgerError):
            lg.append_entry(Path("/x"), "nope", {})

    def test_issues_section_requires_explicit_filename(self):
        with self.assertRaises(lg.LedgerError):
            lg.ledger_path(Path("/x"), "issues")


class TestAppendAndRead(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()) / ".governance"

    def test_append_and_read_review_ledger(self):
        lg.append_entry(self.dir, "review-ledger",
                        {"event": "review-mutation-check", "ts": "t",
                         "source": "hypit", "survived": 1})
        rows = lg.read_section(self.dir, "review-ledger")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event"], "review-mutation-check")

    def test_append_missing_required_field_rejected(self):
        with self.assertRaises(lg.LedgerError):
            lg.append_entry(self.dir, "review-ledger",
                            {"event": "e"})  # 缺 ts/source

    def test_skiplog_entry_roundtrip_via_contract(self):
        e = gc.make_skiplog_entry("doc-governance", "2026-10-07T00:00:00Z",
                                  "abc123", "wip commit")
        lg.append_entry(self.dir, "skip-log", e)
        rows = lg.read_section(self.dir, "skip-log")
        self.assertEqual(rows, [e])

    def test_read_missing_file_is_empty_ledger(self):
        self.assertEqual(lg.read_section(self.dir, "skip-log"), [])

    def test_corrupt_line_is_error_not_silent(self):
        (self.dir / "skip-log.jsonl").parent.mkdir(parents=True)
        (self.dir / "skip-log.jsonl").write_text("{broken\n")
        with self.assertRaises(lg.LedgerError):
            lg.read_section(self.dir, "skip-log")

    def test_non_object_json_line_is_error_in_strict_read(self):
        """I-158 复核 N-06：合法 JSON 但非对象行（`[]`/`null`/`"x"`）在**严格读**
        里归 LedgerError（旧实现塞进返回值，消费方 `.get()` 才裸崩）。"""
        (self.dir / "skip-log.jsonl").parent.mkdir(parents=True)
        for bad in ("[]", "null", '"gate"', "1"):
            with self.subTest(line=bad):
                (self.dir / "skip-log.jsonl").write_text(
                    '{"gate":"a","ts":"t","pre_commit_sha":"s","reason":"r"}\n'
                    + bad + "\n", encoding="utf-8")
                with self.assertRaises(lg.LedgerError):
                    lg.read_section(self.dir, "skip-log")

    def test_non_object_json_line_tolerated_as_bad_row(self):
        """N-06：容错读把非对象行当**坏行**报告，其余行照常返回（不裸崩）。"""
        (self.dir / "skip-log.jsonl").parent.mkdir(parents=True)
        (self.dir / "skip-log.jsonl").write_text(
            '{"gate":"a","ts":"t","pre_commit_sha":"s","reason":"r"}\n'
            '[]\n'
            'not-json\n'
            '{"gate":"b","ts":"t","pre_commit_sha":"s2","reason":"r2"}\n',
            encoding="utf-8")
        rows, bad = lg.read_section_tolerant(self.dir, "skip-log")
        self.assertEqual([r["gate"] for r in rows], ["a", "b"])
        self.assertEqual(len(bad), 2, bad)
        self.assertTrue(any("非对象" in b for b in bad), bad)

    def test_append_only_preserves_existing_lines(self):
        lg.append_entry(self.dir, "skip-log",
                        gc.make_skiplog_entry("a", "t", "s1", "r1"))
        lg.append_entry(self.dir, "skip-log",
                        gc.make_skiplog_entry("b", "t", "s2", "r2"))
        rows = lg.read_section(self.dir, "skip-log")
        self.assertEqual([r["gate"] for r in rows], ["a", "b"])

    def test_read_section_shared_lock_no_tear(self):
        """WB4-08：读侧持共享 flock——与并发 append 互斥，瞬态并发写
        不被误读为损坏（并发 append 后立即读，全行完整）。"""
        import multiprocessing as mp
        if not hasattr(os, "fork"):
            self.skipTest("并发读测试依赖 POSIX fork")
        ctx = mp.get_context("fork")
        procs = [ctx.Process(target=_append_worker,
                             args=(str(self.dir), f"r{i}"))
                 for i in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=30)
        rows = lg.read_section(self.dir, "skip-log")
        self.assertEqual(len(rows), 4)  # 全为完整行，无损坏误报

    def test_corrupt_line_still_error_after_locking(self):
        """WB4-08 回归：共享锁不放宽损坏判定——残缺行仍 LedgerError。"""
        (self.dir / "skip-log.jsonl").parent.mkdir(parents=True, exist_ok=True)
        (self.dir / "skip-log.jsonl").write_text('{"gate":"a"}\n{"broken\n')
        with self.assertRaises(lg.LedgerError):
            lg.read_section(self.dir, "skip-log")

    def test_empty_string_required_field_rejected(self):
        """WB3-05：str 必填字段空串直写台账的绕过通道封死。"""
        with self.assertRaises(lg.LedgerError):
            lg.append_entry(self.dir, "skip-log",
                            {"gate": "", "ts": "t", "pre_commit_sha": "s",
                             "reason": "r"})
        with self.assertRaises(lg.LedgerError):
            lg.append_entry(self.dir, "review-ledger",
                            {"event": "e", "ts": "", "source": "s"})

    def test_skiplog_forced_through_contract_constructor(self):
        """WB3-05：skip-log 节 append 强制走 make_skiplog_entry 口径。"""
        e = lg.append_entry(self.dir, "skip-log",
                            {"gate": "g", "ts": "t", "pre_commit_sha": "s",
                             "reason": "r", "extra": 1})
        self.assertEqual(e["gate"], "g")  # 契约构造四字段校验已过
        self.assertEqual(e["extra"], 1)   # 扩展键保留

    def test_big_entry_no_short_write_tear(self):
        """WB2-05：超缓冲大条目（~200KB）写读一致——锁内循环写满防短写撕裂。"""
        filler = "x" * 200_000
        lg.append_entry(self.dir, "review-ledger",
                        {"event": "big", "ts": "t", "source": filler})
        rows = lg.read_section(self.dir, "review-ledger")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], filler)

    def test_concurrent_appends_no_torn_lines(self):
        """A2-08：O_APPEND+flock 单次写——并发 append 不产生撕裂行。"""
        import multiprocessing as mp
        if not hasattr(os, "fork"):
            self.skipTest("并发 append 测试依赖 POSIX fork")
        ctx = mp.get_context("fork")
        procs = [ctx.Process(target=_append_worker,
                             args=(str(self.dir), f"g{i}"))
                 for i in range(8)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=30)
        rows = lg.read_section(self.dir, "skip-log")
        self.assertEqual(len(rows), 8)
        for r in rows:  # 每行都是完整 JSON（无撕裂）
            self.assertIn(r["gate"], {f"g{i}" for i in range(8)})


def _append_worker(dir_str, gate):
    """子进程体：向 skip-log 追加一条；fork 继承父进程已导入模块。"""
    lg.append_entry(Path(dir_str), "skip-log",
                    gc.make_skiplog_entry(gate, "t", "sha", "r"))


class TestLedgerOsError(unittest.TestCase):
    """I-105：台账两腿的 `OSError` 必须归 `LedgerError`（要件①：一切异常归
    退出码 2）——裸 `IsADirectoryError`/`PermissionError` 会穿透
    `engines/commit_msg_gate.py` 的 `except gc.ContractError`，被读成
    rc=1（实红）而非 2（配置错）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / ".governance"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _make_path_a_dir(self, section="review-ledger"):
        """把节文件造成**目录** → os.open/read 必抛 IsADirectoryError。"""
        p = lg.ledger_path(self.dir, section)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def test_read_section_path_is_dir_raises_ledger_error(self):
        self._make_path_a_dir()
        with self.assertRaises(lg.LedgerError):
            lg.read_section(self.dir, "review-ledger")

    def test_append_entry_path_is_dir_raises_ledger_error(self):
        self._make_path_a_dir()
        with self.assertRaises(lg.LedgerError):
            lg.append_entry(self.dir, "review-ledger",
                            {"event": "e", "ts": "t", "source": "s"})

    def test_ledger_error_is_contract_error(self):
        """归类的意义：下游 `except gc.ContractError` 能接住 → exit 2。"""
        self.assertTrue(issubclass(lg.LedgerError, gc.ContractError))

    def test_read_section_toctou_missing_file_is_empty_ledger(self):
        """边界：`exists()` 通过后文件被删（TOCTOU）→ 归**空账**，
        与 `not path.exists()` 早退同语义，不误报错。"""
        from unittest import mock
        p = lg.ledger_path(self.dir, "review-ledger")
        p.write_text("", encoding="utf-8")
        real_open = os.open

        def flaky_open(path, flags, *a, **kw):
            if str(path) == str(p):
                raise FileNotFoundError(2, "No such file or directory")
            return real_open(path, flags, *a, **kw)

        with mock.patch("engines.lib.ledger.os.open", flaky_open):
            self.assertEqual(lg.read_section(self.dir, "review-ledger"), [])

    def test_normal_read_write_unaffected(self):
        """正常：常规读写逐字不变。"""
        lg.append_entry(self.dir, "review-ledger",
                        {"event": "e", "ts": "t", "source": "s"})
        self.assertEqual(len(lg.read_section(self.dir, "review-ledger")), 1)


class TestGateMatching(unittest.TestCase):
    """要件⑤：commit-msg 检查器按 gate 名精确匹配 skip-log。"""

    def test_filter_by_gate_exact_not_substring(self):
        entries = [{"gate": "doc-governance"}, {"gate": "doc"},
                   {"gate": "other"}]
        self.assertEqual([e["gate"] for e in lg.filter_by_gate(
            entries, "doc")], ["doc"])

    def test_filter_by_gate_non_dict_is_contract_error(self):
        """A2-07：非 dict 条目收进 ContractError（不静默吞）。"""
        with self.assertRaises(gc.ContractError):
            lg.filter_by_gate([{"gate": "a"}, "not-a-dict"], "a")


class TestWriterDeclarations(unittest.TestCase):
    """【占位自检，非行为测试】三节唯一写入方声明的**文本存在性**检查——
    只验证 docstring 含声明字样，不验证运行时写入方身份仲裁（那靠
    MODULES.md 登记 + 上层接线，POSIX 权限面无法机器验证）。真正的行为
    校验归接线步（3b/3c）。"""

    def test_writer_declarations_present(self):
        src = Path(lg.__file__).read_text()
        for marker in ("唯一写入方：doc-governance", "唯一写入方：review-gate",
                       "唯一写入方：hook-runner"):
            self.assertIn(marker, src)


class TestLibImportDiscipline(unittest.TestCase):
    """A2-04：白名单制 import 纪律。"""

    def test_no_domain_imports(self):
        try:
            from engines.lib import testsupport as ts
        except ImportError:
            import testsupport as ts
        ts.assert_lib_imports_clean(Path(lg.__file__))


if __name__ == "__main__":
    unittest.main()
