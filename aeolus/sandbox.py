"""Repo (the shared `dev` tree) and Sandbox (isolated copy where checks run).
NOTE: isolation is a subprocess in a scratch directory with a scrubbed environment.
It is not a network/container jail; run the whole system in a container for that."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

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


IGNORE = shutil.ignore_patterns(".aeolus", "__pycache__", ".git", ".pytest_cache", "*.pyc", ".ruff_cache",
                                ".env*", "*.pem", "*.key", "id_*", "credentials*", "secrets*")
RUNNER = str(Path(__file__).with_name("minirunner.py"))


class Repo:
    """The `dev` tree. Patches are {relative_path: new_content | None(delete)}."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.version = 0

    def read(self, rel: str) -> str | None:
        with self.lock:
            p = self.root / rel
            if not p.is_file() and (self.root / "src" / rel).is_file():
                p = self.root / "src" / rel
            if not p.is_file():
                return None
            return p.read_text(encoding="utf-8", errors="replace")

    def apply(self, patch: dict) -> dict:
        from .diffs import apply_file_patch
        with self.lock:
            inverse = {}
            for rel, raw_content in patch.items():
                p = self.root / rel
                if not p.exists() and not p.parent.exists() and (self.root / "src" / rel).parent.exists():
                    p = self.root / "src" / rel
                orig = self.read(rel)
                inverse[rel] = orig
                content = apply_file_patch(orig, raw_content) if (raw_content is not None and not isinstance(raw_content, str)) else raw_content
                if content is None:
                    if p.exists():
                        try:
                            os.chmod(p, 0o666)
                        except OSError:
                            pass
                        p.unlink(missing_ok=True)
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    if p.exists():
                        try:
                            os.chmod(p, 0o666)
                        except OSError:
                            pass
                    p.write_text(content, encoding="utf-8")
            self.version += 1
            return inverse

    def revert(self, inverse: dict) -> None:
        self.apply(inverse)

    def snapshot(self, prefixes=(), max_bytes=2_000_000) -> dict:
        with self.lock:
            out, total = {}, 0
            for p in sorted(self.root.rglob("*")):
                if not p.is_file() or any(x in p.parts for x in (".aeolus", "__pycache__", ".git")):
                    continue
                rel = p.relative_to(self.root).as_posix()
                if is_secret_path(rel):
                    continue
                if prefixes and not any(rel.startswith(x) for x in prefixes):
                    continue
                try:
                    txt = p.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                total += len(txt)
                if total > max_bytes:
                    break
                out[rel] = txt
            return out


@dataclass
class RunResult:
    rc: int
    out: str
    secs: float


