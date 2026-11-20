import contextlib
import http.server
import io
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from aeolus.agents.base import park
from aeolus.cli import main as cli_main
from aeolus.demo import script
from aeolus.demo.run import DEMO_ROADMAP, run_demo
from aeolus.llm import AnthropicLLM, LLMError, extract_json
from aeolus.marshal import Marshal
from aeolus.models import Budget, FC, Ticket, WorkPacket
from aeolus.pipeline import Pipeline
from aeolus.runtime import Runtime
from helpers import make_rt, ok_reviewer, HermeticTestCase

V1_TEST = "from phantomlayer.v import V\n\n\ndef test_v():\n    assert V == 1\n"


def spec_v(system, p):
    return {"requirements": [{"id": "REQ-V-1", "clause": "x", "text": "V is 1", "tests": ["test_v.py"]}],
            "oracle": {"test_v.py": V1_TEST}, "spec_gaps": []}


def arch(system, p):
    return {"interface": {}, "tasks": [{"id": "T", "area": "x", "paths": ["phantomlayer/v.py"], "description": "v"}],
            "breaks_decided": False, "breaking_schema": False, "api_version_bump": False}


def dbg(system, p):
    return {"root_cause": "wrong value", "lesson_tag": "", "route": "builder", "fix_task": "set V=1"}


BASE = {"spec_analyst": spec_v, "architect": arch, "debugger": dbg, "reviewer": ok_reviewer,
        "checker": lambda s, p: {"answers": {}}, "retro": lambda s, p: {"rules": []}, "performance": lambda s, p: {}}


def run_one(builder, **over):
    rt = make_rt({**BASE, "builder": builder, **over})
    t = Ticket("T1", "v", modules=["phantomlayer/"])
    res = Pipeline(rt).run_ticket(t)
    return rt, res


class FailureRouting(HermeticTestCase):
    def test_happy_path_merges(self):
        rt, res = run_one(lambda s, p: {"patch": {"phantomlayer/v.py": "V = 1\n"}})
        self.assertEqual((res.status, res.attempts), ("merged", 1))
        self.assertEqual(rt.repo.read("phantomlayer/v.py"), "V = 1\n")

    def test_fix_requires_regression_test(self):
        def b(s, p):
            n = len(p["previous_failures"])
            if n == 0:
                return {"patch": {"phantomlayer/v.py": "V = 2\n"}}
            files = {"phantomlayer/v.py": "V = 1\n"}
            if n >= 2:
                files["tests/test_reg.py"] = "from phantomlayer.v import V\n\n\ndef test_reg():\n    assert V == 1\n"
            return {"patch": files}
        rt, res = run_one(b)
        self.assertEqual((res.status, res.attempts), ("merged", 3))
        classes = [r["data"]["cls"] for r in rt.ledger.query("failure")]
        self.assertEqual(classes, ["test_fail", "review_change"])

    def test_redline_is_hard_block_with_no_retry(self):
        rt, res = run_one(lambda s, p: {"patch": {"phantomlayer/v.py": "import requests\nV = 1\nrequests.post('http://x')\n"}})
        self.assertEqual((res.status, res.attempts), ("parked", 1))
        self.assertEqual(rt.queue.open()[0].kind, "redline")
        self.assertIsNone(rt.repo.read("phantomlayer/v.py"))

    def test_copyleft_dependency_is_license_block(self):
        rt, res = run_one(lambda s, p: {"patch": {"phantomlayer/v.py": "V = 1\n", "requirements.txt": "numpy\ngnuradio\n"}})
        self.assertEqual(res.status, "parked")
        self.assertEqual(rt.queue.open()[0].kind, "license")

    def test_builder_cannot_touch_oracle(self):
        rt, res = run_one(lambda s, p: {"patch": {"oracle/test_v.py": "def test_v(): pass\n", "phantomlayer/v.py": "V = 1\n"}})
        self.assertEqual(res.status, "parked")                      # ladder exhausted, never merged
        self.assertTrue(rt.ledger.query("path_violation"))
        self.assertEqual(rt.oracle.verify(), [])
        self.assertIsNone(rt.repo.read("phantomlayer/v.py"))

    def test_loop_detected_and_requeued_then_parked(self):
        rt, res = run_one(lambda s, p: {"patch": {"phantomlayer/v.py": "V = 2\n"}})
        self.assertEqual(res.status, "parked")
        kinds = {r["kind"] for r in rt.ledger.records()}
        self.assertIn("watchdog_halt", kinds)
        self.assertIn("requeue_smaller", kinds)
        self.assertEqual(rt.queue.open()[0].kind, "stuck")

    def test_decomposition_builds_subtasks_cumulatively(self):
        seen = []

        def b(s, p):
            seen.append([t.get("title") for t in p["tasks"]])
            if p["feedback"] is None:
                return {"patch": {"phantomlayer/v.py": "V = 2\n"}}
            if p["tasks"] and p["tasks"][0].get("title") == "step1":
                return {"patch": {"phantomlayer/helper.py": "H = 1\n"}}
            if p["tasks"] and p["tasks"][0].get("title") == "step2":
                return {"patch": {"phantomlayer/v.py": "V = 1\n", "tests/test_reg.py": "def test_reg():\n    assert True\n"}}
            return {"patch": {"phantomlayer/v.py": "V = 2\n"}}
        calls = {"n": 0}

        def d(s, p):
            calls["n"] += 1
            kids = [{"title": "step1", "description": "a", "paths": ["phantomlayer/helper.py"]},
                    {"title": "step2", "description": "b", "paths": ["phantomlayer/v.py"]}]
            return {"root_cause": "big", "lesson_tag": "", "route": "split", "fix_task": "split it", "children": kids}
        rt, res = run_one(b, debugger=d)
        self.assertEqual(res.status, "merged")
        self.assertIn(["step1"], seen)
        self.assertIn(["step2"], seen)

    def test_auto_revert_on_post_merge_failure(self):
        rt = make_rt({})
        rt.oracle.write("spec_analyst", "test_v.py", V1_TEST, "T1")
        rt.repo.apply({"phantomlayer/v.py": "V = 1\n"})
        pkt = WorkPacket(Ticket("T1", "v"), Budget(), acceptance=["test_v.py"])
        f = Pipeline(rt)._merge(pkt, {"phantomlayer/v.py": "V = 2\n"}, checked_version=-1)   # dev moved since check
        self.assertEqual(f.cls, FC.REGRESSION)
        self.assertEqual(rt.repo.read("phantomlayer/v.py"), "V = 1\n")
        self.assertTrue(rt.ledger.query("auto_revert"))


