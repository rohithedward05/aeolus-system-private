from __future__ import annotations

import json
import sys

from ..models import FC, Failure
from ..sandbox import Sandbox
from .base import Agent

BENCH = "bench/realtime_margin.py"


class Performance(Agent):
    role = "performance"

    def applies(self, patch, ticket) -> bool:
        return ticket.perf_gate or any(seg in p.split("/") for p in patch for seg in ("signals", "sky", "gateway"))

    def run(self, patch: dict, packet) -> Failure | None:
        rt, t = self.rt, packet.ticket
        if not self.applies(patch, t):
            return None
        with Sandbox(rt.repo, rt.oracle, patch) as sb:
            if not (sb.tree / BENCH).exists():
                rt.ledger.append("perf", self.role, t.id, status="no_benchmark")
                return (Failure(FC.PERF_MISS, "performance", f"perf-gated ticket needs {BENCH} printing JSON {{'margin': x}}")
                        if t.perf_gate else None)
            r = sb.run([sys.executable, BENCH], rt.cfg.step_timeout_s)
            try:
                margin = float(json.loads([l for l in r.out.splitlines() if l.startswith("{")][-1])["margin"])
            except (IndexError, KeyError, ValueError, json.JSONDecodeError):
                return Failure(FC.ENV, "performance", "benchmark produced no parsable result", log=r.out[-1500:])
            ok = margin >= rt.cfg.perf_threshold
            rt.ledger.append("perf", self.role, t.id, margin=margin, threshold=rt.cfg.perf_threshold, ok=ok)
            if ok or not rt.cfg.enforce_perf:
                return None
            prof = sb.run([sys.executable, "-m", "cProfile", "-s", "cumtime", BENCH], rt.cfg.step_timeout_s)
        resp = self.ask("Real-time margin is below target. Choose the optimisation strategy from the profile.",
                        {"margin": margin, "target": rt.cfg.perf_threshold, "profile_top": prof.out[:3000]}, packet)
        return Failure(FC.PERF_MISS, "performance", f"real-time margin {margin:.2f}x < {rt.cfg.perf_threshold}x; "
                       f"strategy={resp.get('strategy')}: {resp.get('task')}", {"margin": margin, "strategy": resp.get("strategy")})