class Sandbox:
    _warned_subprocess = False

    def __init__(self, repo: Repo, oracle, patch: dict | None = None, runner: str = "auto", scope: set | None = None, sandbox_type: str = "subprocess"):
        self.repo, self.oracle, self.patch, self.scope = repo, oracle, patch or {}, scope
        self.work = Path(tempfile.mkdtemp(prefix="aeolus-sb-"))
        self.tree = self.work / "tree"
        self.runner = runner
        self.sandbox_type = sandbox_type
        self.empty_ini = self.work / "empty.ini"

    def __enter__(self):
        self.build()
        return self

    def __exit__(self, *exc):
        self.cleanup()

    def build(self):
        from .diffs import apply_file_patch
        with self.repo.lock:
            shutil.copytree(self.repo.root, self.tree, ignore=IGNORE)
        for rel, raw_content in self.patch.items():
            p = self.tree / rel
            if not p.exists() and not p.parent.exists() and (self.tree / "src" / rel).parent.exists():
                p = self.tree / "src" / rel
            orig = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
            content = apply_file_patch(orig, raw_content) if (raw_content is not None and not isinstance(raw_content, str)) else raw_content
            if content is None:
                if p.exists():
                    try:
                        os.chmod(p, 0o666)
                    except OSError:
                        pass
                    p.unlink(missing_ok=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.exists():
                    try:
                        os.chmod(p, 0o666)
                    except OSError:
                        pass
                p.write_text(content, encoding="utf-8")
        self.oracle.export_to(self.tree / "oracle", self.scope)
        self.empty_ini.write_text("[pytest]\n", encoding="utf-8")

    def cleanup(self):
        import stat
        def fix(func, path, _):
            try:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            try:
                func(path)
            except OSError:
                pass
        if self.work.exists():
            shutil.rmtree(self.work, onerror=fix)

    def env(self, seed: str = "0") -> dict:
        base = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.work),
            "PYTHONPATH": os.pathsep.join([str(self.tree), str(self.tree / "src")]),
            "PYTHONHASHSEED": seed,
            "PYTHONDONTWRITEBYTECODE": "1",
            "AEOLUS_SANDBOX": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        for k in ("SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE"):
            if k in os.environ:
                base[k] = os.environ[k]
        return base

    def run(self, cmd: list[str], timeout: int = 300, seed: str = "0") -> RunResult:
        if self.sandbox_type in ("docker", "podman"):
            runtime = shutil.which(self.sandbox_type)
            if not runtime:
                raise RuntimeError(f"Container runtime '{self.sandbox_type}' was requested but is not installed or not in PATH.")

            oracle_dir = self.tree / "oracle"
            container_cmd = [
                self.sandbox_type, "run", "--rm",
                "--network", "none",
                "--cpus", "2.0",
                "--memory", "2g",
                "-v", f"{self.tree.resolve().as_posix()}:/workspace",
                "-v", f"{oracle_dir.resolve().as_posix()}:/workspace/oracle:ro",
                "-w", "/workspace",
                "-e", f"PYTHONHASHSEED={seed}",
                "-e", "PYTHONDONTWRITEBYTECODE=1",
                "-e", "AEOLUS_SANDBOX=1",
                "-e", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
                "python:3.11-slim",
                *cmd
            ]
            t = time.monotonic()
            try:
                p = subprocess.run(container_cmd, capture_output=True, text=True, timeout=timeout)
                return RunResult(p.returncode, (p.stdout + p.stderr)[-12000:], time.monotonic() - t)
            except subprocess.TimeoutExpired as e:
                return RunResult(124, f"container timeout after {timeout}s\n{(e.stdout or b'')[-2000:]!r}", time.monotonic() - t)

        # Subprocess mode: emit warning once per session
        if not Sandbox._warned_subprocess:
            Sandbox._warned_subprocess = True
            print("[WARNING: INSECURE SANDBOX] Running in subprocess mode. Subprocess execution does not provide "
                  "a network or filesystem boundary. Use --sandbox docker or --sandbox podman for isolation.",
                  file=sys.stderr)

        t = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=self.tree, env=self.env(seed), capture_output=True,
                               text=True, timeout=timeout)
            return RunResult(p.returncode, (p.stdout + p.stderr)[-12000:], time.monotonic() - t)
        except subprocess.TimeoutExpired as e:
            return RunResult(124, f"timeout after {timeout}s\n{(e.stdout or b'')[-2000:]!r}", time.monotonic() - t)

    @staticmethod
    def pytest_available() -> bool:
        try:
            import pytest  # noqa: F401
            return True
        except ImportError:
            return False

    def tests(self, target: str, label: str, seed: str = "0", timeout: int = 300) -> tuple[dict, RunResult]:
        """Run one test directory -> ({test_id: {outcome, message}}, RunResult)."""
        if not (self.tree / target).exists():
            return {}, RunResult(5, f"{target}: no such directory", 0.0)
        use_pytest = self.runner == "pytest" or (self.runner == "auto" and self.pytest_available())
        out = self.work / f"res_{label}_{seed}.json"
        if use_pytest:
            return self._pytest(target, label, seed, timeout)
        r = self.run([sys.executable, RUNNER, target, str(out), label], timeout, seed)
        try:
            return json.loads(out.read_text(encoding="utf-8")), r
        except (OSError, json.JSONDecodeError):
            return {}, r

    def _pytest(self, target, label, seed, timeout):
        import xml.etree.ElementTree as ET
        junit = self.work / f"junit_{label}_{seed}.xml"
        cmd = [sys.executable, "-m", "pytest", target, "-q", "--import-mode=importlib",
               "-p", "no:cacheprovider", "-c", str(self.empty_ini), "--rootdir", str(self.tree),
               f"--junitxml={junit}"]
        if label == "oracle":
            cmd.append("--noconftest")
        r = self.run(cmd, timeout, seed)
        res = {}
        try:
            for tc in ET.parse(junit).getroot().iter("testcase"):
                key = f"{tc.get('classname', label)}::{tc.get('name')}"
                bad = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
                res[key] = {"outcome": "pass" if bad is None else "fail",
                            "message": (bad.get("message") or "")[:1500] if bad is not None else ""}
        except (OSError, ET.ParseError):
            pass
        return res, r
