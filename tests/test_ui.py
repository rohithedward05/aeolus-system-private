"""Regression test suite for AEOLUS Phase 4 UI/UX capabilities.
Verifies all REST and SSE endpoints, static asset serving, session tokens,
dynamic agent status tracking, illustrative data badging, double-start protection,
and offline operation without CDNs.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from aeolus.config import Config
from aeolus.demo.script import build_llm
from aeolus.runtime import Runtime
from aeolus.ui.server import (
    AEOLUSUIHandler,
    broadcaster,
    compute_phantom_sky_positions,
    pipeline_mgr,
)
try:
    from .helpers import HermeticTestCase
except ImportError:
    from helpers import HermeticTestCase


class MockSocket:
    """Simulates a TCP client socket with raw HTTP requests and responses."""

    def __init__(self, raw_input: bytes):
        self.rfile = io.BytesIO(raw_input)
        self.wfile = io.BytesIO()

    def makefile(self, mode: str, bufsize: int = -1):
        if "r" in mode:
            return self.rfile
        elif "w" in mode:
            return self.wfile
        raise ValueError(f"Unknown mode: {mode}")

    def sendall(self, data: bytes):
        self.wfile.write(data)

    def get_response(self) -> tuple[int, dict[str, str], bytes]:
        raw = self.wfile.getvalue()
        parts = raw.split(b"\r\n\r\n", 1)
        header_block = parts[0].decode("latin-1") if parts else ""
        body = parts[1] if len(parts) > 1 else b""

        status_line = header_block.splitlines()[0] if header_block else "HTTP/1.0 500"
        code = int(status_line.split()[1])
        headers = {}
        for h in header_block.splitlines()[1:]:
            if ":" in h:
                k, v = h.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        return code, headers, body


def get_ephemeral_port() -> int:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class UIServerPhase4Tests(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="aeolus-ui-p4-"))
        (cls.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (cls.tmp / "ROADMAP.md").write_text("# Roadmap\n", encoding="utf-8")

        cfg = Config(project=cls.tmp)
        rt = Runtime.build(cfg, build_llm())
        roadmap_path = Path(__file__).parent.parent / "aeolus" / "data" / "roadmap.json"
        roadmap = json.loads(roadmap_path.read_text(encoding="utf-8"))

        import secrets
        cls.token = secrets.token_hex(20)
        cls.port = get_ephemeral_port()
        AEOLUSUIHandler.project_dir = cls.tmp
        AEOLUSUIHandler.cfg = cfg
        AEOLUSUIHandler.rt = rt
        AEOLUSUIHandler.roadmap = roadmap
        AEOLUSUIHandler.session_token = cls.token
        AEOLUSUIHandler.server_port = cls.port

    @classmethod
    def tearDownClass(cls):
        pipeline_mgr.reset()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        AEOLUSUIHandler.project_dir = Path(".")
        AEOLUSUIHandler.cfg = None
        AEOLUSUIHandler.rt = None
        AEOLUSUIHandler.roadmap = {}
        AEOLUSUIHandler.session_token = ""
        AEOLUSUIHandler.server_port = 8080

    def setUp(self):
        super().setUp()
        self.port = get_ephemeral_port()
        self._saved_handler_state = {
            "project_dir": AEOLUSUIHandler.project_dir,
            "cfg": AEOLUSUIHandler.cfg,
            "rt": AEOLUSUIHandler.rt,
            "roadmap": AEOLUSUIHandler.roadmap,
            "session_token": AEOLUSUIHandler.session_token,
            "server_port": AEOLUSUIHandler.server_port,
        }
        self._saved_pipeline_state = dict(pipeline_mgr.state)
        pipeline_mgr.reset()
        AEOLUSUIHandler.server_port = self.port

    def tearDown(self):
        pipeline_mgr.reset()
        for k, v in self._saved_handler_state.items():
            setattr(AEOLUSUIHandler, k, v)
        with pipeline_mgr._lock:
            pipeline_mgr.state = dict(self._saved_pipeline_state)
        super().tearDown()

    def _invoke(self, raw_http: bytes) -> tuple[int, dict, bytes]:
        sock = MockSocket(raw_http)

        class MockServer:
            server_name = "127.0.0.1"
            server_port = self.port

        AEOLUSUIHandler(sock, ("127.0.0.1", 54321), MockServer())
        return sock.get_response()

    def test_serve_static_index_html_injects_session_token(self):
        req = f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        html = body.decode("utf-8")
        self.assertIn(f'<meta name="aeolus-token" content="{self.token}">', html)
        self.assertIn("AMBASTION // AEOLUS", html)

    def test_serve_static_css_and_js_with_correct_mime(self):
        # 1. CSS Stylesheet
        req_css = f"GET /static/css/styles.css HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        code_css, headers_css, body_css = self._invoke(req_css)
        self.assertEqual(code_css, 200)
        self.assertIn("text/css", headers_css.get("content-type", ""))
        self.assertIn("--bg-darkest", body_css.decode("utf-8"))

        # 2. JS Module
        req_js = f"GET /static/js/api.js HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        code_js, headers_js, body_js = self._invoke(req_js)
        self.assertEqual(code_js, 200)
        self.assertIn("application/javascript", headers_js.get("content-type", ""))
        self.assertIn("apiFetch", body_js.decode("utf-8"))

    def test_serve_static_path_traversal_blocked(self):
        req = f"GET /static/../../aeolus/config.py HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertIn(code, (403, 404))

    def test_api_status_returns_dynamic_agent_states_and_cost(self):
        req = f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))

        self.assertIn("agents", data)
        agents = data["agents"]
        self.assertTrue(len(agents) >= 10)

        # Confirm each agent has dynamic fields: status, last_action, tokens_used, cost_usd
        for a in agents:
            self.assertIn("role", a)
            self.assertIn("status", a)
            self.assertIn("last_action", a)
            self.assertIn("tokens_used", a)
            self.assertIn("cost_usd", a)

        # Confirm Cost meter exists
        self.assertIn("cost", data)
        self.assertIn("run_usd", data["cost"])
        self.assertIn("max_run_usd", data["cost"])

        # Confirm Watchdog info exists
        self.assertIn("watchdog", data)

    def test_api_sky_is_marked_illustrative(self):
        req = f"GET /api/sky HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("is_illustrative"))
        self.assertIn("ILLUSTRATIVE - not engine data", data.get("label", ""))
        self.assertTrue(len(data.get("satellites", [])) > 0)

    def test_api_ticket_endpoint_returns_detail_and_ledger(self):
        req = f"GET /api/ticket/R0-PWR HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["ticket"]["id"], "R0-PWR")
        self.assertIn("status", data)
        self.assertIn("ledger_events", data)

        # Non-existent ticket returns 404
        bad_req = f"GET /api/ticket/NON-EXISTENT-XYZ HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        b_code, _, _ = self._invoke(bad_req)
        self.assertEqual(b_code, 404)

    def test_api_evidence_endpoint_lists_requirements_and_chain(self):
        # 1. Without req query param -> returns requirements list
        req = f"GET /api/evidence HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("requirements", data)
        self.assertTrue(len(data["requirements"]) > 0)

        # 2. With req query param -> returns chain
        req_chain = f"GET /api/evidence?req=REQ-R0-SIG-001 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        c_code, _, c_body = self._invoke(req_chain)
        self.assertEqual(c_code, 200)
        c_data = json.loads(c_body.decode("utf-8"))
        self.assertEqual(c_data["requirement"], "REQ-R0-SIG-001")
        self.assertIn("chain", c_data)

    def test_api_ledger_endpoint_returns_records(self):
        req = f"GET /api/ledger?limit=10 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("total", data)
        self.assertIn("records", data)

    def test_api_settings_shows_key_status_without_leaking_keys(self):
        req = f"GET /api/settings HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("backend", data)
        self.assertIn("key_status", data)
        ks = data["key_status"]
        for provider_key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            self.assertIn(ks[provider_key], ("CONFIGURED", "NOT_SET"))
            # Must NEVER contain actual secrets
            self.assertNotIn("AIza", ks[provider_key])
            self.assertNotIn("sk-", ks[provider_key])

    def test_api_playbooks_and_rollback(self):
        # 1. GET playbooks
        req = f"GET /api/playbooks HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, _, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("playbooks", data)

        # 2. POST rollback
        post_body = json.dumps({"role": "builder", "target_version": 0}).encode("utf-8")
        roll_req = (f"POST /api/playbooks/rollback HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                    f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
        r_code, _, r_body = self._invoke(roll_req)
        self.assertEqual(r_code, 200)
        r_data = json.loads(r_body.decode("utf-8"))
        self.assertTrue(r_data.get("success"))

    def test_api_verify_integrity_endpoint(self):
        post_body = b"{}"
        req = (f"POST /api/verify HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
        code, _, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("ledger", data)
        self.assertIn("oracle", data)
        self.assertTrue(data["ledger"]["ok"])

    def test_api_action_supports_resume_flag(self):
        # Add a test item to queue
        q_item = AEOLUSUIHandler.rt.queue.add(
            "spec_gap", "R0-PWR", "Test approval item", "Detail", "Approve to proceed", "Ticket stays parked"
        )
        post_body = json.dumps({"id": q_item.id, "approve": True, "resume": True, "note": "Approved & Resumed"}).encode("utf-8")
        req = (f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
        code, _, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data.get("success"))
        self.assertTrue(data.get("resumed"))

    def test_api_run_double_start_guard(self):
        # Simulate active running pipeline
        pipeline_mgr.state["status"] = "running"
        pipeline_mgr.state["release"] = "R0"

        try:
            post_body = json.dumps({"release": "R0", "parallel": 2}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 409)
            data = json.loads(body.decode("utf-8"))
            self.assertIn("already in progress", data.get("error", ""))
        finally:
            pipeline_mgr.state["status"] = "idle"

    def test_api_run_blocks_when_no_llm_key_and_not_demo(self):
        old_backend = AEOLUSUIHandler.cfg.backend
        old_proj = AEOLUSUIHandler.project_dir
        old_key = os.environ.get("GEMINI_API_KEY")

        try:
            AEOLUSUIHandler.cfg.backend = "gemini"
            AEOLUSUIHandler.project_dir = Path("C:/projects/production_repo")
            if "GEMINI_API_KEY" in os.environ:
                del os.environ["GEMINI_API_KEY"]

            post_body = json.dumps({"release": "R0", "parallel": 2}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertIn("GEMINI_API_KEY", data.get("error", ""))
        finally:
            AEOLUSUIHandler.cfg.backend = old_backend
            AEOLUSUIHandler.project_dir = old_proj
            if old_key is not None:
                os.environ["GEMINI_API_KEY"] = old_key

    def test_api_run_blocked_when_auto_and_no_keys_in_env_non_demo(self):
        pipeline_mgr.state["status"] = "idle"
        old_backend = AEOLUSUIHandler.cfg.backend
        old_proj = AEOLUSUIHandler.project_dir
        saved_keys = {k: os.environ.pop(k, None) for k in ["GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"]}

        try:
            AEOLUSUIHandler.cfg.backend = "auto"
            AEOLUSUIHandler.project_dir = Path("C:/projects/empty_non_demo_project")

            post_body = json.dumps({"release": "R0", "parallel": 1}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 400, f"Expected 400 blocked, got {code} with body: {body.decode()}")
            data = json.loads(body.decode("utf-8"))
            self.assertIn("No LLM API key", data.get("error", ""))
        finally:
            AEOLUSUIHandler.cfg.backend = old_backend
            AEOLUSUIHandler.project_dir = old_proj
            for k, v in saved_keys.items():
                if v is not None:
                    os.environ[k] = v

    def test_api_run_blocked_when_scripted_and_non_demo(self):
        pipeline_mgr.state["status"] = "idle"
        old_backend = AEOLUSUIHandler.cfg.backend
        old_proj = AEOLUSUIHandler.project_dir

        try:
            AEOLUSUIHandler.cfg.backend = "scripted"
            AEOLUSUIHandler.project_dir = Path("C:/projects/empty_non_demo_project")

            post_body = json.dumps({"release": "R0", "parallel": 1}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 400, f"Expected 400 blocked, got {code} with body: {body.decode()}")
            data = json.loads(body.decode("utf-8"))
            self.assertIn("Scripted backend is only permitted for explicit demo projects", data.get("error", ""))
        finally:
            AEOLUSUIHandler.cfg.backend = old_backend
            AEOLUSUIHandler.project_dir = old_proj

    def test_api_run_allowed_when_scripted_and_demo_project(self):
        pipeline_mgr.state["status"] = "idle"
        old_backend = AEOLUSUIHandler.cfg.backend
        old_proj = AEOLUSUIHandler.project_dir
        old_roadmap = AEOLUSUIHandler.roadmap

        try:
            AEOLUSUIHandler.cfg.backend = "scripted"
            demo_dir = Path(tempfile.mkdtemp(prefix="demo_proj_"))
            (demo_dir / "specs").mkdir()
            (demo_dir / "specs" / "IS-GPS-200N-excerpt.txt").write_text("demo excerpt", encoding="utf-8")
            AEOLUSUIHandler.project_dir = demo_dir
            AEOLUSUIHandler.roadmap = {
                "releases": [{"id": "DEMO-A", "name": "Demo Release"}],
                "tickets": [{"id": "D1", "release": "DEMO-A"}]
            }

            post_body = json.dumps({"release": "DEMO-A", "parallel": 1}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("status"), "started")
        finally:
            pipeline_mgr.state["status"] = "idle"
            AEOLUSUIHandler.cfg.backend = old_backend
            AEOLUSUIHandler.project_dir = old_proj
            AEOLUSUIHandler.roadmap = old_roadmap

    def test_api_run_allowed_when_key_present(self):
        pipeline_mgr.state["status"] = "idle"
        old_backend = AEOLUSUIHandler.cfg.backend
        old_proj = AEOLUSUIHandler.project_dir
        saved_key = os.environ.get("GEMINI_API_KEY")

        try:
            os.environ["GEMINI_API_KEY"] = "test-live-key"
            AEOLUSUIHandler.cfg.backend = "auto"
            AEOLUSUIHandler.project_dir = Path("C:/projects/real_project")

            post_body = json.dumps({"release": "R0", "parallel": 1}).encode("utf-8")
            req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(post_body)}\r\n\r\n").encode() + post_body
            code, _, body = self._invoke(req)
            self.assertEqual(code, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data.get("status"), "started")
        finally:
            pipeline_mgr.state["status"] = "idle"
            AEOLUSUIHandler.cfg.backend = old_backend
            AEOLUSUIHandler.project_dir = old_proj
            if saved_key is not None:
                os.environ["GEMINI_API_KEY"] = saved_key
            else:
                os.environ.pop("GEMINI_API_KEY", None)

    def test_api_stop_and_pause_resume_endpoints(self):
        pipeline_mgr.state["status"] = "running"
        try:
            # 1. Pause
            p_req = (f"POST /api/pause HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                     f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: 2\r\n\r\n{{}}").encode()
            code_p, _, _ = self._invoke(p_req)
            self.assertEqual(code_p, 200)
            self.assertEqual(pipeline_mgr.state["status"], "paused")

            # 2. Resume
            r_req = (f"POST /api/resume HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                     f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: 2\r\n\r\n{{}}").encode()
            code_r, _, _ = self._invoke(r_req)
            self.assertEqual(code_r, 200)
            self.assertEqual(pipeline_mgr.state["status"], "running")

            # 3. Stop
            s_req = (f"POST /api/stop HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                     f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: 2\r\n\r\n{{}}").encode()
            code_s, _, _ = self._invoke(s_req)
            self.assertEqual(code_s, 200)
            self.assertEqual(pipeline_mgr.state["status"], "stopped")
        finally:
            pipeline_mgr.state["status"] = "idle"

    def test_sse_broadcaster_event_sequencing_and_replay(self):
        init_seq = broadcaster._seq
        broadcaster.broadcast("test_event_1", {"msg": "first"})
        broadcaster.broadcast("test_event_2", {"msg": "second"})

        self.assertEqual(broadcaster._seq, init_seq + 2)

        # Replay events since init_seq
        replayed = broadcaster.get_events_since(init_seq)
        self.assertEqual(len(replayed), 2)
        self.assertIn("test_event_1", replayed[0])
        self.assertIn(f"id: {init_seq + 1}", replayed[0])
        self.assertIn("test_event_2", replayed[1])
        self.assertIn(f"id: {init_seq + 2}", replayed[1])


    def test_static_zero_external_requests(self):
        """Zero external requests: no CDN, remote fonts, or remote URLs in static assets."""
        import re
        static_dir = Path(__file__).parent.parent / "aeolus" / "ui" / "static"
        external_url_pattern = re.compile(r"https?://(?!127\.0\.0\.1|localhost)[^\s'\"`<>]+", re.IGNORECASE)

        violations = []
        for p in static_dir.rglob("*"):
            if p.is_file() and p.suffix in {".html", ".js", ".css"}:
                content = p.read_text(encoding="utf-8")
                matches = external_url_pattern.findall(content)
                if matches:
                    violations.append(f"{p.name}: {matches}")

        self.assertEqual(violations, [], f"Found external URL requests in static assets: {violations}")

    def test_status_has_specs_flag(self):
        """Test has_specs flag in /api/status is accurate for spec existence."""
        # 1. Initially tmp/specs has no spec files -> has_specs should be False
        req = (f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"X-Aeolus-Token: {self.token}\r\n\r\n").encode()
        code, _, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("has_specs", data)
        self.assertFalse(data["has_specs"])

        # 2. Add a dummy spec file >= 20KB -> has_specs should be True
        spec_file = self.tmp / "specs" / "test_spec.pdf"
        spec_file.write_bytes(b"%PDF-1.4 " + (b"x" * 25_000))
        try:
            code, _, body = self._invoke(req)
            self.assertEqual(code, 200)
            data2 = json.loads(body.decode("utf-8"))
            self.assertTrue(data2["has_specs"])
        finally:
            spec_file.unlink(missing_ok=True)

    def test_ticket_attempts_in_drawer_endpoint(self):
        """Test /api/ticket returns attempts from closed_tickets correctly even if 0."""
        # Append a ticket_closed event with attempts=0 (e.g. spec_missing)
        AEOLUSUIHandler.rt.ledger.append(
            "ticket_closed", "marshal", "T-TEST-SPEC",
            status="parked", attempts=0, tokens=0, note="spec_missing: no spec"
        )
        # Add ticket to roadmap
        old_tickets = AEOLUSUIHandler.roadmap.get("tickets", [])
        AEOLUSUIHandler.roadmap["tickets"] = old_tickets + [{"id": "T-TEST-SPEC", "release": "R0", "title": "Spec Test Ticket"}]
        try:
            # Query string form
            req = (f"GET /api/ticket?id=T-TEST-SPEC HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\n\r\n").encode()
            code, _, body = self._invoke(req)
            self.assertEqual(code, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data["status"], "parked")
            self.assertEqual(data["attempts"], 0)

            # REST path form
            req_path = (f"GET /api/ticket/T-TEST-SPEC HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                        f"X-Aeolus-Token: {self.token}\r\n\r\n").encode()
            code2, _, body2 = self._invoke(req_path)
            self.assertEqual(code2, 200)
            data2 = json.loads(body2.decode("utf-8"))
            self.assertEqual(data2["status"], "parked")
            self.assertEqual(data2["attempts"], 0)
        finally:
            AEOLUSUIHandler.roadmap["tickets"] = old_tickets


    def test_cost_unknown_handling_and_roster(self):
        """Test cost unknown behavior: if model rate is unknown, cost is reported as cost_unknown."""
        old_cost = getattr(AEOLUSUIHandler.rt, "cost", None)
        try:
            from aeolus.cost import CostTracker
            ct = CostTracker(state_dir=self.tmp)
            ct.has_unknown_cost = True
            AEOLUSUIHandler.rt.cost = ct

            req = (f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"X-Aeolus-Token: {self.token}\r\n\r\n").encode()
            code, _, body = self._invoke(req)
            self.assertEqual(code, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["cost"]["cost_unknown"])
        finally:
            AEOLUSUIHandler.rt.cost = old_cost

    def test_inbox_rejection_and_approval_controls(self):
        """Test resolving actions with approve=True and approve=False (reject)."""
        # Add a parked item
        parked = AEOLUSUIHandler.rt.queue.add(
            "spec_gap", "T-TEST-INBOX", "Test Parked Item",
            "Needs founder decision", "Approve or reject", "default_action"
        )
        try:
            # 1. Reject action
            reject_body = json.dumps({
                "id": parked.id,
                "approve": False,
                "note": "Rejected test item by founder",
                "resume": False
            }).encode("utf-8")
            req_rej = (f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                       f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                       f"Content-Length: {len(reject_body)}\r\n\r\n").encode() + reject_body
            code, _, body = self._invoke(req_rej)
            self.assertEqual(code, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["success"])
            self.assertEqual(data["status"], "rejected")
            self.assertEqual(parked.status, "rejected")

            # 2. Add another and approve
            parked2 = AEOLUSUIHandler.rt.queue.add(
                "spec_gap", "T-TEST-INBOX-2", "Test Parked Item 2",
                "Needs founder approval", "Approve", "default_action"
            )
            approve_body = json.dumps({
                "id": parked2.id,
                "approve": True,
                "note": "Approved test item by founder",
                "resume": False
            }).encode("utf-8")
            req_app = (f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                       f"X-Aeolus-Token: {self.token}\r\nContent-Type: application/json\r\n"
                       f"Content-Length: {len(approve_body)}\r\n\r\n").encode() + approve_body
            code2, _, body2 = self._invoke(req_app)
            self.assertEqual(code2, 200)
            data2 = json.loads(body2.decode("utf-8"))
            self.assertTrue(data2["success"])
            self.assertEqual(data2["status"], "approved")
            self.assertEqual(parked2.status, "approved")
        finally:
            pass


if __name__ == "__main__":
    unittest.main()
