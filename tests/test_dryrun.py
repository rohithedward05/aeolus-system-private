"""Regression test suite for Phase 6 Dry Run capabilities.
Verifies src/ package layout resolution in Repo and Sandbox,
ticket scoping in Checker.audit_oracle, and bytecode cache ignoring in Oracle.verify.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from aeolus.agents.checker import Checker
from aeolus.demo.script import build_llm
from aeolus.models import WorkPacket, Budget, Ticket
from aeolus.oracle import Oracle
from aeolus.sandbox import Repo, Sandbox
from helpers import HermeticTestCase


class DryRunRegressionTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-dryrun-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_repo_and_sandbox_resolve_src_layout(self):
        # Setup repo with src/ layout
        src_pkg = self.tmp / "src" / "phantomlayer" / "sky"
        src_pkg.mkdir(parents=True, exist_ok=True)
        (src_pkg / "__init__.py").write_text("# init\n", encoding="utf-8")
        (src_pkg / "existing.py").write_text("VAL = 42\n", encoding="utf-8")

        repo = Repo(self.tmp)
        # 1. Repo.read resolves relative path without src/ if src/ exists
        self.assertIn("VAL = 42", repo.read("phantomlayer/sky/existing.py"))

        # 2. Repo.apply applies patch to src/ package
        patch = {"phantomlayer/sky/new_module.py": "NEW = 100\n"}
        repo.apply(patch)
        self.assertTrue((self.tmp / "src" / "phantomlayer" / "sky" / "new_module.py").exists())
        self.assertEqual(repo.read("phantomlayer/sky/new_module.py").strip(), "NEW = 100")

    def test_oracle_verify_ignores_pycache_and_pyc(self):
        oracle_dir = self.tmp / "oracle"
        oracle = Oracle(oracle_dir)
        oracle.write("spec_analyst", "test_r0_power.py", "def test_exit_r0_power_dummy(): pass\n")
        self.assertEqual(oracle.verify(), [])

        # Simulate pytest generating __pycache__ and bytecode
        pycache_dir = oracle_dir / "__pycache__"
        pycache_dir.mkdir(parents=True, exist_ok=True)
        (pycache_dir / "test_r0_power.cpython-315.pyc").write_bytes(b"\x00\x00\x00\x00")

        # Must not report unregistered bytecode problem
        self.assertEqual(oracle.verify(), [])

    def test_checker_audit_oracle_scopes_to_ticket(self):
        from aeolus.config import Config
        from aeolus.runtime import Runtime

        (self.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("IS-GPS-200N Specification " + ("A" * 25000), encoding="utf-8")
        cfg = Config(project=self.tmp)
        rt = Runtime.build(cfg, build_llm())

        # Write two KATs: one for R0-SIG, one for R0-PWR
        rt.oracle.write("spec_analyst", "kat_r0_sig.json", json.dumps({"question": "PRN 1-5 taps", "answers": {"1": "1440"}}))
        rt.oracle.write("spec_analyst", "test_r0_power.py", "def test_exit_r0_power(): pass\n")

        checker = Checker(rt)
        t = Ticket("R0-PWR", "R0", "Link budget", area="sky", spec_refs=["IS-GPS-200N"], modules=["phantomlayer/sky/"])
        packet = WorkPacket(t, Budget(10000, 3, 60))
        packet.requirements = [{"id": "REQ-R0-PWR-001", "tests": ["test_r0_power.py"]}]

        # Checker.audit_oracle should not crash or disagree with kat_r0_sig.json
        try:
            checker.audit_oracle(packet)
            audited = True
        except Exception:
            audited = False
        self.assertTrue(audited)

    def test_demo_script_rejects_non_demo_tickets(self):
        from aeolus.demo.script import spec_analyst, architect, builder
        # DEMO-1 must be supported
        spec_res = spec_analyst("sys", {"ticket": "DEMO-1"})
        self.assertIn("requirements", spec_res)
        arch_res = architect("sys", {"ticket": "DEMO-1", "title": "Demo title"})
        self.assertIn("tasks", arch_res)
        build_res = builder("sys", {"ticket": "DEMO-1", "regression_test_required": False})
        self.assertIn("patch", build_res)

        # Real roadmap tickets like R0-PWR must be REJECTED with KeyError
        with self.assertRaises(KeyError):
            spec_analyst("sys", {"ticket": "R0-PWR"})

        with self.assertRaises(KeyError):
            architect("sys", {"ticket": "R0-PWR", "title": "Power"})

        with self.assertRaises(KeyError):
            builder("sys", {"ticket": "R0-PWR", "regression_test_required": False})


if __name__ == "__main__":
    unittest.main()
