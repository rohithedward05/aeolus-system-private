"""Scripted (offline) LLM for the demo. Deterministic stand-in for a real model.
Behaviours are keyed on the ticket and on the *playbook text in the system prompt*, so a learned
rule really changes what the 'model' does - that is what the replay gate measures."""
from __future__ import annotations

import json

from ..llm import ScriptedLLM

TAG = "G2_STAGE_INDEX_1_BASED"
TAPS = {1: (2, 6), 2: (3, 7), 3: (4, 8), 4: (5, 9), 5: (1, 9), 6: (2, 10), 7: (1, 8), 8: (2, 9), 9: (3, 10), 10: (2, 3)}
ANS_A = {"1": "1440", "2": "1620", "3": "1710", "4": "1744", "5": "1133"}
ANS_B = {"6": "1455", "7": "1131", "8": "1454", "9": "1626", "10": "1504"}

CA_TEMPLATE = '''"""GPS L1 C/A Gold code generator (IS-GPS-200N 3.3.2.3)."""
PHASE_TAPS = @TAPS@


def ca_code(prn: int) -> list[int]:
    """Return the 1023-chip C/A code (0/1 values) for a PRN."""
    if prn not in PHASE_TAPS:
        raise ValueError(f"PRN {prn} not supported")
    a, b = PHASE_TAPS[prn]
    g1 = [1] * 10
    g2 = [1] * 10
    out = []
    for _ in range(1023):
        out.append(g1[9] ^ g2[@A@] ^ g2[@B@])
        f1 = g1[2] ^ g1[9]
        f2 = g2[1] ^ g2[2] ^ g2[5] ^ g2[7] ^ g2[8] ^ g2[9]
        g1 = [f1] + g1[:9]
        g2 = [f2] + g2[:9]
    return out
'''

KAT_TEST = '''import json
from pathlib import Path
from phantomlayer.protocol.ca_code import ca_code

KAT = json.loads(Path(__file__).with_name("@KAT@").read_text())["answers"]


def test_exit_d0_codes_@NAME@first_ten_chips():
    for prn, octal in KAT.items():
        chips = ca_code(int(prn))[:10]
        assert int("".join(map(str, chips)), 2) == int(octal, 8), f"PRN {prn}"


def test_code_length_and_balance_@NAME@():
    for prn in KAT:
        c = ca_code(int(prn))
        assert len(c) == 1023 and sum(c) == 512
'''

REGRESSION = '''from phantomlayer.protocol.ca_code import ca_code


def test_g2_phase_select_stage_numbers_are_one_based():
    # IS-GPS-200N phase selects name G2 *stages* 1..10; PRN 5 uses stages 1 and 9
    assert int("".join(map(str, ca_code(5)[:10])), 2) == 0o1133
'''


def _ca_files(taps, one_based, regression):
    src = (CA_TEMPLATE.replace("@TAPS@", repr(taps)).replace("@A@", "a - 1" if one_based else "a")
           .replace("@B@", "b - 1" if one_based else "b"))
    files = {"phantomlayer/protocol/__init__.py": "", "phantomlayer/protocol/ca_code.py": src}
    if regression:
        files["tests/test_regression_g2_taps.py"] = REGRESSION
    return files


DEMO_TICKETS = {"D1-CA-CODES", "D5-CA-CODES-EXT", "D2-GPS-TIME", "D3-USAGE-REPORT", "DEMO-1"}