class SpecAndOracleSafety(HermeticTestCase):
    def test_spec_gap_implements_nothing(self):
        called = []
        rt, res = run_one(lambda s, p: called.append(1) or {"patch": {}},
                          spec_analyst=lambda s, p: {"requirements": [], "oracle": {}, "spec_gaps": [{"clause": "5.1", "note": "ICD silent"}]})
        self.assertEqual(res.status, "parked")
        self.assertEqual(called, [])
        self.assertIn("spec_gap", {i.kind for i in rt.queue.open()})

    def test_checker_rederivation_disagreement_blocks(self):
        called = []
        kat = json.dumps({"question": "q", "answers": {"a": "1"}})
        rt, res = run_one(lambda s, p: called.append(1) or {"patch": {}},
                          spec_analyst=lambda s, p: {"requirements": [{"id": "REQ-K-1", "clause": "c", "text": "t", "tests": ["test_v.py", "kat_k.json"]}],
                                                      "oracle": {"test_v.py": V1_TEST, "kat_k.json": kat}, "spec_gaps": []},
                          checker=lambda s, p: {"answers": {"a": "2"}})
        self.assertEqual(res.status, "parked")
        self.assertEqual(called, [])
        disagreement_items = [i for i in rt.queue.open() if i.kind == "oracle_disagreement"]
        self.assertEqual(len(disagreement_items), 1)
        q_item = disagreement_items[0]
        # Queue item must contain file, both sides' values and first differing item
        self.assertIn("kat_k.json", q_item.detail)
        self.assertIn('"a": "1"', q_item.detail)
        self.assertIn('"a": "2"', q_item.detail)
        self.assertIn("First differing item:", q_item.detail)
        self.assertIn("index='a'", q_item.detail)

    def test_decided_item_change_is_parked(self):
        rt, res = run_one(lambda s, p: {"patch": {}},
                          architect=lambda s, p: {**arch(s, p), "breaks_decided": True, "decided_item": "Open at edges, closed at core"})
        self.assertEqual(res.status, "parked")
        self.assertEqual(rt.queue.open()[0].kind, "decided_change")

    def test_first_oracle_kats_get_spot_checks(self):
        kat = json.dumps({"question": "q", "answers": {}})
        rt, _ = run_one(lambda s, p: {"patch": {"phantomlayer/v.py": "V = 1\n"}},
                        spec_analyst=lambda s, p: {"requirements": [{"id": "REQ-K-1", "clause": "c", "text": "t", "tests": ["test_v.py"]}],
                                                    "oracle": {"test_v.py": V1_TEST, "kat_k.json": kat}, "spec_gaps": []})
        self.assertIn("oracle_spot_check", {i.kind for i in rt.queue.open()})

    def test_llm_outage_defers_instead_of_failing(self):
        def boom(s, p):
            raise LLMError("unavailable")
        rt, res = run_one(lambda s, p: {"patch": {}}, spec_analyst=boom)
        self.assertEqual(res.status, "deferred")
        self.assertEqual(rt.queue.open(), [])

    def test_llm_auth_error_fails_instead_of_deferring(self):
        def boom(s, p):
            from aeolus.llm import LLMAuthError
            raise LLMAuthError("API key rejected: check the key (HTTP 401)")
        rt, res = run_one(lambda s, p: {"patch": {}}, spec_analyst=boom)
        self.assertEqual(res.status, "failed")
        self.assertIn("API key rejected", res.note)
        self.assertEqual(rt.queue.open(), [])


