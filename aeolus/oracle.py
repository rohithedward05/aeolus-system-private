"""Oracle store: known-answer values and conformance tests.
Only the spec_analyst and checker roles may write. Sealed by sha256 manifest."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

WRITERS = {"spec_analyst", "checker"}
NAME_RE = re.compile(r"^(test_[\w]+\.py|kat_[\w]+\.json|golden/[\w./-]+)$")


class OracleError(Exception):
    pass


class Oracle:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root.parent / (self.root.name + ".manifest.json")
        self._lock = threading.RLock()
        if not self.manifest_path.exists():
            self._save({"files": {}, "writes": []})

    def _load(self) -> dict:
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def _save(self, m: dict) -> None:
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.manifest_path)          # atomic: concurrent readers never see a partial file

    @staticmethod
    def valid_name(name: str) -> bool:
        return bool(NAME_RE.match(name)) and ".." not in name

    def write(self, role: str, name: str, content: str, ticket: str | None = None) -> None:
        if role not in WRITERS:
            raise OracleError(f"role '{role}' may not write to the oracle")
        if not self.valid_name(name):
            raise OracleError(f"invalid oracle file name '{name}'")
        with self._lock:
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists():
                try:
                    os.chmod(p, 0o666)
                except OSError:
                    pass
            # Normalize to \n to ensure deterministic cross-platform hashes
            norm_content = content.replace("\r\n", "\n")
            raw_bytes = norm_content.encode("utf-8")
            p.write_bytes(raw_bytes)
            try:
                os.chmod(p, 0o444)
            except OSError:
                pass
            m = self._load()
            m["files"][name] = hashlib.sha256(raw_bytes).hexdigest()
            m["writes"].append({"role": role, "name": name, "ticket": ticket,
                                "ts": round(time.time(), 3)})
            self._save(m)

    def read(self, name: str) -> str:
        with self._lock:
            return (self.root / name).read_text(encoding="utf-8")

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._load()["files"])

    def write_count(self) -> int:
        with self._lock:
            return len(self._load()["writes"])

    def verify(self) -> list[str]:
        """Return list of problems (empty = intact)."""
        with self._lock:
            m, problems = self._load()["files"], []
            for name, digest in m.items():
                p = self.root / name
                if not p.exists():
                    problems.append(f"missing: {name}")
                else:
                    data = p.read_bytes()
                    norm_data = data.replace(b"\r\n", b"\n")
                    if hashlib.sha256(data).hexdigest() != digest and hashlib.sha256(norm_data).hexdigest() != digest:
                        problems.append(f"modified: {name}")
            for p in self.root.rglob("*"):
                if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
                    continue
                if p.is_file() and p.relative_to(self.root).as_posix() not in m:
                    problems.append(f"unregistered: {p.relative_to(self.root)}")
            return problems

    def manifest_hash(self) -> str:
        with self._lock:
            return hashlib.sha256(json.dumps(self._load()["files"], sort_keys=True).encode()).hexdigest()

    def owner(self, name: str) -> str | None:
        """Ticket that last wrote this oracle file."""
        with self._lock:
            for w in reversed(self._load()["writes"]):
                if w["name"] == name:
                    return w["ticket"]
            return None

    def tests_for(self, tickets: set) -> set[str]:
        with self._lock:
            return {n for n in sorted(self._load()["files"]) if n.startswith("test_") and self.owner(n) in tickets}

    def export_to(self, dest: Path, test_scope: set | None = None) -> None:
        """Export data files always; test files only if in scope (None = all)."""
        with self._lock:
            for name in sorted(self._load()["files"]):
                if name.startswith("test_") and test_scope is not None and name not in test_scope:
                    continue
                out = Path(dest) / name
                out.parent.mkdir(parents=True, exist_ok=True)
                if out.exists():
                    try:
                        os.chmod(out, 0o666)
                    except OSError:
                        pass
                out.write_bytes((self.root / name).read_bytes())
                try:
                    os.chmod(out, 0o444)
                except OSError:
                    pass