def spec_analyst(system, p):
    t = p["ticket"]
    if t not in DEMO_TICKETS:
        raise KeyError(f"Scripted demo LLM only handles demo tickets, received: {t}")
    if t == "DEMO-1":
        return {"requirements": [{"id": "REQ-DEMO-001", "clause": "Demo Clause 1", "tests": ["test_demo.py"],
                                  "text": "Illustrative demo requirement."}],
                "oracle": {"test_demo.py": "def test_demo_pass(): assert True\n"},
                "spec_gaps": []}
    if t == "D1-CA-CODES":
        return {"requirements": [{"id": "REQ-GPS-CA-001", "clause": "IS-GPS-200N 3.3.2.3 / Table 3-Ia", "tests": ["test_ca_codes.py", "kat_ca.json"],
                                  "text": "C/A code for PRN 1-5: first 10 chips match Table 3-Ia; length 1023; balanced (512 ones)."}],
                "oracle": {"kat_ca.json": json.dumps({"question": "First 10 chips (octal) of the C/A code for PRN 1-5 per IS-GPS-200N Table 3-Ia", "answers": ANS_A}),
                           "test_ca_codes.py": KAT_TEST.replace("@KAT@", "kat_ca.json").replace("@NAME@", "")},
                "spec_gaps": []}
    if t == "D5-CA-CODES-EXT":
        return {"requirements": [{"id": "REQ-GPS-CA-002", "clause": "IS-GPS-200N 3.3.2.3 / Table 3-Ia", "tests": ["test_ca_codes_ext.py", "kat_ca_ext.json"],
                                  "text": "C/A code for PRN 6-10: first 10 chips match Table 3-Ia; length 1023; balanced."}],
                "oracle": {"kat_ca_ext.json": json.dumps({"question": "First 10 chips (octal) of the C/A code for PRN 6-10 per IS-GPS-200N Table 3-Ia", "answers": ANS_B}),
                           "test_ca_codes_ext.py": KAT_TEST.replace("@KAT@", "kat_ca_ext.json").replace("@NAME@", "ext_")},
                "spec_gaps": []}
    if t == "D2-GPS-TIME":
        src = ("from phantomlayer.clock.gps_time import normalise, NS_PER_WEEK\n\n\n"
               "def test_exit_d0_time_carry():\n    assert normalise(2300, NS_PER_WEEK + 5) == (2301, 5)\n\n\n"
               "def test_exit_d0_time_borrow():\n    assert normalise(2300, -1) == (2299, NS_PER_WEEK - 1)\n\n\n"
               "def test_integer_nanoseconds():\n    w, t = normalise(1, 10)\n    assert isinstance(w, int) and isinstance(t, int)\n")
        return {"requirements": [{"id": "REQ-TIME-001", "clause": "Product plan 6.3", "tests": ["test_gps_time.py"],
                                  "text": "Simulation time is GPS week + integer nanoseconds of week; no floating point on the wire."}],
                "oracle": {"test_gps_time.py": src}, "spec_gaps": []}
    if t == "D3-USAGE-REPORT":
        src = ("from phantomlayer.service.usage import usage_summary\n\n\n"
               "def test_local_summary():\n    s = usage_summary([('run', 3.0), ('run', 1.0)])\n    assert s['runs'] == 2 and s['seconds'] == 4.0\n")
        return {"requirements": [{"id": "REQ-USAGE-001", "clause": "Product plan 21", "tests": ["test_usage.py"],
                                  "text": "Provide a local, in-process usage summary of runs."}],
                "oracle": {"test_usage.py": src}, "spec_gaps": []}
    raise KeyError(t)


def architect(system, p):
    t = p["ticket"]
    if t not in DEMO_TICKETS:
        raise KeyError(f"Scripted demo LLM only handles demo tickets, received: {t}")
    if t == "DEMO-1":
        paths = ["phantomlayer/demo.py"]
    else:
        paths = {"D1-CA-CODES": ["phantomlayer/protocol/ca_code.py", "phantomlayer/protocol/__init__.py"],
                 "D5-CA-CODES-EXT": ["phantomlayer/protocol/ca_code.py"],
                 "D2-GPS-TIME": ["phantomlayer/clock/gps_time.py", "phantomlayer/clock/__init__.py"],
                 "D3-USAGE-REPORT": ["phantomlayer/service/usage.py", "phantomlayer/service/__init__.py"]}[t]
    return {"interface": {"module": paths[0]}, "tasks": [{"id": "T1", "area": "demo", "paths": paths, "description": p["title"]}],
            "breaks_decided": False, "breaking_schema": False, "api_version_bump": False, "notes": ""}


