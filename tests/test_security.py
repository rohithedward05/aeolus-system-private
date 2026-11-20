import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

from aeolus.config import Config
from aeolus.guards import scan, validate_patch
from aeolus.llm import AnthropicLLM, GeminiLLM, LLMError, OpenAILLM, extract_json
from aeolus.models import FC, Ticket
from aeolus.runtime import Runtime
from aeolus.sandbox import Repo, Sandbox
from helpers import make_rt, HermeticTestCase


class SecretExclusionTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="aeolus-sec-test-"))
        self.repo = Repo(self.tmp)
        # Create various secret and legitimate files
        (self.tmp / ".env").write_text("GEMINI_API_KEY=leak-gemini-key\n", encoding="utf-8")
        (self.tmp / ".env.local").write_text("SECRET=1\n", encoding="utf-8")
        (self.tmp / "id_rsa").write_text("-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n", encoding="utf-8")
        (self.tmp / "server.key").write_text("private-key-data\n", encoding="utf-8")
        (self.tmp / "cert.pem").write_text("pem-data\n", encoding="utf-8")
        (self.tmp / "credentials.json").write_text('{"token": "oauth-leak"}\n', encoding="utf-8")
        (self.tmp / "secrets.yaml").write_text("password: 123\n", encoding="utf-8")
        (self.tmp / "src").mkdir(parents=True, exist_ok=True)
        (self.tmp / "src" / "code.py").write_text("X = 1\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_repo_snapshot_excludes_secrets(self):
        snap = self.repo.snapshot()
        self.assertIn("src/code.py", snap)
        for secret_file in (".env", ".env.local", "id_rsa", "server.key", "cert.pem", "credentials.json", "secrets.yaml"):
            self.assertNotIn(secret_file, snap, f"{secret_file} was found in Repo.snapshot()")

    def test_sandbox_build_excludes_secrets(self):
        rt = make_rt({})
        with Sandbox(self.repo, rt.oracle) as sb:
            self.assertTrue((sb.tree / "src" / "code.py").exists())
            for secret_file in (".env", ".env.local", "id_rsa", "server.key", "cert.pem", "credentials.json", "secrets.yaml"):
                self.assertFalse((sb.tree / secret_file).exists(), f"{secret_file} was copied to Sandbox tree")


class GuardianSecurityRuleTests(HermeticTestCase):
    def test_patch_path_blocks_secrets(self):
        secret_patches = [
            {".env": "FOO=1"},
            {".env.production": "FOO=1"},
            {"certs/server.key": "key"},
            {"certs/cert.pem": "pem"},
            {"id_ed25519": "key"},
            {"credentials.json": "{}"},
            {"config/secrets.yaml": "pwd"},
        ]
        for p in secret_patches:
            problems = validate_patch(p)
            self.assertTrue(len(problems) > 0, f"validate_patch failed to block secret patch: {p}")

    def test_guardian_blocks_api_key_references(self):
        leak_cases = {
            "gemini_leak": "key = os.environ.get('GEMINI_API_KEY')",
            "anthropic_leak": "key = os.environ['ANTHROPIC_API_KEY']",
            "openai_leak": "k = os.getenv('OPENAI_API_KEY')",
        }
        for name, code in leak_cases.items():
            viol = scan({"leak.py": code})
            self.assertTrue(any(v.rule == "no_api_keys" for v in viol),
                            f"scan failed to detect API key reference in {name}")

    def test_guardian_run_returns_failure_on_path_violation(self):
        from aeolus.agents.guardian import Guardian
        rt = make_rt({})
        g = Guardian(rt)
        # Patch with forbidden secret path
        f = g.run({".env": "LEAK=1"}, "T1")
        self.assertIsNotNone(f, "Guardian.run should return Failure on secret path violation")
        self.assertEqual(f.cls, FC.REDLINE)


class EnvLoaderTests(HermeticTestCase):
    def test_env_loader_does_not_override_existing(self):
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-env-test-"))
        try:
            (tmp / ".env").write_text("EXISTING_VAR=new_val\nNEW_VAR=hello\n", encoding="utf-8")
            os.environ["EXISTING_VAR"] = "original_val"
            os.environ.pop("NEW_VAR", None)
            
            cfg = Config(project=tmp)
            self.assertEqual(os.environ["EXISTING_VAR"], "original_val")
            self.assertEqual(os.environ.get("NEW_VAR"), "hello")
        finally:
            os.environ.pop("EXISTING_VAR", None)
            os.environ.pop("NEW_VAR", None)
            shutil.rmtree(tmp, ignore_errors=True)


class LLMClientHardeningTests(HermeticTestCase):
    def test_gemini_key_via_header_not_url(self):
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
                    "content": {"parts": [{"text": '{"gemini_ok": true}'}]},
                    "finishReason": "STOP"
                }],
                "usageMetadata": {"totalTokenCount": 42}
            }).encode("utf-8")
            return DummyResponse(out)

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="secret-gemini-key", opener=test_opener)
        r = llm.complete("builder", "sys", "{}")
        self.assertEqual(extract_json(r.text), {"gemini_ok": True})
        url, headers, body = calls[0]
        self.assertNotIn("key=", url, "API key leaked in URL query parameter")
        self.assertNotIn("secret-gemini-key", url)
        self.assertEqual(headers.get("X-goog-api-key"), "secret-gemini-key")
        self.assertEqual(body.get("generationConfig", {}).get("responseMimeType"), "application/json")

    def test_gemini_detects_max_tokens_truncation(self):
        class DummyResponse:
            def read(self):
                return json.dumps({
                    "candidates": [{
                        "content": {"parts": [{"text": '{"patch": {"truncated":'}]},
                        "finishReason": "MAX_TOKENS"
                    }],
                    "usageMetadata": {"totalTokenCount": 8000}
                }).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="k", opener=lambda req, timeout=None: DummyResponse())
        with self.assertRaises(LLMError) as cm:
            llm.complete("builder", "sys", "{}")
        self.assertIn("truncated", str(cm.exception).lower())

    def test_gemini_detects_empty_candidates(self):
        class DummyResponse:
            def read(self):
                return json.dumps({"candidates": [], "usageMetadata": {}}).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="k", opener=lambda req, timeout=None: DummyResponse())
        with self.assertRaises(LLMError) as cm:
            llm.complete("builder", "sys", "{}")
        self.assertIn("empty", str(cm.exception).lower())

    def test_key_redaction_in_exception(self):
        def failing_opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request with secret-gemini-key in body",
                                         {}, io_bytes := __import__("io").BytesIO(b"error with secret-gemini-key"))

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="secret-gemini-key", opener=failing_opener)
        with self.assertRaises(LLMError) as cm:
            llm.complete("builder", "sys", "{}")
        err_msg = str(cm.exception)
        self.assertNotIn("secret-gemini-key", err_msg, "API key leaked in exception message")
        self.assertIn("[REDACTED", err_msg)

    def test_retry_after_honoured_on_429(self):
        sleeps = []
        fail_once = [True]

        class DummyResponse:
            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}]
                }).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        def opener(req, timeout=None):
            if fail_once[0]:
                fail_once[0] = False
                import io
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests",
                                             {"Retry-After": "3.5"}, io.BytesIO(b"rate limited"))
            return DummyResponse()

        llm = GeminiLLM(model="gemini-2.5-flash", api_key="k", sleep=lambda s: sleeps.append(s), opener=opener)
        llm.complete("builder", "sys", "{}")
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(sleeps[0], 3.5)


