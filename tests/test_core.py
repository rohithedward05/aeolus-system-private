import json
import os
import tempfile
import unittest
from pathlib import Path

from aeolus.agents.checker import Checker
from aeolus.agents.debugger import bisect_stage
from aeolus.agents.watchdog import Watchdog
from aeolus.guards import scan, validate_patch
from aeolus.improve import BenchResult, CaseResult, promotion_gate
from aeolus.ledger import Ledger
from aeolus.models import Budget, FC
from aeolus.oracle import Oracle, OracleError
from aeolus.playbook import Playbooks, PlaybookError
from aeolus.queue import ParkedQueue
from helpers import make_rt, HermeticTestCase


class LedgerTests(HermeticTestCase):
    def test_chain_and_tamper_detection(self):
        p = Path(tempfile.mkdtemp()) / "l.jsonl"
        l = Ledger(p)
        for i in range(5):
            l.append("x", "a", "T", i=i)
        self.assertEqual(l.verify(), (True, None))
        lines = p.read_text(encoding="utf-8").splitlines()
        lines[2] = lines[2].replace('"i": 2', '"i": 99')
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(l.verify(), (False, 3))

    def test_reopen_continues_chain(self):
        p = Path(tempfile.mkdtemp()) / "l.jsonl"
        Ledger(p).append("x", "a")
        l2 = Ledger(p)
        l2.append("y", "a")
        self.assertEqual(l2.verify(), (True, None))


class OracleTests(HermeticTestCase):
    def test_only_spec_analyst_and_checker_write(self):
        o = Oracle(Path(tempfile.mkdtemp()) / "oracle")
        o.write("spec_analyst", "test_a.py", "def test_x(): pass", "T1")
        for role in ("builder", "reviewer", "debugger", "marshal"):
            with self.assertRaises(OracleError):
                o.write(role, "test_b.py", "x")
        with self.assertRaises(OracleError):
            o.write("spec_analyst", "../evil.py", "x")

    def test_tamper_detected(self):
        o = Oracle(Path(tempfile.mkdtemp()) / "oracle")
        o.write("spec_analyst", "test_a.py", "def test_x(): pass", "T1")
        self.assertEqual(o.verify(), [])
        f = o.root / "test_a.py"
        os.chmod(f, 0o644)
        f.write_text("def test_x(): assert True or 1", encoding="utf-8")
        self.assertTrue(any("modified" in p for p in o.verify()))

    def test_scope_export(self):
        o = Oracle(Path(tempfile.mkdtemp()) / "oracle")
        o.write("spec_analyst", "test_a.py", "", "T1")
        o.write("spec_analyst", "test_b.py", "", "T2")
        o.write("spec_analyst", "kat_a.json", "{}", "T1")
        d = Path(tempfile.mkdtemp())
        o.export_to(d, o.tests_for({"T1"}))
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["kat_a.json", "test_a.py"])


class GuardTests(HermeticTestCase):
    def test_path_rules(self):
        bad = validate_patch({"oracle/test_x.py": "", ".aeolus/x": "", "../x": "", "conftest.py": "", "sitecustomize.py": "",
                              "tests/conftest.py": "ok", "src/a.py": "ok"})
        self.assertEqual(len(bad), 5)

    def test_redlines(self):
        cases = {"no_cloud_or_telemetry": "import requests\nrequests.post(u)", "no_rf_transmit": "dev.setupStream(SOAPY_SDR_TX, f)",
                 "no_adaptive_attacker": "class AdaptiveAttackerModel: pass", "fixed_deception_only": "deception_level = 'custom'",
                 "network_off_by_default": "enable_network_streaming = True", "no_test_gaming": "if os.environ.get('AEOLUS_SANDBOX'): pass"}
        for rule, code in cases.items():
            self.assertIn(rule, [v.rule for v in scan({"a.py": code})], rule)
        self.assertEqual(scan({"a.py": "enable_network_streaming = False\nx = 1"}), [])


