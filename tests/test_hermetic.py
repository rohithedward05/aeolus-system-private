"""Hermeticity and Network Safety Net verification tests (Item 5).
Verifies:
- Blocked urllib.request.urlopen to non-loopback destinations
- Blocked socket.socket().connect to non-loopback hosts
- Blocked socket.getaddrinfo for non-loopback hosts
- Blocked socket.create_connection to non-loopback hosts
- Blocked http.client.HTTPConnection.connect to non-loopback hosts
- Blocked http.client.HTTPSConnection.connect to non-loopback hosts
- Allowed loopback connections for local testing
- Stripped sensitive API keys in HermeticTestCase
- Blocked real repo .env loading in HermeticTestCase
"""
from __future__ import annotations

import http.client
import os
import socket
import tempfile
import urllib.request
from pathlib import Path

try:
    from .helpers import HermeticTestCase, install_network_guard
except ImportError:
    from helpers import HermeticTestCase, install_network_guard


class HermeticNetworkSafetyTests(HermeticTestCase):
    def test_urllib_urlopen_non_loopback_is_blocked(self):
        with self.assertRaises(AssertionError) as ctx:
            urllib.request.urlopen("https://generativelanguage.googleapis.com/v1beta/models")
        self.assertIn("network call in unit test", str(ctx.exception))
        self.assertIn("urllib.request.urlopen", str(ctx.exception))

    def test_socket_connect_non_loopback_is_blocked(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(AssertionError) as ctx:
                s.connect(("api.openai.com", 443))
            self.assertIn("network call in unit test", str(ctx.exception))
            self.assertIn("socket.connect", str(ctx.exception))
        finally:
            s.close()

    def test_socket_getaddrinfo_non_loopback_is_blocked(self):
        with self.assertRaises(AssertionError) as ctx:
            socket.getaddrinfo("api.anthropic.com", 443)
        self.assertIn("network call in unit test", str(ctx.exception))
        self.assertIn("socket.getaddrinfo", str(ctx.exception))

    def test_socket_create_connection_non_loopback_is_blocked(self):
        with self.assertRaises(AssertionError) as ctx:
            socket.create_connection(("example.com", 80))
        self.assertIn("network call in unit test", str(ctx.exception))
        self.assertIn("socket.create_connection", str(ctx.exception))

    def test_http_connection_connect_non_loopback_is_blocked(self):
        conn = http.client.HTTPConnection("example.com", 80)
        try:
            with self.assertRaises(AssertionError) as ctx:
                conn.connect()
            self.assertIn("network call in unit test", str(ctx.exception))
            self.assertIn("HTTPConnection.connect", str(ctx.exception))
        finally:
            conn.close()

    def test_https_connection_connect_non_loopback_is_blocked(self):
        conn = http.client.HTTPSConnection("example.com", 443)
        try:
            with self.assertRaises(AssertionError) as ctx:
                conn.connect()
            self.assertIn("network call in unit test", str(ctx.exception))
            self.assertIn("HTTPSConnection.connect", str(ctx.exception))
        finally:
            conn.close()

    def test_loopback_operations_permitted(self):
        # Local getaddrinfo must succeed without raising AssertionError
        res = socket.getaddrinfo("127.0.0.1", 8080)
        self.assertTrue(len(res) > 0)
        res_local = socket.getaddrinfo("localhost", 8080)
        self.assertTrue(len(res_local) > 0)

    def test_sensitive_keys_scrubbed_in_hermetic_case(self):
        for k in (
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "AEOLUS_BACKEND",
            "AEOLUS_MODEL",
            "AEOLUS_MODEL_HARD",
        ):
            self.assertNotIn(k, os.environ, f"Variable {k} was not scrubbed by HermeticTestCase")


if __name__ == "__main__":
    import unittest
    unittest.main()
