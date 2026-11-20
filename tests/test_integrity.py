import ast
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

from aeolus.agents.spec_analyst import SpecAnalyst
from aeolus.agents.architect import Architect
from aeolus.config import Config
from aeolus.models import AgentError, Budget, FC, Stop, Ticket, WorkPacket
from aeolus.pipeline import Pipeline
from aeolus.runtime import Runtime
from aeolus.specs import add_spec
from helpers import make_rt, ok_reviewer, HermeticTestCase

V1_TEST = "def test_v(): assert True\n"


class SpecAnalystTraceabilityTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-spec-test-"))
        (self.tmp / "specs").mkdir(parents=True, exist_ok=True)
        # Create a valid spec file >= 20 KB
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("IS-GPS-200N Specification text\n" * 1000, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_spec_analyst_accepts_exact_oracle_name(self):
        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "3.1", "text": "desc", "tests": ["test_exact.py"]}],
                "oracle": {"test_exact.py": V1_TEST},
                "spec_gaps": []
            }
        }, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        SpecAnalyst(rt).run(packet)
        self.assertEqual(packet.requirements[0]["tests"], ["test_exact.py"])

    def test_spec_analyst_accepts_name_with_py_appended(self):
        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "3.1", "text": "desc", "tests": ["test_base"]}],
                "oracle": {"test_base.py": V1_TEST},
                "spec_gaps": []
            }
        }, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        SpecAnalyst(rt).run(packet)
        self.assertEqual(packet.requirements[0]["tests"], ["test_base.py"])

    def test_spec_analyst_reasks_on_unknown_test_and_succeeds(self):
        call_count = [0]
        def ask_mock(s, p):
            call_count[0] += 1
            if call_count[0] == 1:
                # First response cites unknown test
                return {
                    "requirements": [{"id": "REQ-1", "clause": "3.1", "text": "desc", "tests": ["test_bad_name"]}],
                    "oracle": {"test_real.py": V1_TEST},
                    "spec_gaps": []
                }
            else:
                # Corrected response after re-ask
                return {
                    "requirements": [{"id": "REQ-1", "clause": "3.1", "text": "desc", "tests": ["test_real.py"]}],
                    "oracle": {"test_real.py": V1_TEST},
                    "spec_gaps": []
                }

        rt = make_rt({"spec_analyst": ask_mock}, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        SpecAnalyst(rt).run(packet)
        self.assertEqual(call_count[0], 2)
        self.assertEqual(packet.requirements[0]["tests"], ["test_real.py"])

    def test_spec_analyst_parks_when_reask_fails(self):
        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "3.1", "text": "desc", "tests": ["test_bad_name"]}],
                "oracle": {"test_real.py": V1_TEST},
                "spec_gaps": []
            }
        }, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        with self.assertRaises(Stop):
            SpecAnalyst(rt).run(packet)
        self.assertTrue(any(i.kind == "spec_gap" for i in rt.queue.open()))
        self.assertIn("Invalid test citation", rt.queue.open()[0].title)


class PipelineFeedbackRetryTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-pipe-test-"))
        (self.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("IS-GPS-200N Specification text\n" * 1000, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_pipeline_retries_spec_analyst_on_agent_error(self):
        attempts = [0]
        def flake_spec(s, p):
            attempts[0] += 1
            if attempts[0] < 2:
                raise AgentError("spec_analyst: malformed JSON response")
            return {
                "requirements": [{"id": "REQ-1", "clause": "1", "text": "t", "tests": ["test_v.py"]}],
                "oracle": {"test_v.py": V1_TEST}, "spec_gaps": []
            }

        rt = make_rt({
            "spec_analyst": flake_spec,
            "architect": lambda s, p: {"tasks": [{"id": "T", "paths": ["src/v.py"]}], "breaks_decided": False},
            "builder": lambda s, p: {"patch": {"src/v.py": "V = 1\n"}},
            "checker": lambda s, p: {"answers": {}},
            "reviewer": ok_reviewer,
            "debugger": lambda s, p: {},
            "retro": lambda s, p: {"rules": []},
            "performance": lambda s, p: {}
        }, root=self.tmp)

        t = Ticket("T1", "t", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertEqual(attempts[0], 2)
        self.assertEqual(res.status, "merged")
        self.assertTrue(any(r["kind"] == "spec_retry" for r in rt.ledger.records()))

    def test_pipeline_parks_spec_analyst_after_max_retries(self):
        def bad_spec(s, p):
            raise AgentError("spec_analyst: invalid JSON format")

        rt = make_rt({"spec_analyst": bad_spec}, root=self.tmp)
        t = Ticket("T1", "t", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertEqual(res.status, "parked")
        self.assertTrue(any("spec failed after 2 retries" in i.title for i in rt.queue.open()))

    def test_pipeline_retries_architect_on_agent_error(self):
        attempts = [0]
        def flake_arch(s, p):
            attempts[0] += 1
            if attempts[0] < 2:
                raise AgentError("architect: unparseable tasks")
            return {"tasks": [{"id": "T", "paths": ["src/v.py"]}], "breaks_decided": False}

        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "1", "text": "t", "tests": ["test_v.py"]}],
                "oracle": {"test_v.py": V1_TEST}, "spec_gaps": []
            },
            "architect": flake_arch,
            "builder": lambda s, p: {"patch": {"src/v.py": "V = 1\n"}},
            "checker": lambda s, p: {"answers": {}},
            "reviewer": ok_reviewer,
            "debugger": lambda s, p: {},
            "retro": lambda s, p: {"rules": []},
            "performance": lambda s, p: {}
        }, root=self.tmp)

        t = Ticket("T1", "t", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertEqual(attempts[0], 2)
        self.assertEqual(res.status, "merged")
        self.assertTrue(any(r["kind"] == "architect_retry" for r in rt.ledger.records()))

    def test_pipeline_retry_passes_exact_error_to_retry_prompt(self):
        attempts = [0]
        def flake_spec(system_prompt, payload):
            attempts[0] += 1
            if attempts[0] == 1:
                raise AgentError("SPECIFIC_ERROR_CODE_42: requirement ids must start with REQ-")
            prompt_and_payload = str(system_prompt) + " " + str(payload)
            if "SPECIFIC_ERROR_CODE_42" not in prompt_and_payload:
                raise AgentError("FAILED: Error text was not provided in retry prompt!")
            return {
                "requirements": [{"id": "REQ-1", "clause": "1", "text": "t", "tests": ["test_v.py"]}],
                "oracle": {"test_v.py": V1_TEST}, "spec_gaps": []
            }

        rt = make_rt({
            "spec_analyst": flake_spec,
            "architect": lambda s, p: {"tasks": [{"id": "T", "paths": ["src/v.py"]}], "breaks_decided": False},
            "builder": lambda s, p: {"patch": {"src/v.py": "V = 1\n"}},
            "checker": lambda s, p: {"answers": {}},
            "reviewer": ok_reviewer,
            "debugger": lambda s, p: {},
            "retro": lambda s, p: {"rules": []},
            "performance": lambda s, p: {}
        }, root=self.tmp)

        t = Ticket("T1", "t", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertEqual(attempts[0], 2)
        self.assertEqual(res.status, "merged")


class SpecsIngestionTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-specs-ingest-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_specs_add_converts_real_pdf_with_metadata(self):
        # Locate real IS-GPS-200N.pdf in project root
        pdf_path = Path(__file__).parent.parent / "IS-GPS-200N.pdf"
        if not pdf_path.exists():
            self.skipTest("IS-GPS-200N.pdf not in project root")

        meta = add_spec(pdf_path, name="IS-GPS-200N", dest_dir=self.tmp)
        self.assertTrue((self.tmp / "IS-GPS-200N.txt").exists())
        self.assertTrue((self.tmp / "IS-GPS-200N.meta.json").exists())
        txt = (self.tmp / "IS-GPS-200N.txt").read_text(encoding="utf-8")
        self.assertGreater(len(txt), 20_000, "Spec text should exceed 20 KB")
        self.assertIn("--- Page", txt, "Should preserve page boundaries")
        self.assertIn("Table", txt)

    def test_spec_missing_or_under_20kb_parks_ticket(self):
        # Spec file is under 20 KB (stub)
        (self.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("Small stub specification\n", encoding="utf-8")
        
        rt = make_rt({}, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        with self.assertRaises(Stop):
            SpecAnalyst(rt).run(packet)
        self.assertTrue(any(i.kind == "spec_missing" for i in rt.queue.open()))

    def test_specs_add_rejects_nul_bytes(self):
        bad_txt = self.tmp / "corrupted.txt"
        bad_txt.write_bytes(b"Valid header text\x00\x00\x00corrupted with NUL bytes" + b"A" * 25000)
        with self.assertRaises(ValueError) as ctx:
            add_spec(bad_txt, name="CORRUPT-SPEC", dest_dir=self.tmp)
        self.assertIn("NUL", str(ctx.exception))

    def test_runtime_specs_for_section_aware_retrieval(self):
        # Create spec text with sections across multiple pages
        spec_text = (
            "--- Page 1 of 5 ---\n"
            "Front Matter and Change Log\n"
            "TOC\n\x0c"
            "--- Page 2 of 5 ---\n"
            "3.3.1.6 User-Received Signal Levels\n"
            "Table 3-Va: The minimum received power for Block IIR, IIR-M, IIF, GPS III, GPS IIIF on Channel L1 Signal C/A shall be -158.5 dBW.\n\x0c"
            "--- Page 3 of 5 ---\n"
            "3.3.2.3 C/A Code Generator\n"
            "G1 and G2 10-stage LFSR generators.\n\x0c"
            "--- Page 4 of 5 ---\n"
            "20.3.3 Navigation Message\n"
            "LNAV 300 bit subframes at 50 bps.\n\x0c"
            "--- Page 5 of 5 ---\n"
            "Appendix\n"
        )
        spec_file = self.tmp / "specs" / "IS-GPS-200N.txt"
        spec_file.parent.mkdir(parents=True, exist_ok=True)
        spec_file.write_text(spec_text * 100, encoding="utf-8") # make > 20KB
        
        # Write index
        index = [
            {"spec": "IS-GPS-200N", "section": "3.3.1.6", "title": "User-Received Signal Levels", "page": 2, "keywords": ["power", "minimum"]},
            {"spec": "IS-GPS-200N", "section": "3.3.2.3", "title": "C/A Code Generator", "page": 3, "keywords": ["code", "generator", "ca"]},
            {"spec": "IS-GPS-200N", "section": "20.3.3", "title": "Navigation Message", "page": 4, "keywords": ["navigation", "message", "lnav"]}
        ]
        (self.tmp / "specs" / "IS-GPS-200N.index.json").write_text(json.dumps(index), encoding="utf-8")

        rt = make_rt({}, root=self.tmp)
        ticket = Ticket("T1", "C/A Code Generator", spec_refs=["IS-GPS-200N: 3.3.2.3"])
        retrieved = rt.specs_for(["IS-GPS-200N"], ticket=ticket)
        spec_content = retrieved.get("IS-GPS-200N.txt", "")
        self.assertIn("3.3.2.3", spec_content, "Retrieved text must contain the requested section")
        self.assertIn("Page", spec_content, "Retrieved text must include page numbers")

    def test_spec_analyst_validates_spec_citation_exists_in_index(self):
        # Create spec and index
        (self.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("Valid spec text\n" * 1500, encoding="utf-8")
        index = [
            {"spec": "IS-GPS-200N", "section": "3.3.2.3", "title": "C/A Code Generator", "page": 3, "keywords": ["ca", "code"]}
        ]
        (self.tmp / "specs" / "IS-GPS-200N.index.json").write_text(json.dumps(index), encoding="utf-8")

        # Spec Analyst response cites fake section 99.99.99 on Page 999
        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{
                    "id": "REQ-1",
                    "clause": "IS-GPS-200N Section 99.99.99, Page 999",
                    "text": "fake requirement",
                    "tests": ["test_sample.py"]
                }],
                "oracle": {"test_sample.py": V1_TEST},
                "spec_gaps": []
            }
        }, root=self.tmp)
        packet = WorkPacket(Ticket("T1", "t", spec_refs=["IS-GPS-200N"]), Budget())
        with self.assertRaises(Stop):
            SpecAnalyst(rt).run(packet)
        self.assertTrue(any(i.kind == "spec_gap" for i in rt.queue.open()))
        self.assertIn("Invalid specification citation", rt.queue.open()[0].title)

    def test_spec_citations_in_docs_match_actual_spec_pages(self):
        from scripts.spec_cite import cite_spec

        # Authoritative verified citations that MUST match real pages and sections in specs/
        authoritative_citations = [
            # IRNSS Facts
            {"spec": "IRNSS-SPS-ICD", "pattern": r"25\s*bps", "expected_page": 22, "expected_section": "4.1.1"},
            {"spec": "IRNSS-SPS-ICD", "pattern": r"rate 1/2", "expected_page": 23, "expected_section": "5.2"},
            {"spec": "IRNSS-SPS-ICD", "pattern": r"600\s*symbols", "expected_page": 23, "expected_section": "5"},
            {"spec": "IRNSS-SPS-ICD", "pattern": r"2400\s*symbols", "expected_page": 25, "expected_section": "5.9"},
            {"spec": "IRNSS-SPS-ICD", "pattern": r"48\s*sec", "expected_page": 51, "expected_section": "6.3"},

            # GPS Facts
            {"spec": "IS-GPS-200N", "pattern": r"-158\.5", "expected_page": 35, "expected_section": "Table 3-Va"},
            {"spec": "IS-GPS-200N", "pattern": r"300\s*bits", "expected_page": 98, "expected_section": "20.3.2"},
            {"spec": "IS-GPS-200N", "pattern": r"every 6 seconds", "expected_page": 110, "expected_section": "20.3.3.2"},
        ]

        for item in authoritative_citations:
            matches = cite_spec(item["spec"], item["pattern"], specs_dir="specs")
            self.assertTrue(matches, f"Pattern {item['pattern']} not found in {item['spec']}")
            matching_pages = [m["page"] for m in matches]
            self.assertIn(item["expected_page"], matching_pages,
                          f"Expected pattern {item['pattern']} on page {item['expected_page']}, but found on {matching_pages}")
            page_match = next(m for m in matches if m["page"] == item["expected_page"])
            self.assertIn(item["expected_section"], page_match["section"],
                          f"Expected section {item['expected_section']} on page {item['expected_page']}, got: {page_match['section']}")

    def test_old_hallucinated_citations_fail(self):
        from scripts.spec_cite import cite_spec
        # Demonstrating that the old wrong citations fail verification against authoritative text:
        # 1. Old claim: IRNSS 600 symbols is at Section 6.1 on Page 23 (Section 6.1 is not on Page 23)
        matches = cite_spec("IRNSS-SPS-ICD", r"600\s*symbols", specs_dir="specs")
        p23_match = next(m for m in matches if m["page"] == 23)
        self.assertNotIn("6.1", p23_match["section"])

        # 2. Old claim: IRNSS 2400 symbols is at Section 6.2 on Page 25 (Section 6.2 is not on Page 25)
        m2400 = cite_spec("IRNSS-SPS-ICD", r"2400\s*symbols", specs_dir="specs")
        p25_match = next(m for m in m2400 if m["page"] == 25)
        self.assertNotIn("6.2", p25_match["section"])

        # 3. Old claim: GPS -158.5 dBW is at Section 3.3.1.4 on Page 35 (Section 3.3.1.4 is not on Page 35)
        m_pwr = cite_spec("IS-GPS-200N", r"-158\.5", specs_dir="specs")
        p35_match = next(m for m in m_pwr if m["page"] == 35)
        self.assertNotIn("3.3.1.4", p35_match["section"])

    def test_gps_min_power_citation_integrity(self):
        from scripts.spec_cite import cite_spec

        # Authoritative spec checks via cite_spec
        matches = cite_spec("IS-GPS-200N", r"-158\.5", specs_dir="specs")
        self.assertTrue(len(matches) >= 6, f"Expected at least 6 citations for -158.5 in IS-GPS-200N, got {len(matches)}")

        # Verify page 35 matches Table 3-Va
        p35_matches = [m for m in matches if m["page"] == 35]
        self.assertTrue(any("Table 3-Va" in m["section"] for m in p35_matches))

        # Verify page 36 matches Table 3-Vb
        p36_matches = [m for m in matches if m["page"] == 36]
        self.assertTrue(any("Table 3-Vb" in m["section"] for m in p36_matches))

        # Negative test helper: verifies that citing -158.5 dBW without naming the table on the cited page is rejected
        def validate_doc_citation(text: str) -> None:
            for line in text.splitlines():
                if "-158.5" in line:
                    # If page 35 is cited, Table 3-Va must be named
                    if "page 35" in line.lower() or "p. 35" in line.lower() or "p35" in line.lower():
                        if "Table 3-Va" not in line and "Table 3-V" not in line:
                            raise ValueError(f"Citation cites page 35 for -158.5 dBW without naming Table 3-Va: '{line.strip()}'")
                    # If page 36 is cited, Table 3-Vb must be named
                    if "page 36" in line.lower() or "p. 36" in line.lower() or "p36" in line.lower():
                        if "Table 3-Vb" not in line:
                            raise ValueError(f"Citation cites page 36 for -158.5 dBW without naming Table 3-Vb: '{line.strip()}'")
                    # Must not be a bare number without table context or specification section
                    if "dBW" in line and not any(kw in line for kw in ("Table", "Section", "Table 3-Va", "Table 3-Vb", "round(-158.5")):
                        raise ValueError(f"Bare citation of -158.5 dBW without table or section: '{line.strip()}'")

        # Verify project docs comply
        for doc_path in [Path("docs/DECISIONS.md"), Path("aeolus/data/roadmap.json")]:
            if doc_path.exists():
                validate_doc_citation(doc_path.read_text(encoding="utf-8"))

        # Verify negative test: invalid citations fail
        invalid_doc_p35 = "GPS L1 C/A minimum received power is -158.5 dBW at Page 35."
        with self.assertRaises(ValueError) as ctx:
            validate_doc_citation(invalid_doc_p35)
        self.assertIn("Table 3-Va", str(ctx.exception))

        invalid_doc_p36 = "GPS L1 C/A minimum received power is -158.5 dBW at Page 36."
        with self.assertRaises(ValueError) as ctx:
            validate_doc_citation(invalid_doc_p36)
        self.assertIn("Table 3-Vb", str(ctx.exception))


class FlaggedTableMisalignmentAndCrossCheckTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.spec_file = Path("specs/IS-GPS-200N.txt")
        self.assertTrue(self.spec_file.is_file(), "specs/IS-GPS-200N.txt must exist")
        full_spec = self.spec_file.read_text(encoding="utf-8")
        p25_start = full_spec.find("--- Page 25 of 248 ---")
        p26_start = full_spec.find("--- Page 26 of 248 ---")
        self.assertTrue(p25_start != -1 and p26_start != -1)
        self.page_25_fixture = full_spec[p25_start:p26_start]

    def test_flagged_table_marker_present_on_retrieval(self):
        from aeolus.specs import TABLE_MISALIGNED_MARKER, wrap_flagged_table

        wrapped = wrap_flagged_table(self.page_25_fixture, "Table 3-Ia")
        self.assertIn(TABLE_MISALIGNED_MARKER, wrapped)
        self.assertTrue(wrapped.startswith(TABLE_MISALIGNED_MARKER))
        self.assertTrue(wrapped.endswith(TABLE_MISALIGNED_MARKER))

    def test_requirement_citing_table_3ia_without_flag_is_rejected(self):
        from aeolus.specs import validate_flagged_table_requirements

        # Non-computable value with no table_unverified flag
        req_unflagged = [
            {"id": "REQ-1", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "P-code X2 delay chips = 1"}
        ]
        is_valid, err, needs_park, _ = validate_flagged_table_requirements(req_unflagged, spec_text=self.page_25_fixture)
        self.assertFalse(is_valid)
        self.assertIn("without 'table_unverified': true", err)

        # In SpecAnalyst execution: raises AgentError when requirement lacks flag
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-tbl-test-"))
        try:
            (tmp / "specs").mkdir(parents=True, exist_ok=True)
            (tmp / "specs" / "IS-GPS-200N.txt").write_text(self.spec_file.read_text(encoding="utf-8"), encoding="utf-8")
            rt = make_rt({
                "spec_analyst": lambda s, p: {
                    "requirements": [
                        {"id": "REQ-1", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "P-code X2 delay chips = 1", "tests": ["test_t.py"]}
                    ],
                    "oracle": {"test_t.py": "def test_t(): assert True\n"},
                    "spec_gaps": []
                }
            }, root=tmp)
            packet = WorkPacket(Ticket("T1", "test ticket", spec_refs=["IS-GPS-200N"]), Budget())
            with self.assertRaises(AgentError) as ctx:
                SpecAnalyst(rt).run(packet)
            self.assertIn("without 'table_unverified': true", str(ctx.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_requirement_citing_table_3ia_with_flag_parks_ticket(self):
        from aeolus.specs import validate_flagged_table_requirements

        req_flagged = [
            {"id": "REQ-1", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "P-code X2 delay chips = 1", "table_unverified": True}
        ]
        is_valid, err, needs_park, park_reason = validate_flagged_table_requirements(req_flagged, spec_text=self.page_25_fixture)
        self.assertTrue(is_valid)
        self.assertTrue(needs_park)
        self.assertIn("Founder spot-check required", park_reason)

        # In SpecAnalyst execution: raises Stop and ticket is parked
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-tbl-test-"))
        try:
            (tmp / "specs").mkdir(parents=True, exist_ok=True)
            (tmp / "specs" / "IS-GPS-200N.txt").write_text(self.spec_file.read_text(encoding="utf-8"), encoding="utf-8")
            rt = make_rt({
                "spec_analyst": lambda s, p: {
                    "requirements": [
                        {"id": "REQ-1", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "P-code X2 delay chips = 1", "table_unverified": True, "tests": ["test_t.py"]}
                    ],
                    "oracle": {"test_t.py": "def test_t(): assert True\n"},
                    "spec_gaps": []
                }
            }, root=tmp)
            packet = WorkPacket(Ticket("T1", "test ticket", spec_refs=["IS-GPS-200N"]), Budget())
            with self.assertRaises(Stop):
                SpecAnalyst(rt).run(packet)
            open_items = rt.queue.open()
            self.assertTrue(any(i.kind == "table_unverified" for i in open_items))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_computational_cross_check_catches_misaligned_prn3_and_verifies_prn1(self):
        from aeolus.specs import cross_check_ca_first_10_chips, validate_flagged_table_requirements

        # In page 25 pdftotext -layout: 1440 prints next to PRN 3 line due to layout shift.
        # Computational cross-check must detect that 1440 is FALSE for PRN 3:
        self.assertFalse(cross_check_ca_first_10_chips(3, "1440", spec_text=self.page_25_fixture))

        # The true computed value for PRN 3 (taps 4, 8) is 1710:
        self.assertTrue(cross_check_ca_first_10_chips(3, "1710", spec_text=self.page_25_fixture))

        # For PRN 1 (taps 2, 6), 1440 is the true computed value:
        self.assertTrue(cross_check_ca_first_10_chips(1, "1440", spec_text=self.page_25_fixture))
        self.assertTrue(cross_check_ca_first_10_chips(1, "1100100000", spec_text=self.page_25_fixture))

        # A requirement with matching PRN 1 computation is auto-verified and does NOT park:
        req_matching = [
            {"id": "REQ-1", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "PRN 1 first 10 chips 1440"}
        ]
        is_valid, err, needs_park, _ = validate_flagged_table_requirements(req_matching, spec_text=self.page_25_fixture)
        self.assertTrue(is_valid)
        self.assertFalse(needs_park)
        self.assertTrue(req_matching[0].get("cross_checked_by_computation"))
        self.assertFalse(req_matching[0].get("table_unverified"))

        # A requirement with misaligned PRN 3 = 1440 without flag is rejected:
        req_misaligned = [
            {"id": "REQ-2", "clause": "IS-GPS-200N Table 3-Ia, Page 25", "text": "PRN 3 first 10 chips 1440"}
        ]
        is_valid, err, needs_park, _ = validate_flagged_table_requirements(req_misaligned, spec_text=self.page_25_fixture)
        self.assertFalse(is_valid)
        self.assertIn("without 'table_unverified': true", err)

    def test_all_32_prns_cross_checked_by_computation(self):
        from aeolus.specs import cross_check_ca_first_10_chips

        expected_octals = {
            1: "1440", 2: "1620", 3: "1710", 4: "1744", 5: "1133", 6: "1455", 7: "1131", 8: "1454",
            9: "1626", 10: "1504", 11: "1642", 12: "1750", 13: "1764", 14: "1772", 15: "1775", 16: "1776",
            17: "1156", 18: "1467", 19: "1633", 20: "1715", 21: "1746", 22: "1763", 23: "1063", 24: "1706",
            25: "1743", 26: "1761", 27: "1770", 28: "1774", 29: "1127", 30: "1453", 31: "1625", 32: "1712",
        }
        for prn, expected in expected_octals.items():
            self.assertTrue(
                cross_check_ca_first_10_chips(prn, expected),
                f"PRN {prn} expected {expected} failed computational cross-check"
            )


class SymbolsLostAndUnverifiedTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.spec_file = Path("specs/IRNSS-SPS-ICD.txt")
        self.assertTrue(self.spec_file.is_file(), "specs/IRNSS-SPS-ICD.txt must exist")
        full_spec = self.spec_file.read_text(encoding="utf-8")
        p15_start = full_spec.find("--- Page 15 of 72 ---")
        p16_start = full_spec.find("--- Page 16 of 72 ---")
        self.assertTrue(p15_start != -1 and p16_start != -1, "Page 15 must be present in IRNSS-SPS-ICD.txt")
        self.page_15_fixture = full_spec[p15_start:p16_start]

        p18_start = full_spec.find("--- Page 18 of 72 ---")
        p19_start = full_spec.find("--- Page 19 of 72 ---")
        self.assertTrue(p18_start != -1 and p19_start != -1, "Page 18 must be present in IRNSS-SPS-ICD.txt")
        self.page_18_fixture = full_spec[p18_start:p19_start]
        self.assertTrue(
            "elevation angle is" in self.page_18_fixture and "higher than 5°" in self.page_18_fixture,
            "NavIC page 18 fixture must contain 'elevation angle is higher than 5°'",
        )

    def test_navic_page_18_fixture_indexing_is_clean(self):
        from aeolus.specs import build_section_index

        index = build_section_index("IRNSS-SPS-ICD", [self.page_18_fixture])
        sec_map = {item["section"]: item for item in index}

        self.assertIn("3.5", sec_map)
        self.assertFalse(sec_map["3.5"]["symbols_lost"])
        self.assertEqual(sec_map["3.5"]["lost_count"], 0)

        self.assertIn("3.8.1", sec_map)
        self.assertFalse(sec_map["3.8.1"]["symbols_lost"])
        self.assertEqual(sec_map["3.8.1"]["lost_count"], 0)

        self.assertIn("3.8.2", sec_map)
        self.assertFalse(sec_map["3.8.2"]["symbols_lost"])
        self.assertEqual(sec_map["3.8.2"]["lost_count"], 0)

    def test_navic_page_15_fixture_indexing_marks_symbols_lost(self):
        from aeolus.specs import build_section_index

        index = build_section_index("IRNSS-SPS-ICD", [self.page_15_fixture])
        sec_map = {item["section"]: item for item in index}

        self.assertIn("3.3.2.1", sec_map)
        self.assertTrue(sec_map["3.3.2.1"]["symbols_lost"])
        self.assertEqual(sec_map["3.3.2.1"]["lost_count"], 3)

    def test_requirement_citing_symbols_lost_without_flag_is_rejected(self):
        from aeolus.specs import validate_symbols_lost_requirements

        # Section 3.3.2.1 has PUA symbols: rejected without symbols_unverified flag
        req_unflagged = [
            {"id": "REQ-NAVIC-1", "clause": "IRNSS-SPS-ICD Section 3.3.2.1, Page 15", "text": "Mathematical Description"}
        ]
        is_valid, err, needs_park, _ = validate_symbols_lost_requirements(req_unflagged, spec_text=self.page_15_fixture)
        self.assertFalse(is_valid)
        self.assertIn("without 'symbols_unverified': true", err)

        # In SpecAnalyst execution: raises AgentError
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-sym-test-"))
        try:
            (tmp / "specs").mkdir(parents=True, exist_ok=True)
            (tmp / "specs" / "IRNSS-SPS-ICD.txt").write_text(self.spec_file.read_text(encoding="utf-8"), encoding="utf-8")
            rt = make_rt({
                "spec_analyst": lambda s, p: {
                    "requirements": [
                        {
                            "id": "REQ-NAVIC-1",
                            "clause": "IRNSS-SPS-ICD Section 3.3.2.1, Page 15",
                            "text": "Mathematical Description",
                            "tests": ["test_navic.py"],
                        }
                    ],
                    "oracle": {"test_navic.py": "def test_navic(): assert True\n"},
                    "spec_gaps": [],
                }
            }, root=tmp)
            packet = WorkPacket(Ticket("T1", "test navic", spec_refs=["IRNSS-SPS-ICD"]), Budget())
            with self.assertRaises(AgentError) as ctx:
                SpecAnalyst(rt).run(packet)
            self.assertIn("without 'symbols_unverified': true", str(ctx.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_requirement_citing_symbols_lost_with_flag_parks_ticket(self):
        from aeolus.specs import validate_symbols_lost_requirements

        # With symbols_unverified flag: accepted and flagged for founder spot-check
        req_flagged = [
            {
                "id": "REQ-NAVIC-1",
                "clause": "IRNSS-SPS-ICD Section 3.3.2.1, Page 15",
                "text": "Mathematical Description",
                "symbols_unverified": True,
            }
        ]
        is_valid, err, needs_park, park_reason = validate_symbols_lost_requirements(req_flagged, spec_text=self.page_15_fixture)
        self.assertTrue(is_valid)
        self.assertTrue(needs_park)
        self.assertIn("Founder spot-check required", park_reason)
        self.assertIn("3 lost symbol(s)", park_reason)

        # In SpecAnalyst execution: raises Stop and ticket is parked under kind='symbols_unverified'
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-sym-test-"))
        try:
            (tmp / "specs").mkdir(parents=True, exist_ok=True)
            (tmp / "specs" / "IRNSS-SPS-ICD.txt").write_text(self.spec_file.read_text(encoding="utf-8"), encoding="utf-8")
            rt = make_rt({
                "spec_analyst": lambda s, p: {
                    "requirements": [
                        {
                            "id": "REQ-NAVIC-1",
                            "clause": "IRNSS-SPS-ICD Section 3.3.2.1, Page 15",
                            "text": "Mathematical Description",
                            "symbols_unverified": True,
                            "tests": ["test_navic.py"],
                        }
                    ],
                    "oracle": {"test_navic.py": "def test_navic(): assert True\n"},
                    "spec_gaps": [],
                }
            }, root=tmp)
            packet = WorkPacket(Ticket("T1", "test navic", spec_refs=["IRNSS-SPS-ICD"]), Budget())
            with self.assertRaises(Stop):
                SpecAnalyst(rt).run(packet)
            open_items = rt.queue.open()
            self.assertTrue(any(i.kind == "symbols_unverified" for i in open_items))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_requirement_citing_clean_section_does_not_park(self):
        from aeolus.specs import validate_symbols_lost_requirements

        # Section 3.8.1 on Page 18 is clean: does not require symbols_unverified
        req_clean = [
            {
                "id": "REQ-NAVIC-2",
                "clause": "IRNSS-SPS-ICD Section 3.8.1, Page 18",
                "text": "Minimum received power when elevation angle is higher than 5°",
            }
        ]
        is_valid, err, needs_park, _ = validate_symbols_lost_requirements(req_clean, spec_text=self.page_18_fixture)
        self.assertTrue(is_valid)
        self.assertFalse(needs_park)

        # In SpecAnalyst execution: completes without Stop
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-sym-test-"))
        try:
            (tmp / "specs").mkdir(parents=True, exist_ok=True)
            (tmp / "specs" / "IRNSS-SPS-ICD.txt").write_text(self.spec_file.read_text(encoding="utf-8"), encoding="utf-8")
            rt = make_rt({
                "spec_analyst": lambda s, p: {
                    "requirements": [
                        {
                            "id": "REQ-NAVIC-2",
                            "clause": "IRNSS-SPS-ICD Section 3.8.1, Page 18",
                            "text": "Minimum received power when elevation angle is higher than 5°",
                            "tests": ["test_navic.py"],
                        }
                    ],
                    "oracle": {"test_navic.py": "def test_navic(): assert True\n"},
                    "spec_gaps": [],
                }
            }, root=tmp)
            packet = WorkPacket(Ticket("T1", "test navic", spec_refs=["IRNSS-SPS-ICD"]), Budget())
            SpecAnalyst(rt).run(packet)
            self.assertEqual(len(packet.requirements), 1)
            self.assertEqual(len(rt.queue.open()), 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_section_containing_equation_marked_symbols_lost(self):
        from aeolus.specs import build_section_index, validate_symbols_lost_requirements

        eq_fixture = (
            "--- Page 20 of 100 ---\n"
            "SECTION 3.3.1 User Equations\n"
            "The relativistic clock correction equation is:\n"
            "delta_t_r = F * e * A_root * sin(E_k)\n"
        )
        idx = build_section_index("TEST-SPEC", [eq_fixture])
        self.assertTrue(any(e["section"] == "3.3.1" and e["symbols_lost"] for e in idx))

        req_eq = [{"id": "REQ-EQ-1", "clause": "TEST-SPEC Section 3.3.1, Page 20", "text": "Relativistic clock correction"}]
        is_valid, err, needs_park, _ = validate_symbols_lost_requirements(req_eq, spec_text=eq_fixture)
        self.assertFalse(is_valid)
        self.assertIn("without 'symbols_unverified': true", err)


class SourceEncodingIntegrityTests(HermeticTestCase):
    @staticmethod
    def _scan_source_tree(repo_root: Path, dirs: tuple[str, ...]) -> list[dict]:
        violations = []
        for d in dirs:
            target_dir = repo_root / d
            if not target_dir.is_dir():
                continue
            for path in target_dir.rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    # Builtin open()
                    if isinstance(node.func, ast.Name) and node.func.id == "open":
                        mode = None
                        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                            mode = node.args[1].value
                        for kw in node.keywords:
                            if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                mode = kw.value.value
                        if mode and "b" in mode:
                            continue
                        has_enc = (len(node.args) >= 4) or any(kw.arg == "encoding" for kw in node.keywords)
                        if not has_enc:
                            violations.append({"file": str(path), "line": node.lineno, "call": "open"})
                    elif isinstance(node.func, ast.Attribute):
                        attr = node.func.attr
                        if attr == "read_text":
                            has_enc = (len(node.args) >= 1) or any(kw.arg == "encoding" for kw in node.keywords)
                            if not has_enc:
                                violations.append({"file": str(path), "line": node.lineno, "call": "read_text"})
                        elif attr == "write_text":
                            has_enc = (len(node.args) >= 2) or any(kw.arg == "encoding" for kw in node.keywords)
                            if not has_enc:
                                violations.append({"file": str(path), "line": node.lineno, "call": "write_text"})
                        elif attr == "open":
                            recv_name = None
                            if isinstance(node.func.value, ast.Name):
                                recv_name = node.func.value.id
                            elif isinstance(node.func.value, ast.Attribute):
                                recv_name = node.func.value.attr
                            if recv_name in ("webbrowser", "tarfile", "zipfile", "queue", "os"):
                                continue
                            if path.name == "queue.py" and recv_name == "self":
                                continue
                            if recv_name in ("io", "codecs"):
                                mode = None
                                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                                    mode = node.args[1].value
                                for kw in node.keywords:
                                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                        mode = kw.value.value
                                if mode and "b" in mode:
                                    continue
                                has_enc = (len(node.args) >= 4) or any(kw.arg == "encoding" for kw in node.keywords)
                                if not has_enc:
                                    violations.append({"file": str(path), "line": node.lineno, "call": f"{recv_name}.open"})
                            else:
                                mode = None
                                if len(node.args) >= 1 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                                    mode = node.args[0].value
                                for kw in node.keywords:
                                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                        mode = kw.value.value
                                if mode and "b" in mode:
                                    continue
                                has_enc = (len(node.args) >= 3) or any(kw.arg == "encoding" for kw in node.keywords)
                                if not has_enc:
                                    violations.append({"file": str(path), "line": node.lineno, "call": "Path.open"})
        return violations

    def test_text_mode_file_operations_specify_explicit_encoding(self):
        repo_root = Path(__file__).parent.parent
        violations = self._scan_source_tree(repo_root, ("aeolus", "scripts", "tests"))
        if violations:
            msg = "\n".join(f"{v['file']}:{v['line']} {v['call']} missing explicit encoding" for v in violations)
            self.fail(f"Found {len(violations)} unencoded text-mode file operation(s):\n{msg}")

    def test_encoding_scanner_detects_unencoded_operations(self):
        bad_sample = "open('f.txt'); p.read_text(); p.write_text('s'); p.open('r')"
        tmp_dir = Path(tempfile.mkdtemp(prefix="aeolus-enc-test-"))
        try:
            sample_file = tmp_dir / "sample.py"
            sample_file.write_text(bad_sample, encoding="utf-8")
            violations = self._scan_source_tree(tmp_dir, (".",))
            calls = {v["call"] for v in violations}
            self.assertEqual(calls, {"open", "read_text", "write_text", "Path.open"})
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)



if __name__ == "__main__":
    unittest.main()