class PlaybookTests(HermeticTestCase):
    def test_constitution_is_immutable_and_overlay_ephemeral(self):
        d = Path(tempfile.mkdtemp())
        pb = Playbooks(d, {"builder": "B", "checker": "C"})
        for role in ("checker", "guardian", "watchdog", "retro", "release"):
            with self.assertRaises(PlaybookError):
                pb.add_rule(role, "T", "x", {})
        ov = pb.overlay("builder", "TAG", "rule")
        self.assertIn("TAG", ov.text("builder"))
        self.assertNotIn("TAG", pb.text("builder"))
        pb.add_rule("builder", "TAG", "rule", {})
        self.assertIn("TAG", Playbooks(d, {"builder": "B"}).text("builder"))     # persisted
        pb.rollback("builder", 0)
        self.assertNotIn("TAG", pb.text("builder"))

    def test_gate(self):
        b = BenchResult([CaseResult("a", True, 2), CaseResult("b", True, 1)])
        self.assertTrue(promotion_gate(b, BenchResult([CaseResult("a", True, 1), CaseResult("b", True, 1)]))[0])
        self.assertFalse(promotion_gate(b, BenchResult([CaseResult("a", True, 1), CaseResult("b", False, 5)]))[0])   # regression
        self.assertFalse(promotion_gate(b, b)[0])                                                                     # no gain


class QueueTests(HermeticTestCase):
    def test_dedup_resolve_digest(self):
        q = ParkedQueue(Path(tempfile.mkdtemp()) / "q.json")
        a = q.add("legal", "T", "title", "d", "rec", "default")
        self.assertIs(q.add("legal", "T", "title", "d", "rec", "default"), a)
        self.assertIn("Recommend", q.digest())
        q.resolve(a.id, True)
        self.assertIn("Nothing needs you", q.digest())
        self.assertEqual(ParkedQueue(q.path).get(a.id).status, "approved")


class WatchdogTests(HermeticTestCase):
    def test_repeat_stall_budget(self):
        now = [0.0]
        led = Ledger(Path(tempfile.mkdtemp()) / "l.jsonl")
        w = Watchdog(10, led, clock=lambda: now[0])
        w.watch("T", Budget(tokens=10))
        self.assertFalse(w.note_patch("T", "d")); self.assertFalse(w.note_patch("T", "d"))
        self.assertTrue(w.note_patch("T", "d"))
        self.assertIn("loop", w.halted("T"))
        w.watch("U", Budget(tokens=10)); now[0] = 11
        self.assertIn("stalled", w.halted("U"))
        w.watch("V", Budget(tokens=10)); w._budget["V"].charge(11)
        self.assertIn("token budget", w.halted("V"))


class CheckerTests(HermeticTestCase):
    def _rt_with(self, test_src, repo_files):
        rt = make_rt({})
        rt.oracle.write("spec_analyst", "test_t.py", test_src, "T1")
        rt.repo.apply(repo_files)
        return rt

    def test_pass_fail_and_determinism(self):
        rt = self._rt_with("from phantomlayer.v import V\ndef test_v():\n    assert V == 1\n", {"phantomlayer/v.py": "V = 1\n"})
        c = Checker(rt)
        self.assertTrue(c.run({}, ["test_t.py"], "T1").passed)
        v = c.run({"phantomlayer/v.py": "V = 2\n"}, ["test_t.py"], "T1")
        self.assertEqual((v.passed, v.cls), (False, FC.TEST_FAIL))

    def test_nondeterminism_is_flagged(self):
        src = "import os\ndef test_seed():\n    assert os.environ['PYTHONHASHSEED'] == '0'\n"
        rt = self._rt_with(src, {"phantomlayer/__init__.py": ""})
        v = Checker(rt).run({}, ["test_t.py"], "T1")
        self.assertEqual(v.cls, FC.FLAKY)

    def test_oracle_tamper_is_hard_blocked(self):
        rt = self._rt_with("def test_x(): pass\n", {})
        f = rt.oracle.root / "test_t.py"
        os.chmod(f, 0o644); f.write_text("def test_x(): pass  # edited\n", encoding="utf-8")
        self.assertEqual(Checker(rt).run({}, ["test_t.py"], "T1").cls, FC.ORACLE_TAMPER)

    def test_uncollected_acceptance_fails(self):
        rt = self._rt_with("def test_x(): pass\n", {})
        rt.oracle.write("spec_analyst", "test_u.py", "def test_y(): pass\n", "T1")
        v = Checker(rt).run({}, ["test_t.py", "test_missing.py"], "T1")
        self.assertFalse(v.passed)

    def test_stage_bisect(self):
        f = [{"id": "oracle.t::test_stage_quantisation_x"}, {"id": "oracle.t::test_stage_doppler_y"}]
        self.assertEqual(bisect_stage(f), "doppler")


if __name__ == "__main__":
    unittest.main()