class MockSocket:
    def __init__(self, raw_request: bytes):
        import io
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode="r", *args, **kwargs):
        import io
        if "b" in mode:
            return self._wfile if "w" in mode else self._rfile
        return io.TextIOWrapper(self._wfile if "w" in mode else self._rfile)

    def sendall(self, b):
        self._wfile.write(b)

    def get_response(self) -> tuple[int, dict, bytes]:
        self._wfile.seek(0)
        lines = self._wfile.getvalue().split(b"\r\n\r\n", 1)
        header_block = lines[0].decode("utf-8", errors="replace")
        body = lines[1] if len(lines) > 1 else b""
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


class UIServerSecurityTests(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        from aeolus.ui.server import AEOLUSUIHandler
        cls.tmp = Path(tempfile.mkdtemp(prefix="aeolus-ui-test-"))
        (cls.tmp / "specs").mkdir(parents=True, exist_ok=True)
        (cls.tmp / "ROADMAP.md").write_text("# Roadmap\n", encoding="utf-8")
        
        cfg = Config(project=cls.tmp)
        from aeolus.demo.script import build_llm
        rt = Runtime.build(cfg, build_llm())
        roadmap = json.loads((Path(__file__).parent.parent / "aeolus" / "data" / "roadmap.json").read_text(encoding="utf-8"))
        
        import secrets
        cls.token = secrets.token_hex(16)
        cls.base_port = get_ephemeral_port()
        AEOLUSUIHandler.project_dir = cls.tmp
        AEOLUSUIHandler.cfg = cfg
        AEOLUSUIHandler.rt = rt
        AEOLUSUIHandler.roadmap = roadmap
        AEOLUSUIHandler.session_token = cls.token
        AEOLUSUIHandler.server_port = cls.base_port

    @classmethod
    def tearDownClass(cls):
        from aeolus.ui.server import AEOLUSUIHandler, pipeline_mgr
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
        from aeolus.ui.server import AEOLUSUIHandler, pipeline_mgr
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
        from aeolus.ui.server import AEOLUSUIHandler, pipeline_mgr
        pipeline_mgr.reset()
        for k, v in self._saved_handler_state.items():
            setattr(AEOLUSUIHandler, k, v)
        with pipeline_mgr._lock:
            pipeline_mgr.state = dict(self._saved_pipeline_state)
        super().tearDown()

    def _invoke(self, raw_http: bytes) -> tuple[int, dict, bytes]:
        from aeolus.ui.server import AEOLUSUIHandler
        sock = MockSocket(raw_http)
        class MockServer:
            server_name = "127.0.0.1"
            server_port = self.port
        AEOLUSUIHandler(sock, ("127.0.0.1", 54321), MockServer())
        return sock.get_response()

    def test_missing_token_rejected(self):
        req = f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 403)

    def test_bad_host_rejected(self):
        req = f"GET /api/status HTTP/1.1\r\nHost: evil.com\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 400)

    def test_cross_origin_plain_post_rejected(self):
        # Cross-origin text/plain POST (CSRF attempt)
        req = (f"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"Origin: http://evil.com\r\nContent-Type: text/plain\r\n"
               f"X-Aeolus-Token: {self.token}\r\nContent-Length: 18\r\n\r\n"
               f'{{"release": "R0"}}').encode()
        code, headers, body = self._invoke(req)
        self.assertIn(code, (403, 415))

    def test_valid_request_with_token_succeeds(self):
        req = f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nX-Aeolus-Token: {self.token}\r\n\r\n".encode()
        code, headers, body = self._invoke(req)
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("project", data)
        self.assertNotIn("access-control-allow-origin", headers)


if __name__ == "__main__":
    unittest.main()
