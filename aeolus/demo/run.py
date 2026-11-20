from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

from ..config import Config
from ..marshal import Marshal
from ..runtime import Runtime
from .script import build_llm

SPEC = """IS-GPS-200N excerpt (paraphrased for the AEOLUS demo - not the full ICD text)
3.3.2.3 C/A-code generation: C/A = G1 xor G2(delayed), each a 10-stage LFSR initialised to all ones.
G1 polynomial 1 + x^3 + x^10. G2 polynomial 1 + x^2 + x^3 + x^6 + x^8 + x^9 + x^10.
The G2 delay is realised by XOR of two G2 *stages* (phase select); stage numbering starts at 1.
Table 3-Ia phase selects (stages): PRN1 2,6  PRN2 3,7  PRN3 4,8  PRN4 5,9  PRN5 1,9  PRN6 2,10  PRN7 1,8  PRN8 2,9  PRN9 3,10  PRN10 2,3
Table 3-Ia first 10 chips (octal): PRN1 1440 PRN2 1620 PRN3 1710 PRN4 1744 PRN5 1133 PRN6 1455 PRN7 1131 PRN8 1454 PRN9 1626 PRN10 1504
"""

DEMO_ROADMAP = {
    "releases": [
        {"id": "DEMO-A", "name": "Demo release A", "exit_tests": [{"type": "oracle", "tag": "exit_d0_codes"}, {"type": "oracle", "tag": "exit_d0_time"}]},
        {"id": "DEMO-B", "name": "Demo release B (needs the founder)", "exit_tests": []}],
    "tickets": [
        {"id": "D1-CA-CODES", "release": "DEMO-A", "title": "GPS C/A codes PRN 1-5", "area": "protocol", "modules": ["phantomlayer/protocol/"], "spec_refs": ["IS-GPS-200N"], "exit_tags": ["exit_d0_codes"], "estimate_h": 2},
        {"id": "D2-GPS-TIME", "release": "DEMO-A", "title": "GPS time as week + integer ns", "area": "signals", "modules": ["phantomlayer/clock/"], "exit_tags": ["exit_d0_time"], "estimate_h": 1},
        {"id": "D5-CA-CODES-EXT", "release": "DEMO-A", "title": "Extend C/A codes to PRN 6-10", "area": "protocol", "modules": ["phantomlayer/protocol/"], "spec_refs": ["IS-GPS-200N"], "deps": ["D1-CA-CODES"], "exit_tags": ["exit_d0_codes"], "estimate_h": 1},
        {"id": "D3-USAGE-REPORT", "release": "DEMO-B", "title": "Local usage summary", "area": "service", "modules": ["phantomlayer/service/"], "estimate_h": 1},
        {"id": "D4-DECEPTION-LIB", "release": "DEMO-B", "title": "Add a new deception profile level", "area": "interference", "requires_founder": ["redline"], "estimate_h": 4},
        {"id": "H-LEGAL", "release": "DEMO-B", "kind": "human", "title": "Legal review of licence boundaries", "requires_founder": ["legal"]}]}


def make_project(root: Path) -> None:
    (root / "specs").mkdir(parents=True, exist_ok=True)
    (root / "specs" / "IS-GPS-200N-excerpt.txt").write_text(SPEC, encoding="utf-8")
    (root / "phantomlayer").mkdir(exist_ok=True)
    (root / "phantomlayer" / "__init__.py").write_text("", encoding="utf-8")
    (root / "ARCHITECTURE.md").write_text("# PhantomLayer (demo)\nPure-Python engine packages under phantomlayer/.\n", encoding="utf-8")


def run_demo(workdir: Path | None = None) -> dict:
    root = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="aeolus-demo-"))
    make_project(root)
    cfg = Config(project=root, flaky_reruns=2, rederive_fraction=1.0)
    rt = Runtime.build(cfg, build_llm())
    m = Marshal(rt, copy.deepcopy(DEMO_ROADMAP))
    print(f"[demo] project: {root}\n[demo] running the pipeline with no human input...\n")
    summary = m.run()
    print("== Ticket outcomes ==")
    for r in rt.ledger.query("ticket_closed"):
        print(f"  {r['ticket']:<18} {r['data']['status']:<8} attempts={r['data']['attempts']}  {r['data']['note'][:70]}")
    print("\n== Failures handled (Debugger) ==")
    for r in rt.ledger.query("failure"):
        d = r["data"]
        print(f"  {r['ticket']}: [{d['cls']}] -> {d['route']}  tag={d['tag']}")
    print("\n== Self-improvement ==")
    for r in rt.ledger.query("playbook_promoted") + rt.ledger.query("playbook_rejected"):
        print(f"  {r['kind']}: {r['data'].get('tag')}  {r['data'].get('why') or r['data'].get('reason')}")
    print("\n== Release candidates ==", summary["candidates"])
    ok, bad = rt.ledger.verify()
    print(f"== Ledger {'intact' if ok else 'TAMPERED'} ({sum(1 for _ in rt.ledger.records())} records) | oracle {'intact' if not rt.oracle.verify() else 'TAMPERED'}")
    ev = rt.ledger.evidence_chain("REQ-GPS-CA-001")
    print(f"== Evidence chain REQ-GPS-CA-001: ticket={ev['ticket']} tests={ev['tests']} code={ev['code']} complete={ev['complete']}")
    print("\n" + rt.queue.digest(m.status_header()))
    return summary


if __name__ == "__main__":
    run_demo()