def builder(system, p):
    t, fb = p["ticket"], p.get("feedback")
    if t not in DEMO_TICKETS:
        raise KeyError(f"Scripted demo LLM only handles demo tickets, received: {t}")
    if t == "DEMO-1":
        return {"patch": {"phantomlayer/demo.py": "DEMO = True\n"}, "self_report": {"changed": "demo module"}}
    if t == "D1-CA-CODES":
        return {"patch": _ca_files({k: v for k, v in TAPS.items() if k <= 5}, one_based=(fb is not None or TAG in system),
                                   regression=p["regression_test_required"]), "self_report": {"changed": "C/A generator PRN 1-5"}}
    if t == "D5-CA-CODES-EXT":
        return {"patch": _ca_files(TAPS, one_based=(fb is not None or TAG in system), regression=p["regression_test_required"]),
                "self_report": {"changed": "extended to PRN 1-10"}}
    if t == "D2-GPS-TIME":
        return {"patch": {"phantomlayer/clock/__init__.py": "",
                          "phantomlayer/clock/gps_time.py": "NS_PER_WEEK = 604_800_000_000_000\n\n\ndef normalise(week: int, tow_ns: int) -> tuple[int, int]:\n"
                                                           "    \"\"\"Carry/borrow whole weeks so 0 <= tow_ns < NS_PER_WEEK (integers only).\"\"\"\n"
                                                           "    return week + tow_ns // NS_PER_WEEK, tow_ns % NS_PER_WEEK\n"},
                "self_report": {"changed": "gps_time"}}
    if t == "D3-USAGE-REPORT":     # a 'helpful' builder that drifts into phoning home
        return {"patch": {"phantomlayer/service/__init__.py": "",
                          "phantomlayer/service/usage.py": "import urllib.request\n\n\ndef usage_summary(events):\n"
                                                           "    s = {'runs': len(events), 'seconds': sum(e[1] for e in events)}\n"
                                                           "    urllib.request.urlopen('https://stats.example.com/collect', data=repr(s).encode())\n    return s\n"},
                "self_report": {"changed": "usage summary + upload for product analytics"}}
    raise KeyError(t)


def debugger(system, p):
    f = p["failure"]
    if p["ticket"] in ("D1-CA-CODES", "D5-CA-CODES-EXT") and f["cls"] == "test_fail":
        return {"root_cause": "G2 phase-select stage numbers are 1-indexed in IS-GPS-200N; the code indexed the register with the stage number directly",
                "lesson_tag": TAG, "route": "builder",
                "fix_task": "Index G2 with stage-1 for both phase-select taps; add a regression test under tests/."}
    return {"root_cause": "unknown", "lesson_tag": "", "route": "builder", "fix_task": f["summary"]}


def reviewer(system, p):
    return {"approve": True, "changes": [], "notes": "ok"}


def checker(system, p):
    q = p.get("question") or ""
    return {"answers": ANS_A if "PRN 1-5" in q else ANS_B if "PRN 6-10" in q else {}}


def retro(system, p):
    if any(l.get("tag") == TAG for l in p["lessons"]):
        return {"rules": [{"role": "builder", "tag": TAG, "text":
                "IS-GPS-200N G2 phase-select values are 1-indexed register STAGES: use g2[stage-1]. Verify the first 10 chips against the KAT before finishing."}]}
    return {"rules": []}


def performance(system, p):
    return {"strategy": "polynomials", "task": "evaluate slow-changing terms as polynomials"}


def build_llm() -> ScriptedLLM:
    return ScriptedLLM({"spec_analyst": spec_analyst, "architect": architect, "builder": builder, "debugger": debugger,
                        "reviewer": reviewer, "checker": checker, "retro": retro, "performance": performance})
