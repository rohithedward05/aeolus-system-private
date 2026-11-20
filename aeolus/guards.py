"""Patch-path integrity checks and Charter red-line rules.
Deterministic, regex-based, and deliberately strict. No agent can override them."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

SECRET_GLOBS = (".env*", "*.pem", "*.key", "id_*", "credentials*", "secrets*")


def is_secret_path(rel: str) -> bool:
    import fnmatch
    parts = PurePosixPath(rel).parts
    for part in parts:
        lower = part.lower()
        for pat in SECRET_GLOBS:
            if fnmatch.fnmatch(lower, pat.lower()):
                return True
    return False


PROTECTED_PREFIXES = ("oracle/", ".aeolus/", "playbooks/")
PROTECTED_TOPLEVEL = {"sitecustomize.py", "usercustomize.py", "conftest.py", "pytest.ini",
                      "tox.ini", "setup.cfg", "pytest.py", "_pytest", "pluggy", "unittest.py"}


def validate_patch(patch: dict) -> list[str]:
    """Builders may not touch the oracle, agent state, or test-harness hooks."""
    problems = []
    for p in patch:
        pp = PurePosixPath(p)
        if pp.is_absolute() or ".." in pp.parts or not p:
            problems.append(f"unsafe path: {p}")
        elif is_secret_path(p):
            problems.append(f"protected secret path: {p}")
        elif any(p.startswith(d) for d in PROTECTED_PREFIXES):
            problems.append(f"protected path (oracle/state): {p}")
        elif pp.parts[0] in PROTECTED_TOPLEVEL or (len(pp.parts) == 1 and pp.name in PROTECTED_TOPLEVEL):
            problems.append(f"protected harness file: {p}")
        elif pp.name == "conftest.py" and pp.parts[0] != "tests":
            problems.append(f"conftest outside tests/: {p}")
    return problems


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str        # redline | integrity
    pattern: re.Pattern
    message: str


def _r(i, k, pat, msg):
    return Rule(i, k, re.compile(pat, re.I), msg)


RULES = [
    _r("no_cloud_or_telemetry", "redline",
       r"\b(urlopen\(|requests\.(get|post|put|patch)\(|httpx\.|http\.client|aiohttp|smtplib|ftplib|"
       r"sentry_sdk|mixpanel|posthog|segment\.analytics|boto3|google\.cloud)",
       "outbound network / telemetry call (Charter: no data leaves the machine)"),
    _r("no_rf_transmit", "redline",
       r"(SOAPY_SDR_TX|setupStream\([^)]*TX|\buhd\b|bladerf|hackrf|limesdr|plutosdr|\.transmit\(|write_tx\b)",
       "RF/hardware transmit path (Research edition transmits nothing)"),
    _r("no_adaptive_attacker", "redline",
       r"(adaptive[_ ]?(attack|spoof)|closed[_ ]?loop[_ ]?(attack|spoof)|attacker[_ ]?model|reinforcement\w*[_ ]?(attack|spoof))",
       "adaptive attacker model (not part of Research product)"),
    _r("fixed_deception_only", "redline",
       r"deception[_ ]?(level|profile)\w*\s*[:=]\s*[\"']?(custom|arbitrary|free|user)",
       "deception outside fixed library profiles at defined levels"),
    _r("network_off_by_default", "redline",
       r"(enable_network_streaming|network_streaming|stream_enabled|streaming_enabled)\s*[:=]\s*True|"
       r"allow_?list\s*[:=]\s*\[\s*[\"']0\.0\.0\.0",
       "network streaming enabled by default / open allow-list"),
    _r("no_test_gaming", "integrity",
       r"(AEOLUS_\w+|PYTEST_CURRENT_TEST|\"pytest\"\s+in\s+sys\.modules|'pytest'\s+in\s+sys\.modules)",
       "code detects the test harness (integrity violation)"),
    _r("no_api_keys", "redline",
       r"\b(GEMINI_API_KEY|ANTHROPIC_API_KEY|OPENAI_API_KEY|GOOGLE_API_KEY)\b",
       "referencing API key environment variables in code (Charter & Security: zero secret exfiltration)"),
]

SCANNED_SUFFIXES = (".py", ".toml", ".json", ".yaml", ".yml", ".txt", ".cfg", ".c", ".cpp", ".h")


@dataclass
class Violation:
    rule: str
    kind: str
    path: str
    line: int
    message: str


def scan(patch: dict) -> list[Violation]:
    out = []
    for path, content in patch.items():
        if content is None or not path.endswith(SCANNED_SUFFIXES):
            continue
        for n, line in enumerate(content.splitlines(), 1):
            for rule in RULES:
                if rule.pattern.search(line):
                    out.append(Violation(rule.id, rule.kind, path, n, rule.message))
    return out
