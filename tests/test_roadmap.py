import json
import unittest
from pathlib import Path
try:
    from .helpers import HermeticTestCase
except ImportError:
    from helpers import HermeticTestCase

DATA = Path(__file__).parent.parent / "aeolus" / "data" / "roadmap.json"


class RoadmapTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.rm = json.loads(DATA.read_text(encoding="utf-8"))
        self.t = {x["id"]: x for x in self.rm["tickets"]}

    def test_ids_unique_and_deps_exist(self):
        self.assertEqual(len(self.t), len(self.rm["tickets"]))
        for t in self.t.values():
            for d in t.get("deps", []):
                self.assertIn(d, self.t, f"{t['id']} depends on unknown {d}")

    def test_no_cycles_and_engine_before_desktop(self):
        state = {}

        def visit(i):
            if state.get(i) == 1:
                self.fail(f"cycle at {i}")
            if state.get(i) == 2:
                return
            state[i] = 1
            for d in self.t[i].get("deps", []):
                visit(d)
            state[i] = 2
        for i in self.t:
            visit(i)
        self.assertIn("R3-A1", self.t["R4-A6"]["deps"])            # Desktop only after the control API

    def test_every_release_exit_tag_is_owned_by_a_ticket(self):
        tags = {g for t in self.t.values() for g in t.get("exit_tags", [])}
        for r in self.rm["releases"]:
            for ex in r["exit_tests"]:
                if ex["type"] == "oracle":
                    self.assertIn(ex["tag"], tags, f"{r['id']}: nobody produces {ex['tag']}")

    def test_founder_gates_present(self):
        self.assertEqual(self.t["R3-DECEPT"]["requires_founder"], ["redline"])
        self.assertEqual(self.t["H-LEGAL"]["kind"], "human")
        self.assertTrue(self.t["R3-RT"]["perf_gate"])


if __name__ == "__main__":
    unittest.main()
