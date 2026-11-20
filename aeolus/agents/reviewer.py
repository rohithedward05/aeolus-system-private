from __future__ import annotations

import json
import re

from ..models import FC, Failure
from ..sandbox import Sandbox
from .base import Agent

LICENSES = json.loads((__import__("pathlib").Path(__file__).parent.parent / "data" / "licenses.json").read_text(encoding="utf-8"))
GPL_IMPORT = re.compile(r"^\s*(import|from)\s+(gnuradio|gnss_sdr|pyfgi|fgi_gsrx)\b", re.M)
RISKY = re.compile(r"\b(eval|exec)\(|__import__\(|pickle\.loads?\(")


DEP_RE = re.compile(r"^([A-Za-z0-9_.\-]+)\s*(\[[^\]]*\])?\s*((==|>=|<=|~=|!=|<|>).*)?$")


def parse_deps(text: str | None) -> set[str]:
    deps = set()
    for line in (text or "").splitlines():
        s = line.strip().rstrip(",").strip().strip("\"'")
        if not s or s.startswith(("#", "[", "-")) or "=" in s.split("[")[0].split("<")[0].split(">")[0].split("~")[0].split("!")[0].replace("==", ""):
            continue
        m = DEP_RE.match(s)
        if m:
            deps.add(m.group(1).lower().replace("_", "-"))
    return deps


def classify(pkg: str) -> str:
    for cls, names in LICENSES.items():
        if pkg in names:
            return cls
    return "unknown"


class Reviewer(Agent):
    role = "reviewer"

    def run(self, patch: dict, packet) -> Failure | None:
        rt, t = self.rt, packet.ticket
        changes: list[str] = []
        for path, content in patch.items():
            if not content:
                continue
            if path.endswith(".py"):
                if GPL_IMPORT.search(content):
                    rt.ledger.append("review", self.role, t.id, ok=False, reason="gpl_import", path=path)
                    return Failure(FC.LICENSE, "reviewer", f"GPL tool imported into the engine ({path}); GPL tools connect only via files/sockets")
                if RISKY.search(content):
                    changes.append(f"{path}: avoid eval/exec/__import__/pickle (security, compiled-core friendliness)")
            if path.split("/")[-1].startswith("requirements") or path.endswith("pyproject.toml"):
                new = parse_deps(content) - parse_deps(rt.repo.read(path))
                for pkg in sorted(new):
                    c = classify(pkg)
                    if c == "copyleft":
                        rt.ledger.append("review", self.role, t.id, ok=False, reason="copyleft_dep", pkg=pkg)
                        return Failure(FC.LICENSE, "reviewer", f"dependency '{pkg}' is GPL/AGPL: conflicts with the closed core / sovereignty rule")
                    if c == "unknown":
                        changes.append(f"dependency '{pkg}': licence unknown; justify and record in THIRD_PARTY_NOTICES before adding")
        static = self._static(patch, t.id)
        changes += static
        resp = self.ask("Review this patch for quality, security and spec alignment.",
                        {"patch": {k: (v or "")[:6000] for k, v in patch.items()}, "requirements": packet.requirements}, packet)
        if not resp.get("approve", False):
            changes += [str(c) for c in resp.get("changes", [])] or ["reviewer rejected without comments"]
        rt.ledger.append("review", self.role, t.id, ok=not changes, changes=changes[:10])
        return Failure(FC.REVIEW, "reviewer", "; ".join(changes)[:1500], {"changes": changes}) if changes else None

    def _static(self, patch, ticket) -> list[str]:
        py = [p for p, c in patch.items() if c and p.endswith(".py")]
        if not py or "ruff" not in self.rt.cfg.static_tools:
            return []
        with Sandbox(self.rt.repo, self.rt.oracle, patch) as sb:
            import sys
            r = sb.run([sys.executable, "-m", "ruff", "check", "--select", "E9,F63,F7,F82", "--output-format", "concise", *py], 120)
        if "No module named ruff" in r.out:
            self.rt.ledger.append("static_skipped", self.role, ticket, tool="ruff")
            return []
        return [f"ruff: {l}" for l in r.out.splitlines() if l.strip() and r.rc != 0][:10]
