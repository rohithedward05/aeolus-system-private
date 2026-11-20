from __future__ import annotations

import http.client
import os
import socket
import tempfile
import unittest
import unittest.mock
import urllib.parse
import urllib.request
from pathlib import Path

from aeolus.config import Config
from aeolus.demo.run import make_project
from aeolus.demo.script import build_llm
from aeolus.llm import ScriptedLLM
from aeolus.runtime import Runtime

SENSITIVE_ENV_VARS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "AEOLUS_BACKEND",
    "AEOLUS_MODEL",
    "AEOLUS_MODEL_HARD",
)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "test"}

_NETWORK_GUARD_INSTALLED = False
_orig_urlopen = urllib.request.urlopen
_orig_socket_connect = socket.socket.connect
_orig_create_connection = socket.create_connection
_orig_getaddrinfo = socket.getaddrinfo
_orig_http_connect = http.client.HTTPConnection.connect
_orig_https_connect = http.client.HTTPSConnection.connect


def _is_loopback(host: str | None) -> bool:
    if host is None or host == "":
        return True
    h = str(host).strip("[]").lower()
    return h in LOOPBACK_HOSTS or h.startswith("127.")


def _guarded_urlopen(url, *args, **kwargs):
    target = url.full_url if hasattr(url, "full_url") else str(url)
    parsed = urllib.parse.urlparse(target)
    host = parsed.hostname
    if not _is_loopback(host):
        raise AssertionError(f"network call in unit test: urllib.request.urlopen to '{target}'")
    return _orig_urlopen(url, *args, **kwargs)


def _guarded_socket_connect(self, address):
    host = address[0] if isinstance(address, (tuple, list)) and len(address) > 0 else None
    if not _is_loopback(host):
        raise AssertionError(f"network call in unit test: socket.connect to {address}")
    return _orig_socket_connect(self, address)


def _guarded_create_connection(address, *args, **kwargs):
    host = address[0] if isinstance(address, (tuple, list)) and len(address) > 0 else None
    if not _is_loopback(host):
        raise AssertionError(f"network call in unit test: socket.create_connection to {address}")
    return _orig_create_connection(address, *args, **kwargs)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    if not _is_loopback(host):
        raise AssertionError(f"network call in unit test: socket.getaddrinfo for host '{host}'")
    return _orig_getaddrinfo(host, port, *args, **kwargs)


def _guarded_http_connect(self):
    if not _is_loopback(self.host):
        raise AssertionError(f"network call in unit test: http.client.HTTPConnection.connect to '{self.host}'")
    return _orig_http_connect(self)


def _guarded_https_connect(self):
    if not _is_loopback(self.host):
        raise AssertionError(f"network call in unit test: http.client.HTTPSConnection.connect to '{self.host}'")
    return _orig_https_connect(self)


def install_network_guard() -> None:
    """Installs safety nets replacing urllib, socket, and http.client connections to prevent any non-loopback network calls."""
    global _NETWORK_GUARD_INSTALLED
    if _NETWORK_GUARD_INSTALLED:
        return
    urllib.request.urlopen = _guarded_urlopen
    socket.socket.connect = _guarded_socket_connect
    socket.create_connection = _guarded_create_connection
    socket.getaddrinfo = _guarded_getaddrinfo
    http.client.HTTPConnection.connect = _guarded_http_connect
    http.client.HTTPSConnection.connect = _guarded_https_connect
    _NETWORK_GUARD_INSTALLED = True


class HermeticTestCase(unittest.TestCase):
    """Base test class guaranteeing hermetic environment and zero non-loopback network calls:
    - Automatically patches os.environ to strip all LLM API keys and model configs.
    - Prevents reading any real repository/system .env file.
    - Enforces network call interception via install_network_guard().
    """

    def setUp(self):
        super().setUp()
        install_network_guard()
        self._saved_env = dict(os.environ)
        for var in SENSITIVE_ENV_VARS:
            os.environ.pop(var, None)
        os.environ["AEOLUS_TEST_HERMETIC"] = "1"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        super().tearDown()


def make_rt(handlers=None, root=None, **cfg_kw):
    if root is None:
        root = Path(tempfile.mkdtemp(prefix="aeolus-test-"))
    if not (root / "specs").exists():
        make_project(root)
    cfg = Config(project=root, flaky_reruns=2, rederive_fraction=1.0, **cfg_kw)
    llm = ScriptedLLM(handlers) if handlers is not None else build_llm()
    return Runtime.build(cfg, llm)


def ok_reviewer(system, p):
    return {"approve": True, "changes": []}