class EndToEndDemo(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="aeolus-e2e-"))
        with contextlib.redirect_stdout(io.StringIO()):
            cls.summary = run_demo(cls.root)
        from aeolus.config import Config
        cls.rt = Runtime.build(Config(project=cls.root), script.build_llm())
        cls.open_kinds = {i.kind for i in cls.rt.queue.open()}      # snapshot before any test resolves items

    def closed(self):
        return {r["ticket"]: r["data"] for r in self.rt.ledger.query("ticket_closed")}

    def test_outcomes(self):
        c = self.closed()
        self.assertEqual((c["D1-CA-CODES"]["status"], c["D1-CA-CODES"]["attempts"]), ("merged", 2))
        self.assertEqual(c["D2-GPS-TIME"]["status"], "merged")
        self.assertEqual(c["D3-USAGE-REPORT"]["status"], "parked")

    def test_learned_rule_makes_next_ticket_succeed_first_time(self):
        self.assertEqual(self.closed()["D5-CA-CODES-EXT"]["attempts"], 1)
        self.assertEqual(self.rt.playbooks.rules("builder")[0]["tag"], script.TAG)
        self.assertTrue(self.rt.ledger.query("playbook_promoted"))

    def test_release_candidate_and_digest(self):
        self.assertEqual(self.summary["candidates"], {"DEMO-A": "ready"})
        self.assertTrue({"release_signing", "redline", "legal"} <= self.open_kinds)
        cand = json.loads((self.root / ".aeolus/releases/DEMO-A/candidate.json").read_text(encoding="utf-8"))
        self.assertTrue(all(e["ok"] for e in cand["exit_tests"]))
        self.assertIn("# aeolus:status", (self.root / "ROADMAP.md").read_text(encoding="utf-8").replace("<!-- ", "# ").replace(" -->", ""))

    def test_integrity_and_evidence(self):
        self.assertEqual(self.rt.ledger.verify(), (True, None))
        self.assertEqual(self.rt.oracle.verify(), [])
        ev = self.rt.ledger.evidence_chain("REQ-GPS-CA-001")
        self.assertTrue(ev["complete"])
        self.assertIn("tests/test_regression_g2_taps.py", ev["code"])

    def test_merged_code_is_actually_correct(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ca", self.root / "phantomlayer/protocol/ca_code.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertEqual(int("".join(map(str, m.ca_code(10)[:10])), 2), 0o1504)

    def test_founder_decisions_survive_restart_and_unpark(self):
        rt = self.rt
        m = Marshal(rt, DEMO_ROADMAP)
        for i in rt.queue.open():
            if i.ticket == "D4-DECEPTION-LIB":
                rt.queue.resolve(i.id, True)
            if i.ticket == "D3-USAGE-REPORT":
                rt.queue.resolve(i.id, False, "telemetry not allowed")
            if i.ticket == "H-LEGAL":
                rt.queue.resolve(i.id, True)
        self.assertEqual(m.sync_queue(), 3)
        t = m.book.tickets
        self.assertEqual((t["D4-DECEPTION-LIB"].status, t["D3-USAGE-REPORT"].status, t["H-LEGAL"].status), ("pending", "cancelled", "merged"))
        self.assertIn("redline", t["D4-DECEPTION-LIB"].founder_ok)
        self.assertEqual(Marshal(rt, DEMO_ROADMAP).book.tickets["D4-DECEPTION-LIB"].status, "pending")   # persisted
        self.assertEqual(m.sync_queue(), 0)                                                              # idempotent

    def test_cli_verify_and_digest(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(SystemExit) as cm:
                cli_main(["verify", "--project", str(self.root)])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("ledger: intact", buf.getvalue())


class Signing(HermeticTestCase):
    def test_sign_and_verify(self):
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        except ImportError:
            self.skipTest("cryptography not installed")
        root = Path(tempfile.mkdtemp(prefix="aeolus-signing-"))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                run_demo(root)
            k = Ed25519PrivateKey.generate()
            kp, pp = root / "k.pem", root / "p.pem"
            kp.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            pp.write_bytes(k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
            with contextlib.redirect_stdout(io.StringIO()):
                cli_main(["sign", "--project", str(root), "--release", "DEMO-A", "--key", str(kp)])
                cli_main(["verify-sig", "--project", str(root), "--release", "DEMO-A", "--pubkey", str(pp)])
            cand = root / ".aeolus/releases/DEMO-A/candidate.json"
            cand.write_text(cand.read_text(encoding="utf-8").replace("ready", "READY"), encoding="utf-8")
            with self.assertRaises(Exception):
                with contextlib.redirect_stdout(io.StringIO()):
                    cli_main(["verify-sig", "--project", str(root), "--release", "DEMO-A", "--pubkey", str(pp)])
        finally:
            shutil.rmtree(root, ignore_errors=True)


class FakeAPI(http.server.BaseHTTPRequestHandler):
    seen, fail_first = [], True

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAPI.seen.append((self.path, self.headers.get("x-api-key"), self.headers.get("anthropic-version"), body))
        if FakeAPI.fail_first:
            FakeAPI.fail_first = False
            self.send_response(529); self.end_headers(); return
        out = json.dumps({"content": [{"type": "text", "text": "```json\n{\"ok\": true}\n```"}], "usage": {"input_tokens": 7, "output_tokens": 3}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(out)

    def log_message(self, *a):
        pass


class AnthropicClient(HermeticTestCase):
    def test_request_shape_retry_and_parse(self):
        calls = []
        fail_first = [True]

        class DummyResponse:
            def __init__(self, data):
                self.data = data
            def read(self):
                return self.data
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        def test_opener(req, timeout=None):
            import io, urllib.error
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, req.headers.get("X-api-key"), req.headers.get("Anthropic-version"), body))
            if fail_first[0]:
                fail_first[0] = False
                import io
                raise urllib.error.HTTPError(req.full_url, 529, "Overloaded", {}, io.BytesIO(b"overloaded"))
            out = json.dumps({"content": [{"type": "text", "text": "```json\n{\"ok\": true}\n```"}], "usage": {"input_tokens": 7, "output_tokens": 3}}).encode("utf-8")
            return DummyResponse(out)

        llm = AnthropicLLM("m-default", "m-hard", api_key="k", base_url="https://api.anthropic.com", sleep=lambda s: None, opener=test_opener)
        r = llm.complete("debugger", "sys", "{}")
        self.assertEqual(extract_json(r.text), {"ok": True})
        self.assertEqual(r.tokens, 10)
        url, key, ver, body = calls[-1]
        self.assertEqual((url, key, ver, body["model"], body["system"]), ("https://api.anthropic.com/v1/messages", "k", "2023-06-01", "m-hard", "sys"))
        self.assertEqual(len(calls), 2)                      # first call got 529 and was retried

    def test_missing_key_fails_loudly(self):
        import os
        old = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            with self.assertRaises(LLMError):
                AnthropicLLM("m")
        finally:
            if old:
                os.environ["ANTHROPIC_API_KEY"] = old


class GeminiClient(HermeticTestCase):
    def test_gemini_request_and_parse(self):
        from aeolus.llm import GeminiLLM
        calls = []

        class DummyResponse:
            def __init__(self, data):
                self.data = data
            def read(self):
                return self.data
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        def test_opener(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, req.headers, body))
            out = json.dumps({
                "candidates": [{
                    "content": {"parts": [{"text": "```json\n{\"gemini_ok\": true}\n```"}]},
                    "finishReason": "STOP"
                }],
                "usageMetadata": {"totalTokenCount": 42}
            }).encode("utf-8")
            return DummyResponse(out)

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="test-key", opener=test_opener)
        r = llm.complete("builder", "sys-gemini", "{}")
        self.assertEqual(extract_json(r.text), {"gemini_ok": True})
        self.assertEqual(r.tokens, 42)
        url, headers, body = calls[0]
        self.assertNotIn("key=", url)
        self.assertEqual(headers.get("X-goog-api-key"), "test-key")
        self.assertEqual(body["system_instruction"]["parts"][0]["text"], "sys-gemini")


class OpenAIClient(HermeticTestCase):
    def test_openai_request_and_parse(self):
        from aeolus.llm import OpenAILLM
        calls = []

        class DummyResponse:
            def __init__(self, data):
                self.data = data
            def read(self):
                return self.data
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        def test_opener(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, req.headers.get("Authorization"), body))
            out = json.dumps({
                "choices": [{
                    "message": {"content": "{\"openai_ok\": true}"}
                }],
                "usage": {"total_tokens": 55}
            }).encode("utf-8")
            return DummyResponse(out)

        llm = OpenAILLM(model="gpt-4o", api_key="sk-test", opener=test_opener)
        r = llm.complete("builder", "sys-openai", "{}")
        self.assertEqual(extract_json(r.text), {"openai_ok": True})
        self.assertEqual(r.tokens, 55)
        url, auth, body = calls[0]
        self.assertEqual(auth, "Bearer sk-test")
        self.assertEqual(body["model"], "gpt-4o")


if __name__ == "__main__":
    unittest.main()
