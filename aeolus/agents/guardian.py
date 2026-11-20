"""Red-Line Guardian. Deterministic, parallel to the Checker, beats every other agent."""
from __future__ import annotations

from ..guards import scan, validate_patch
from ..models import FC, Failure


class Guardian:
    role = "guardian"

    def __init__(self, rt):
        self.rt = rt

    def run(self, patch: dict, ticket: str) -> Failure | None:
        viol = scan(patch)
        paths = validate_patch(patch)
        self.rt.ledger.append("guardian", self.role, ticket, ok=not (viol or paths),
                              violations=[f"{v.rule}@{v.path}:{v.line}" for v in viol][:20] + paths[:20])
        if paths:
            return Failure(FC.REDLINE, "guardian", f"path integrity violation: {'; '.join(paths[:3])}",
                           {"paths": paths})
        if viol:
            red = [v for v in viol if v.kind == "redline"]
            first = (red or viol)[0]
            return Failure(FC.REDLINE, "guardian", f"{first.rule}: {first.message} ({first.path}:{first.line})",
                           {"violations": [v.__dict__ for v in viol][:10]})
        return None
