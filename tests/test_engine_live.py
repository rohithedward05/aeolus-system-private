"""Regression and unit tests for Phase 3:
1. Search/replace & unified diff patch engine.
2. Builder diff integration.
3. Per-role model routing & Checker independence warning.
4. Cost and currency budget accounting with kill switch.
5. Repository Map (symbols/signatures) generation and prompt size capping.
6. System preflight doctor diagnostics.
7. Git mode clean tree enforcement.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

from aeolus.agents.builder import Builder
from aeolus.agents.checker import Checker
from aeolus.config import Config
from aeolus.cost import CostTracker, BudgetExceededError, KillSwitchTriggeredError
from aeolus.diffs import apply_file_patch, apply_search_replace_block, apply_unified_diff, PatchError
from aeolus.doctor import run_doctor
from aeolus.git_integration import check_clean_tree, DirtyTreeError
from aeolus.llm import LLMResult, RouterLLM, ScriptedLLM, create_llm
from aeolus.models import Budget, Ticket, WorkPacket
from aeolus.repomap import generate_repo_map, extract_file_outline
from helpers import make_rt, HermeticTestCase


class DiffEngineTests(HermeticTestCase):
    def test_search_replace_exact_match(self):
        orig = "def foo():\n    return 1\n"
        search = "    return 1"
        replace = "    return 2"
        res = apply_search_replace_block(orig, search, replace)
        self.assertEqual(res, "def foo():\n    return 2\n")

    def test_search_replace_block_format(self):
        orig = "line 1\nline 2\nline 3\n"
        patch = "<<<<<<< SEARCH\nline 2\n=======\nline 2.5\nline 2.8\n>>>>>>> REPLACE"
        res = apply_file_patch(orig, patch)
        self.assertEqual(res, "line 1\nline 2.5\nline 2.8\nline 3\n")

    def test_dict_edits_format(self):
        orig = "alpha = 10\nbeta = 20\n"
        patch = {"edits": [
            {"search": "alpha = 10", "replace": "alpha = 100"},
            {"search": "beta = 20", "replace": "beta = 200"}
        ]}
        res = apply_file_patch(orig, patch)
        self.assertEqual(res, "alpha = 100\nbeta = 200\n")

    def test_unified_diff_format(self):
        orig = "one\ntwo\nthree\n"
        diff = "--- a/file.py\n+++ b/file.py\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"
        res = apply_file_patch(orig, diff)
        self.assertEqual(res, "one\nTWO\nthree\n")

    def test_patch_error_on_missing_search_block(self):
        orig = "def foo(): return 1\n"
        patch = "<<<<<<< SEARCH\nnon_existent\n=======\nbar\n>>>>>>> REPLACE"
        with self.assertRaises(PatchError):
            apply_file_patch(orig, patch)


class BuilderDiffIntegrationTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-builder-test-"))
        (self.tmp / "phantomlayer").mkdir(parents=True, exist_ok=True)
        (self.tmp / "phantomlayer" / "math_mod.py").write_text("def calc():\n    return 10\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_builder_applies_search_replace_edits_cleanly(self):
        def builder_handler(system, payload):
            return {
                "patch": {
                    "phantomlayer/math_mod.py": {
                        "edits": [{"search": "return 10", "replace": "return 42"}]
                    }
                },
                "self_report": {"changed": "updated calc", "assumed": ""}
            }

        rt = make_rt({"builder": builder_handler}, root=self.tmp)
        t = Ticket("T1", "t", modules=["phantomlayer/"])
        packet = WorkPacket(t, Budget())
        packet.tasks = [{"id": "T", "paths": ["phantomlayer/math_mod.py"]}]

        Builder(rt).run(packet, feedback=None)
        self.assertIn("phantomlayer/math_mod.py", packet.patch)
        self.assertEqual(packet.patch["phantomlayer/math_mod.py"], "def calc():\n    return 42\n")


class CostAndBudgetAccountingTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-cost-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()
        super().tearDown()

    def test_cost_recording_and_summary(self):
        tracker = CostTracker(self.tmp, max_run_usd=10.0, max_day_usd=50.0)
        # Record usage for Gemini
        usd1 = tracker.record_usage("T1", "builder", "gemini", "gemini-2.5-flash", 1_000_000)
        self.assertAlmostEqual(usd1, 0.30, places=3)

        # Record usage for Claude
        usd2 = tracker.record_usage("T1", "spec_analyst", "anthropic", "claude-3-5-sonnet-20241022", 500_000)
        self.assertAlmostEqual(usd2, 3.00, places=3)

        summary = tracker.summary()
        self.assertEqual(summary["run_tokens"], 1_500_000)
        self.assertAlmostEqual(summary["run_usd"], 3.30, places=2)
        self.assertIn("T1", summary["by_ticket"])
        self.assertIn("builder", summary["by_role"])
        self.assertIn("gemini", summary["by_provider"])

    def test_hard_run_cap_triggers_kill_switch(self):
        tracker = CostTracker(self.tmp, max_run_usd=1.0)
        # 10M tokens on sonnet is $60.00, well over $1.00 cap
        with self.assertRaises(BudgetExceededError):
            tracker.record_usage("T1", "builder", "anthropic", "claude-3-5-sonnet-20241022", 10_000_000)
        self.assertTrue(tracker.is_kill_switch_active())

        # Subsequent call blocked by kill switch
        with self.assertRaises(KillSwitchTriggeredError):
            tracker.record_usage("T2", "builder", "gemini", "gemini-2.5-flash", 100)

    def test_free_models_and_unknown_models(self):
        from aeolus.cost import compute_cost
        # Model ending in :free is $0
        self.assertEqual(compute_cost(500_000, "openrouter", "nvidia/nemotron-4-340b-instruct:free"), 0.0)
        self.assertEqual(compute_cost(100_000, "openrouter", "meta-llama/llama-3.2-3b-instruct:free"), 0.0)

        # Unknown model returns None (cost unknown)
        self.assertIsNone(compute_cost(500_000, "openrouter", "unknown-provider/some-random-model"))

        tracker = CostTracker(self.tmp, max_run_usd=10.0)
        usd_free = tracker.record_usage("T1", "builder", "openrouter", "nemotron:free", 200_000)
        self.assertEqual(usd_free, 0.0)
        self.assertFalse(tracker.has_unknown_cost)
        self.assertEqual(tracker.summary()["run_usd"], 0.0)

        usd_unknown = tracker.record_usage("T2", "builder", "openrouter", "unlisted-model-xyz", 100_000)
        self.assertIsNone(usd_unknown)
        self.assertTrue(tracker.has_unknown_cost)
        s = tracker.summary()
        self.assertIsNone(s["run_usd"])
        self.assertTrue(s["cost_unknown"])


class RepoMapTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-repomap-test-"))
        pkg = self.tmp / "pkg"
        pkg.mkdir(parents=True)
        (pkg / "service.py").write_text(
            "import os\nfrom pathlib import Path\n\n"
            "class Server:\n    '''Main HTTP server'''\n    def start(self, port: int = 8080) -> None:\n        pass\n\n"
            "def helper(x: int) -> bool:\n    '''Helper check'''\n    return x > 0\n",
            encoding="utf-8"
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_repo_map_extracts_classes_functions_and_imports(self):
        repomap = generate_repo_map(self.tmp, max_chars=10_000)
        self.assertIn("class Server:", repomap)
        self.assertIn("def start(self", repomap)
        self.assertIn("-> None:", repomap)
        self.assertIn("def helper(x: int) -> bool:", repomap)
        self.assertIn("import os", repomap)

    def test_repo_map_caps_prompt_size(self):
        repomap = generate_repo_map(self.tmp, max_chars=40)
        self.assertLessEqual(len(repomap), 200)
        self.assertIn("truncated", repomap.lower())


class PerRoleRoutingTests(HermeticTestCase):
    def test_router_llm_dispatches_per_role(self):
        builder_client = ScriptedLLM({"builder": lambda s, p: {"role": "builder"}})
        checker_client = ScriptedLLM({"checker": lambda s, p: {"role": "checker"}})
        default_client = ScriptedLLM({"marshal": lambda s, p: {"role": "default"}})

        router = RouterLLM(
            routes={"builder": builder_client, "checker": checker_client},
            default=default_client
        )

        r_build = router.complete("builder", "sys", "{}")
        self.assertEqual(json.loads(r_build.text), {"role": "builder"})

        r_check = router.complete("checker", "sys", "{}")
        self.assertEqual(json.loads(r_check.text), {"role": "checker"})

        r_def = router.complete("marshal", "sys", "{}")
        self.assertEqual(json.loads(r_def.text), {"role": "default"})

    def test_anthropic_default_models_are_claude_5_5(self):
        from aeolus.llm import create_llm, AnthropicLLM
        err_buf = io.StringIO()
        old_stderr = sys.stderr
        sys.stderr = err_buf
        try:
            with unittest.mock.patch.dict(os.environ, {
                "ANTHROPIC_API_KEY": "sk-ant-test",
                "AEOLUS_MODEL": "",
                "AEOLUS_MODEL_HARD": ""
            }):
                client = create_llm(backend="anthropic")
                self.assertIsInstance(client, AnthropicLLM)
                self.assertEqual(client.model, "claude-sonnet-5-5")
                self.assertEqual(client.model_hard, "claude-sonnet-5-5")
        finally:
            sys.stderr = old_stderr
        self.assertIn("[WARNING: UNVERIFIED MODEL]", err_buf.getvalue())
        self.assertIn("confirmed by founder", err_buf.getvalue())

    def test_unset_gemini_model_refuses_to_start(self):
        from aeolus.llm import GeminiLLM, LLMError
        with unittest.mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AEOLUS_MODEL": ""}):
            with self.assertRaises(LLMError) as ctx:
                GeminiLLM()
            self.assertIn("No model configured for Gemini", str(ctx.exception))
            self.assertIn("AEOLUS_MODEL", str(ctx.exception))

    def test_unset_openai_model_refuses_to_start(self):
        from aeolus.llm import OpenAILLM, LLMError
        with unittest.mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "AEOLUS_MODEL": ""}):
            with self.assertRaises(LLMError) as ctx:
                OpenAILLM()
            self.assertIn("No model configured for OpenAI", str(ctx.exception))
            self.assertIn("AEOLUS_MODEL", str(ctx.exception))

    def test_explicit_model_works(self):
        from aeolus.llm import GeminiLLM, OpenAILLM
        with unittest.mock.patch.dict(os.environ, {"AEOLUS_MODEL": "", "AEOLUS_MODEL_HARD": ""}):
            g = GeminiLLM(model="custom-gemini", api_key="k")
            self.assertEqual(g.model, "custom-gemini")
            o = OpenAILLM(model="custom-openai", api_key="k")
            self.assertEqual(o.model, "custom-openai")

    def test_llm_client_error_classification(self):
        from aeolus.llm import GeminiLLM, LLMModelError, LLMAuthError, LLMBusyError, LLMNetworkError
        import urllib.error

        # 404 -> model name rejected
        def opener_404(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"model not found"))
        g = GeminiLLM(model="test", api_key="k", opener=opener_404, retries=1)
        with self.assertRaises(LLMModelError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("model name rejected by provider: set AEOLUS_MODEL", str(ctx.exception))

        # 401 -> API key rejected
        def opener_401(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"invalid api key"))
        g = GeminiLLM(model="test", api_key="k", opener=opener_401, retries=1)
        with self.assertRaises(LLMAuthError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("API key rejected: check the key", str(ctx.exception))

        # 400 with key mentioned -> API key rejected
        def opener_400_key(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b"API_KEY_INVALID"))
        g = GeminiLLM(model="test", api_key="k", opener=opener_400_key, retries=1)
        with self.assertRaises(LLMAuthError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("API key rejected: check the key", str(ctx.exception))

        # 429 -> provider busy
        def opener_429(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limit"))
        g = GeminiLLM(model="test", api_key="k", opener=opener_429, retries=2, sleep=lambda s: None)
        with self.assertRaises(LLMBusyError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 2", str(ctx.exception))

        # 503 -> provider busy
        def opener_503(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"busy"))
        g = GeminiLLM(model="test", api_key="k", opener=opener_503, retries=2, sleep=lambda s: None)
        with self.assertRaises(LLMBusyError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 2", str(ctx.exception))

        # network error -> network problem
        def opener_net(req, timeout=None):
            raise urllib.error.URLError("connection refused")
        g = GeminiLLM(model="test", api_key="k", opener=opener_net, retries=2, sleep=lambda s: None)
        with self.assertRaises(LLMNetworkError) as ctx:
            g.complete("role", "sys", "usr")
        self.assertIn("network problem", str(ctx.exception))


class LiveSmokeTimeoutTests(HermeticTestCase):
    def test_mocked_503_and_fake_clock_ends_within_deadline(self):
        """Verifies wall-clock deadline is strictly enforced with mocked 503 and fake clock."""
        from aeolus.llm import GeminiLLM, LLMBusyError

        curr_time = [100.0]
        def fake_monotonic():
            return curr_time[0]

        def fake_sleep(secs):
            curr_time[0] += secs

        headers = {"Retry-After": "25"}
        def opener_503(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", headers, io.BytesIO(b"busy"))

        g = GeminiLLM(
            model="gemini-test", api_key="test-key",
            timeout=180.0, max_wait=60.0, retries=10,
            sleep=fake_sleep, opener=opener_503
        )

        with unittest.mock.patch("time.monotonic", side_effect=fake_monotonic):
            with self.assertRaises(LLMBusyError) as ctx:
                g.complete("role", "sys", "usr")

        total_elapsed = curr_time[0] - 100.0
        self.assertLessEqual(total_elapsed, 60.0)
        self.assertIn("provider busy or rate-limited", str(ctx.exception))
        self.assertIn("Wall-clock deadline of 60.0s exceeded", str(ctx.exception))
        self.assertLessEqual(g.last_time_waiting, 60.0)

    def test_socket_timeout_capped_at_remaining_deadline(self):
        """Amendment E: Verifies socket timeout passed to open_fn is capped at time remaining on overall deadline."""
        from aeolus.llm import GeminiLLM, LLMBusyError

        curr_time = [10.0]
        def fake_monotonic():
            return curr_time[0]

        def fake_sleep(secs):
            curr_time[0] += secs

        observed_timeouts = []
        def opener_spy(req, timeout=None):
            observed_timeouts.append(timeout)
            curr_time[0] += 3.0
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"busy"))

        g = GeminiLLM(
            model="gemini-test", api_key="test-key",
            timeout=100.0, max_wait=8.0, retries=5,
            sleep=fake_sleep, opener=opener_spy
        )

        with unittest.mock.patch("time.monotonic", side_effect=fake_monotonic):
            with self.assertRaises(LLMBusyError):
                g.complete("role", "sys", "usr")

        self.assertTrue(len(observed_timeouts) >= 2)
        for t in observed_timeouts:
            self.assertLessEqual(t, 8.0)

    def test_hanging_mock_server_respects_deadline(self):
        """Amendment E: Verifies real hanging mock server on loopback terminates within deadline."""
        from aeolus.llm import GeminiLLM, LLMBusyError, LLMError
        import socket
        import threading
        import time

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        stop_event = threading.Event()
        def accept_and_hang():
            try:
                srv.settimeout(2.0)
                conn, _ = srv.accept()
                stop_event.wait(5.0)
                conn.close()
            except Exception:
                pass
            finally:
                srv.close()

        th = threading.Thread(target=accept_and_hang, daemon=True)
        th.start()

        g = GeminiLLM(
            model="gemini-test", api_key="test-key",
            base_url=f"http://127.0.0.1:{port}",
            timeout=60.0, max_wait=0.8, retries=2
        )

        t0 = time.monotonic()
        with self.assertRaises((LLMBusyError, LLMError)):
            g.complete("role", "sys", "usr")
        elapsed = time.monotonic() - t0

        stop_event.set()
        th.join(timeout=1.0)
        self.assertLess(elapsed, 3.0)

    def test_live_smoke_cli_exit_codes_and_options(self):
        """Verifies live_smoke.py CLI exit codes: 0 = PASS, 1 = FAIL, 2 = DEFERRED."""
        import scripts.live_smoke as live_smoke
        from aeolus.models import TicketResult

        with contextlib.redirect_stdout(io.StringIO()):
            # 1. Unset Gemini model -> exit 1 with error
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "gemini", "--model", ""]):
                with unittest.mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AEOLUS_MODEL": ""}):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 1)

            # 2. Pipeline returns "merged" -> exit 0 (PASS)
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--timeout", "10", "--retries", "2"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("merged", attempts=1)):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 0)

            # 3. Pipeline returns "deferred" -> exit 2 (DEFERRED)
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--timeout", "10"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("deferred", note="LLM unavailable")):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 2)

            # 4. Pipeline returns "failed" -> exit 1 (FAIL)
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--timeout", "10"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("failed", note="Check failed")):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 1)

            # 5. Provider 401/403 (rejected key) -> exit 1 (FAIL), not 2 (DEFERRED)
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--timeout", "10"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("failed", note="API key rejected: HTTP 401")):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 1)

        # 6. --keep-workdir (default off): keeps workdir and prints its path
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--keep-workdir"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("merged", attempts=1)):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Work directory:", out)
        m = re.search(r"Work directory:\s*(.+)", out)
        self.assertIsNotNone(m)
        kept_path = Path(m.group(1).strip())
        self.assertTrue(kept_path.exists())
        shutil.rmtree(kept_path, ignore_errors=True)

        # 7. Without --keep-workdir: does not print "Work directory:" and cleans up
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("merged", attempts=1)):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 0)
        self.assertNotIn("Work directory:", buf.getvalue())

        # 8. --verbose on oracle_disagreement prints details, diff, and redacted raw model replies
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--verbose"]):
                def fake_pipe_run(self_pipe, ticket):
                    self_pipe.rt._disagreement_info = {
                        "file": "kat_smoke_01_ca.json",
                        "spec_answers": [1, 1, 0, 0, 1],
                        "checker_answers": [1, 1, 0, 1, 1],
                        "diff_index": "[3]",
                        "spec_diff": 0,
                        "checker_diff": 1,
                        "spec_raw": "raw spec with sk-12345678901234567890 key",
                        "checker_raw": "raw checker with AIza12345678901234567890123456789012345 key",
                    }
                    return TicketResult("parked", note="oracle_disagreement: Oracle disagreement in kat_smoke_01_ca.json")
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", fake_pipe_run):
                    rc = live_smoke.main()
                    self.assertEqual(rc, 1)
        out = buf.getvalue()
        self.assertIn("ORACLE DISAGREEMENT", out)
        self.assertIn("kat_smoke_01_ca.json", out)
        self.assertIn("Spec Analyst's value(s):", out)
        self.assertIn("Checker's re-derived value(s):", out)
        self.assertIn("First differing item:", out)
        self.assertIn("index='[3]'", out)
        self.assertIn("Spec Analyst=0", out)
        self.assertIn("Checker=1", out)
        self.assertIn("Raw Model Reply: Spec Analyst", out)
        self.assertIn("[REDACTED_API_KEY]", out)
        self.assertNotIn("sk-12345678901234567890", out)
        self.assertIn("[REDACTED_GEMINI_KEY]", out)
        self.assertNotIn("AIza12345678901234567890123456789012345", out)

        # 9. Cost: :free model is $0, unknown model is "cost unknown"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--model", "unlisted:free"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("merged")):
                    live_smoke.main()
        self.assertIn("Calculated Cost: $0.00000 USD", buf.getvalue())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with unittest.mock.patch("sys.argv", ["live_smoke.py", "--backend", "scripted", "--model", "unknown-model"]):
                with unittest.mock.patch("aeolus.pipeline.Pipeline.run_ticket", return_value=TicketResult("merged")):
                    with unittest.mock.patch("aeolus.cost.CostTracker.summary", return_value={"run_tokens": 100, "run_usd": None, "cost_unknown": True}):
                        live_smoke.main()
        self.assertIn("Calculated Cost: cost unknown", buf.getvalue())


class DoctorPreflightTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-doctor-test-"))
        (self.tmp / "specs").mkdir()
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("Specification " * 2000, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()
        super().tearDown()

    def test_doctor_runs_and_passes_on_valid_setup(self):
        old_stdout = sys.stdout
        buf = io.StringIO()
        sys.stdout = buf
        try:
            rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("[PASS] Python Version", out)
        self.assertIn("[PASS] Spec 'IS-GPS-200N.txt'", out)
        # Verify keys are NEVER printed
        self.assertNotIn("AIza", out)
        self.assertNotIn("sk-ant", out)

    def test_doctor_with_fake_key_uses_mock_never_network(self):
        from aeolus.llm import LLMResult
        mock_llm = unittest.mock.MagicMock()
        mock_llm.complete.return_value = LLMResult(text="OK", tokens=1)

        old_stdout = sys.stdout
        buf = io.StringIO()
        sys.stdout = buf
        try:
            with unittest.mock.patch.dict(os.environ, {
                "GEMINI_API_KEY": "fake-gemini-key-for-test",
                "AEOLUS_MODEL": "gemini-3.8-flash",
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            }):
                with unittest.mock.patch("aeolus.llm.create_llm", return_value=mock_llm) as mock_creator:
                    rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout

        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("[PASS] 1-Token Model Ping: OK", out)
        mock_creator.assert_called_once()
        mock_llm.complete.assert_called_once_with("doctor", "Reply with OK", "ping")

    def test_doctor_openai_model_ping_not_skipped(self):
        from aeolus.llm import LLMResult
        mock_llm = unittest.mock.MagicMock()
        mock_llm.complete.return_value = LLMResult(text="OK", tokens=1)

        old_stdout = sys.stdout
        buf = io.StringIO()
        sys.stdout = buf
        try:
            with unittest.mock.patch.dict(os.environ, {
                "OPENAI_API_KEY": "fake-openai-key-for-test",
                "AEOLUS_MODEL": "gpt-4o",
                "GEMINI_API_KEY": "",
                "GOOGLE_API_KEY": "",
                "ANTHROPIC_API_KEY": "",
            }):
                with unittest.mock.patch("aeolus.llm.create_llm", return_value=mock_llm) as mock_creator:
                    rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout

        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("[PASS] OpenAI API Key: [PRESENT]", out)
        self.assertIn("[PASS] 1-Token Model Ping: OK", out)
        self.assertNotIn("Skipped model ping because OPENAI_API_KEY is not set", out)
        mock_creator.assert_called_once()
        mock_llm.complete.assert_called_once_with("doctor", "Reply with OK", "ping")

    def test_doctor_python_version_checks(self):
        from collections import namedtuple
        V = namedtuple("VersionInfo", ["major", "minor", "micro"])

        # 1. Under 3.11 (e.g. 3.10.0) -> FAIL non-zero (rc=1)
        buf = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = buf
        try:
            with unittest.mock.patch("sys.version_info", V(3, 10, 0)):
                with unittest.mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": "", "GOOGLE_API_KEY": "",
                    "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "",
                    "AEOLUS_BACKEND": "scripted", "AEOLUS_MODEL": "", "AEOLUS_MODEL_HARD": ""
                }):
                    rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout
        out = buf.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("[FAIL] Python Version: 3.10.0 (requires >= 3.11)", out)
        self.assertIn("Upgrade Python to 3.11 or higher.", out)

        # 2. At 3.14 or higher (e.g. 3.14.0) -> WARN loudly but continue (rc=0 on valid setup)
        buf = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = buf
        try:
            with unittest.mock.patch("sys.version_info", V(3, 14, 0)):
                with unittest.mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": "", "GOOGLE_API_KEY": "",
                    "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "",
                    "AEOLUS_BACKEND": "scripted", "AEOLUS_MODEL": "", "AEOLUS_MODEL_HARD": ""
                }):
                    rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        expected_warn = "Python 3.14 is outside the tested range 3.11-3.13. Install Python 3.12 from python.org and re-run."
        self.assertIn(f"[WARN] {expected_warn}", out)

    def test_doctor_fails_when_model_unset_for_api_backend(self):
        old_stdout = sys.stdout
        buf = io.StringIO()
        sys.stdout = buf
        try:
            # Force backend to gemini with empty model
            with unittest.mock.patch.dict(os.environ, {
                "GEMINI_API_KEY": "test-key",
                "AEOLUS_MODEL": "",
                "AEOLUS_MODEL_HARD": "",
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            }):
                rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout
        out = buf.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("[FAIL] Model Name: [UNSET]", out)
        self.assertIn("AEOLUS_MODEL", out)

    def test_doctor_fails_when_gemini_or_openai_model_unset(self):
        for key_env, backend in [("GEMINI_API_KEY", "gemini"), ("OPENAI_API_KEY", "openai")]:
            buf = io.StringIO()
            old_stdout = sys.stdout
            sys.stdout = buf
            try:
                with unittest.mock.patch.dict(os.environ, {
                    key_env: "test-key",
                    "AEOLUS_MODEL": "",
                    "AEOLUS_MODEL_HARD": "",
                    "ANTHROPIC_API_KEY": "",
                    ("OPENAI_API_KEY" if key_env == "GEMINI_API_KEY" else "GEMINI_API_KEY"): ""
                }):
                    rc = run_doctor(self.tmp)
            finally:
                sys.stdout = old_stdout
            out = buf.getvalue()
            self.assertEqual(rc, 1)
            self.assertIn(f"[FAIL] Model Name: [UNSET] (Required for active backend '{backend}')", out)
            self.assertIn("AEOLUS_MODEL", out)

    def test_doctor_error_classification_mocked(self):
        from aeolus.llm import LLMModelError, LLMAuthError, LLMBusyError, LLMNetworkError

        class MockLLM:
            def __init__(self, exc):
                self.exc = exc
            def complete(self, *a, **kw):
                raise self.exc

        test_cases = [
            (LLMModelError("model name rejected by provider: set AEOLUS_MODEL"), 1, "[FAIL] 1-Token Model Ping: model name rejected by provider: set AEOLUS_MODEL"),
            (LLMAuthError("API key rejected: check the key"), 1, "[FAIL] 1-Token Model Ping: API key rejected: check the key"),
            (LLMBusyError("provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 4", retries=4), 2, "[WARN] 1-Token Model Ping: provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 4"),
            (LLMBusyError("provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 4", retries=4), 2, "provider-busy condition"),
            (LLMNetworkError("network problem"), 1, "[FAIL] 1-Token Model Ping: network problem"),
        ]

        for exc, expected_rc, expected_msg in test_cases:
            buf = io.StringIO()
            old_stdout = sys.stdout
            sys.stdout = buf
            try:
                with unittest.mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": "test-key",
                    "AEOLUS_MODEL": "gemini-3.8-flash",
                    "ANTHROPIC_API_KEY": "",
                    "OPENAI_API_KEY": ""
                }):
                    with unittest.mock.patch("aeolus.llm.create_llm", return_value=MockLLM(exc)):
                        rc = run_doctor(self.tmp)
            finally:
                sys.stdout = old_stdout
            out = buf.getvalue()
            self.assertEqual(rc, expected_rc, f"Expected rc={expected_rc} for {exc}, got {rc}\nOutput:\n{out}")
            self.assertIn(expected_msg, out)

    def test_doctor_warns_on_unverified_model(self):
        old_stdout = sys.stdout
        buf = io.StringIO()
        sys.stdout = buf
        try:
            with unittest.mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test", "AEOLUS_MODEL": "claude-sonnet-5-5"}):
                rc = run_doctor(self.tmp)
        finally:
            sys.stdout = old_stdout
        out = buf.getvalue()
        self.assertIn("[WARN] Model Name 'claude-sonnet-5-5': UNVERIFIED", out)

    def test_pricing_and_backends_doc_labeled_unverified(self):
        backends_doc = (Path(__file__).parent.parent / "docs" / "LLM_BACKENDS.md").read_text(encoding="utf-8")
        self.assertNotIn("Accessed: November 2026", backends_doc)
        self.assertNotIn("Verified Models", backends_doc)
        self.assertIn("UNVERIFIED", backends_doc)
        self.assertIn("UNVERIFIED - confirm in provider docs before use", backends_doc)

        cost_py = (Path(__file__).parent.parent / "aeolus" / "cost.py").read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED ESTIMATED PRICING TABLE", cost_py)
        self.assertIn("MUST be checked against live provider billing pages", cost_py)


class GitIntegrationTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-git-test-"))
        # Initialize git repo
        subprocess.run(["git", "init"], cwd=str(self.tmp), capture_output=True, check=True)
        subprocess.run(["git", "config", "user.name", "AeolusTest"], cwd=str(self.tmp), capture_output=True, check=True)
        subprocess.run(["git", "config", "user.email", "aeolus@test.local"], cwd=str(self.tmp), capture_output=True, check=True)
        (self.tmp / "README.md").write_text("# Test Repo\n", encoding="utf-8")
        (self.tmp / "specs").mkdir()
        (self.tmp / "specs" / "IS-GPS-200N.txt").write_text("Spec text\n" * 3000, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=str(self.tmp), capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(self.tmp), capture_output=True, check=True)
        subprocess.run(["git", "branch", "aeolus/dev"], cwd=str(self.tmp), capture_output=True, check=True)

    def tearDown(self):
        # Prune worktrees before removing
        try:
            subprocess.run(["git", "worktree", "prune"], cwd=str(self.tmp), capture_output=True)
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def test_git_mode_refuses_dirty_tree(self):
        # Create uncommitted file
        (self.tmp / "dirty.txt").write_text("uncommitted", encoding="utf-8")
        rt = make_rt({}, root=self.tmp, git_mode=True)
        t = Ticket("T1", "t", spec_refs=["IS-GPS-200N"])
        from aeolus.pipeline import Pipeline
        with self.assertRaises(DirtyTreeError):
            Pipeline(rt).run_ticket(t)

    def test_git_mode_success_path_merges_to_aeolus_dev(self):
        from aeolus.pipeline import Pipeline
        from aeolus.git_integration import run_git
        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "1", "text": "t", "tests": ["test_sample.py"]}],
                "oracle": {"test_sample.py": "def test_ok(): assert True\n"},
                "spec_gaps": []
            },
            "architect": lambda s, p: {"tasks": [{"id": "T", "paths": ["src/module.py"]}], "breaks_decided": False},
            "builder": lambda s, p: {"patch": {"src/module.py": "MOD = True\n"}, "self_report": {"changed": "added"}},
            "checker": lambda s, p: {"answers": {}},
            "reviewer": lambda s, p: {"approve": True, "changes": []},
            "debugger": lambda s, p: {},
            "retro": lambda s, p: {"rules": []},
            "performance": lambda s, p: {}
        }, root=self.tmp, git_mode=True)

        t = Ticket("T1", "Ticket One", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertEqual(res.status, "merged")

        # Verify commit is in aeolus/dev without relying on -n limit or timing sort
        subjects = run_git(["log", "aeolus/dev", "--format=%s"], cwd=self.tmp).splitlines()
        self.assertTrue(any(s.startswith("Ticket T1") for s in subjects),
                        f"Expected commit starting with 'Ticket T1' on aeolus/dev, got: {subjects}")
        self.assertTrue(any("Merge aeolus/ticket/T1" in s for s in subjects),
                        f"Expected merge commit on aeolus/dev, got: {subjects}")
        # Verify worktree cleaned up
        self.assertFalse((self.tmp / ".aeolus" / "worktrees" / "T1").exists())

    def test_git_mode_failure_path_leaves_aeolus_dev_untouched(self):
        from aeolus.pipeline import Pipeline
        from aeolus.git_integration import run_git
        initial_head = run_git(["rev-parse", "aeolus/dev"], cwd=self.tmp)

        rt = make_rt({
            "spec_analyst": lambda s, p: {
                "requirements": [{"id": "REQ-1", "clause": "1", "text": "t", "tests": ["test_sample.py"]}],
                "oracle": {"test_sample.py": "def test_ok(): assert False\n"},
                "spec_gaps": []
            },
            "architect": lambda s, p: {"tasks": [{"id": "T", "paths": ["src/bad.py"]}], "breaks_decided": False},
            "builder": lambda s, p: {"patch": {"src/bad.py": "BAD = True\n"}, "self_report": {"changed": "added"}},
            "checker": lambda s, p: {"answers": {}},
            "reviewer": lambda s, p: {"approve": True, "changes": []},
            "debugger": lambda s, p: {},
            "retro": lambda s, p: {"rules": []},
            "performance": lambda s, p: {}
        }, root=self.tmp, git_mode=True)

        t = Ticket("T1", "Failing Ticket", spec_refs=["IS-GPS-200N"])
        res = Pipeline(rt).run_ticket(t)
        self.assertNotEqual(res.status, "merged")

        # Verify aeolus/dev is unchanged
        post_head = run_git(["rev-parse", "aeolus/dev"], cwd=self.tmp)
        self.assertEqual(initial_head, post_head, "aeolus/dev should not change on failure")
        # Verify worktree cleaned up
        self.assertFalse((self.tmp / ".aeolus" / "worktrees" / "T1").exists())


if __name__ == "__main__":
    unittest.main()
